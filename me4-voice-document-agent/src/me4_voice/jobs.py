"""Durable background jobs: one supervised SQLite worker, one task type (web research).

Run the worker beside the voice server, against the same --jobs-db:
  PYTHONPATH=src python -m me4_voice.jobs --db data/jobs.sqlite worker

A job is a row that outlives the browser and the worker. Each provider call is a step:
the worker records its intent (``inflight``) before calling, and stores the step's output
in the same transaction that clears the intent. On restart, a job with no call in flight
resumes from its last checkpoint. A job whose call was in flight when the worker died has
an unknown provider outcome, so it becomes ``interrupted`` and is not called again until
someone explicitly retries it. A retry reuses any search already stored.
"""

import argparse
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
RETRYABLE = ("interrupted", "failed")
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
"""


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


def event(db, job_id, name, detail=None):
    db.execute("INSERT INTO job_events VALUES (?,?,?,?)",
               (job_id, time(), name, None if detail is None else json.dumps(detail, ensure_ascii=False)))


def update(db, job_id, **fields):
    fields["updated_at"] = time()
    names = ", ".join(f"{name}=?" for name in fields)
    db.execute(f"UPDATE jobs SET {names} WHERE id=?", (*fields.values(), job_id))


def submit(path, question, domains=()):
    question = question.strip()
    if not question:
        raise ValueError("Enter a web research question.")
    job_id = f"wr-{uuid.uuid4().hex[:16]}"
    now = time()
    with connect(path) as db:
        db.execute("INSERT INTO jobs (id, kind, status, request, created_at, updated_at) VALUES (?,?,?,?,?,?)",
                   (job_id, KIND, "queued", json.dumps({"question": question, "domains": list(domains)}), now, now))
        event(db, job_id, "submitted")
    return job_id


def view(row, events=None):
    job = {"id": row["id"], "kind": row["kind"], "status": row["status"],
           "request": json.loads(row["request"]), "inflight": row["inflight"], "reason": row["reason"],
           "runs": row["runs"], "created_at": row["created_at"], "updated_at": row["updated_at"],
           "finished_at": row["finished_at"], "search_stored": row["gathered"] is not None,
           "result": json.loads(row["result"]) if row["result"] else None}
    if events is not None:
        job["events"] = [{"at": e["at"], "event": e["event"]} for e in events]
    return job


def get(path, job_id, events=False):
    with connect(path) as db:
        row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        rows = db.execute("SELECT at, event FROM job_events WHERE job_id=? ORDER BY rowid",
                          (job_id,)).fetchall() if row and events else None
    return view(row, rows) if row else None


def recent(path, limit=10):
    with connect(path) as db:
        rows = db.execute("SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [view(row) for row in rows]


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
    """Explicitly requeue an interrupted or failed job. Returns the job, or None if not retryable."""
    with connect(path) as db:
        row = db.execute("SELECT status, inflight FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row or row["status"] not in RETRYABLE:
            return None
        update(db, job_id, status="queued", inflight=None, reason=None, finished_at=None)
        event(db, job_id, "retry_requested", {"after": row["status"], "unknown_step": row["inflight"]})
    return get(path, job_id)


def recover(path):
    """Run once at worker start, before claiming work. Only one worker runs at a time."""
    with connect(path) as db:
        rows = db.execute("SELECT id, inflight FROM jobs WHERE status='running'").fetchall()
        for row in rows:
            if row["inflight"]:
                update(db, row["id"], status="interrupted", reason=f"{row['inflight']}_outcome_unknown")
                event(db, row["id"], "interrupted", {"unknown_step": row["inflight"]})
            else:
                update(db, row["id"], status="queued")
                event(db, row["id"], "resumed")
    return len(rows)


class Worker:
    def __init__(self, path, gather=None, select=None):
        self.path = path
        self.gather = gather or research.gather
        self.select = select or research.select
        self.started_at, self.last_beat = time(), 0.0

    def beat(self):
        if time() - self.last_beat < HEARTBEAT_SECONDS:
            return
        with connect(self.path) as db:
            db.execute("INSERT OR REPLACE INTO worker_heartbeat VALUES (1, ?, ?, ?)",
                       (os.getpid(), self.started_at, time()))
        self.last_beat = time()

    def claim(self):
        with connect(self.path) as db:
            row = db.execute("SELECT * FROM jobs WHERE status='queued' ORDER BY created_at LIMIT 1").fetchone()
            if row:
                update(db, row["id"], status="running", runs=row["runs"] + 1)
                event(db, row["id"], "claimed")
        return row

    def dispatch(self, job_id, step):
        # Intent is durable before the provider sees the request.
        with connect(self.path) as db:
            update(db, job_id, inflight=step)
            event(db, job_id, f"dispatch_{step}")

    def finish(self, job_id, status, result=None, reason=None):
        with connect(self.path) as db:
            update(db, job_id, status=status, inflight=None, reason=reason, finished_at=time(),
                   result=None if result is None else json.dumps(result, ensure_ascii=False))
            event(db, job_id, status, {"reason": reason} if reason else None)

    def run(self, row):
        job_id, request = row["id"], json.loads(row["request"])
        question, domains = request["question"], tuple(request["domains"])
        started = perf_counter()
        try:
            gathered = json.loads(row["gathered"]) if row["gathered"] else None
            if gathered is None:
                self.dispatch(job_id, "search")
                gathered = self.gather(question, domains)
                with connect(self.path) as db:
                    update(db, job_id, gathered=json.dumps(gathered, ensure_ascii=False), inflight=None)
                    event(db, job_id, "search_stored", {"sources": len(gathered["evidence"])})
            else:
                with connect(self.path) as db:
                    event(db, job_id, "search_reused")
            if gathered["evidence"]:
                self.dispatch(job_id, "select")
            result, model_ms, model_usage = self.select(question, gathered["evidence"])
        except (OSError, RuntimeError, ValueError) as error:
            # The provider answered with an error or the request failed: the outcome is known.
            self.finish(job_id, "failed", reason=f"{type(error).__name__}: {error}"[:300])
            return
        result = {**result, "timing_ms": {"search": gathered["search_ms"], "model": model_ms,
                                          "worker_run": (perf_counter() - started) * 1000},
                  "usage": {"tavily": gathered["usage"], "openrouter": model_usage}}
        self.finish(job_id, "completed", result)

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
    main()
