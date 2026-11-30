import json
from datetime import date

import pytest

from me4_voice import research
from native_evidence import turn

TODAY = date(2026, 11, 30)


def tool_reply(name, arguments):
    return {"choices": [{"finish_reason": "tool_calls", "message": {
        "role": "assistant", "content": None, "tool_calls": [{
            "id": "read", "type": "function", "function": {
                "name": name, "arguments": json.dumps(arguments),
            },
        }],
    }}]}, 0


def synthesis_reply(rows):
    return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({
        "abstain": False,
        "claims": [{"evidence_id": row["id"], "text": row["text"], "quote": row["text"]} for row in rows],
    })}}]}, 0


def test_recorded_runaway_completes_with_original_query():
    question = "Summarize last week's NBA updates."
    calls = []
    row = {"id": "W2", "source": "https://sports.example.org/arena", "locator": "article",
           "text": "The league announced that the Sunday exhibition moved to Harbor Arena."}
    rewrite = "NBA news recap week of October 21 2024"
    dated = research.dated([dict(row, published_date="2026-11-27")], TODAY)[0]
    assert not research.names_year(dated, research.period(rewrite, TODAY))
    assert research.names_year(dated, research.period(question, TODAY))

    def tools(messages, schemas):
        assert not calls
        assert TODAY.isoformat() in messages[0]["content"]
        calls.append("native")
        # The first rewrite from the stopped live run. Tool args cannot change the bound query.
        return tool_reply("web", {"query": rewrite})

    def public(query, domains):
        assert query == question and domains == ()
        calls.append("web")
        return [row]

    def synth(prompt, content, name, schema, **kwargs):
        assert name == "native_grounded_answer"
        assert json.loads(content)["evidence"] == [row]
        calls.append("synthesis")
        return synthesis_reply([row])

    result = turn(question, lambda _: pytest.fail("unexpected local read"), public,
                  tools, synth, today=TODAY)
    assert calls == ["native", "web", "synthesis"]
    assert result["status"] == "answered" and result["claims"][0]["evidence_id"] == "W2"


def test_contextual_route_uses_resolved_query_but_keeps_original_question_and_history():
    question = "And what's its current population?"
    history = [{"user": "What's the capital of Australia?", "swift": "The capital of Australia is Canberra.",
                "route": "direct", "status": "answered"}]
    row = {"id": "W2", "source": "https://statistics.example.org/canberra", "locator": "city estimate",
           "text": "Canberra city had an estimated population of 400,000 residents on 29 November 2026."}

    def tools(messages, schemas):
        user = json.loads(messages[-1]["content"])
        assert user == {"question": question, "recent_turns": history}
        assert [schema["function"]["name"] for schema in schemas] == ["web"]
        return tool_reply("web", {"query": "rewritten unrelated query"})

    def public(query, domains):
        assert query == "Canberra population estimate today" and domains == ()
        return [row]

    def synth(prompt, content, name, schema, **kwargs):
        payload = json.loads(content)
        assert payload["question"] == question and payload["recent_turns"] == history
        assert payload["evidence"] == [row]
        return synthesis_reply([row])

    result = turn(question, lambda _: pytest.fail("unexpected local read"), public, tools, synth, today=TODAY,
                  history=history, allowed_kinds=("web",), web_query="Canberra population estimate today")
    assert result["status"] == "answered" and result["claims"][0]["evidence_id"] == "W2"


@pytest.mark.parametrize("official_available", [True, False])
def test_independent_mixed_read_binds_scope_and_keeps_supported_claims(official_available):
    question = "When did our depot open, and when was the canal restored? Check canal.example.org."
    clause = "when was the canal restored?"
    host = ("canal.example.org",)
    local = {"id": "D1", "source": "depot.md", "locator": "line 1", "text": "The depot opened in 2015."}
    official = {"id": "W1", "source": "https://canal.example.org/history", "locator": "article",
                "text": "The canal was restored in 1998."}
    distractor = dict(official, id="W2", source="https://canal.example.org.example.net/history")
    expected = [local, official] if official_available else [local]
    calls = []

    def tools(messages, schemas):
        assert not calls
        assert [schema["function"]["name"] for schema in schemas] == ["mixed_evidence"]
        calls.append("native")
        return tool_reply("mixed_evidence", {})

    def documents(query):
        assert query == question
        calls.append("documents")
        return [local]

    def public(query, domains):
        assert query == clause and domains == host
        calls.append("web")
        return ([official] if official_available else []) + [distractor]

    def synth(prompt, content, name, schema, **kwargs):
        payload = json.loads(content)
        assert payload["evidence"] == expected
        assert payload["missing_source_kinds"] == ([] if official_available else ["web"])
        calls.append("synthesis")
        # Even a model which calls the partial answer complete cannot overrule missing scope.
        return synthesis_reply(expected)

    trace = {}
    result = turn(question, documents, public, tools, synth, today=TODAY, domains=host,
                  public_clause=clause, trace=trace)
    assert calls == ["native", "documents", "web", "synthesis"]
    assert result["status"] == ("answered" if official_available else "abstained")
    assert [claim["evidence_id"] for claim in result["claims"]] == [row["id"] for row in expected]
    assert trace["rejections"] == [{"id": "W2", "accepted": False, "reason": "domain"}]
