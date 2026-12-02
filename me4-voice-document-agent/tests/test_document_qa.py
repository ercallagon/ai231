from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from me4_voice import grounded, openrouter
from me4_voice.__main__ import UNALIGNED_SERIES, ask, in_depth, verify
from me4_voice.index import ingest, retrieve


class DocumentQATest(unittest.TestCase):
    def setup_index(self, directory, db):
        source = Path(directory) / "manual.md"
        source.write_text("# Operations\n## Restart\nThe Juniper pump waits 45 seconds.\n")
        ingest(db, Path(directory))
        rows = retrieve(db, "What is the Juniper pump wait?")
        self.assertEqual(len(rows), 1)
        return source, rows

    def test_reindex_keeps_citation_id_and_locates_original(self):
        with TemporaryDirectory() as directory, closing(sqlite3.connect(":memory:")) as db:
            source, rows = self.setup_index(directory, db)
            ingest(db, Path(directory))
            indexed = retrieve(db, "Juniper")
            self.assertEqual(rows, indexed)
            result = verify(response(indexed[0]["id"], "waits 45 seconds."), indexed)
            self.assertEqual(result["answer"], "waits 45 seconds.")
            self.assertEqual(result["sources"][0]["path"], str(source))
            self.assertEqual(result["sources"][0]["locator"], "Operations / Restart (lines 3–3)")

    def test_unknown_edited_and_stale_sources_are_rejected(self):
        with TemporaryDirectory() as directory, closing(sqlite3.connect(":memory:")) as db:
            source, rows = self.setup_index(directory, db)
            known_id = rows[0]["id"]
            checks = [
                (response("E-missing", "waits 45 seconds."), "unknown_evidence_id"),
                (response(known_id, "waits 54 seconds."), "unsupported_quote"),
                (response(known_id, "5 seconds."), "unsupported_quote"),
            ]
            for completion, reason in checks:
                with self.subTest(reason=reason):
                    result = verify(completion, rows)
                    self.assertEqual(result["reason"], reason)
                    self.assertEqual(result["sources"], [])
            source.write_text("The Juniper pump waits 54 seconds.\n")
            result = verify(response(known_id, "waits 45 seconds."), rows)
            self.assertEqual(result["reason"], "source_changed_reingest")
            self.assertEqual(result["sources"], [])


class WrittenAnswerTest(unittest.TestCase):
    """In-depth questions get a written answer verified like the benchmark's; lookups keep exact quotes."""

    def test_agreement_discovers_shared_entries_and_rejects_one_sided_answers(self):
        with TemporaryDirectory() as directory, closing(sqlite3.connect(":memory:")) as db:
            root = Path(directory)
            current = root / "current.md"
            older = root / "older.md"
            newer_text = "The authorized access modules are Atlas (generation A) and Birch (generation B)."
            older_text = "The entry controllers are Atlas (original) and Birch (original), plus Cedar."
            current.write_text(newer_text)
            older.write_text(older_text)
            ingest(db, root)
            question = "Which access modules are authorized? Do the documents agree?"
            lead = retrieve(db, "authorized access modules")[0]
            self.assertEqual(lead["path"], str(current))

            def answer(prompt, content, *args, **options):
                rows = json.loads(content[0]["text"])["evidence"]
                self.assertEqual(len(rows), 2)
                self.assertIn("Attribute each finding", prompt)
                quotes = [{"id": row["id"], "quote": row["text"]} for row in rows]
                selected = {"abstain": False, "invalid_premise": False, "images": [], "calculation": "",
                            "answer": "The current file lists Atlas and Birch. The older file also lists Cedar.",
                            "quotes": quotes if both else quotes[:1]}
                return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(selected)}}]}, 0

            both = False
            with patch("me4_voice.__main__.retrieve_evidence", return_value=([lead], None, [])), \
                    patch.object(openrouter, "request_completion", side_effect=answer) as model:
                partial = ask(db, question)
                self.assertEqual((partial["reason"], partial["sources"]), ("comparison_needs_two_documents", []))
                self.assertEqual(model.call_count, 2)
                both = True
                compared = ask(db, question)
            self.assertEqual([(s["path"], grounded.comparable(s["quote"])) for s in compared["sources"]],
                             [(str(current), grounded.comparable(newer_text)),
                              (str(older), grounded.comparable(older_text))])

    def test_depth_is_judged_on_the_current_question_and_quantity_questions_stay_quoted(self):
        for question, deep in (("How long does the pump wait?", False), ("How many orphan drugs were approved?", False),
                               ("How does the review program work?", True), ("Explain the restart steps.", True),
                               ("What are the six modernization initiatives?", True),
                               ("Prior question: Explain the restart steps in full detail for the night shift.\n"
                                "Current question: And the wait?", False)):
            self.assertEqual(in_depth(question), deep, question)

    def test_an_in_depth_answer_is_written_cited_and_rechecked_against_the_original(self):
        with TemporaryDirectory() as directory, closing(sqlite3.connect(":memory:")) as db:
            source = Path(directory) / "manual.md"
            source.write_text("# Operations\n## Restart\nThe Juniper pump waits 45 seconds.\n"
                              "Then the operator checks the valve and resets the alarm.\n")
            ingest(db, Path(directory))
            row = retrieve(db, "Juniper pump restart")[0]

            def unit(content, text):
                return next(line.split("]")[0][1:] for line in content[0]["text"].splitlines() if text in line)

            def cited_reply(prompt, content, *args, **options):
                self.assertIn("Begin with one sentence that directly answers", prompt)
                reply = (f"The pump waits 45 seconds [{unit(content, '45 seconds')}]. Then the operator checks the "
                         f"valve and resets the alarm [{unit(content, 'checks the valve')}]. It restarts at 90 "
                         f"percent [{unit(content, 'checks the valve')}].")
                return {"choices": [{"finish_reason": "stop", "message": {"content": reply}}],
                        "usage": {"cost": 0.002}}, 9.0

            with patch.object(openrouter, "request_text", side_effect=cited_reply):
                result = ask(db, "Explain how the Juniper pump restart works.")
            # Each sentence stands on its own citations: the invented "90 percent" sentence is dropped, never shown.
            self.assertEqual((result["status"], result["answer_kind"], result["answer"]),
                             ("answered", "written", "The pump waits 45 seconds. Then the operator checks the valve "
                                                     "and resets the alarm."))
            self.assertEqual(result["sources"][0], {"id": row["id"], "path": str(source), "locator": row["locator"],
                                                    "quote": "The Juniper pump waits 45 seconds."})
            self.assertEqual(result["usage"], {"calls": [{"cost": 0.002}]})
            with patch.object(openrouter, "request_completion", return_value=(
                    response(row["id"], "The Juniper pump waits 45 seconds."), 9.0)) as model:
                quoted = ask(db, "How long does the Juniper pump wait?")
            self.assertEqual((model.call_args[0][2], quoted["answer"]),
                             ("grounded_quotes", "The Juniper pump waits 45 seconds."))
            with patch.object(openrouter, "request_text", side_effect=cited_reply), \
                    patch("me4_voice.cited.paired_series", return_value=True):
                unaligned = ask(db, "Explain how the Juniper pump restart works.")
            self.assertEqual((unaligned["reason"], unaligned["answer"]), ("unaligned_series", UNALIGNED_SERIES),
                             "a refused chart pairing says why instead of a generic abstention")
            source.write_text("The Juniper pump waits 54 seconds.\n")
            with patch.object(openrouter, "request_text", side_effect=cited_reply):
                stale = ask(db, "Explain how the Juniper pump restart works.")
            self.assertEqual((stale["status"], stale["reason"], stale["sources"]),
                             ("abstained", "source_changed_reingest", []))


def response(evidence_id, quote):
    return {"choices": [{"finish_reason": "stop", "message": {
        "content": json.dumps({"abstain": False, "quotes": [{"id": evidence_id, "quote": quote}]}),
    }}]}
