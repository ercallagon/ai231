"""One unfamiliar mixed ZIP through the whole agent: intake, indexing, cited answers, a follow-up, an exact
calculation, a generated site with steering, a service restart, approval, publication and task status.

Real: ZIP intake, extraction of every format, FTS retrieval, table calculation, citation verifiers, the HTTP
coordinator, conversation store, durable task registry and worker, headless Chromium when present, and the
official github-mcp-server binary when ME4_TEST_GITHUB_MCP is set (else the REST fallback), against a fake GitHub
API. Doubles: the router, quote selector, table planner and site generator replies (mock model evidence).
"""

import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    from aiohttp.test_utils import TestClient, TestServer
    from me4_voice import agent, jobs, site_task, voice_server, zip_intake
    from me4_voice.index import ingest
except ImportError:
    voice_server = None
from github_doubles import TOKEN, FakeGitHub  # noqa: E402

CONVERSATION = "e2" * 16
# Headless Chromium for browser checks: ME4_TEST_CHROMIUM, else ME4_CHROMIUM, else one on PATH; else skipped.
CHROME = Path(os.environ.get("ME4_TEST_CHROMIUM") or os.environ.get("ME4_CHROMIUM") or shutil.which("chromium")
              or shutil.which("chromium-browser") or "/nonexistent/chromium")
MCP = os.environ.get("ME4_TEST_GITHUB_MCP")
DEFAULTS = {"route": "", "answer": "", "document_query": "", "web_clause": 0, "task_goal": "", "task_publish": False,
            "task_edit": False, "action": "", "action_value": "", "task_op": "", "task_ref": "", "task_repository": ""}
SCRIPT = {  # what a correct router returns for each question
    "commissioning pressure": ({"route": "documents", "document_query": "Kestrel line commissioning pressure"},
                               [r"4\.2 bar"]),
    "gloves": ({"route": "documents", "document_query": "gloves near the Kestrel pumps"}, [r"gloves"]),
    "average yield": ({"route": "data", "document_query": "average Yield of Harbour trials"}, None),
    "Build a one-page site": ({"route": "task", "task_goal": "A one-page site showing the Harbour trial average "
                               "yield of 65.75", "task_publish": True}, None),
    "Also add": ({"route": "task", "task_goal": "Add a note that the Kestrel line is commissioned at 4.2 bar",
                  "task_publish": True, "task_edit": True}, None),
    "safety page": ({"route": "agent"}, [r"4\.2 bar", r"gloves"]),  # the loop gathers the facts first
    "Okay, stop": ({"route": "task_status", "task_op": "cancel"}, None),  # live: dismissals were routed as cancels
    "What did you finish": ({"route": "task_status", "task_op": "finished"}, None),
}


def page(heading, note="", result="65.75"):
    return (f'<!doctype html><html lang="en"><head><title>Harbour trials</title></head><body><h1 id="h">{heading}'
            f'</h1><p id="n">{note}</p><button id="b">Show</button><p id="o"></p><script>document.getElementById("b")'
            f'.onclick = () => {{ document.getElementById("o").textContent = {json.dumps(result)}; }};</script></body></html>')


class Models:
    def __init__(self):
        self.routes = []

    def request_completion(self, prompt, content, name, schema, **kwargs):
        body = json.loads(content)
        if name == "swift_route":
            self.routes.append(body)
            reply, self.patterns = next(v for k, v in SCRIPT.items() if k in body["question"])
            return self.reply(DEFAULTS | reply)
        if name == "grounded_quotes":
            # A plain document question is answered before (without) the router: script it by its own words.
            self.patterns = next((patterns for key, (_, patterns) in SCRIPT.items() if key in body.get("question", "")),
                                 getattr(self, "patterns", None))
            quotes = [next(({"id": row["id"], "quote": sentence} for row in body["evidence"]
                            for sentence in re.split(r"(?<=\.)\s+", " ".join(row["text"].split()))
                            if re.search(pattern, sentence)), None) for pattern in self.patterns]
            quotes = [quote for quote in quotes if quote][:2]  # the loop asks one topic at a time
            return self.reply({"abstain": not quotes, "quotes": quotes})
        if name == "table_query":
            table = next(t for t in body["tables"] if t["sheet"] == "Trials")
            return self.reply({"abstain": False, "table": table["id"], "operation": "average", "column": "Yield",
                               "filters": [{"column": "Site", "op": "eq", "value": "Harbour"}], "group_by": "", "compare_column": "", "across": []})
        if name == "artifact_grounding":
            artifact = next(row["content"] for row in body["artifact_files"] if row["path"] == "index.html")
            excerpts = " ".join(row["quote"] for row in body["sources"])
            facts = [fact for fact in ("65.75", "4.2 bar", "class 2 insulated gloves") if fact in artifact]
            return self.reply({"issues": [fact for fact in facts if fact.casefold() not in excerpts.casefold()]})
        raise AssertionError(name)

    @staticmethod
    def reply(value):
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(value)}}],
                "usage": {"cost": 0.0001}}, 3.0


def generator(goal, existing=None, failures=None):
    safety = "safety page" in goal.casefold()
    note = ("The Kestrel line is commissioned at 4.2 bar. Wear class 2 insulated gloves near the Kestrel pumps."
            if safety else "The Kestrel line is commissioned at 4.2 bar." if existing else "")
    title, result = ("Kestrel safety", "Safety guidance") if safety else ("Harbour average 65.75", "65.75")
    return {"summary": goal[:80], "files": site_task.checked_files([{"path": "index.html",
                                                                      "content": page(title, note, result)}]),
            "checks": [{"click": "#b", "expect": "#o", "contains": result}], "model_ms": 1.0, "usage": {}}


@unittest.skipIf(voice_server is None, "voice requirements not installed")
class EndToEndTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.fake = FakeGitHub()
        self.addCleanup(self.fake.close)
        api = self.fake.url + ("/api/v3" if MCP else "")
        self.enterContext(patch.dict(os.environ, {
            "ME4_GITHUB_TOKEN": TOKEN, "ME4_GITHUB_API": api, "ME4_GITHUB_MCP_COMMAND": f"{MCP} stdio" if MCP else "",
            "ME4_TASK_WORKSPACES": str(self.tmp / "work")}))
        self.models = Models()
        self.enterContext(patch.object(agent, "web_available", return_value=False))
        self.enterContext(patch.object(agent.openrouter, "request_completion", side_effect=self.models.request_completion))
        self.db, self.jobs_db = self.tmp / "documents.sqlite", str(self.tmp / "jobs.sqlite")
        self.handler = site_task.Handler(generator=generator, chromium=CHROME if CHROME.exists() else None,
                                         poll_s=0, polls=3)

    async def app(self):
        client = TestClient(TestServer(voice_server.build_app(self.db, jobs_db=self.jobs_db)))
        await client.start_server()
        return client

    async def turn(self, client, question):
        response = await client.post("/api/turn", json={"question": question, "conversation_id": CONVERSATION})
        self.assertEqual(response.status, 200)
        result = await response.json()
        if result["status"] != "answered":
            self.assertEqual(result["sources"], [], "no partial citations")
        return result

    async def work(self):
        """The worker is its own process in production: run it off the test's event loop."""
        await asyncio.to_thread(jobs.Worker(self.jobs_db, handlers={site_task.KIND: self.handler}).serve, True)

    async def test_a_composite_request_gathers_cited_facts_then_its_task_survives_a_restart(self):
        """The router's agent route: the bounded loop reads two documents, starts one durable publish task whose
        goal carries only verified facts, and the task survives a restart, a dismissal and approval."""
        from mixed_packet import packet

        archive = self.tmp / "packet.zip"
        archive.write_bytes(packet(images=False))
        zip_intake.extract_zip(archive, self.tmp / "docs")
        with closing(sqlite3.connect(self.db)) as connection:
            ingest(connection, self.tmp / "docs")

        def call(name, **arguments):
            return {"id": f"{name}-{len(steps)}", "type": "function",
                    "function": {"name": name, "arguments": json.dumps(arguments)}}

        steps = []
        steps += [[call("search_documents", query="Kestrel line commissioning pressure")],
                  [call("search_documents", query="gloves near the Kestrel pumps")],
                  [call("start_site_task", goal="A one-page Kestrel safety page: commissioned at 4.2 bar; wear class "
                                                "2 insulated gloves near the Kestrel pumps.", publish=True, edit=False,
                        repository="")],
                  "I found both facts in annual-review.pdf and handbook.docx and started the page."]
        seen = []

        def tools(messages, schemas):
            seen.append([m["role"] for m in messages])
            step = steps.pop(0)
            message = ({"role": "assistant", "content": step} if isinstance(step, str)
                       else {"role": "assistant", "content": "", "tool_calls": step})
            return {"choices": [{"finish_reason": "stop", "message": message}], "usage": {"cost": 0.0001}}, 3.0

        client = await self.app()
        with patch.object(agent.openrouter, "request_tools", side_effect=tools):
            build = await self.turn(client, "Make a safety page from our documents with the Kestrel pressure and "
                                            "the glove rule, and publish it")
        self.assertEqual((build["route"], build["status"]), ("agent", "answered"), build)
        self.assertEqual(sorted(Path(s["path"]).name for s in build["sources"]), ["annual-review.pdf", "handbook.docx"])
        self.assertNotIn("That is from", voice_server.spoken(build), "the sources are kept, not read out")
        self.assertIn("“Kestrel safety page”, with publishing subject to your approval in Tasks.", build["answer"])
        task_id = build["task"]["id"]
        self.assertIn("4.2 bar", jobs.get(self.jobs_db, task_id)["request"]["goal"])
        self.assertEqual([t["name"] for t in build["tools"]], ["search_documents", "search_documents", "start_site_task"])
        # Spend covers every paid call of the turn: the router, four loop steps and the two quote selections.
        self.assertAlmostEqual(build["cost_usd"], 7 * 0.0001)
        spend = (await (await client.get("/api/status")).json())["spend"]
        self.assertEqual(spend["today"]["turns"], 1)
        self.assertAlmostEqual(spend["today"]["cost_usd"], 0.0007)

        await self.work()
        self.assertEqual(jobs.get(self.jobs_db, task_id)["status"], "awaiting_approval")
        self.assertEqual(self.fake.writes(), [], "nothing is written to GitHub before approval")
        await client.close()

        jobs.recover(self.jobs_db)  # service restart; the dashboard reconnects to the same conversation
        client = await self.app()
        view = await (await client.get(f"/api/conversations/{CONVERSATION}")).json()
        self.assertEqual([t["route"] for t in view["turns"]], ["agent"])
        dismissed = await self.turn(client, "Okay, stop.")
        self.assertTrue(dismissed["answer"].startswith("Should I stop the site task"), dismissed["answer"])
        self.assertEqual(jobs.get(self.jobs_db, task_id)["status"], "awaiting_approval", "a dismissal stops nothing")

        approval = jobs.get(self.jobs_db, task_id)["approval"]
        await client.post(f"/api/jobs/{task_id}/approval", json={"approval_id": approval["id"], "approve": True})
        await self.work()
        done = jobs.get(self.jobs_db, task_id)
        self.assertEqual(done["status"], "completed", done["error"])
        self.assertEqual(sum(w == ("POST", "/user/repos") for w in self.fake.writes()), 1, "one repository")
        finished = await self.turn(client, "What did you finish?")
        self.assertIn("is finished and published at", finished["answer"])
        self.assertNotIn(TOKEN, json.dumps(view) + finished["answer"])
        await client.close()

    async def test_unfamiliar_zip_to_published_site_across_a_restart(self):
        from mixed_packet import packet

        archive = self.tmp / "packet.zip"
        archive.write_bytes(packet(images=False))
        intake = zip_intake.extract_zip(archive, self.tmp / "docs")
        with closing(sqlite3.connect(self.db)) as connection:
            report = ingest(connection, self.tmp / "docs")
        self.assertEqual(report["files_indexed"], 6, report)  # pdf, pptx, docx, csv, xlsx, md
        self.assertEqual(sorted(Path(s["path"]).name for s in report["skipped"]),
                         ["bad.png", "corrupt.pdf", "empty.pptx", "truncated.xlsx"], "each malformed file fails alone")
        self.assertIn("unsupported_format", {f["status"] for f in intake["files"]})

        client = await self.app()
        pressure = await self.turn(client, "What is the commissioning pressure for the Kestrel line?")
        self.assertEqual((pressure["route"], pressure["status"]), ("documents", "answered"))
        [source] = pressure["sources"]
        self.assertEqual((Path(source["path"]).name, source["locator"]), ("annual-review.pdf", "page 2"))
        self.assertIn("4.2 bar", voice_server.spoken(pressure))
        self.assertEqual(self.models.routes, [], "a plain document question needs no routing call")

        gloves = await self.turn(client, "And what gloves do I need near those pumps?")
        self.assertEqual(Path(gloves["sources"][0]["path"]).name, "handbook.docx")
        self.assertEqual(self.models.routes[-1]["recent_turns"][0]["user"],
                         "What is the commissioning pressure for the Kestrel line?", "the follow-up saw the context")

        average = await self.turn(client, "What is the average yield of the Harbour trials?")
        self.assertEqual(average["route"], "data")
        self.assertIn("65.75", average["answer"])
        self.assertIn("That is from trials", voice_server.spoken(average))

        build = await self.turn(client, "Build a one-page site showing that average and publish it")
        self.assertEqual(build["route"], "task")
        self.assertNotIn("published", build["answer"].replace("Publishing", ""), "no success claimed at start")
        steer = await self.turn(client, "Also add the Kestrel line's pressure to the page and publish that edit")
        self.assertIn("to follow the current build", steer["answer"])
        first, second = build["task"]["id"], steer["task"]["id"]

        await self.work()  # builds and tests the first site; the steered edit waits behind it
        self.assertEqual(jobs.get(self.jobs_db, first)["status"], "awaiting_approval", jobs.get(self.jobs_db, first)["error"])
        self.assertEqual(jobs.get(self.jobs_db, second)["status"], "queued")
        approval = jobs.get(self.jobs_db, first)["approval"]
        self.assertEqual(self.fake.writes(), [], "nothing is written to GitHub before approval")
        await client.close()

        # Service restart, then the dashboard reconnects: conversation, tasks and the pending approval are intact.
        jobs.recover(self.jobs_db)
        client = await self.app()
        view = await (await client.get(f"/api/conversations/{CONVERSATION}")).json()
        self.assertEqual([t["route"] for t in view["turns"]], ["documents", "documents", "data", "task", "task"])
        listed = {job["id"]: job for job in (await (await client.get("/api/jobs")).json())["jobs"]}
        self.assertEqual(listed[first]["approval"]["id"], approval["id"])
        status = await self.turn(client, "What's running?")
        self.assertIn("waiting for your approval", status["answer"])

        # Cancelling unrelated work never touches these tasks.
        other = jobs.submit_task(self.jobs_db, site_task.KIND, {"goal": "An unrelated recipe card"})
        self.assertEqual((await client.post(f"/api/jobs/{other}/cancel")).status, 200)
        self.assertEqual(jobs.get(self.jobs_db, other)["status"], "cancelled")
        self.assertEqual((jobs.get(self.jobs_db, first)["status"], jobs.get(self.jobs_db, second)["status"]),
                         ("awaiting_approval", "queued"))

        approved = await client.post(f"/api/jobs/{first}/approval", json={"approval_id": approval["id"], "approve": True})
        self.assertEqual((await approved.json())["status"], "queued")
        await self.work()  # publishes the first, then the steered edit builds on it and waits for its own approval
        done = jobs.get(self.jobs_db, first)
        self.assertEqual(done["status"], "completed", done["error"])
        self.assertTrue(done["result"]["receipts"]["verify"]["index_sha256"])
        edit = jobs.get(self.jobs_db, second)
        self.assertEqual(edit["status"], "awaiting_approval", edit["error"])
        self.assertEqual(edit["approval"]["plan"]["actions"], ["Commit 1 changed file(s) to main: index.html"])
        await client.post(f"/api/jobs/{second}/approval", json={"approval_id": edit["approval"]["id"], "approve": True})
        await self.work()
        edit = jobs.get(self.jobs_db, second)
        self.assertEqual(edit["status"], "completed", edit["error"])
        full = done["result"]["receipts"]["repository"]["full_name"]
        self.assertIn(b"4.2 bar", self.fake.blobs[self.fake.files_at(full)["index.html"]])
        writes = self.fake.writes()
        self.assertEqual(sum(w == ("POST", "/user/repos") for w in writes), 1, "one repository, no duplicates")
        self.assertEqual(sum(w[0] == "POST" and w[1].endswith("/git/commits") for w in writes), 2)
        if MCP:
            self.assertIn("mcp:push_files", edit["result"]["receipts"]["calls"])

        finished = await self.turn(client, "What did you finish?")
        self.assertIn("is finished and published at", finished["answer"])
        self.assertIn("“Unrelated recipe card” was cancelled and is not finished", finished["answer"])
        self.assertEqual(len(jobs.overview(self.jobs_db)), 3, "no duplicate jobs")
        for text in (json.dumps(view), json.dumps(listed), finished["answer"]):
            self.assertNotIn(TOKEN, text)
        await client.close()
