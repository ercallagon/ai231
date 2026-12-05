"""Natural task awareness: "What's running?", "How's the website?", "Continue the last task", "Stop that task",
"What did you finish?" — resolved by the server from durable job state, without task IDs.

Speech never claims more than the job record proves: only a completed job is "finished", a running job with a
cancel request is "stopping", and interrupted, failed or cancelled work is named as such. Interrupting Swift's
speech never reaches this module; only an explicit request to stop a task cancels one.
"""

import re
from time import time

from . import jobs

OPS = ("status", "continue", "cancel", "finished")
STEP_WORDS = {"generate": "writing the code", "test": "testing it in a browser", "repair": "fixing a failed check",
              "retest": "re-testing the fix", "plan": "preparing the publish plan", "repository": "creating the repository",
              "push": "pushing the commit", "pages": "turning on GitHub Pages", "verify": "checking the live site",
              "read": "reading the repository", "search": "searching", "select": "choosing sources",
              "authority": "identifying the requested source", "answer": "writing the answer",
    "destination": "checking the GitHub destination", "public_search": "searching public sources",
    "public_select": "verifying research evidence", "public_search_2": "checking more public sources",
    "public_select_2": "verifying research evidence", "create_target": "creating the target repository",
    "publish_report": "publishing and reading back the report"}
KIND_WORDS = {"site_task": {"website", "site", "page", "app", "game", "build", "repo", "repository"},
              "web_research": {"research", "search", "question", "lookup"}}
GENERIC = {"task", "tasks", "job", "jobs", "the", "that", "this", "my", "last", "latest", "current", "one", "it",
           "background", "work", "thing"}
RECENT_S = 7 * 24 * 3600
CANCEL_VERB = re.compile(r"\b(?:stop|cancel|abort|kill|halt|terminate|scrap|call off)\b", re.I)
TASK_NOUN = re.compile(r"\b(?:task|job|build|building|website|site|page|app|game|research|search|repo|repository)s?\b",
                       re.I)
AFFIRM = re.compile(r"(?:yes|yeah|yep|yup|sure|ok(?:ay)?|please|do it|go ahead|confirm(?:ed)?|stop it|cancel it)"
                    r"(?:[\s,]+(?:yes|please|stop it|cancel it|do it|go ahead|thanks))*", re.I)
CONFIRM = "Should I stop the "
PUBLICATION_REPLY = re.compile(
    r"(?:ask (?:me )?(?:for approval|before (?:publishing|you publish))|"
    r"(?:and )?(?:verify|check) (?:the published report|that (?:it|the report) was published)\b.*|"
    r"(?:has|did) (?:that(?: research| report| publication)?|it|the research|the report|the publication) (?:been published|publish|finish)|"
    r"(?:where|what|which) (?:did (?:it|that|the report) (?:go|publish)|(?:repository|repo|branch|commit|url|link)\b.*)|"
    r"(?:give|show|tell) me (?:its|the|that) (?:repository|repo|branch|commit|artifact|report|url|link)\b.*|"
    r"how(?:'s| is) (?:that|the|my) (?:research|publication|report)(?: going)?|"
    r"what (?:step|stage) is (?:it|the research) on|"
    r"(?:is|was) (?:it|that|the (?:research|report|publication)) (?:been )?(?:published|done|finished|complete|completed|ready)(?: yet)?|"
    r"did (?:it|that|the (?:research|report)) (?:get published|go through|work)|"
    r"what(?:'s| is) the (?:repository|repo|branch|commit|url|link)\b.*)", re.I)
APPROVE_PUBLICATION = re.compile(r"(?:yes|yeah|yep|sure|go ahead|(?:i )?approve(?: (?:it|that|the plan))?)", re.I)
REJECT_PUBLICATION = re.compile(r"(?:no|no thanks|reject (?:it|that|the plan)|do not publish|don't publish)", re.I)
CORRECT_REPOSITORY = re.compile(
    r"(?:actually[ ,]+)?(?:(?:use|i meant) (?:the )?repo(?:sitory)?(?: named)?|"
    r"change (?:the )?repo(?:sitory)? to) (.+?)(?: instead)?", re.I)

FAST = [
    (r"^(?:what'?s|what is|what are you)\s+(?:running|in progress|working on|doing in the background)"
     r"|^(?:any|are there any)\s+(?:tasks?|jobs?)\s+running|^(?:show|list)\s+(?:my\s+)?(?:tasks|jobs)", "status", None),
    (r"^(?:how'?s|how is|how are)\s+(?:the|my|that)\s+(.+?)(?:\s+(?:going|coming along|doing|getting on))?", "status", 1),
    (r"^(?:what|which)\s+(?:did|have)\s+you\s+(?:finish|finished|complete|completed|done)(?:\s+.*)?"
     r"|^what'?s\s+(?:finished|done)|^what\s+is\s+(?:finished|done)", "finished", None),
    (r"^(?:(?:can|could|would)\s+you\s+)?(?:please\s+)?(?:stop|cancel|abort|kill|call off)\s+"
     r"(?:the|that|this|my)\s+((?:last\s+|current\s+)?"
     r"(?:[\w-]+\s+){0,3}(?:task|job|build|website|site|research))", "cancel", 1),
    (r"^(?:(?:can|could|would)\s+you\s+)?(?:please\s+)?(?:continue|resume|retry|restart|finish)\s+"
     r"(?:the|that|this|my)\s+((?:last\s+)?"
     r"(?:[\w-]+\s+){0,3}(?:task|job|build|website|site|research))", "continue", 1),
]


def command(text):
    """(op, reference) for explicit task phrasings, else None. 'Stop' alone is never a task command."""
    clean = re.sub(r"^(?:hey\s+swift[,!.]?\s*)", "", " ".join(text.split()), flags=re.IGNORECASE).rstrip(" .!?")
    for pattern, op, group in FAST:
        if match := re.fullmatch(f"(?:{pattern})", clean, re.IGNORECASE):
            return op, (match[group] or "").strip() if group else ""
    return None


def label(job):
    request = job["request"]
    if job["kind"] == "site_task":
        from .site_task import site_title

        title = site_title(request.get("goal") or "")
        return request.get("repository", title) if title == "Site build" else title
    if job["kind"] == "github_task" and request.get("research_date"):
        from .research_publication import scope

        try:
            topic = scope(request["instruction"])["question"]
        except ValueError:
            topic = ""
        text = f"Publish research on {topic}" if topic else "Publish research"
    else:
        text = request.get("goal") or request.get("question") or job["kind"].replace("_", " ")
    text = " ".join(str(text).split())
    return text if len(text) <= 80 else text[:77].rsplit(" ", 1)[0] + "…"


def noun(job):
    return {"site_task": "site task", "web_research": "research task"}.get(job["kind"], "task")


def describe(job):
    """One truthful spoken sentence for a job."""
    what, status, result = f"The {noun(job)} “{label(job)}”", job["status"], job.get("result") or {}
    done = job["progress"]["done"]
    if status == "completed":
        if job["kind"] == "github_task":
            writes = [r for r in (result.get("receipts") or []) if r.get("op") == "write_files"
                      and r.get("repository") and r.get("branch") and r.get("commit") and r.get("files")]
            if writes:
                return " ".join(
                    f"Verified {r['repository']}, branch {r['branch']}, commit {r['commit']}. "
                    + " ".join(file["url"] for file in r["files"] if file.get("url"))
                    for r in writes)
        tests = result.get("tests") or {}
        checks = (f", {tests['checks_passed']} of {tests['checks_run']} behaviour checks passed"
                  if tests.get("checks_run") else "")
        if result.get("url"):
            commit = ((result.get("receipts") or {}).get("push") or {}).get("commit", "")
            return f"{what} is finished and published at {result['url']}" + (
                f" (commit {commit[:7]})" if commit else "") + f"{checks}."
        if job["kind"] == "site_task":
            count = len(result.get("manifest") or [])
            files = f"{count} file" + ("s" if count != 1 else "")
            return f"{what} is finished: {files} built and tested{checks}. " \
                   "It is not published."
        if job["kind"] == jobs.KIND and result.get("status") == "abstained":
            return f"{what} finished without a verified answer."
        return f"{what} is finished; the answer is in Tasks."
    if status == "running":
        if job["cancel_requested"]:
            return f"{what} is stopping at its next step."
        step = STEP_WORDS.get(job["progress"]["current"] or "", "working")
        return f"{what} is running: {step}" + (f", {done} step{'s' * (done != 1)} done." if done else ".")
    if status == "queued":
        if job["request"].get("base_task"):
            return f"{what} is queued; it builds on the earlier version once that stops running."
        return f"{what} is queued and will start shortly."
    if status == "awaiting_approval":
        plan = (job.get("approval") or {}).get("plan") or {}
        if job["request"].get("research_date") and plan.get("actions"):
            return "Awaiting approval for this publication: " + ". ".join(plan["actions"]) + "."
        return f"{what} is built and waiting for your approval in Tasks before anything is written to GitHub."
    if status == "interrupted":
        step = (job.get("error") or {}).get("step") or job.get("reason", "").removesuffix("_outcome_unknown")
        return (f"{what} was interrupted while {STEP_WORDS.get(step, step or 'working')}. It is not finished; "
                "say “continue the last task” to resume it.")
    if status == "failed":
        message = (job.get("error") or {}).get("message", "")
        return f"{what} failed and is not finished" + (f": {message.rstrip('.')}." if message else ".")
    if status == "cancelled":
        return f"{what} was cancelled and is not finished."
    return f"{what} is {status.replace('_', ' ')}."


def tokens(text):
    return {t for t in re.findall(r"[a-z0-9]+", text.casefold()) if len(t) > 2 and t not in GENERIC}


class Desk:
    def __init__(self, jobs_db, conversation=None, clock=time):
        self.jobs_db, self.conversation, self.clock = jobs_db, conversation, clock

    def jobs(self):
        cutoff = self.clock() - RECENT_S
        return [job for job in jobs.overview(self.jobs_db) if job["updated_at"] >= cutoff]

    def repositories(self):
        return jobs.conversation_repositories(self.jobs_db, self.conversation) if self.conversation else ()

    def context(self):
        """A small, ID-free summary for the router."""
        return [{"kind": job["kind"], "status": job["status"], "about": label(job)} for job in self.jobs()[:5]]

    def publication_reply(self, question, history, submit=None):
        """Resolve a follow-up in this conversation using jobs, never a model's assertion of approval."""
        from . import research_publication as publication

        clean = question.strip(" .!?").replace("’", "'")
        first = re.split(r"[?.!]\s+", clean, maxsplit=1)[0]
        approve = bool(APPROVE_PUBLICATION.fullmatch(clean))
        reject = bool(REJECT_PUBLICATION.fullmatch(clean))
        status = bool(PUBLICATION_REPLY.fullmatch(first))
        correction = CORRECT_REPOSITORY.fullmatch(clean)
        if not (approve or reject or status or correction):
            return None
        mine = [j for j in self.jobs() if self.conversation and j["kind"] == "github_task"
                and j["request"].get("conversation_id") == self.conversation
                and j["request"].get("research_date")]
        last = history[-1] if history else {}
        previous = last.get("user") or ""
        current_turn = last.get("request_id")
        bound = next((job for job in mine if current_turn
                      and job["request"].get("turn_request_id") == current_turn), None)
        previous_status = PUBLICATION_REPLY.fullmatch(re.split(r"[?.!]\s+", previous.strip(" .!?"), maxsplit=1)[0]
                                                     .replace("’", "'"))
        related = bool(bound or publication.candidate(previous) or previous_status)
        # Approval is resolved only for one pending durable plan in this conversation.
        waiting = [job for job in mine if job["status"] == "awaiting_approval" and job.get("approval")]
        newest = max(mine, key=lambda j: j["created_at"], default=None)
        if correction and related:
            if len(waiting) > 1 or waiting and newest is not waiting[0]:
                return self.answer("Which pending publication should use that repository?", "ambiguous_task", waiting)
            if waiting and bound is not waiting[0] and not previous_status:
                return self.answer("Which pending publication should use that repository?", "ambiguous_task", waiting)
            original = waiting[0]["request"]["instruction"] if waiting else previous
            if not publication.candidate(original):
                return None
            if not waiting and (last.get("status") != "abstained" or any(
                    j["request"].get("instruction") == original for j in mine)):
                return self.answer("That destination is already bound to its job. Give a new publication request.",
                                   "destination_already_bound")
            if submit is None:
                return self.answer("The task worker is unavailable.", "tasks_unavailable")
            try:
                revised = publication.corrected_destination(original, correction[1])
                if waiting:
                    job = waiting[0]
                    if jobs.decide(self.jobs_db, job["id"], job["approval"]["id"], False) is None:
                        return self.answer("The pending plan changed. Nothing was redirected.", "approval_changed")
                from .agent import start_github_task

                return start_github_task({"kind": "github_task", "instruction": revised}, submit)
            except ValueError as error:
                return self.answer(str(error), "destination_unclear")
        names_publication = bool(re.search(r"\b(?:research|publication|published)\b", first, re.I))
        github = [j for j in self.jobs() if self.conversation and j["kind"] == "github_task"
                  and j["request"].get("conversation_id") == self.conversation]
        latest = max(github, key=lambda j: j["created_at"], default=None)
        if status and latest is not None and not latest["request"].get("research_date") \
                and not first.lower().startswith("ask ") and not re.search(r"\bresearch\b", first, re.I):
            return self.answer(describe(latest), None, [latest])
        if status and (first.lower().startswith("ask ") or related or (mine and names_publication)):
            if newest is None:
                return self.answer("There is no publication job or approval plan for this request.", "no_task")
            job = bound or newest
            return self.answer(describe(job), None, [job])
        if approve or reject:
            if not related:
                return (self.answer("There is no pending action tied to that reply.", "no_pending_approval")
                        if mine else None)
            if len(waiting) != 1:
                return self.answer("Which publication plan do you mean?" if waiting else
                                   "There is no publication plan awaiting approval in this conversation.",
                                   "ambiguous_task" if waiting else "no_pending_approval", waiting)
            job = waiting[0]
            if newest is not job or (bound is not job and not previous_status
                                     and previous != job["request"]["instruction"]):
                return self.answer("That reply does not identify the pending publication plan.",
                                   "no_pending_approval")
            changed = jobs.decide(self.jobs_db, job["id"], job["approval"]["id"], approve)
            if changed is None:
                return self.answer("That plan is no longer awaiting a decision.", "approval_changed")
            destination = job["approval"]["plan"]["destination"]["repository"]
            return self.answer(f"Approved the pending plan for {destination}. I’ll report completion after read-back."
                               if approve else f"Rejected the pending plan for {destination}.", None, [changed])
        return None

    def matching(self, reference, candidates):
        words = tokens(reference)
        kinds = {kind for kind, names in KIND_WORDS.items() if words & names}
        topic = words - set().union(*KIND_WORDS.values())
        if kinds:
            candidates = [job for job in candidates if job["kind"] in kinds]
        if topic:
            scored = [(len(topic & (tokens(label(job)) | tokens(job["request"].get("goal") or ""))), job)
                      for job in candidates]
            best = max((score for score, _ in scored), default=0)
            candidates = [job for score, job in scored if score == best and score > 0]
        mine = [job for job in candidates if self.conversation
                and job["request"].get("conversation_id") == self.conversation]
        return mine or candidates

    def run(self, op, reference="", fast=False, *, question=""):
        """An agent outcome for one task request, or None when a fast phrase names no known task."""
        if op == "continue":
            intent = command(question)
            if intent is None or intent[0] != "continue":
                return self.answer("To resume an unfinished job, ask me to continue that task.", "continue_required")
            reference = intent[1]  # never let the model supply a different job's name
        everything = self.jobs()
        named = bool(tokens(reference))
        found = self.matching(reference, everything) if named else everything
        if fast and named and not found:
            return None  # "how is the economy" is not about a task: let the router decide
        if op == "status":
            return self.status(found if named else everything)
        if op == "finished":
            return self.finished(found)
        if op == "cancel":
            return self.cancel([job for job in found if job["status"] in (*jobs.CANCELLABLE, "running")
                                and not job["cancel_requested"]])
        return self.resume(found)

    def answer(self, text, reason=None, jobs_seen=()):
        return {"status": "answered" if reason is None else "abstained", "answer": text, "reason": reason,
                "sources": [], "tasks": [{"id": job["id"], "kind": job["kind"], "status": job["status"]}
                                         for job in jobs_seen]}

    def status(self, found):
        live = [job for job in found if job["status"] in ("queued", "running", "awaiting_approval")]
        attention = [job for job in found if job["status"] in ("interrupted", "failed")]
        newest = max(found, key=lambda job: job["created_at"], default=None)
        if not live and newest is not None and newest["status"] == "completed" and attention:
            # Pi 1.3.10 (2026-12-02): "How is my website task going?" right after a site task completed answered
            # with an older failed one and never the new result. As in ME3 (newest task first), the latest task leads
            # and older unfinished ones follow.
            older = [job for job in attention if job is not newest][:2]
            return self.answer(describe(newest) + " Older and not finished: " + " ".join(describe(job) for job in older),
                               None, [newest, *older])
        shown = (live + attention)[:4]
        if not shown:
            last = next((job for job in found if job["status"] == "completed"), None)
            if last is None:
                return self.answer("Nothing is running, and there are no recent tasks.", None)
            return self.answer("Nothing is running. " + describe(last), None, [last])
        intro = "" if len(shown) == 1 else f"{len(live)} running or waiting" + (
            f", {len(attention)} not finished" if attention else "") + ". "
        return self.answer(intro + " ".join(describe(job) for job in shown), None, shown)

    def finished(self, found):
        completed = [job for job in found if job["status"] == "completed"][:3]
        unfinished = [job for job in found if job["status"] in ("interrupted", "failed", "cancelled")][:2]
        if not completed:
            text = "I haven't finished any tasks recently."
        else:
            text = " ".join(describe(job) for job in completed)
        if unfinished:
            text += " Not finished: " + " ".join(describe(job) for job in unfinished)
        return self.answer(text, None, completed + unfinished)

    def cancel(self, candidates):
        live = [job for job in candidates if job["status"] in ("queued", "running", "awaiting_approval")]
        candidates = live or candidates  # "stop the website" means the one still working
        if not candidates:
            return self.answer("There's no running task to stop.", "no_task")
        if len(candidates) > 1:  # never guess which work to throw away
            names = "; ".join(f"the {noun(job)} “{label(job)}”" for job in candidates[:3])
            return self.answer(f"Which one should I stop? {names}.", "ambiguous_task", candidates[:3])
        job = jobs.cancel(self.jobs_db, candidates[0]["id"])
        if job is None:
            return self.answer(describe(candidates[0]), "not_cancellable", candidates)
        text = (f"I've asked the {noun(job)} “{label(job)}” to stop; it stops at its next step." if job["status"] == "running"
                else f"Cancelled the {noun(job)} “{label(job)}”. Nothing more will run for it.")
        return self.answer(text, None, [job])

    def live(self, reference=""):
        candidates = [job for job in self.matching(reference, self.jobs()) if tokens(reference)] or self.jobs()
        return [job for job in candidates if job["status"] in ("queued", "running", "awaiting_approval")
                and not job["cancel_requested"]]

    def explicit_cancel(self, question):
        """True only when the words ask to stop a task: a stop verb plus a task noun or a live task's topic."""
        if not CANCEL_VERB.search(question):
            return False
        return bool(TASK_NOUN.search(question) or any(tokens(question) & tokens(label(job)) for job in self.live()))

    def ask_to_cancel(self, reference=""):
        """Ask before throwing work away; nothing changes until the user confirms."""
        candidates = self.live(reference)
        if not candidates:
            return self.answer("Okay. Nothing is running, so there's nothing to stop.", None)
        job = candidates[0]
        return self.answer(f"{CONFIRM}{noun(job)} “{label(job)}”? Say yes to stop it; otherwise it keeps running.",
                           "confirm_cancel", [job])

    def confirmed_cancel(self, question, history):
        """The cancel the user just confirmed, or None. Only Swift's own question, answered yes, counts."""
        last = str((history or [{}])[-1].get("swift") or "") if history else ""
        if not last.startswith(CONFIRM) or not AFFIRM.fullmatch(question.strip(" .!?")):
            return None
        about = re.search(r"“(.+?)”", last)
        found = [job for job in self.live() if about and label(job) == about[1]]
        if not found:
            return self.answer("That task isn't running any more, so there's nothing to stop.", None)
        return self.cancel(found)

    def resume(self, found):
        # Work that stopped by accident comes before work the user deliberately cancelled.
        unfinished = sorted((job for job in found if job["status"] in jobs.RETRYABLE),
                            key=lambda job: job["status"] == "cancelled")
        if not unfinished:
            busy = next((job for job in found if job["status"] in ("queued", "running", "awaiting_approval")), None)
            if busy:
                return self.answer(describe(busy), None, [busy])
            return self.answer("There's no unfinished task to continue.", "no_task")
        job = jobs.retry(self.jobs_db, unfinished[0]["id"])
        if job is None:
            return self.answer(describe(unfinished[0]), "not_retryable", unfinished[:1])
        note = (" Anything it may already have written is read back before any step is repeated."
                if unfinished[0]["status"] == "interrupted" else "")
        return self.answer(f"Continuing the {noun(job)} “{label(job)}”. Completed steps are reused.{note}", None, [job])
