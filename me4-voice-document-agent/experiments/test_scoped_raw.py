"""Raw-input replay using frozen provider responses. No paid calls."""

from dataclasses import replace
from datetime import date
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from scoped_raw import Page, raw_turn
from scoped_raw_compare import compare


FIXTURE = json.loads(Path(__file__).with_name("scoped_raw_cases.json").read_text())
AS_OF = date.fromisoformat(FIXTURE["as_of"])
CASES = {case["id"]: case for case in FIXTURE["cases"]}


def need(kind, subject, aspect, rank=None):
    return dict(kind=kind, subject=subject, aspect=aspect, rank=rank)


def intent(needs, clause="", authority="", reference=""):
    return dict(needs=needs, public_clause=clause, authority=authority, public_reference=reference)


def fact(slot, page, quote, text=None):
    return dict(slot=slot, page=page, quote=quote, text=text or quote)


def replay(case, plan, facts, pages=None):
    pages = pages if pages is not None else [Page(**p) for p in case["pages"]]
    observed = []

    def response(_prompt, content, name, schema, **kwargs):
        observed.append((name, json.loads(content)))
        output = plan if name == "scoped_intent" else {"facts": facts}
        assert schema["additionalProperties"] is False
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(output)}}]}, 0

    model = Mock(side_effect=response)
    reader = Mock(side_effect=lambda kind, *_: [p for p in pages if p.kind == kind])
    out = raw_turn(case["question"], case["history"], reader, model, today=AS_OF,
                   domains_by_issuer={"iea": ("iea.org",), "international energy agency": ("iea.org",)})
    assert model.call_count == len(observed)
    print(json.dumps({"case": case["id"], "status": out.status, "stages": out.stages,
                      "calls": model.call_count, "reads": reader.call_count, "ms": round(out.elapsed_ms, 2)}))
    return out, observed, reader


@pytest.mark.parametrize("case_id,subject,aspect,reference", [
    ("news", "NBA", "weekly update", ""), ("entity", "Canberra", "city population", "Canberra"),
])
def test_captured_exact_quote_is_not_enough(case_id, subject, aspect, reference):
    c = CASES[case_id]
    plan = intent([need("web", subject, aspect)], c["question"], reference=reference)
    # Even a deliberately bad model reply pointing to an exact span must not pass the entity anchor.
    out, calls, reader = replay(c, plan, [fact(0, "W1", c["pages"][0]["text"])])
    assert out.status == "abstained" and not out.citations
    assert [name for name, _ in calls] == ["scoped_intent", "scoped_ground"]
    if reference:
        assert calls[0][1]["previous_public_answer"] == "The capital of Australia is Canberra."
        assert reader.call_args.args[1].startswith("Canberra: ")


def test_mixed_uses_scoped_read_and_rejects_other_domains_before_model():
    c = CASES["mixed"]
    p = intent([need("documents", "Asterhaven", "start date"), need("web", "IEA", "founding year")],
               "when was the IEA founded?", "International Energy Agency")
    out, calls, reader = replay(c, p, [fact(0, "D1", c["pages"][0]["text"]), fact(1, "W2", c["pages"][3]["text"])])
    assert out.status == "answered"
    assert "2021" in out.speech and "1974" in out.speech and "Birch" not in out.speech
    assert [x.source for x in out.citations] == ["AH_service_scope.md", "https://www.iea.org/about/history"]
    assert calls[0][1]["previous_public_answer"] == ""
    assert {item["id"] for item in calls[0][1]["available_local_evidence"]} == {"D1", "D2"}
    assert {page["id"] for page in calls[1][1]["pages"]} == {"D1", "D2", "W2"}
    assert ("web", "when was the IEA founded?", ("iea.org",)) in [a.args for a in reader.call_args_list]
    denied, calls, _ = replay(c, p, [], [Page(**row) for row in c["pages"][:-1]])
    assert denied.status == "abstained" and len(calls) == 1
    assert "ground_model" not in denied.stages
    denied, calls, reader = replay(c, p | {"public_clause": c["question"]}, [])
    assert denied.status == "abstained" and len(calls) == 1
    assert all(a.args[0] == "documents" for a in reader.call_args_list)


def test_independent_complete_news_synthesis_and_missing_slot():
    q = "Summarize the two harbour safety updates this week."
    pages = [
        Page("W1", "web", "https://example.org/bollards", "body",
             "The harbour's replacement bollards passed inspection.", "2026-11-27"),
        Page("W2", "web", "https://example.org/gate", "body",
             "The harbour reopened the east gate after repairs.", "2026-11-28"),
        Page("W3", "web", "https://example.org/stale", "body",
             "The harbour's west gate was closed for repairs.", "2026-08-01"),
    ]
    c = {"id": "held-news", "question": q, "history": []}
    p = intent([need("web", "harbour", "bollards"), need("web", "harbour", "gate")], q)
    facts = [fact(0, "W1", pages[0].text, "The replacement bollards passed inspection"),
             fact(1, "W2", pages[1].text, "The east gate reopened after repairs")]
    out, calls, _ = replay(c, p, facts, pages)
    assert out.speech == "The replacement bollards passed inspection. The east gate reopened after repairs."
    assert {page["id"] for page in calls[1][1]["pages"]} == {"W1", "W2"}
    assert [x.locator for x in out.citations] == ["body", "body"]
    missing, _, _ = replay(c, p, facts[:1], pages)
    assert missing.status == "abstained"


def test_independent_ranked_raw_table_keeps_numbers_out_of_speech():
    q = "Name the top two teams in the North conference."
    page = Page("W1", "web", "https://example.org/standings", "ranked rows",
                "North conference: | 1 | Foxes | 14 | .762 | | 2 | Cranes | 10 | .600 |")
    p = intent([need("web", "North", "team", rank) for rank in (1, 2)], q)
    out, _, _ = replay({"id": "held-standings", "question": q, "history": []}, p,
                       [fact(0, "W1", page.text, "Foxes"), fact(1, "W1", page.text, "Cranes")], [page])
    assert out.speech == "North: Foxes and Cranes."
    assert len(out.citations) == 2 and ".762" in out.citations[0].quote


def test_unanchored_referent_unknown_citation_and_unsupported_number():
    c = CASES["entity"]
    p = intent([need("web", "Canberra", "population")], c["question"], reference="Canberra")
    denied, _, reader = replay(c, p | {"public_reference": "ACT"}, [])
    assert denied.status == "abstained" and all(a.args[0] == "documents" for a in reader.call_args_list)
    actual = Page("W2", "web", "https://example.org/city", "body",
                  "Canberra has 400,000 residents.", "2026-11-29")
    for bad in (fact(0, "W2", actual.text, "Canberra has 490,000 residents"),
                fact(0, "W99", actual.text), fact(0, "W2", "Canberra has 500,000 residents.")):
        out, _, _ = replay(c, p, [bad], [actual])
        assert out.status == "abstained"
    ok, _, _ = replay(c, p, [fact(0, "W2", actual.text)], [actual])
    assert ok.status == "answered"


def test_summary_topic_uses_named_source_anchor_not_topic_phrase():
    c = CASES["news"]
    pages = [Page(**row) for row in c["pages"] + c["live_supplement"]]
    plan = intent([need("web", "NBA", "arena change"), need("web", "NBA", "rookie program")], c["question"])
    facts = [fact(0, "W2", pages[1].text, "The Sunday exhibition moved to Harbor Arena for maintenance."),
             fact(1, "W3", pages[2].text, "A new rookie mentoring program starts in December.")]
    out, observed, _ = replay(c, plan, facts, pages)
    assert out.status == "answered" and len(out.citations) == 2
    assert "Harbor Arena" in out.speech and "mentoring" in out.speech


def test_full_followup_answer_and_expanded_issuer_resolve_through_configured_alias():
    c = CASES["entity"]
    actual = Page("W2", "web", "https://example.org/city", "body",
                  "Canberra city had an estimated population of 400,000 residents.", "2026-11-29")
    p = intent([need("web", "Canberra", "population")], c["question"],
               reference="The capital of Australia is Canberra.")
    out, _, _ = replay(c, p, [fact(0, "W2", actual.text)], [actual])
    assert out.status == "answered" and "400,000" in out.speech


def test_raw_fast_path_never_constructs_requests():
    fail = Mock(side_effect=AssertionError("unexpected call"))
    assert raw_turn("2 + 2", [], fail, fail, today=AS_OF).speech == "4"
    assert not fail.called


def test_matched_runner_counts_incumbent_repair_and_joint_normalization():
    c = CASES["news"]
    one, two = c["live_supplement"]
    seen = []

    def transport(body, _timeout, _case, arm, stage):
        seen.append((arm, stage))
        if stage == "swift_route":
            output = {"route": "web", "answer": "", "document_query": "", "web_clause": 1}
        elif stage == "scoped_intent":
            output = intent([need("web", "NBA", "arena"), need("web", "NBA", "rookies")], c["question"])
        elif stage == "scoped_ground":
            output = {"facts": [fact(0, "W2", one["text"]), fact(1, "W3", two["text"])]}
        else:
            n = seen.count((arm, stage))
            output = {"abstain": False, "quotes": [{"id": "W3", "quote": "bad quote" if n == 1 else two["text"]}]}
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(output)}}],
                "usage": {"cost": 0.001}}, 5

    baseline, challenger = list(compare([c], AS_OF, transport))
    assert [call["stage"] for call in baseline["model_calls"]] == ["swift_route", "grounded_quotes", "grounded_quotes"]
    assert baseline["model_calls"][-1]["verification_feedback"]
    assert baseline["billed_openrouter_usd_reported"] == 0.003
    assert [call["stage"] for call in challenger["model_calls"]] == ["scoped_intent", "scoped_ground"]
    assert challenger["billed_openrouter_usd_reported"] == 0.002
    assert challenger["status"] == "answered" and challenger["tavily_credits"] == 0


@pytest.mark.xfail(strict=True, reason="Exact entity and numeric anchors cannot prove same-span entailment")
def test_known_limit_when_both_entities_occur_in_one_quote():
    c = CASES["entity"]
    span = "Canberra is in the ACT, which has 490,000 residents."
    p = intent([need("web", "Canberra", "population")], c["question"], reference="Canberra")
    page = Page("W1", "web", "https://example.org/mixed", "body", span, "2026-11-29")
    result, _, _ = replay(c, p, [fact(0, "W1", span, "Canberra has 490,000 residents")], [page])
    assert result.status == "abstained"
