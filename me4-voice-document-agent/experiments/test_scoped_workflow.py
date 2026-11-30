"""Run with PYTHONPATH=src .venv/bin/python -m pytest -q -s experiments/test_scoped_workflow.py."""

from dataclasses import replace
import json
import sqlite3
from threading import Barrier
from unittest.mock import Mock

import pytest

from me4_voice import openrouter, research, voice_server
from me4_voice.agent_loop import arithmetic
from me4_voice.index import ingest
from scoped_workflow import Claim, Plan, Reference, Requirement, exact_table_fact, run, structured_planner, verified_passages


def claim(id, need, text, quote=None, *, url="https://example.org/report", locator="section 1"):
    quote = quote or text
    return Claim(id, need, text, url, locator, quote, f"Evidence: {quote}")


def frozen_reader(*facts):
    return Mock(return_value=facts)


def incumbent_web(facts):
    """Replay the actual quote verifier and speech formatter with frozen selector replies."""
    evidence = [{"id": f.id, "url": f.source, "text": f.original} for f in facts]
    selected = {"abstain": False, "quotes": [{"id": f.id, "quote": f.quote} for f in facts]}
    response = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(selected)}}]}
    answer = research.verify(response, evidence)
    return answer["status"], voice_server.spoken(answer)


def report(case, baseline, result):
    print(json.dumps({"case": case, "baseline": baseline, "status": result.status, "speech": result.speech,
                      "stages": result.stages, "offline_ms": round(result.elapsed_ms, 3)}))


@pytest.mark.parametrize("case,question,need,wrong,quote", [
    ("nba-summary", "Summarize last week's NBA updates.", Requirement("web", "NBA", "weekly update"),
     Requirement("web", "NBA", "podcast title"), "Rookie Awards + Do the Raptors REGRET the Kawhi Trade? | Slam N Jam"),
    ("canberra", "What's its current population?", Requirement("web", "Canberra", "population"),
     Requirement("web", "ACT", "population"), "The ACT's population is nearly 490,000 people."),
])
def test_wrong_scope_and_incomplete_summary(case, question, need, wrong, quote):
    fact = claim("w", wrong, quote)
    baseline, speech = incumbent_web([fact])
    assert baseline == "answered" and quote in speech
    plan = Mock(return_value=Plan((need,), question, use_reference=case == "canberra"))
    reader = frozen_reader(fact)
    result = run(question, plan, {"web": reader}, reference=Reference("Canberra") if case == "canberra" else None)
    if case == "canberra":
        assert reader.call_args.args[0] == f"Canberra: {question}"
    assert result.status == "abstained" and not result.citations
    assert result.stages == ("plan_model", "read_web")
    report(case, baseline, result)


def test_standings_use_only_ranked_names_and_keep_raw_citations():
    q = "Who are the top three teams on east and west conference?"
    groups = (("East", ("76ers", "Hawks", "Pistons"), ("16 | 5 | .762", "12 | 6 | .667", "12 | 6 | .667")),
              ("West", ("Spurs", "Lakers", "Rockets"), ("16 | 4 | .800", "15 | 4 | .789", "15 | 5 | .750")))
    facts, rows = [], []
    for conference, teams, scores in groups:
        original = " ".join(f"| {i} | {team} {team} | {score} |"
                            for i, (team, score) in enumerate(zip(teams, scores), 1))
        aggregate = Requirement("web", conference, "raw")
        rows.append(claim(conference, aggregate, original))
        for i, team in enumerate(teams, 1):
            need = Requirement("web", conference, "team", i)
            facts.append(claim(f"{conference}-{i}", need, team, original))
    baseline, raw = incumbent_web(rows)
    assert "|" in raw and ".762" in raw
    result = run(q, Mock(return_value=Plan(tuple(f.requirement for f in facts), q)), {"web": frozen_reader(*facts)})
    assert result.status == "answered"
    assert result.speech == "East: 76ers, Hawks, and Pistons. West: Spurs, Lakers, and Rockets."
    assert all("|" in c.quote for c in result.citations)
    report("standings", baseline + " with raw speech", result)


def test_combined_parallel_reads_with_authority_and_no_old_context():
    q = "When did Asterhaven start heat service, and when was the IEA founded? Check the IEA's website."
    doc = Requirement("documents", "Asterhaven", "service date")
    web = Requirement("web", "IEA", "foundation date")
    stale = claim("stale", Requirement("documents", "Birch Reach", "seats"), "15 seats")
    local = claim("a", doc, "Asterhaven started heat service on 9 September 2021", url="AH_service_scope.md")
    wrong = claim("w", web, "IEA was founded in 1974", url="https://en.wikipedia.org/wiki/IEA")
    # Held source-availability control, not a claim this page was captured by the live turn.
    official = claim("b", web, "IEA was founded in 1974", url="https://www.iea.org/about")
    plan = Mock(return_value=Plan((doc, web), "when was the IEA founded?", authority="IEA"))
    a = frozen_reader(stale, local)
    b = frozen_reader(wrong)
    denied = run(q, plan, {"documents": a, "web": b}, domains_by_issuer={"iea": ("iea.org",)})
    assert denied.status == "abstained"
    assert b.call_args.args == ("when was the IEA founded?", (web,), ("iea.org",))
    assert not denied.citations
    report("combined-frozen-secondary-only", "answered and cited Wikipedia", denied)

    barrier = Barrier(2, timeout=5)

    def coordinated(*facts):
        def call(*_):
            barrier.wait()  # a serialized executor cannot pass this check
            return facts
        return call

    result = run(q, plan, {"documents": coordinated(stale, local), "web": coordinated(wrong, official)},
                 reference=Reference("Birch Reach"), domains_by_issuer={"iea": ("iea.org",)})
    assert plan.call_args.args == (q, None)
    assert result.status == "answered" and result.citations == (local, official)
    assert "Birch" not in result.speech and "15" not in result.speech
    report("held-out-combined-with-authority", None, result)


def test_local_task_uses_existing_receipt_and_never_binds_repository():
    q = "Build a simple local countdown webpage. Keep it local."
    response = {"id": "mock-job", "kind": "site_task", "status": "queued", "request": {}}
    submit = Mock(return_value=response)
    plan = Mock(return_value=Plan(local_build=True))
    assert run(q, plan, {}, submit=submit).status == "abstained"
    assert not submit.called
    result = run(q, plan, {}, submit=submit, allow_local_build=True)
    assert submit.call_args.args == ({"goal": q, "instruction": q, "publish": False, "edit": False},)
    assert result.status == "answered" and "queued" in result.speech
    report("local-task", "queued against unrelated repository, then failed", result)


def test_agreement_synthesis_requires_both_attributed_values():
    q = "Do Asterhaven's operations and assurance reports agree?"
    op = Requirement("documents", "operations", "heat pumps")
    qa = Requirement("documents", "assurance", "heat pumps")
    facts = (claim("op", op, "Operations reported 74", url="operations.md"),
             claim("qa", qa, "Assurance reported 69", url="assurance.md"))
    reader = frozen_reader(replace(facts[0], id="bad", text="Operations reported 69"), *facts)
    result = run(q, Mock(return_value=Plan((op, qa))), {"documents": reader})
    assert result.status == "answered" and result.citations == facts
    assert result.speech == "Operations reported 74. Assurance reported 69."
    report("contradiction", "clarify despite both sources", result)


def test_held_out_summary_selects_once_and_requires_every_slot():
    q = "Summarize the harbour's two safety updates."
    one = Requirement("web", "harbour", "bollards")
    two = Requirement("web", "harbour", "access")
    items = [claim("a", one, "New bollards installed"), claim("b", one, "Bollards passed inspection"),
             claim("c", two, "East gate reopened")]
    choose = Mock(return_value=("b", "c"))
    result = run(q, Plan((one, two), q), {"web": frozen_reader(*items)}, choose=choose)
    assert result.status == "answered" and [c.id for c in result.citations] == ["b", "c"]
    assert result.stages == ("read_web", "synthesis_model") and choose.call_count == 1
    choose.return_value = ("a", "b")
    assert run(q, Plan((one, two), q), {"web": frozen_reader(*items)}, choose=choose).status == "abstained"
    report("held-out-complete-summary", None, result)


def test_held_out_fast_controls_and_denial_before_tool_execution():
    plan = Mock()
    result = run("2 + 2", plan, {})
    assert result.speech == "4" and not result.stages and not plan.called
    assert arithmetic("840 + 910 + 980") == "2730"  # exact calculation component retained
    read = frozen_reader()
    q = "Read my local report, and find the IEA date on its website."
    needs = (Requirement("documents", "report", "summary"), Requirement("web", "IEA", "date"))
    for ask in (q, "find the IEA date on its website.", "private project code"):
        assert run(q, Plan(needs, ask), {"web": read, "documents": read}).status == "abstained"
    assert run(q, plan, {}, stopped=lambda: True).status == "interrupted"
    assert not read.called and not plan.called
    report("held-out-local-fast-path", None, result)


def test_held_out_actual_local_retrieval_and_exact_calculation(tmp_path, monkeypatch):
    (tmp_path / "manual.txt").write_text("The frost valve opens at 42 bar.\n")
    table = tmp_path / "flow.csv"
    table.write_text("site,litres\nNorth,2.2\nNorth,3.4\nSouth,100\n")
    db = tmp_path / "index.sqlite"
    with sqlite3.connect(db) as conn:
        ingest(conn, tmp_path)

    q = "What pressure opens the frost valve?"
    need = Requirement("documents", "frost valve", "opening pressure")

    def local(question, requirements, _):
        candidates = verified_passages(db, question)
        return tuple(Claim(row["id"], requirements[0], row["text"], row["path"], row["locator"],
                           row["text"], row["text"]) for row in candidates if row["path"].endswith("manual.txt"))

    result = run(q, Plan((need,)), {"documents": local})
    assert result.speech == "The frost valve opens at 42 bar."
    assert result.citations[0].source.endswith("manual.txt")
    report("held-out-actual-local-retrieval", None, result)

    def table_plan(_prompt, content, *args, **kwargs):
        plan = {"abstain": False, "table": json.loads(content)["tables"][0]["id"], "operation": "sum",
                "column": "litres", "filters": [{"column": "site", "op": "eq", "value": "North"}],
                "group_by": "", "compare_column": "", "across": []}
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(plan)}}]}, 0.0

    provider = Mock(side_effect=table_plan)
    monkeypatch.setattr(openrouter, "request_completion", provider)
    need = Requirement("data", "North", "total litres")
    read = lambda q, requirements, _: exact_table_fact(db, q, requirements[0])
    q = "What is the total litres for North in flow.csv?"
    result = run(q, Plan((need,)), {"data": read})
    assert result.status == "answered" and "5.6" in result.speech
    assert "rows 2–3" in result.citations[0].locator
    assert result.stages == ("read_data",) and provider.call_count == 1
    report("held-out-actual-exact-csv", None, result)
    table.write_text("site,litres\nNorth,200\n")
    assert run(q, Plan((need,)), {"data": read}).status == "abstained"


def test_native_structured_planner_is_called_once_and_sees_no_unrelated_reference():
    model = Mock()
    structured = model.with_structured_output.return_value
    structured.invoke.return_value = {"needs": [{"kind": "documents", "subject": "valve", "aspect": "pressure"}]}
    planner = structured_planner(model)
    need = Requirement("documents", "valve", "pressure")
    docs = frozen_reader(claim("v", need, "The valve opens at 42 bar", url="manual.txt"))
    out = run("What pressure opens the valve?", planner, {"documents": docs}, reference=Reference("Canberra"))
    assert out.status == "answered" and out.stages == ("plan_model", "read_documents")
    assert structured.invoke.call_count == 1
    assert "Canberra" not in str(structured.invoke.call_args)
    structured.invoke.return_value = {"needs": [{"kind": "documents"}]}
    docs.reset_mock()
    assert run("What pressure opens the valve?", planner, {"documents": docs}).status == "abstained"
    assert not docs.called
