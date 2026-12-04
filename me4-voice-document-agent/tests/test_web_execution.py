"""Focused offline checks for the new current-information paths."""

from datetime import date, datetime
from unittest.mock import patch

from me4_voice import agent, market, openrouter, research


def test_market_uses_provider_identity_and_preserves_delayed_close():
    rows = [{"asset": "STOCKS", "symbol": "EXM", "name": "Example Corp"}]
    quote = {"symbol": "EXM", "companyName": "Example Corp", "exchange": "NASDAQ-GS",
             "marketStatus": "Closed", "primaryData": {"lastSalePrice": "$123.45",
             "lastTradeTimestamp": "Dec 4, 2026 04:00 PM ET", "isRealTime": False}}
    with patch.object(market, "read", side_effect=[rows, quote]):
        result = market.lookup("Example", datetime.fromisoformat("2026-12-04T22:00:00+00:00"))
    assert result["quote"] == {"symbol": "EXM", "price": "123.45", "currency": "USD", "exchange": "NASDAQ-GS",
                               "timestamp": "2026-12-04T16:00:00-05:00", "market_status": "Closed",
                               "quote_type": "regular-session close", "is_real_time": False}
    assert "delayed" in result["answer"]
    assert market.subject("And what about Other?", "What is the latest Example stock price?") == "Other"
    assert not market.subject("And what about Other?", "What is the population of Example?")


def test_web_rewrite_reuses_measure_and_rejects_new_or_dropped_subject():
    previous, followup = "What is the current population of Tokyo?", "And what about Osaka?"
    assert agent.continuation_query("Current population of Osaka?", previous, followup)
    assert not agent.continuation_query("Current population of Tokyo?", previous, followup)
    assert not agent.continuation_query("Current population of Kyoto and Osaka?", previous, followup)


def test_calendar_windows_distinguish_yesterday_last_week_and_still_true():
    today = date(2026, 12, 4)
    assert research.period("Events from the past seven days", today)["start"] == "2026-11-28"
    assert research.period("Events last week", today)["end"] == "2026-11-29"
    assert research.period("What happened yesterday?", today)["end"] == "2026-12-03"
    assert research.period("Is it still supported today?", today)["window_days"] is None


def test_answer_timeout_fallback_uses_the_same_evidence_once():
    attempts = []

    def post(body, timeout):
        attempts.append((body, timeout))
        if len(attempts) == 1:
            error = RuntimeError("timed out")
            error.cause = "timeout"
            raise error
        return {"choices": []}, 1

    with patch.dict("os.environ", {"ME4_ANSWER_MODEL": "glm"}), patch.object(openrouter, "post", post):
        openrouter.request_completion("verify", "public and local evidence", "grounded_answer", {},
                                      answer=True, answer_timeout_fallback=True)
    assert [(body["model"], timeout) for body, timeout in attempts] == [
        ("z-ai/glm-5.3-flash", 20), (openrouter.MODEL, 12)]
    assert attempts[0][0]["messages"] == attempts[1][0]["messages"]
    assert attempts[0][0]["response_format"] == attempts[1][0]["response_format"]


def test_quote_route_accepts_named_symbol_and_elliptical_followup(tmp_path):
    from me4_voice import index
    import sqlite3

    db = tmp_path / "empty.sqlite"
    (tmp_path / "maintenance.md").write_text("# Maintenance\nA technician tightens the fixture bolt.")
    with sqlite3.connect(db) as connection:
        index.ingest(connection, tmp_path)
    first = "What is the latest available Northwind (NWD) share price? Include the timestamp and session status."
    attempts = []

    def quote(subject, _now):
        attempts.append(subject)
        return {"status": "answered", "answer": "verified test quote", "sources": []}

    with patch.object(market, "lookup", quote):
        head = agent.routed_turn(db, first, web=True)
        follow = agent.routed_turn(db, "And Woodford?", web=True, history=[
            {"user": first, "route": "web", "status": "answered"}])
        second = agent.routed_turn(db, "And Pinebridge?", web=True, history=[
            {"user": first, "route": "web", "status": "answered"},
            {"user": "And Woodford?", "route": "web", "status": "answered"}])
    assert head["route"] == follow["route"] == second["route"] == "web"
    assert attempts == ["NWD", "Woodford", "Pinebridge"]
    assert market.subject("And can you stop the timer?", first) is None
    assert market.subject("And Woodford?", "What is the population of Northwind?") is None
