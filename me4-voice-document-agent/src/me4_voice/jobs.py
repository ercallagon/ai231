"""Durable agent tasks: one supervised SQLite worker running registered task kinds step by step.

Run the worker beside the voice server, against the same --jobs-db:
  PYTHONPATH=src python -m me4_voice.jobs --db data/jobs.sqlite worker

A job is a row that outlives the browser and the worker. Each provider call is a step:
the worker records its intent (``inflight``) before calling, and stores the step's output
in the same transaction that clears the intent. On restart, a job with no call in flight
resumes from its last checkpoint. A job whose call was in flight when the worker died has
an unknown provider outcome, so it becomes ``interrupted`` and is not called again until
someone explicitly retries it. A retry reuses any step output already stored.

Every kind uses the same interface: a task ID, status, per-step progress (``job_steps``), structured
errors, and cancellation. Cancelling a queued or stopped task ends it at once; a running task stops
before its next step (a provider call already in flight is never cut off mid-request).
"""

import argparse
from datetime import date
import hashlib
from contextlib import closing, contextmanager
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import sys
from time import perf_counter, sleep, time
import uuid

from . import research


KIND = "web_research"
ACTIVE = ("queued", "running")
RETRYABLE = ("interrupted", "failed", "cancelled")
FINISHED = ("completed", *RETRYABLE)
LIVE = ("queued", "running", "awaiting_approval")
WEB_NOT_CONFIGURED = "Web research isn't configured on this Swift, so nothing was searched. Add a Tavily key, then retry."
CANCELLABLE = ("queued", "interrupted", "failed", "awaiting_approval")
POLL_SECONDS = 0.25
HEARTBEAT_SECONDS = 5
STALE_SECONDS = 90  # longer than one run (Tavily 20 s + OpenRouter 30 s timeouts), so a busy worker is not "stopped"
SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL, request TEXT NOT NULL,
  gathered TEXT, result TEXT, inflight TEXT, reason TEXT, runs INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL, updated_at REAL NOT NULL, finished_at REAL);
CREATE TABLE IF NOT EXISTS job_events (
  job_id TEXT NOT NULL, at REAL NOT NULL, event TEXT NOT NULL, detail TEXT);
CREATE INDEX IF NOT EXISTS jobs_by_status ON jobs (status, created_at);
CREATE TABLE IF NOT EXISTS worker_heartbeat (
  id INTEGER PRIMARY KEY CHECK (id = 1), pid INTEGER NOT NULL, started_at REAL NOT NULL, beat_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS job_steps (
  job_id TEXT NOT NULL, step TEXT NOT NULL, status TEXT NOT NULL, output TEXT, error TEXT,
  attempts INTEGER NOT NULL DEFAULT 0, started_at REAL, finished_at REAL, PRIMARY KEY (job_id, step));
"""
COLUMNS = {"cancel_requested": "INTEGER NOT NULL DEFAULT 0", "error": "TEXT",
           "approval": "TEXT", "archived_at": "REAL"}  # added to older databases


class Cancelled(Exception):
    pass


class AwaitingApproval(Exception):
    """A consequential step needs a person's decision on exactly this plan."""

    def __init__(self, plan):
        super().__init__("approval required")
        self.plan = plan


def plan_digest(plan):
    return hashlib.sha256(json.dumps(plan, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class TaskError(Exception):
    """A known task failure with a stable code; message is safe to show."""

    def __init__(self, code, message, *, retryable=True):
        super().__init__(message)
        self.code, self.retryable = code, retryable


def error_detail(code, message, step=None, retryable=True):
    return {"code": code, "message": str(message)[:300], "step": step, "retryable": retryable}


@contextmanager
def connect(path):
    """One short transaction; commits on success."""
    with closing(sqlite3.connect(path, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        with db:
            yield db


def initialize(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=5)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)
        present = {row[1] for row in db.execute("PRAGMA table_info(jobs)")}
        for name, kind in COLUMNS.items():
            if name not in present:
                db.execute(f"ALTER TABLE jobs ADD COLUMN {name} {kind}")
        db.commit()


def event(db, job_id, name, detail=None):
    db.execute("INSERT INTO job_events VALUES (?,?,?,?)",
               (job_id, time(), name, None if detail is None else json.dumps(detail, ensure_ascii=False)))


def update(db, job_id, **fields):
    fields["updated_at"] = time()
    names = ", ".join(f"{name}=?" for name in fields)
    db.execute(f"UPDATE jobs SET {names} WHERE id=?", (*fields.values(), job_id))


def web_research_request(request):
    question = str(request.get("question", "")).strip()
    if not question:
        raise ValueError("Enter a web research question.")
    return {"question": question, "domains": list(request.get("domains", ())),
            "research_date": research.now().date().isoformat()} | {
        field: request[field] for field in ("conversation_id", "turn_request_id", "first_party") if request.get(field)}


# kind -> (ID prefix, request validator). Workers bind each kind to a step handler.
KINDS = {KIND: ("wr", web_research_request)}


def set_document_index(path, document_db):
    """The server's current document index, for tasks that compute from it. Never taken from a task request."""
    with connect(path) as db:
        db.execute("CREATE TABLE IF NOT EXISTS server_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.execute("INSERT OR REPLACE INTO server_settings VALUES ('document_index', ?)", (str(document_db),))


def document_index(path):
    with connect(path) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='server_settings'").fetchone() is None:
            return None
        row = db.execute("SELECT value FROM server_settings WHERE key='document_index'").fetchone()
    return row[0] if row else None


def submit_task(path, kind, request, *, document_db=None):
    if kind not in KINDS:
        raise ValueError(f"Unknown task kind: {kind}")
    prefix, validate = KINDS[kind]
    request = validate(request)
    if document_db is not None:
        request["document_index"] = str(Path(document_db).resolve())
    job_id = f"{prefix}-{uuid.uuid4().hex[:16]}"
    now = time()
    with connect(path) as db:
        db.execute("INSERT INTO jobs (id, kind, status, request, created_at, updated_at) VALUES (?,?,?,?,?,?)",
                   (job_id, kind, "queued", json.dumps(request, ensure_ascii=False), now, now))
        event(db, job_id, "submitted")
    return job_id


def submit(path, question, domains=()):
    return submit_task(path, KIND, {"question": question, "domains": list(domains)})


def step_view(row):
    elapsed = (row["finished_at"] - row["started_at"]) * 1000 if row["finished_at"] and row["started_at"] else None
    return {"step": row["step"], "status": row["status"], "attempts": row["attempts"],
            "elapsed_ms": round(elapsed, 1) if elapsed is not None else None,
            "error": json.loads(row["error"]) if row["error"] else None}


def view(row, events=None, steps=()):
    job = {"id": row["id"], "kind": row["kind"], "status": row["status"],
           "request": json.loads(row["request"]), "inflight": row["inflight"], "reason": row["reason"],
           "error": json.loads(row["error"]) if row["error"] else None,
           "approval": json.loads(row["approval"]) if row["approval"] else None,
           "cancel_requested": bool(row["cancel_requested"]),
           "runs": row["runs"], "created_at": row["created_at"], "updated_at": row["updated_at"],
           "finished_at": row["finished_at"], "archived_at": row["archived_at"], "search_stored": row["gathered"] is not None,
           "steps": [step_view(step) for step in steps],
           "result": public_result(row["result"])}
    from . import task_status

    job["title"] = task_status.label(job)
    job["progress"] = {"done": sum(s["status"] == "done" for s in job["steps"]), "current": row["inflight"]}
    if events is not None:
        job["events"] = [{"at": e["at"], "event": e["event"]} for e in events]
    return job


def public_result(raw):
    """File contents stay in the database; views carry the manifest and links."""
    result = json.loads(raw) if raw else None
    if isinstance(result, dict) and "files" in result:
        result = {k: v for k, v in result.items() if k != "files"}
    return result


def stored_files(path, job_id):
    with connect(path) as db:
        row = db.execute("SELECT kind, status, result FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not row or not row["result"]:
        return None
    return {"kind": row["kind"], "status": row["status"], "files": json.loads(row["result"]).get("files")}


def overview(path, limit=20):
    """The most recently updated tasks, for natural status questions (newest first)."""
    with connect(path) as db:
        rows = db.execute("SELECT * FROM jobs WHERE archived_at IS NULL ORDER BY updated_at DESC LIMIT ?", (limit,)).fetchall()
        steps = steps_of(db, [row["id"] for row in rows])
    return [view(row, steps=steps.get(row["id"], ())) for row in rows]


def latest(path, kind, conversation_id, statuses=("completed",)):
    """The newest task of a kind started from one conversation (for "change it" follow-ups)."""
    with connect(path) as db:
        row = db.execute(f"SELECT id, request FROM jobs WHERE kind=? AND status IN ({','.join('?' * len(statuses))}) "
                         "AND json_extract(request, '$.conversation_id')=? ORDER BY created_at DESC LIMIT 1",
                         (kind, *statuses, conversation_id)).fetchone()
    return (row["id"], json.loads(row["request"])) if row else None


def research_turns(path, conversation_id, request_ids):
    """Research receipts for visible conversation turns, so a reconnect keeps following them."""
    if not request_ids:
        return {}
    with connect(path) as db:
        rows = db.execute("SELECT id, kind, status, json_extract(request, '$.turn_request_id') AS turn_request_id "
                          "FROM jobs WHERE kind=? AND json_extract(request, '$.conversation_id')=? "
                          f"AND json_extract(request, '$.turn_request_id') IN ({','.join('?' * len(request_ids))}) "
                          "ORDER BY created_at", (KIND, conversation_id, *request_ids)).fetchall()
    return {row["turn_request_id"]: {key: row[key] for key in ("id", "kind", "status")} for row in rows}


def conversation_repositories(path, conversation_id, limit=10):
    """GitHub repositories that tasks of one conversation produced ("rename it" follow-ups), newest first.

    A site task that stopped after its repository step (live 2026-11-29: Pages refused with HTTP 403 after the push)
    still produced that repository on the user's account, so "change that page" and "rename it" can reach it."""
    with connect(path) as db:
        rows = db.execute("SELECT id, kind, status, request, result FROM jobs WHERE status IN ('completed','failed',"
                          "'interrupted','cancelled') AND kind IN ('site_task','github_task') "
                          "AND json_extract(request, '$.conversation_id')=? ORDER BY created_at DESC LIMIT 20",
                          (conversation_id,)).fetchall()
        made = {row["job_id"] for row in db.execute(
            f"SELECT job_id FROM job_steps WHERE step='repository' AND status='done' AND job_id IN "
            f"({','.join('?' * len(rows))})", [row["id"] for row in rows])} if rows else set()
    found = []
    for row in rows:
        if row["status"] != "completed":
            if row["kind"] == "site_task" and row["id"] in made:
                request = json.loads(row["request"])
                found.append(request.get("source_repository") or request["repository"])
            continue
        result = json.loads(row["result"] or "{}")
        receipts = result.get("receipts")
        names = [((receipts or {}).get("repository") or {}).get("full_name")] if isinstance(receipts, dict) else [
            r.get("full_name") or r.get("repository") for r in receipts or [] if r.get("op") != "delete_repository"]
        found += [n for n in names if n]
    return list(dict.fromkeys(found))[:limit]


def steps_of(db, job_ids):
    rows = db.execute(f"SELECT * FROM job_steps WHERE job_id IN ({','.join('?' * len(job_ids))}) "
                      "ORDER BY started_at, rowid", job_ids).fetchall() if job_ids else []
    grouped = {}
    for row in rows:
        grouped.setdefault(row["job_id"], []).append(row)
    return grouped


def get(path, job_id, events=False):
    with connect(path) as db:
        row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        rows = db.execute("SELECT at, event FROM job_events WHERE job_id=? ORDER BY rowid",
                          (job_id,)).fetchall() if row and events else None
        steps = steps_of(db, [job_id]).get(job_id, ()) if row else ()
    return view(row, rows, steps) if row else None


def recent(path, limit=10, *, archived=False):
    with connect(path) as db:
        condition = "IS NOT NULL" if archived else "IS NULL"
        rows = db.execute(f"SELECT * FROM jobs WHERE archived_at {condition} ORDER BY created_at DESC LIMIT ?",
                          (limit,)).fetchall()
        steps = steps_of(db, [row["id"] for row in rows])
    return [view(row, steps=steps.get(row["id"], ())) for row in rows]


def set_archived(db, *, job_id=None, archived=True):
    now = time()
    state = "NULL" if archived else "NOT NULL"
    target = " AND id=?" if job_id is not None else ""
    statuses = ",".join("?" for _ in FINISHED)
    params = (now if archived else None, now, *FINISHED, *((job_id,) if target else ()))
    rows = db.execute(f"UPDATE jobs SET archived_at=?, updated_at=? WHERE archived_at IS {state} "
                      f"AND status IN ({statuses}){target} RETURNING id", params).fetchall()
    for row in rows:
        event(db, row["id"], "archived" if archived else "restored")
    return len(rows)


def archive(path, job_id, *, archived=True):
    """Hide a finished job without changing its status, evidence or history."""
    with connect(path) as db:
        set_archived(db, job_id=job_id, archived=archived)
    row = get(path, job_id)
    return row if row and row["status"] in FINISHED else None


def archive_finished(path):
    with connect(path) as db:
        return set_archived(db)


def counts(path):
    with connect(path) as db:
        return {row["status"]: row["n"] for row in db.execute("SELECT status, count(*) AS n FROM jobs GROUP BY status")}


def worker_status(path):
    """Whether a worker has written a heartbeat recently. Read-only; never touches the worker lock."""
    with connect(path) as db:
        row = db.execute("SELECT pid, started_at, beat_at FROM worker_heartbeat WHERE id=1").fetchone()
    if row is None:
        return {"running": False, "last_heartbeat_s": None}
    age = max(0.0, time() - row["beat_at"])
    return {"running": age < STALE_SECONDS, "last_heartbeat_s": round(age, 1), "started_at": row["started_at"]}


def retry(path, job_id):
    """Explicitly requeue an interrupted, failed or cancelled job. Returns the job, or None if not retryable."""
    with connect(path) as db:
        row = db.execute("SELECT status, inflight FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row or row["status"] not in RETRYABLE:
            return None
        update(db, job_id, status="queued", inflight=None, reason=None, error=None, finished_at=None,
               cancel_requested=0, archived_at=None)
        # A step whose outcome was unknown is attempted again; completed steps are reused.
        db.execute("DELETE FROM job_steps WHERE job_id=? AND status!='done'", (job_id,))
        event(db, job_id, "retry_requested", {"after": row["status"], "unknown_step": row["inflight"]})
    return get(path, job_id)


def decide(path, job_id, approval_id, approve):
    """Record a person's decision on the pending plan. Returns the job, or None if nothing matches."""
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT status, approval FROM jobs WHERE id=?", (job_id,)).fetchone()
        approval = json.loads(row["approval"]) if row and row["approval"] else None
        if not row or row["status"] != "awaiting_approval" or not approval or approval["id"] != approval_id \
                or approval.get("decision"):
            return None
        approval |= {"decision": "approved" if approve else "rejected", "decided_at": time()}
        if approve:
            update(db, job_id, status="queued", approval=json.dumps(approval, ensure_ascii=False))
            event(db, job_id, "approved", {"approval_id": approval_id})
        else:
            update(db, job_id, status="cancelled", reason="approval_rejected", finished_at=time(),
                   approval=json.dumps(approval, ensure_ascii=False),
                   error=json.dumps(error_detail("approval_rejected", "The plan was rejected; nothing was written.",
                                                 "approval", retryable=False)))
            event(db, job_id, "rejected", {"approval_id": approval_id})
    if not approve:
        from . import task_graph

        task_graph.forget(path, job_id)
    return get(path, job_id)


def cancel(path, job_id):
    """Cancel a task. Returns the job, or None if it has already finished or does not exist."""
    with connect(path) as db:
        row = db.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            return None
        if row["status"] in CANCELLABLE:
            update(db, job_id, status="cancelled", inflight=None, reason="cancelled", finished_at=time(),
                   error=json.dumps(error_detail("cancelled", "Cancelled before it finished.", retryable=True)))
            event(db, job_id, "cancelled")
        elif row["status"] == "running":
            update(db, job_id, cancel_requested=1)
            event(db, job_id, "cancel_requested")
        else:
            return None
    return get(path, job_id)


def recover(path):
    """Run once at worker start, before claiming work. Only one worker runs at a time."""
    with connect(path) as db:
        rows = db.execute("SELECT id, inflight, cancel_requested FROM jobs WHERE status='running'").fetchall()
        for row in rows:
            if row["cancel_requested"]:
                update(db, row["id"], status="cancelled", reason="cancelled", inflight=None, finished_at=time(),
                       error=json.dumps(error_detail("cancelled", "Cancelled while the worker was stopped.",
                                                     row["inflight"])))
                event(db, row["id"], "cancelled")
            elif row["inflight"]:
                step = row["inflight"]
                update(db, row["id"], status="interrupted", reason=f"{step}_outcome_unknown",
                       error=json.dumps(error_detail("outcome_unknown", f"The worker stopped during {step}; "
                                                     "retry explicitly to run it again.", step)))
                db.execute("UPDATE job_steps SET status='unknown' WHERE job_id=? AND step=?", (row["id"], step))
                event(db, row["id"], "interrupted", {"unknown_step": step})
            else:
                update(db, row["id"], status="queued")
                event(db, row["id"], "resumed")
    return len(rows)


class Steps:
    """The job-table side of a running task's steps: the cancel check and recorded step outputs. The steps
    themselves run on LangGraph (task_graph.GraphSteps)."""

    def __init__(self, worker, row):
        self.worker, self.job_id, self.row = worker, row["id"], row

    def check(self):
        with connect(self.worker.path) as db:
            if db.execute("SELECT cancel_requested FROM jobs WHERE id=?", (self.job_id,)).fetchone()[0]:
                raise Cancelled()

    def save(self, name, output, event_name=None, detail=None):
        """Record a step completed elsewhere (or migrated) without running it."""
        now = time()
        with connect(self.worker.path) as db:
            db.execute("INSERT OR REPLACE INTO job_steps (job_id, step, status, output, attempts, started_at, "
                       "finished_at) VALUES (?,?,?,?,1,?,?)", (self.job_id, name, "done",
                                                               json.dumps(output, ensure_ascii=False), now, now))
            if event_name:
                event(db, self.job_id, event_name, detail)


class Worker:
    def __init__(self, path, gather=None, select=None, handlers=None):
        self.path = path
        self.gather = gather or research.gather
        self.select = select or research.select
        from . import github_task, report, site_task  # registers their kinds

        self.handlers = {KIND: self.web_research, site_task.KIND: site_task.Handler(),
                         github_task.KIND: github_task.Handler(), report.LOCAL_KIND: report.local_file,
                         **(handlers or {})}
        self.started_at, self.last_beat = time(), 0.0

    def beat(self):
        if time() - self.last_beat < HEARTBEAT_SECONDS:
            return
        with connect(self.path) as db:
            db.execute("INSERT OR REPLACE INTO worker_heartbeat VALUES (1, ?, ?, ?)",
                       (os.getpid(), self.started_at, time()))
        self.last_beat = time()

    def claim(self):
        """Atomically move the oldest queued job to running: two workers can never both claim one job."""
        with connect(self.path) as db:
            # A follow-up edit waits while the task it builds on is still live (steering mid-build).
            row = db.execute("UPDATE jobs SET status='running', runs=runs+1, updated_at=? WHERE id=(SELECT j.id FROM "
                             "jobs j WHERE j.status='queued' AND NOT EXISTS (SELECT 1 FROM jobs b WHERE "
                             "b.id=json_extract(j.request, '$.base_task') AND b.status IN ('queued','running',"
                             "'awaiting_approval')) ORDER BY j.created_at LIMIT 1) AND status='queued' RETURNING *",
                             (time(),)).fetchone()
            if row:
                event(db, row["id"], "claimed")
        return row

    def finish(self, job_id, status, result=None, reason=None, error=None):
        with connect(self.path) as db:
            update(db, job_id, status=status, inflight=None, reason=reason, finished_at=time(),
                   error=None if error is None else json.dumps(error, ensure_ascii=False),
                   result=None if result is None else json.dumps(result, ensure_ascii=False))
            event(db, job_id, status, {"reason": reason} if reason else None)

    def run(self, row):
        handler = self.handlers.get(row["kind"])
        try:
            if handler is None:
                raise TaskError("unknown_task_kind", f"No worker handler for {row['kind']}.", retryable=False)
            from . import task_graph  # LangGraph's durable functional API runs every step

            result = task_graph.run(self, row, handler)
        except AwaitingApproval as pause:
            approval = {"id": f"ap-{uuid.uuid4().hex[:12]}", "digest": plan_digest(pause.plan), "plan": pause.plan,
                        "requested_at": time()}
            with connect(self.path) as db:
                update(db, row["id"], status="awaiting_approval", inflight=None,
                       approval=json.dumps(approval, ensure_ascii=False))
                event(db, row["id"], "approval_requested", {"approval_id": approval["id"]})
            return
        except Cancelled:
            self.finish(row["id"], "cancelled", reason="cancelled",
                        error=error_detail("cancelled", "Cancelled at a step boundary.", retryable=True))
            return
        except TaskError as error:
            self.finish(row["id"], "failed", reason=f"{error.code}: {error}"[:300],
                        error=error_detail(error.code, error, self.current(row["id"]), error.retryable))
            return
        except (OSError, RuntimeError, ValueError) as error:
            # The provider answered with an error or the request failed: the outcome is known.
            self.finish(row["id"], "failed", reason=f"{type(error).__name__}: {error}"[:300],
                        error=error_detail("provider_error", f"{type(error).__name__}: {error}",
                                           self.current(row["id"])))
            return
        self.finish(row["id"], "completed", result)
        from . import task_graph

        task_graph.forget(self.path, row["id"])

    def current(self, job_id):
        with connect(self.path) as db:
            row = db.execute("SELECT step FROM job_steps WHERE job_id=? AND status='failed' "
                             "ORDER BY finished_at DESC LIMIT 1", (job_id,)).fetchone()
        return row["step"] if row else None

    def web_research(self, steps, request):
        question, domains = request["question"], tuple(request["domains"])
        started = perf_counter()
        today = date.fromisoformat(request["research_date"]) if request.get("research_date") else research.now().date()
        authority_usage = None
        first_party = request.get("first_party", False)

        def require_search_key():
            if self.gather is research.gather:
                try:
                    research.api_key()
                except ValueError:
                    raise TaskError("web_not_configured", WEB_NOT_CONFIGURED) from None

        if first_party and not domains:
            def resolve_authority():
                require_search_key()
                hosts, usage = research.authority_domains(question)
                return [list(hosts), usage]

            domains, authority_usage = steps.run("authority", resolve_authority)
            if not domains:
                return research.authority_abstention() | {"usage": {"openrouter": authority_usage}}
        legacy = steps.row["gathered"]
        if legacy and steps.stored("search") is None:  # stored by an older worker
            steps.save("search", json.loads(legacy))
        def search():
            require_search_key()
            query, plan = research.initial_search(question, today, domains)
            return self.gather(query, domains, **plan)

        gathered = steps.run("search", search, done_event="search_stored",
                             detail=lambda value: {"sources": len(value["evidence"])})
        if not legacy:
            with connect(self.path) as db:
                update(db, steps.job_id, gathered=json.dumps(gathered, ensure_ascii=False))
        evidence = gathered["evidence"]
        if first_party:
            evidence = [row for row in evidence if research.domain_match(row["url"], domains, secure=True)]
        def select():
            return list(self.select(question, evidence, **({"today": today} if self.select is research.select else {})))

        result, model_ms, model_usage = steps.run("select", select) if evidence else select()
        if first_party and result.get("reason") in {"no_source_text", "insufficient_evidence"}:
            result = research.authority_abstention(domains)
        return {**result, "timing_ms": {"search": gathered["search_ms"], "model": model_ms,
                                        "worker_run": (perf_counter() - started) * 1000},
                "usage": {"tavily": gathered["usage"], "openrouter": research.merged(authority_usage, model_usage)
                          if authority_usage else model_usage}}

    def serve(self, once=False):
        recover(self.path)
        while True:
            self.beat()
            row = self.claim()
            if row is not None:
                self.run(row)
            elif once:
                return
            else:
                sleep(POLL_SECONDS)


def single_worker_lock(path):
    lock = open(f"{path}.worker-lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit("Another ME4 job worker is already running for this database.")
    return lock


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", required=True, type=Path, help="job database (separate from the document index)")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("worker", help="run the single supervised worker until stopped")
    submit_cmd = commands.add_parser("submit", help="queue a web research job")
    submit_cmd.add_argument("question")
    submit_cmd.add_argument("--domain", action="append", default=[])
    status_cmd = commands.add_parser("status", help="show one job, or recent jobs")
    status_cmd.add_argument("job_id", nargs="?")
    retry_cmd = commands.add_parser("retry", help="explicitly requeue an interrupted or failed job")
    retry_cmd.add_argument("job_id")
    args = parser.parse_args()
    initialize(args.db)
    if args.command == "worker":
        lock = single_worker_lock(args.db)
        print(f"ME4 job worker ready on {args.db}", flush=True)
        try:
            Worker(args.db).serve()
        except KeyboardInterrupt:
            pass
        finally:
            lock.close()
        return
    if args.command == "submit":
        output = get(args.db, submit(args.db, args.question, args.domain))
    elif args.command == "status":
        output = get(args.db, args.job_id, events=True) if args.job_id else recent(args.db)
    else:
        output = retry(args.db, args.job_id)
    if output is None:
        parser.exit(1, "No such job, or it cannot be retried in its current state.\n")
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    from me4_voice.jobs import main as package_main  # one module instance for kinds and exception types

    package_main()
