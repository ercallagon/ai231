"""The bounded tool loop behind the router's "agent" route, with a scripted tool-calling model (mock evidence).

Real: ME4's document answers and quote verification, exact table calculations, the task registry and desk, the
simulated device owner and the loop's guards. Doubles: the tool-calling model and the web search provider.
"""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from me4_voice import agent, agent_loop, devices as device_actions, jobs, research, task_status

CORPUS = {
    "pump-manual.md": "# Pump manual\n\n## Commissioning\n\nThe pump test pressure is 6 bar for 15 minutes.\n\n"
                      "## Safety\n\nIsolate the supply before opening the casing.\n",
    "travel-policy.md": "# Travel policy\n\n## Mileage reimbursement\n\nThe mileage reimbursement rate for private "
                        "car use is 0.65 dollars per mile.\n",
    "travel-policy-confirmation.md": "# Mileage rate confirmation\n\nFinance confirmed the mileage reimbursement rate "
                                    "is 0.65 dollars per mile on 30 June 2026.\n",
    "trials.csv": "Plot,Variety,Yield\nA1,Rex,64.5\nA2,Rex,70.25\nB1,Nova,61\nB2,Nova,67.25\n",
    "supplier.md": "# Supplier review\n\n## Pumps\n\nOur pump supplier is Kestrel Hydraulics of Leeds.\n",
}
IRS = {"url": "https://www.irs.gov/tax-professionals/standard-mileage-rates", "published_date": "2026-06-30",
       "raw_content": "Updated June 30, 2026. The standard mileage rate for business use is 76 cents per mile."}


def call(name, **arguments):
    return {"id": f"c-{name}-{len(json.dumps(arguments))}", "type": "function",
            "function": {"name": name, "arguments": json.dumps(arguments)}}


class Script:
    """Replays tool-calling steps; each step is a list of tool calls or a final text answer."""

    def __init__(self, *steps):
        self.steps, self.seen = list(steps), []

    def __call__(self, messages, tools):
        self.seen.append([dict(m) for m in messages])
        step = self.steps.pop(0)
        message = {"role": "assistant", "content": step} if isinstance(step, str) else {
            "role": "assistant", "content": "", "tool_calls": step}
        return {"choices": [{"finish_reason": "stop", "message": message}],
                "usage": {"total_tokens": 500, "cost": 0.0001}}, 10.0

    def tool_outputs(self):
        return [json.loads(m["content"]) for m in self.seen[-1] if m["role"] == "tool"]


def quote_selector(prompt, content, name, schema, **kwargs):
    """The real verifier checks whatever this returns against the original evidence; tables run exactly."""
    body = json.loads(content)
    if name == "table_query":
        question, table = body["question"], body["tables"][0]["id"]
        plan = {"abstain": False, "table": table, "operation": "average", "column": "Yield", "filters": [],
                "group_by": "", "compare_column": "", "across": []}
        if "A2" in question:
            plan |= {"operation": "list", "filters": [{"column": "Plot", "op": "eq", "value": "A2"}]}
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(plan)}}],
                "usage": {"total_tokens": 100, "cost": 0.0001}}, 5.0
    wanted = ("0.65 dollars per mile", "6 bar for 15 minutes", "Isolate the supply", "76 cents per mile",
              "Kestrel Hydraulics of Leeds")
    quotes = [{"id": row["id"], "quote": w} for row in body["evidence"] for w in wanted if w in row["text"]][:2]
    return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
        {"abstain": not quotes, "quotes": quotes})}}], "usage": {"total_tokens": 100, "cost": 0.0001}}, 5.0


class Harnessed:
    """The tool state driven by the LangChain harness, as the agent route runs it."""

    def __init__(self, loop):
        self.loop = loop

    def __getattr__(self, name):
        return getattr(self.loop, name)

    def run(self, question):
        from me4_voice import harness

        return harness.run(self.loop, question)


class LoopTests(unittest.TestCase):
    def setUp(self):
        from me4_voice import acceptance

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with patch.object(acceptance, "CORPUS", CORPUS):
            self.db, self.jobs_db = acceptance.setup(root)
        self.enterContext(patch.object(agent, "web_available", return_value=True))  # a search key is configured
        self.searches = []

        def search(query, domains=(), **plan):
            self.searches.append(query)
            return {"results": [IRS], "usage": {"credits": 1}}, 3.0

        self.enterContext(patch.object(research, "search", side_effect=search))
        self.enterContext(patch.object(agent.openrouter, "request_completion", side_effect=quote_selector))
        self.owner = device_actions.Devices()
        self.addCleanup(self.owner.close)
        self.desk = task_status.Desk(self.jobs_db, "conv")

    def loop(self, script, **kwargs):
        from me4_voice import voice_server

        loop = agent_loop.Loop(self.db, web=True, devices=self.owner, desk=self.desk, request_tools=script,
                               submit=lambda task: voice_server.submit_site_task(self.jobs_db, "conv", task), **kwargs)
        return Harnessed(loop)

    def test_composes_documents_web_and_exact_arithmetic_with_every_figure_verified(self):
        script = Script([call("search_documents", query="travel policy mileage reimbursement rate")],
                        [call("web_research", query="current IRS business standard mileage rate")],
                        [call("calculate", expression="0.65 * 120"), call("calculate", expression="0.76 * 120")],
                        "Our policy pays 78 dollars for 120 miles; the IRS rate of 76 cents gives 91.2 dollars "
                        "(travel-policy.md, irs.gov).")
        result = self.loop(script).run("How much would our policy pay for 120 miles, and the IRS rate?")
        self.assertEqual((result["status"], result["reason"]), ("answered", None), result)
        self.assertEqual({"web" if s.get("url") else "documents" for s in result["sources"]}, {"web", "documents"})
        self.assertEqual([t["name"] for t in result["tools"]],
                         ["search_documents", "web_research", "calculate", "calculate"])
        self.assertEqual(script.tool_outputs()[-2:], [{"expression": "0.65 * 120", "value": "78"},
                                                      {"expression": "0.76 * 120", "value": "91.2"}])
        self.assertEqual(set(self.searches), {"current IRS business standard mileage rate"})

    def test_the_spoken_answer_is_plain_text_with_swifts_citations_only(self):
        from me4_voice import voice_server

        script = Script([call("search_documents", query="travel policy mileage reimbursement rate")],
                        [call("web_research", query="current IRS business standard mileage rate")],
                        "**Mileage:** the policy pays `0.65` dollars per mile\n- the IRS rate is 76 cents\n\n"
                        "Sources: *Travel policy* (file) and IRS.gov (web).")
        result = self.loop(script).run("Compare our mileage rate with the current IRS rate")
        self.assertEqual(result["answer"], "Mileage: the policy pays 0.65 dollars per mile. the IRS rate is 76 cents")
        speech = voice_server.spoken(result)
        self.assertEqual(speech.count("That is from"), 1)
        self.assertNotRegex(speech, r"[*`]|Sources:")

    def test_a_web_query_never_carries_a_document_only_figure(self):
        script = Script([call("search_documents", query="travel policy mileage rate")],
                        [call("web_research", query="is 0.65 dollars per mile a fair mileage rate")],
                        [call("web_research", query="current IRS mileage rate")], "The IRS rate is 76 cents.")
        result = self.loop(script).run("Is our mileage rate fair compared with the IRS?")
        refusal = json.loads([m for m in script.seen[2] if m["role"] == "tool"][-1]["content"])
        self.assertIn("private document detail", refusal["error"])
        self.assertEqual(set(self.searches), {"current IRS mileage rate"}, "the private figure never reached search")
        self.assertEqual(result["status"], "answered")

    def test_a_web_query_never_carries_a_private_name_the_user_did_not_say(self):
        script = Script([call("search_documents", query="who is our pump supplier")],
                        [call("web_research", query="Kestrel Hydraulics Leeds reviews")],
                        [call("web_research", query="how to choose a reliable pump supplier")], "Check references.")
        self.loop(script).run("Is our pump supplier any good?")
        refusal = json.loads([m for m in script.seen[2] if m["role"] == "tool"][-1]["content"])
        self.assertIn("private document detail ('Kestrel')", refusal["error"])
        self.assertEqual(set(self.searches), {"how to choose a reliable pump supplier"})
        self.searches.clear()
        said = Script([call("search_documents", query="who is our pump supplier")],
                      [call("web_research", query="Kestrel Hydraulics Leeds reviews")], "Here is what I found.")
        self.loop(said).run("Our supplier is Kestrel Hydraulics in Leeds. Are they any good?")
        self.assertEqual(self.searches, ["Kestrel Hydraulics Leeds reviews"], "the user's own words may be searched")
        self.searches.clear()
        tables = Script([call("table_calculation", question="Yield of plot A2")],
                        [call("web_research", query="is a wheat yield of 70.25 good")], "I can't say.")
        self.loop(tables).run("Is plot A2's yield good for wheat?")
        self.assertEqual(self.searches, [], "a value from the user's tables is private too")

    def test_a_calculation_only_uses_figures_a_tool_returned_or_the_user_said(self):
        script = Script([call("calculate", expression="100 - 1.5")], "It is 98.5 degrees higher.")
        result = self.loop(script).run("How much higher is water's boiling point than our sprinkler start temperature?")
        refusal = json.loads(script.seen[1][-1]["content"])
        self.assertIn("figures no tool returned (1.5)", refusal["error"])
        self.assertNotEqual(result["status"], "answered", "98.5 was never computed from verified inputs")
        script = Script([call("calculate", expression="120 * 0.65 * 2")], "It costs 156 dollars.")
        result = self.loop(script).run("At 0.65 dollars a mile, what does a 120 mile trip cost there and back?")
        self.assertEqual((result["status"], result["answer"]), ("answered", "It costs 156 dollars."))

    def test_iso_timestamps_ground_their_date_and_time_parts(self):
        from me4_voice.agent_loop import figures

        commit = '{"sha": "16da5e5c", "date": "2026-11-24T12:34:56Z", "message": "Add ZIP intake"}'
        self.assertTrue({"2026", "11", "24", "12", "34", "56"} <= figures(commit))
        answer = "The latest commit, on November 24, 2026 at 12:34 UTC, added ZIP intake."
        self.assertEqual(figures(answer) - figures(commit), set(), "a read commit's date and time are grounded")
        self.assertIn("25", figures("2026-11-25") - figures(commit), "a different day is still unverified")

    def test_unverified_figures_get_one_correction_then_an_honest_abstention(self):
        script = Script("It would cost 99 dollars.", "It would cost 99 dollars.")
        result = self.loop(script).run("How much is a 120 mile trip?")
        self.assertIn("No tool returned these figures: 99", script.seen[1][-1]["content"])
        self.assertEqual((result["status"], result["reason"], result["sources"]),
                         ("abstained", "unverified_figures", []))
        fixed = self.loop(Script("It would cost 99 dollars.", [call("calculate", expression="0.65 * 120")],
                                 "At 0.65 a mile it is 78 dollars.")).run("At 0.65 a mile, a 120 mile trip?")
        self.assertEqual(fixed["status"], "answered")

    def test_device_and_task_outcomes_are_reported_in_swifts_own_words(self):
        script = Script([call("device_action", action="set_color", value="blue"),
                         call("device_action", action="set_timer", value="5 minutes")],
                        "Done! I've made everything perfect.")
        result = self.loop(script).run("Turn the light blue and set a timer for 5 minutes.")
        self.assertEqual(result["status"], "answered")
        self.assertNotIn("perfect", result["answer"], "no model paraphrase of device outcomes")
        self.assertIn("blue", result["answer"])
        self.assertIn("timer", result["answer"].casefold())
        snapshot = self.owner.snapshot()
        self.assertEqual(snapshot["light"]["color"], "blue")
        self.assertEqual(len(snapshot["schedules"]), 1)

    def test_a_site_goal_carries_only_verified_facts_and_the_receipt_says_what_happens_next(self):
        before = {j["id"] for j in jobs.overview(self.jobs_db)}
        script = Script([call("start_site_task", goal="Checklist: test at 6 bar for 15 minutes", publish=True,
                              edit=False, repository="")],
                        [call("search_documents", query="pump commissioning test pressure")],
                        [call("search_documents", query="pump safety step before opening the casing")],
                        [call("start_site_task", goal="Checklist: test at 6 bar for 15 minutes; isolate the supply "
                                                      "before opening the casing", publish=True, edit=False,
                              repository="")],
                        "Here is the plan from pump-manual.md.")
        result = self.loop(script).run("Build and publish a checklist site from our pump manual's steps.")
        refusal = json.loads([m for m in script.seen[1] if m["role"] == "tool"][-1]["content"])
        self.assertIn("figures no tool returned (15, 6)", refusal["error"])
        [job] = [j for j in jobs.overview(self.jobs_db) if j["id"] not in before]
        self.assertIn("6 bar for 15 minutes", job["request"]["goal"])
        self.assertTrue(job["request"]["publish"])
        self.assertIn("publishing subject to your approval in Tasks", result["answer"])
        self.assertEqual(result["task"]["id"], job["id"])

    def test_a_refused_dependency_cannot_turn_into_a_successful_task_receipt(self):
        before = jobs.overview(self.jobs_db)
        script = Script([call("start_site_task", goal="Prepare a maintenance brief", publish=False,
                              edit=False, repository="")], "I queued the maintenance brief.")
        result = self.loop(script).run("Build a webpage from our uploaded documents on maintenance.")
        self.assertIn("verified evidence", script.tool_outputs()[0]["error"])
        self.assertEqual((result["status"], result["reason"]), ("abstained", "task_not_queued"))
        self.assertNotIn("task", result)
        self.assertEqual(jobs.overview(self.jobs_db), before)

    def test_task_goal_numbered_labels_are_not_treated_as_evidence_figures(self):
        goal = "Show: 1. The date is 16 November 2026. 2. The founding year is 1974. Water level is 2.5 m."
        state = agent_loop.Loop(self.db, submit=lambda _: {"id": "test", "kind": "site_task", "status": "queued"})
        state.ground("16 November 2026", "1974")
        args = {"goal": goal, "edit": False, "publish": False, "repository": ""}
        blocked = state.use("start_site_task", args, "Build a webpage.")
        self.assertIn("(2.5)", blocked["error"])
        state.ground("2.5 m")
        self.assertEqual(state.use("start_site_task", args, "Build a webpage.")["status"], "answered")

    def test_verified_site_locators_are_metadata_not_factual_figures(self):
        submitted = []

        def submit(task):
            submitted.append(task)
            return {"id": "test", "kind": "site_task", "status": "queued"}

        state = agent_loop.Loop(self.db, submit=submit)
        state.sources = [
            {"path": "/docs/minutes.md", "locator": "Approvals (lines 27–29)", "quote": "Approved 12 units."},
            {"url": "https://example.org/archive/2022/report", "quote": "The units are pending delivery."},
        ]
        state.ground("Approved 12 units.")
        goal = "Show 12 approved units. Cite minutes.md, lines 27-29. Cite https://example.org/archive/2022/report."
        args = {"goal": goal, "edit": False, "publish": False, "repository": ""}
        self.assertIn("(27)", state.use("start_site_task", args | {"goal": goal + " Show 27 units."},
                                       "Build a local page.")["error"])
        self.assertIn("(27, 30)", state.use("start_site_task", args | {"goal": goal.replace("29", "30")},
                                       "Build a local page.")["error"])
        self.assertEqual(state.use("start_site_task", args, "Build a local page.")["status"], "answered")
        self.assertEqual(submitted[0]["evidence"], state.sources)

    def test_cancel_through_the_loop_still_needs_explicit_words(self):
        [tide] = [j for j in jobs.overview(self.jobs_db) if j["status"] == "running"]
        script = Script([call("task_status", op="cancel", ref="")], "Okay.")
        result = self.loop(script).run("Okay, stop.")
        self.assertTrue(result["answer"].startswith("Should I stop the site task"))
        self.assertEqual(jobs.get(self.jobs_db, tide["id"])["cancel_requested"], 0)

    def test_only_verified_repository_identifiers_are_exempt_from_the_task_number_guard(self):
        submitted = []
        repo = "test-owner/notes-1783"

        def submit(task):
            submitted.append(task)
            return {"id": "test", "kind": "github_task", "status": "queued"}

        state = agent_loop.Loop(self.db, desk=self.desk, submit=submit)
        question = 'In that repository, open an issue "Improve the chart".'
        with patch.object(jobs, "conversation_repositories", return_value=[repo]) as receipts:
            for goal in (f"Open an issue in {repo.upper()} with 1783 sales.",
                         "Open an issue in another-owner/notes-1783.",
                         "Open an issue in notes-1783.backup.", "Open an issue in notes-4926."):
                with self.subTest(goal=goal):
                    self.assertIn("no tool returned", state.use("start_github_task", {"goal": goal}, question)["error"])
            for name in (repo, f"https://github.com/{repo}", "notes-1783"):
                state = agent_loop.Loop(self.db, desk=self.desk, submit=submit)
                self.assertEqual(state.use("start_github_task", {"goal": f"Open an issue in {name}."},
                                           question)["status"], "answered")
                duplicate = state.use("start_github_task", {"goal": f"Open an issue in {name}."}, question)
                self.assertEqual(duplicate["task_id"], "test")
                self.assertEqual(len(state.receipts), 1)
            receipts.assert_called_with(self.jobs_db, "conv")
        self.assertEqual(submitted, [{"kind": "github_task", "instruction": question}] * 3)

    def test_tool_and_model_failures_are_reported_truthfully(self):
        with patch.object(research, "search", side_effect=RuntimeError("Tavily returned HTTP 502.")):
            script = Script([call("web_research", query="latest Artemis news")],
                            "I couldn't verify the latest Artemis news right now.")
            result = self.loop(script).run("What's the latest Artemis news and when is the next launch?")
        self.assertEqual(script.tool_outputs(), [{"error": "The web_research tool failed (RuntimeError); it was not "
                                                           "verified."}])
        self.assertEqual((result["status"], result["reason"], result["sources"]),
                         ("abstained", "insufficient_evidence", []))

        def down(messages, tools):
            raise RuntimeError("OpenRouter returned HTTP 503.")

        result = self.loop(down).run("Compare our yields with the regional average.")
        self.assertEqual((result["status"], result["reason"], result["sources"]),
                         ("abstained", "model_unavailable", []))

    def test_the_step_and_tool_budgets_end_in_a_truthful_partial_answer(self):
        endless = Script(*[[call("calculate", expression=f"{n} + 1")] for n in range(20)])
        result = self.loop(endless).run("Keep counting.")
        self.assertEqual((result["status"], result["reason"]), ("abstained", "step_limit"))
        self.assertLessEqual(len(result["tools"]), agent_loop.MAX_TOOL_CALLS)

    def test_a_reply_without_tools_never_reports_an_action(self):
        result = self.loop(Script("Understood. I've reset the context.")).run("Never mind.")
        self.assertEqual(result["answer"], agent.NO_ACTION)

    def test_the_loop_cannot_relax_the_issuer_when_it_rewrites_a_web_query(self):
        question = "Use only the official Acme Tools guidance for pump restart."
        rewritten = "Acme reseller advice for restarting a pump"
        script = Script([call("web_research", query=rewritten)], "Use the reseller's guidance.")
        with patch.object(research, "authority_domains", return_value=(("acme-tools.test",), None)) as resolve, \
                patch.object(research, "research", return_value=research.authority_abstention(("acme-tools.test",))) as find:
            result = self.loop(script).run(question)
        resolve.assert_called_once_with(question)
        find.assert_called_once_with(rewritten, ("acme-tools.test",), require_first_party=True)
        self.assertEqual((result["status"], result["reason"], result["sources"]),
                         ("abstained", "first_party_unverified", []))

    def test_arithmetic_is_exact_and_accepts_nothing_but_numbers(self):
        self.assertEqual(agent_loop.arithmetic("0.1 + 0.2"), "0.3")
        self.assertEqual(agent_loop.arithmetic("(70.25 - 65.75) / 65.75 * 100"), "6.8441064639")
        for bad in ("__import__('os').system('id')", "2 ** 1000", "x + 1", "len('a')"):
            with self.subTest(bad=bad), self.assertRaises((ValueError, SyntaxError)):
                agent_loop.arithmetic(bad)

    def test_the_router_hands_composite_requests_to_the_loop(self):
        route = {"route": "agent", "answer": "", "document_query": "", "web_clause": 0, "task_goal": "",
                 "task_publish": False, "task_edit": False, "action": "", "action_value": "", "task_op": "",
                 "task_ref": "", "task_repository": ""}
        router = ({"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(route)}}],
                   "usage": {"total_tokens": 300}}, 4.0)
        script = Script([call("table_calculation", question="average Yield across all plots")],
                        [call("table_calculation", question="Yield of plot A2")],
                        [call("calculate", expression="70.25 - 65.75")],
                        "Plot A2 yielded 70.25, which is 4.5 above the average of 65.75 (trials.csv).")
        structured = lambda prompt, content, name, schema, *args, **k: router if name == "swift_route" else quote_selector(  # noqa: E731
            prompt, content, name, schema, **k)
        with patch.object(agent.openrouter, "request_completion", side_effect=structured), \
                patch.object(agent.openrouter, "request_tools", side_effect=script):
            result = agent.turn(self.db, "How does plot A2 compare with the average yield?", desk=self.desk,
                                devices=self.owner)
        self.assertEqual((result["route"], result["status"]), ("agent", "answered"), result)
        self.assertIn("4.5", result["answer"])
        self.assertTrue(all(Path(s["path"]).name == "trials.csv" for s in result["sources"]))
        system = script.seen[0][0]
        self.assertEqual(system["role"], "system")
        self.assertIn("indexed files trials.csv contain words from this request: search them first", system["content"])
        self.assertNotIn("indexed files", agent_loop.Loop(self.db).messages("Hi")[0]["content"])

    def test_whether_documents_agree_is_answered_from_one_document_retrieval_without_the_router(self):
        # Live round 5: the router sent "Do the documents agree?" to combined or replied invalidly, and the agent
        # searched the wrong file; one hybrid retrieval ranked both documents' passages first.
        match = agent.fast_documents(self.db, "What is the mileage reimbursement rate per mile? Do the documents agree?", [])
        self.assertEqual(match["kind"], "documents")
        self.assertIsNone(agent.fast_documents(self.db, "Do the documents agree on the Orion launch date?", []))

    def test_a_comparison_that_needs_a_computed_figure_goes_to_the_loop(self):
        measured = {  # the router-only run of 2026-11-24 (6 replies each); the rule only reads the user's words
            "Compare our travel policy's mileage rate with the current IRS standard mileage rate": False,
            "How does our mileage rate compare with the IRS rate?": False,
            "Is our mileage rate higher or lower than the IRS standard rate?": False,
            "How much more per mile is the IRS standard rate than our travel policy's rate?": True,
            "How much would a 120 mile trip pay under our policy and under the IRS rate?": True,
            "What percentage of the IRS rate does our policy pay?": True,
            "What is the total of our 3-night hotel cap and today's IRS meal allowance?": True,
        }
        for question, computed in measured.items():
            with self.subTest(question):
                self.assertEqual(bool(agent.COMPUTED.search(question)), computed)

        route = {"route": "combined", "answer": "", "document_query": "travel policy mileage rate", "web_clause": 2,
                 "task_goal": "", "task_publish": False, "task_edit": False, "action": "", "action_value": "",
                 "task_op": "", "task_ref": "", "task_repository": ""}
        router = ({"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(route)}}],
                   "usage": {"total_tokens": 300}}, 4.0)
        script = Script([call("search_documents", query="travel policy mileage reimbursement rate")],
                        [call("web_research", query="current IRS business standard mileage rate")],
                        [call("calculate", expression="0.76 - 0.65")],
                        "The IRS rate of 76 cents is 0.11 dollars more per mile than the policy's 0.65.")
        structured = lambda prompt, content, name, schema, **k: router if name == "swift_route" else quote_selector(  # noqa: E731
            prompt, content, name, schema, **k)
        with patch.object(agent.openrouter, "request_completion", side_effect=structured), \
                patch.object(agent.openrouter, "request_tools", side_effect=script):
            result = agent.turn(self.db, "How much more per mile is the IRS standard rate than our travel policy's "
                                "rate?", desk=self.desk, devices=self.owner, web=True)
        self.assertEqual((result["route"], result["status"]), ("agent", "answered"), result)
        self.assertIn("0.11", result["answer"])

    def test_a_single_route_evidence_abstention_gets_one_loop_attempt_and_capability_limits_never_do(self):
        def routed(**fields):
            route = {"route": "data", "answer": "", "document_query": "How does plot A2 compare with the average?",
                     "web_clause": 0, "task_goal": "", "task_publish": False, "task_edit": False, "action": "",
                     "action_value": "", "task_op": "", "task_ref": "", "task_repository": ""} | fields
            return ({"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(route)}}],
                     "usage": {"total_tokens": 300}}, 4.0)

        refused = {"abstain": True, "table": "", "operation": "list", "column": "", "filters": [], "group_by": "", "compare_column": "", "across": []}

        def structured(prompt, content, name, schema, *args, **k):
            if name == "swift_route":
                return routed()
            if name == "table_query" and "compare" in json.loads(content)["question"]:
                return ({"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(refused)}}],
                         "usage": {"total_tokens": 100}}, 5.0)
            return quote_selector(prompt, content, name, schema, **k)

        script = Script([call("table_calculation", question="average Yield across all plots")],
                        [call("table_calculation", question="Yield of plot A2")],
                        [call("calculate", expression="70.25 - 65.75")], "A2 is 4.5 above the 65.75 average.")
        with patch.object(agent.openrouter, "request_completion", side_effect=structured), \
                patch.object(agent.openrouter, "request_tools", side_effect=script):
            result = agent.turn(self.db, "How does plot A2 compare with the average?", desk=self.desk)
        self.assertEqual((result["route"], result["escalated_from"], result["status"]), ("agent", "data", "answered"))

        unused = Script()
        with patch.object(agent.openrouter, "request_completion", return_value=routed(route="web", web_clause=1,
                                                                                     document_query="")), \
                patch.object(agent.openrouter, "request_tools", side_effect=unused):
            result = agent.turn(self.db, "What is the latest Python release?", desk=self.desk, web=False)
        self.assertEqual((result["route"], result["reason"]), ("web", "web_unavailable"))
        self.assertEqual(unused.seen, [], "a missing capability is reported, not retried through the loop")

    def test_an_interruption_stops_the_loop_before_any_further_tool_runs(self):
        import threading

        cancelled = threading.Event()
        script = Script([call("search_documents", query="pump commissioning test pressure")],
                        [call("device_action", action="set_color", value="red"),
                         call("start_site_task", goal="A pump page", publish=True, edit=False, repository="")],
                        "Done.")
        real = agent.ask_sync

        def ask_then_interrupt(*args, **kwargs):  # the user barges in while the first tool runs
            result = real(*args, **kwargs)
            cancelled.set()
            return result

        before = len(jobs.overview(self.jobs_db))
        with patch.object(agent, "ask_sync", side_effect=ask_then_interrupt):
            result = self.loop(script, cancelled=cancelled).run("Find the test pressure, turn the light red and "
                                                                "build a pump page.")
        self.assertEqual((result["status"], result["reason"], result["answer"]),
                         ("abstained", "interrupted", "Stopped. Nothing was changed."))
        self.assertEqual(len(script.seen), 1, "no model step after the interruption")
        self.assertNotEqual(self.owner.snapshot()["light"].get("color"), "red")
        self.assertEqual(len(jobs.overview(self.jobs_db)), before, "no task started")

        done = threading.Event()
        script = Script([call("device_action", action="set_color", value="blue")],
                        [call("start_site_task", goal="A pump page", publish=True, edit=False, repository="")])
        original = self.owner.run

        def run_then_interrupt(*args):
            receipt = original(*args)
            done.set()
            return receipt

        with patch.object(self.owner, "run", side_effect=run_then_interrupt):
            result = self.loop(script, cancelled=done).run("Turn the light blue and build a pump page.")
        self.assertEqual(result["reason"], "interrupted")
        self.assertTrue(result["answer"].startswith("Stopped. The light is on, blue"), "what already happened is said")
        self.assertEqual(len(jobs.overview(self.jobs_db)), before)

    def test_an_interruption_between_calls_of_one_model_step_stops_the_rest(self):
        import threading

        cancelled, before, original = threading.Event(), len(jobs.overview(self.jobs_db)), self.owner.run
        script = Script([call("device_action", action="set_color", value="green"),
                         call("start_site_task", goal="A pump page", publish=True, edit=False, repository="")], "Done.")

        def run_then_interrupt(*args):
            receipt = original(*args)
            cancelled.set()  # the user barges in after the first call of the same step
            return receipt

        with patch.object(self.owner, "run", side_effect=run_then_interrupt):
            result = self.loop(script, cancelled=cancelled).run("Turn the light green and build a pump page.")
        self.assertEqual(result["reason"], "interrupted")
        self.assertTrue(result["answer"].startswith("Stopped. The light is on, green"), result["answer"])
        self.assertEqual(len(jobs.overview(self.jobs_db)), before, "no task started after the interruption")

    def test_one_step_with_too_many_calls_runs_only_the_tool_budget(self):
        many = [call("calculate", expression=f"{n} + 1") for n in range(agent_loop.MAX_TOOL_CALLS + 2)]
        result = self.loop(Script(many, "Counted.")).run("Count these.")
        self.assertEqual(len(result["tools"]), agent_loop.MAX_TOOL_CALLS)
        self.assertEqual(result["status"], "answered")

    def test_calls_of_one_step_run_in_order_so_guards_see_earlier_results(self):
        import time

        real = agent.ask_sync

        def slow_ask(*args, **kwargs):  # a slower document search must still finish before the web query runs
            time.sleep(0.3)
            return real(*args, **kwargs)

        script = Script([call("search_documents", query="who is our pump supplier"),
                         call("web_research", query="Kestrel Hydraulics pump recalls")],
                        "Your supplier is Kestrel Hydraulics of Leeds.")
        with patch.object(agent, "ask_sync", side_effect=slow_ask):
            self.loop(script).run("Who supplies our pumps, and have there been recalls?")
        self.assertEqual(self.searches, [], "the private supplier name never reached web search")
        self.assertIn("private document detail", script.tool_outputs()[1]["error"])

    def test_a_tool_error_goes_back_to_the_model_as_data(self):
        script = Script([call("calculate", expression="__import__('os')")], "I can only do plain arithmetic.")
        result = self.loop(script).run("Run this expression.")
        self.assertEqual(script.tool_outputs(), [{"error": "ValueError: only numbers with + - * / and parentheses"}])
        self.assertEqual((result["status"], result["tools"]), ("answered", [{"name": "calculate", "ok": False}]))

    def test_a_cancelled_server_turn_signals_its_thread(self):
        import asyncio
        import threading

        from me4_voice import voice_server

        entered, seen = threading.Event(), {}

        def slow_turn(*args, cancelled=None, **kwargs):
            seen["event"] = cancelled
            entered.set()
            cancelled.wait(5)
            return {"status": "abstained", "answer": "", "reason": "interrupted", "route": "agent"}

        class Holder:
            conversations = None
            agent_turn = voice_server.VoiceApp.agent_turn

            def document_db(self):
                return "unused"
            bge_model = None

        async def scenario():
            task = asyncio.create_task(Holder().agent_turn("Do several things"))
            await asyncio.to_thread(entered.wait, 5)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

        with patch.object(agent, "turn", side_effect=slow_turn):
            asyncio.run(scenario())
        self.assertTrue(seen["event"].is_set(), "the interrupted thread is told to stop")


if __name__ == "__main__":
    unittest.main()
