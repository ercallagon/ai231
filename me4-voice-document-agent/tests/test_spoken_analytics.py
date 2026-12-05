import asyncio
import csv
from hashlib import sha256
import io
import sqlite3
import threading
from time import perf_counter
from unittest.mock import patch

from me4_voice import agent, analysis, openrouter, spoken_analytics, tables, voice_server


def fixture(tmp_path):
    files = {
        "North Inventory.csv": (
            "SKU,Product Name,Category,Sub-Category,Unit Price (PHP)\n"
            "N1,Cedar Cocoa 60g,Beverages,Soft Drinks,4\n"
            "N2,Cedar Cocoa 66g,Beverages,Soft Drinks,9\n"
            "N3,Juniper Roll 3s Pack,Bakery,Rolls,2\n"
            "N4,Moon Water,Beverages,Bottled Water,10\n"
        ),
        "South Inventory.csv": (
            "SKU,Product Name,Category,Sub-Category,Unit Price (PHP)\n"
            "S1,Cedar Cocoa 60g,Beverages,Soft Drinks,5\n"
            "S2,Cedar Cocoa 66g,Beverages,Soft Drinks,7\n"
            "S3,Juniper Roll 3s Pack,Bakery,Rolls,3\n"
        ),
    }
    index = tmp_path / "index.sqlite"
    with sqlite3.connect(index) as db:
        for name, text in files.items():
            data, path = text.encode(), tmp_path / name
            path.write_bytes(data)
            tables.store(db, path, sha256(data).hexdigest(), tables.file_tables(path, data),
                         lambda key: name + key)
    return index


def test_basket_spoken_sizes_and_correction_keep_other_quantities(tmp_path):
    index = fixture(tmp_path)
    original = ("Price a basket at North Inventory and South Inventory. Three Cedar Cocoa 66 grams, "
                "and two Juniper Roll three pack. Give both totals and savings.")
    with patch.object(openrouter, "request_completion", side_effect=AssertionError("unexpected model call")):
        first = agent.turn(index, original, web=False)
        assert "31 at North" in first["answer"] and "27 at South" in first["answer"]
        revised = agent.turn(index, "Change the first item to two. Its size is six zero grams, not 66.",
                             history=[{"user": original, "status": "answered", "route": "data"}], web=False)
        assert "12 at North" in revised["answer"] and "16 at South" in revised["answer"]
        invalid = agent.turn(index, original.replace("66 grams", "68 grams"), web=False)
        assert invalid["reason"] == "basket_item_unmatched" and "68g" in invalid["answer"]
        assert "analysis_csv" not in invalid
        replacement = agent.turn(index, "Change the first item to two cartons of Sun Tea.",
                                 history=[{"user": original, "status": "answered", "route": "data"}], web=False)
        assert replacement["reason"] == "basket_correction_unclear"


def test_classified_export_clarifies_and_retains_filters_and_columns(tmp_path):
    index = fixture(tmp_path)
    original = ("Export a private CSV of North Inventory drinks and beverages priced above 6 pesos. "
                "Include only SKU, Product Name, and Unit Price in pesos. Keep it local.")
    with patch.object(openrouter, "request_completion", side_effect=AssertionError("unexpected model call")):
        first = agent.turn(index, original, web=False)
        assert first["reason"] == "subcategory_unclear" and not first.get("analysis_csv")
        revised = agent.turn(index, "Only Soft Drinks.", web=False, history=[
            {"user": original, "status": "abstained", "route": "data"}])
        explicit = original.replace("drinks and beverages", "Soft Drinks in Beverages")
        lower = agent.turn(index, "Actually, above 3 pesos.", web=False, history=[
            {"user": explicit, "status": "answered", "route": "data"}])
        assert [row[0] for row in list(csv.reader(io.StringIO(lower["analysis_csv"])))[1:]] == ["N1", "N2"]
    assert list(csv.reader(io.StringIO(revised["analysis_csv"]))) == [
        ["SKU", "Product Name", "Unit Price (PHP)"], ["N2", "Cedar Cocoa 66g", "9"]]


def test_distinct_spoken_sources_and_course_code_normalisation():
    aliases = voice_server.keyterm_aliases(["VX 407", "VX 417"])
    utterance = "V X four oh seven and VX four one seven"
    for term, alias in aliases.items():
        utterance = alias.sub(term, utterance)
    assert utterance == "VX 407 and VX 417"
    visual = {"path": "Training_Map.pdf", "locator": "page 1"}
    text = voice_server.spoken({"status": "answered", "answer": "Term three. VX 210 is required.",
                                "sources": [visual, visual, visual | {"locator": "page 2"},
                                            {"path": "Training_Sequence.pdf", "locator": "page 3"}]})
    assert "Training Map, page 1" in text and "Training Sequence, page 3" in text
    assert "page 2" not in text


def test_voice_deadline_returns_before_delayed_worker_and_sets_cancellation(tmp_path):
    voice = voice_server.VoiceApp(str(tmp_path / "absent.sqlite"))
    cancel_seen = threading.Event()

    def blocked(*args, **kwargs):
        assert kwargs["deadline_s"] == 11.0
        cancel_seen.set() if kwargs["cancelled"].wait(14) else None
        return {"status": "answered", "answer": "This must never reach the dashboard.", "sources": []}

    async def exercise():
        start = perf_counter()
        result = await voice.agent_turn("Investigate a slow topic", conversation="b" * 32)
        elapsed = perf_counter() - start
        assert 11.8 <= elapsed < 13.5, elapsed
        assert result["reason"] == "voice_deadline"
        assert await asyncio.to_thread(cancel_seen.wait, 1)
        assert voice.conversations.history("b" * 32)[-1]["status"] == "abstained"

    with patch.object(agent, "turn", side_effect=blocked):
        asyncio.run(exercise())
