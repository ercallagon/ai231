import json
from datetime import date

from native_evidence import turn


def test_native_reads_use_one_tool_round_then_schema_synthesis():
    calls = []
    docs = [{"id": "D1", "source": "Asterhaven.md", "locator": "line 1",
             "text": "Asterhaven started public heat service on 9 September 2021."}]
    web = [{"id": "W1", "source": "https://www.iea.org/about/history", "locator": "page",
            "text": "The IEA was founded in 1974."}]

    def tools(messages, schemas):
        calls.append([tool["function"]["name"] for tool in schemas])
        if len(calls) == 1:
            selected = {tool["function"]["name"] for tool in schemas}
            assert selected == {"documents", "web"}
            return {"choices": [{"finish_reason": "tool_calls", "message": {"role": "assistant",
                    "content": None, "tool_calls": [
                        {"id": "d", "type": "function", "function": {"name": "documents",
                         "arguments": json.dumps({"query": "Asterhaven heat service"})}},
                        {"id": "w", "type": "function", "function": {"name": "web",
                         "arguments": json.dumps({"query": "IEA founded"})}},
                    ]}}]}, 0
        return {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "done"}}]}, 0

    def synth(prompt, content, name, schema, **kwargs):
        assert name == "native_grounded_answer"
        evidence = json.loads(content)["evidence"]
        assert {row["id"] for row in evidence} == {"D1", "W1"}
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({"abstain": False,
                "claims": [{"evidence_id": "D1", "text": "Asterhaven began service on 9 September 2021.",
                            "quote": docs[0]["text"]},
                           {"evidence_id": "W1", "text": "The IEA was founded in 1974.", "quote": web[0]["text"]}]})}}]}, 2

    result = turn("When did Asterhaven start service and when was IEA founded? Check IEA's site.",
                  lambda _: docs, lambda query, domains: web, tools, synth, domains=("iea.org",), trace={})
    assert result["status"] == "answered" and len(result["claims"]) == 2
    assert len(calls) == 2
