"""Background tasks on LangGraph's durable functional API (ME4_TASK_ENGINE=graph while qualifying).

Each job is one LangGraph thread (thread_id = job ID) checkpointed by SqliteSaver with synchronous durability:
every step is a LangGraph task whose output is checkpointed, a finished step is reused when the job resumes after
a restart, failure or retry, and a consequential step pauses with interrupt() until a person approves exactly
that plan. The jobs table stays the queue and registry (claim, heartbeat, cancel, retry, approvals UI).

Swift keeps one rule LangGraph does not have: an external call whose outcome is unknown is never repeated
automatically. Its intent is durable before the call (jobs.inflight and a running step row), so a worker that dies
mid-call leaves the job interrupted until a person retries it (jobs.recover, unchanged).
"""

import json
import os
from pathlib import Path
import sqlite3
from time import time

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.func import entrypoint, task
from langgraph.types import Command, interrupt

from . import jobs

GRAPH_VERSION = 1  # a checkpoint written by another version of the task code is never resumed


def checkpoints(path):
    """The owner-only checkpoint store beside the jobs database."""
    target = Path(path).with_suffix(".checkpoints.sqlite")
    os.close(os.open(target, os.O_CREAT | os.O_WRONLY, 0o600))
    return SqliteSaver(sqlite3.connect(target, check_same_thread=False))


@task
def step(name, call):
    """One checkpointed step: LangGraph stores its output, and a finished step is reused on resume."""
    return call()


class GraphSteps:
    """The step interface task handlers use (jobs.Steps), backed by LangGraph tasks and interrupts."""

    def __init__(self, worker, row):
        self.worker, self.job_id, self.row = worker, row["id"], row
        self.check = jobs.Steps(worker, row).check

    def stored(self, name):
        """Output of a step a pre-LangGraph worker finished (graph steps keep their output in checkpoints)."""
        with jobs.connect(self.worker.path) as db:
            row = db.execute("SELECT output FROM job_steps WHERE job_id=? AND step=? AND status='done' AND output IS "
                             "NOT NULL", (self.job_id, name)).fetchone()
        return None if row is None else json.loads(row["output"])

    def save(self, name, output, event_name=None, detail=None):
        jobs.Steps(self.worker, self.row).save(name, output, event_name, detail)

    def status(self, name):
        with jobs.connect(self.worker.path) as db:
            row = db.execute("SELECT status FROM job_steps WHERE job_id=? AND step=?", (self.job_id, name)).fetchone()
        return row and row["status"]

    def run(self, name, call, *, done_event=None, detail=None, reused_event=None):
        self.check()
        legacy = self.stored(name)
        if legacy is not None or self.status(name) == "done":  # reused: the checkpoint (or older worker's) output
            with jobs.connect(self.worker.path) as db:
                jobs.event(db, self.job_id, reused_event or f"{name}_reused")
        if legacy is not None:  # still a LangGraph task, so later steps keep their checkpoint positions
            return step(name, lambda: legacy).result()

        def execute():
            with jobs.connect(self.worker.path) as db:  # intent is durable before the provider sees the request
                db.execute("INSERT INTO job_steps (job_id, step, status, attempts, started_at) VALUES (?,?,?,1,?) "
                           "ON CONFLICT (job_id, step) DO UPDATE SET status='running', attempts=attempts+1, "
                           "started_at=excluded.started_at, finished_at=NULL, error=NULL",
                           (self.job_id, name, "running", time()))
                jobs.update(db, self.job_id, inflight=name)
                jobs.event(db, self.job_id, f"dispatch_{name}")
            try:
                output = call()
            except BaseException as error:
                code = error.code if isinstance(error, jobs.TaskError) else "provider_error"
                with jobs.connect(self.worker.path) as db:
                    db.execute("UPDATE job_steps SET status='failed', finished_at=?, error=? WHERE job_id=? AND "
                               "step=?", (time(), json.dumps(jobs.error_detail(code, f"{type(error).__name__}: "
                                                                                     f"{error}", name)),
                                          self.job_id, name))
                raise
            with jobs.connect(self.worker.path) as db:
                db.execute("UPDATE job_steps SET status='done', finished_at=? WHERE job_id=? AND step=?",
                           (time(), self.job_id, name))
                jobs.update(db, self.job_id, inflight=None)
                if done_event:
                    jobs.event(db, self.job_id, done_event, detail(output) if callable(detail) else detail)
            return output

        output = step(name, execute).result()
        self.check()
        return output

    def approve(self, plan):
        """Pause for a person's decision on exactly this plan; continue only with an approval of its digest."""
        digest = jobs.plan_digest(plan)
        decision = interrupt({"plan": plan, "digest": digest})
        if decision.get("digest") != digest or decision.get("decision") != "approved":
            raise jobs.TaskError("approval_mismatch", "The approval does not match this plan; nothing was written.",
                                 retryable=False)
        receipt = {"approval_id": decision["approval_id"], "digest": digest, "decided_at": decision["decided_at"]}
        if self.status("approval") != "done":
            self.save("approval", receipt, "approval_used", {"approval_id": decision["approval_id"]})
        return receipt


def run(worker, row, handler):
    """Run or resume one job's thread. Returns the handler's result; raises jobs.AwaitingApproval when paused."""
    saver = checkpoints(worker.path)
    config = {"configurable": {"thread_id": row["id"]}, "metadata": {"graph_version": GRAPH_VERSION}}
    try:
        saved = saver.get_tuple(config)
        if saved and saved.metadata.get("graph_version") != GRAPH_VERSION:
            saver.delete_thread(row["id"])
            raise jobs.TaskError("engine_changed", "Swift was updated while this task was paused; retry to run it "
                                 "again from the start (finished writes are checked first).")
        approval = json.loads(row["approval"]) if row["approval"] else None
        if saved is None:  # a fresh thread: graph step rows without their checkpoint are not reusable
            with jobs.connect(worker.path) as db:
                db.execute("DELETE FROM job_steps WHERE job_id=? AND output IS NULL", (row["id"],))
            value = {"job_id": row["id"]}
        elif approval and approval.get("decision") == "approved":
            value = Command(resume={"approval_id": approval["id"], "digest": approval["digest"],
                                    "decision": "approved", "decided_at": approval["decided_at"]})
        else:
            value = None  # resume after a restart, failure or retry: finished steps are reused
        job = entrypoint(checkpointer=saver)(
            lambda _: handler(GraphSteps(worker, row), json.loads(row["request"])))
        result = job.invoke(value, config, durability="sync")
        if isinstance(result, dict) and (paused := result.get("__interrupt__")):
            raise jobs.AwaitingApproval(paused[0].value["plan"])
        return result
    finally:
        saver.conn.close()


def forget(path, job_id):
    """A completed job's checkpoints are no longer needed (its result is in the jobs table)."""
    saver = checkpoints(path)
    try:
        saver.delete_thread(job_id)
    finally:
        saver.conn.close()
