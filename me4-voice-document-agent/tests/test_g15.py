"""Defects the live G15 check demonstrated (2026-11-29). No provider calls."""
import json

import pytest

from me4_voice import agent, grounded

STEM_2017, STEM_2021 = "FDA Role in Marijuana Regulation 2017", "FDA cannabis products regulation 2021"
ROWS = [{"id": "a", "text": "-Syndros (dronabinol) (2017)", "document": f"/c/{STEM_2017}.pdf"},
        {"id": "b", "text": "3. Syndros (dronabinol) (2016): nausea", "document": f"/c/{STEM_2021}.docx"}]
QUOTES = [{"id": "a", "quote": "Syndros (dronabinol) (2017)"}, {"id": "b", "quote": "Syndros (dronabinol) (2016)"}]


def answered(monkeypatch, text, compare=True):
    reply = {"abstain": False, "invalid_premise": False, "quotes": QUOTES, "images": [], "calculation": "",
             "answer": text}
    data = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(reply)}}], "usage": {}}
    monkeypatch.setattr(grounded.openrouter, "request_completion", lambda *a, **k: (data, 1.0))
    return grounded.answer("When was Syndros approved? Do the documents agree?", grounded.Evidence(ROWS),
                           style="complete", compare_sources=compare)


# The live f04 reply, word for word.
LIVE = ("The provided documents do not agree on the FDA approval date for Syndros. FDA Role in Marijuana Regulation "
        "2017 states that Syndros was approved in 2017. However, the 2021 FDA cannabis products regulation document "
        "lists the approval year as 2016.")


def test_a_year_that_names_a_cited_file_is_not_an_unsupported_claim(monkeypatch):
    assert answered(monkeypatch, LIVE)["status"] == "answered"
    assert answered(monkeypatch, LIVE, compare=False)["reason"] == "unsupported_figure", "comparisons only"


@pytest.mark.parametrize("text", [
    "The documents disagree: Syndros was approved in 2021.",
    "The 2021 approval in the document differs from 2016.",
    "One file says 2016 and the other says 2021.",
    "The 2019 document says 2016.",
])
def test_a_document_year_used_as_a_claim_or_an_unknown_year_is_still_rejected(monkeypatch, text):
    assert answered(monkeypatch, text)["reason"] == "unsupported_figure"


@pytest.mark.parametrize("reason,retried", [("incomplete_chart_series", True), ("insufficient_evidence", False)])
def test_a_rejected_chart_series_never_reaches_the_rewritten_question(tmp_path, monkeypatch, reason, retried):
    question, asked = "In the chart of approvals, how did the number change from 2014 to 2019?", []
    fields = {key: "" for key in agent.ROUTE_FIELDS} | {"web_clause": 0, "task_publish": False, "task_edit": False,
                                                       "route": "documents", "document_query": "Approvals in 2014 and 2019"}
    data = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(fields)}}], "usage": {"cost": 0}}
    monkeypatch.setattr(agent.openrouter, "request_completion", lambda *a, **k: (data, 1.0))
    monkeypatch.setattr(agent, "ready_visuals", lambda *a: False)
    monkeypatch.setattr(agent, "document_probe", lambda *a: [])
    monkeypatch.setattr(agent, "table_summary", lambda *a: [])
    monkeypatch.setattr(agent, "fast_documents", lambda *a: {"kind": "documents"})
    rejected = {"status": "abstained", "answer": "no", "sources": [], "reason": reason}
    monkeypatch.setattr(agent, "fast_answer", lambda *a: dict(rejected))
    monkeypatch.setattr(agent, "ask_sync", lambda db, q, bge: asked.append(q) or dict(rejected))
    assert agent.turn(tmp_path / "d.sqlite", question, web=False)["status"] == "abstained"
    assert asked == ([question] if retried else [])
