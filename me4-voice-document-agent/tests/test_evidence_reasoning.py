import json

import pytest

from me4_voice import bench_adapter, calculation, cited, evidence_select, grounded, openrouter, web_answer, web_evidence


def completion(text):
    return {"choices": [{"finish_reason": "stop", "message": {"content": text}}], "usage": {}}, 0


def test_bounded_calculation_uses_cited_operands_and_never_executes_code():
    assert calculation.evaluate("round(mean(7.3, 8, 6.8, 6.1, 4.8), 2)", "7.3 8 6.8 6.1; Ireland 4.8%") == "6.6"
    assert calculation.evaluate("ceil(log2(1000000))", "1 million items") == "20"
    assert calculation.evaluate("count(1997, 1998)", "won in 1997 and 1998") == "2"
    assert calculation.evaluate("15.0 < 15.7", "15.0% and 15.7%") == "Yes"
    with pytest.raises(ValueError, match="absent"):
        calculation.evaluate("mean(12.3, 15)", "15% in 2024")
    with pytest.raises(ValueError, match="unsupported"):
        calculation.evaluate("__import__(2024)", "2024")


def test_calculated_answer_releases_only_when_scope_passes(monkeypatch):
    monkeypatch.setenv("ME4_EVIDENCE_REASONING", "1")
    evidence = grounded.Evidence([{"id": "table", "label": "2019 spending",
                                   "text": "| Country | 2019 GDP % |\n| Germany | 7.1 |\n| Ireland | 4.8 |"}])
    draft = "Their average was {result}% [1.1, 1.2, 1.3 | round(mean(7.1, 4.8), 2)]."

    def run(supported):
        def verifier(prompt, content, name, schema, **kwargs):
            claim = json.loads(content[0]["text"])["claims"][0]
            assert "5.95%" in claim["claim"]
            assert any("2019 GDP %" in row for row in claim["sources"])
            return completion(json.dumps({"verdicts": [{"n": claim["n"], "supported": supported}]}))

        monkeypatch.setattr(openrouter, "request_text", lambda *a, **kw: completion(draft))
        monkeypatch.setattr(openrouter, "request_completion", verifier)
        return cited.answer("What was the average healthcare spending of Germany and Ireland in 2019?", evidence)

    released = run(True)
    assert released["answer"] == "Their average was 5.95%."
    assert {s["id"] for s in released["sources"]} == {"table"}
    refused = run(False)
    assert refused["status"] == "abstained"
    assert refused["checked"][0]["reason"] == "unsupported_scope"


def test_web_evidence_preserves_headers_and_uses_exact_string_ids(tmp_path, monkeypatch):
    snapshot = tmp_path / "saved.html"
    snapshot.write_text("<title>Historical quotes</title><nav>Open 999</nav><h2>Prices</h2>"
                        "<table><tr><th>Date</th><th>Open</th></tr>"
                        "<tr><td>2024-02-28</td><td>10.64</td></tr></table>")
    packet = web_evidence.pack("What was the open on the previous day?", [{"path": str(snapshot)}])
    table, shown = cited.units(packet, web=True)
    exact = [i for i, unit in table.items() if "10.64" in unit[1]]
    assert exact and exact[0].startswith("W")
    assert "Date | Open" in shown
    assert "999" not in shown

    def model(prompt, content, name, schema, **kwargs):
        assert schema["properties"]["units"]["items"]["type"] == "string"
        return completion(json.dumps({"status": "answered", "answer": "10.64", "units": exact, "calculation": ""}))

    monkeypatch.setattr(openrouter, "request_completion", model)

    def verifier(*args, **kwargs):
        pytest.fail("A future row reached the verifier")

    monkeypatch.setattr(openrouter, "request_text", verifier)
    result = web_answer.answer("What was the open on the previous day?", packet, "", grounded.asked_date("02/27/2024"))
    assert result["reason"] == "after_question_time"


def test_evidence_expansion_is_conditional():
    assert evidence_select.needs_context("How do flexibility and extensibility differ in software systems?")
    assert evidence_select.needs_context("Europe ratification counts by countries in 2024")
    assert not evidence_select.needs_context("When was the policy adopted?")
    assert not evidence_select.needs_context("What was the unemployment rate in France in 2022?")


@pytest.mark.parametrize(("documents", "crag", "expected"), [
    ("1", None, "legacy web"),
    ("1", "0", "legacy web"),
    ("0", "1", "structured web"),
])
def test_saved_web_has_its_own_switch(tmp_path, monkeypatch, documents, crag, expected):
    snapshot = tmp_path / "page.html"
    snapshot.write_text("<p>The harbor opened in 1988.</p>")
    monkeypatch.setenv("ME4_EVIDENCE_REASONING", documents)
    monkeypatch.delenv("ME4_STRUCTURED_CRAG", raising=False)
    if crag is not None:
        monkeypatch.setenv("ME4_STRUCTURED_CRAG", crag)
    monkeypatch.delenv("ME4_BENCH_BUDGET_USD", raising=False)
    monkeypatch.delenv("ME4_BENCH_LEDGER", raising=False)
    monkeypatch.delenv("ME4_BENCH_REPLIES", raising=False)

    def result(answer):
        return {"answer": answer, "status": "answered", "reason": None, "usage": [], "sources": []}

    def legacy(question, evidence, *, context, premise, asked):
        assert premise and all("-" in row for row in evidence.passages)
        return result("legacy web")

    def structured(question, evidence, context, asked):
        assert evidence.passages
        assert all(row.get("document") == "W0" for row in evidence.passages.values())
        return result("structured web")

    monkeypatch.setattr(grounded, "answer", legacy)
    monkeypatch.setattr(web_answer, "answer", structured)
    adapter = bench_adapter.Adapter(tmp_path / "state", None, None)
    assert adapter.answer({
        "mode": "web", "question": "When did the harbor open?", "pages": [{"path": str(snapshot)}],
    })["answer"] == expected


def test_exact_stated_fraction_is_checked_not_used_and_still_needs_scope(monkeypatch):
    evidence = "Germany 7.3 France 8.0 Italy 6.8 Spain 6.1 Ireland 4.8"
    assert calculation.evaluate("mean(7.3, 8.0, 6.8, 6.1, 4.8) = 33/5", evidence) == "6.6"
    for wrong in ("mean(7.3, 8.0, 6.8, 6.1, 4.8) = 34/5", "mean(7.3, 8.0, 6.8, 6.1, 4.8) = 33/0",
                  "mean(7.3, 8.0, 6.8, 6.1, 9.9) = 33/5"):
        with pytest.raises(ValueError):
            calculation.evaluate(wrong, evidence)
    monkeypatch.setenv("ME4_EVIDENCE_REASONING", "1")
    table = grounded.Evidence([{"id": "table", "label": "2019 spending", "text": (
        "| Country | 2019 GDP % |\n| Germany | 7.3 |\n| France | 8.0 |\n| Italy | 6.8 |\n| Spain | 6.1 |\n| Ireland | 4.8 |")}])
    draft = "The average was 6.6% [1.1, 1.2, 1.3, 1.4, 1.5, 1.6 | mean(7.3, 8.0, 6.8, 6.1, 4.8) = 33/5]."
    scoped = []

    def verifier(prompt, content, name, schema, **kwargs):
        claim = json.loads(content[0]["text"])["claims"][0]
        scoped.append(claim["claim"])
        return completion(json.dumps({"verdicts": [{"n": claim["n"], "supported": False}]}))

    monkeypatch.setattr(openrouter, "request_text", lambda *a, **kw: completion(draft))
    monkeypatch.setattr(openrouter, "request_completion", verifier)
    refused = cited.answer("What was the average healthcare spending of the five countries in 2019?", table)
    assert scoped and refused["checked"][0]["reason"] == "unsupported_scope"


def test_evidence_first_releases_only_the_answer_section(monkeypatch):
    monkeypatch.setenv("ME4_EVIDENCE_FIRST", "1")
    evidence = grounded.Evidence([{"id": "p1", "text": "Snake case uses all lowercase letters with underscores."}])
    reply = "SOURCES:\n- style: 1.1, snake case\nANSWER:\nSnake case uses all lowercase letters with underscores [1.1]."
    monkeypatch.setattr(openrouter, "request_text", lambda prompt, *a, **kw: (
        assert_prompt(prompt), completion(reply))[1])
    result = cited.answer("Which style uses all lowercase with underscores?", evidence)
    assert result["answer"] == "Snake case uses all lowercase letters with underscores."
    assert "SOURCES" not in result["answer"] and result["replies"] == [reply]
    assert cited.drafted_answer("SOURCES:\n- a [1.1] cut off") == ""


def assert_prompt(prompt):
    assert prompt.endswith(cited.EVIDENCE_FIRST)


def test_bounded_growth_operations_need_sourced_arguments_and_domains():
    evidence = "9.8 million ICT specialists in 2023; target 20 million by 2030"
    assert calculation.evaluate("round(cagr(9.8, 20, 2030 - 2023), 1)", evidence) == "10.7"
    assert calculation.evaluate("round(root(20 / 9.8, 2030 - 2023), 4)", evidence) == "1.1073"
    for bad in ("cagr(9.8, 20, 7.5)", "cagr(-9.8, 20, 2030 - 2023)", "root(20, 3)", "power(9.8, 2030)",
                "cagr(9.8, 25, 2030 - 2023)"):
        with pytest.raises(ValueError):
            calculation.evaluate(bad, evidence)


def test_chart_rows_are_opt_in_table_lines(tmp_path, monkeypatch):
    (tmp_path / "p1.json").write_text(json.dumps({"rows": [["15-24", "Employment growth 2023 (%)", "2.3%"],
                                                          ["bad|cell", "x", "1%"]]}))
    pages = [("p1", "Figure 1 3.7% 2.3% 1.0%", None)]
    assert "Chart values" not in bench_adapter.page_evidence("q", pages).passages["p1"]["text"]
    monkeypatch.setenv("ME4_CHART_ROWS_DIR", str(tmp_path))
    text = bench_adapter.page_evidence("q", pages).passages["p1"]["text"]
    assert "| 15-24 | Employment growth 2023 (%) | 2.3% |" in text and "bad" not in text
