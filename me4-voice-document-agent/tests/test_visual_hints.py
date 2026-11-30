from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from me4_voice import progressive
from me4_voice.__main__ import ask, verify
from me4_voice.index import evidence_id, retrieve, table_exists


def quote_result(identity, quote):
    content = json.dumps({"abstain": False, "quotes": [{"id": identity, "quote": quote}]})
    return {"choices": [{"finish_reason": "stop", "message": {"content": content}}]}


class VisualHintsTest(unittest.TestCase):
    def setUp(self):
        try:
            import numpy as np
            import pymupdf
        except ImportError:
            self.skipTest("Visual hint retrieval requires NumPy and PyMuPDF")
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.path = self.root / "board.pdf"
        self.db_path = self.root / "index.sqlite"
        self.records = self.root / "hints.jsonl"
        self.model_path = self.root / "model"
        self.model_path.mkdir()
        for name in progressive.MODEL_FILES:
            (self.model_path / name).write_bytes(b"test asset")
        self.settings = {"root": str(self.root), "version": progressive.VERSION, "ocr": "test OCR",
                         "model": progressive.asset_digest(self.model_path, progressive.MODEL_FILES)}
        self.pymupdf = pymupdf
        self.db = self.enterContext(closing(sqlite3.connect(self.db_path)))
        self.db.row_factory = sqlite3.Row
        self.vector = np.zeros(progressive.DIMENSIONS, dtype="<f4")
        self.vector[0] = 1
        self.load = self.enterContext(patch.object(progressive, "load_model"))
        self.load.return_value.query_embed.side_effect = lambda *_: iter([self.vector])
        self.load.return_value.passage_embed.side_effect = (
            lambda rows, **_: (self.vector * 2 for _ in rows)
        )

    def index(self, text):
        with self.pymupdf.open() as pdf:
            page = pdf.new_page()
            if text:
                page.insert_text((50, 50), text)
            pdf.new_page()
            self.path.write_bytes(pdf.tobytes())
        progressive.publish_native(self.db, self.root, self.settings)
        with self.db:
            self.db.execute("UPDATE progressive_sources SET ocr_done=1")
            self.db.execute("INSERT INTO progressive_vectors SELECT id, ? FROM evidence", (self.vector.tobytes(),))

    def hint(self, number, description):
        digest = sha256(self.path.read_bytes()).hexdigest()
        loc = f"page {number}"
        return {"id": evidence_id(self.root, self.path, digest, loc), "path": str(self.path),
                "locator": loc, "digest": digest, "description": description}

    def import_hints(self, *rows):
        self.records.write_text("\n".join(map(json.dumps, rows)))
        return progressive.import_visual_hints(self.db_path, self.records, self.model_path)

    def test_ranked_hints_resolve_to_originals_and_are_deduplicated(self):
        self.index("Service interval is 12 days.")
        first = self.hint(1, "Invented caption says 900 years.")
        blank = self.hint(2, "There is a purple lighthouse.")
        self.assertEqual(self.import_hints(blank, first), {"visual_hints_imported": 2})
        self.assertEqual(self.import_hints(blank), {"visual_hints_imported": 1})
        self.assertEqual(self.db.execute("SELECT count(*) FROM progressive_visual_hints").fetchone()[0], 2)
        result = progressive.retrieve_dense(self.db, "lighthouse", self.model_path)
        self.assertEqual([row["id"] for row in result], [blank["id"], first["id"]])
        self.assertEqual([(r["locator"], r["text"]) for r in result],
                         [("page 2", ""), ("page 1", "Service interval is 12 days.")])
        self.assertEqual(retrieve(self.db, "lighthouse"), [])
        self.assertEqual(progressive.retrieve_dense(self.db, "lighthouse", self.model_path, visual_hints=False),
                         result[1:])

    def test_answer_context_omits_hints_and_quote_verifier_rejects_them(self):
        self.index("Service interval is 12 days.")
        first = self.hint(1, "Invented caption says 900 years.")
        blank = self.hint(2, "There is a purple lighthouse.")
        self.import_hints(blank, first)
        for row in (first, blank):
            reply = quote_result(row["id"], row["description"])
            ranked = progressive.retrieve_dense(self.db, "900 years", self.model_path)
            self.assertEqual(verify(reply, ranked)["reason"], "unsupported_quote")
            with patch("me4_voice.__main__.complete", return_value=(reply, 1)) as complete:
                answer = ask(self.db, "900 years", self.model_path)
            self.assertEqual(complete.call_args.args[1], [r for r in ranked if r["text"]])
            self.assertEqual(answer["status"], "abstained")
            self.assertEqual(answer["sources"], [])

    def test_textless_only_index_can_retrieve_and_abstains_without_model(self):
        self.index("")
        row = self.hint(2, "Purple lighthouse.")
        self.import_hints(row)
        self.assertEqual(progressive.status(self.db)["state"], "ready")
        self.assertEqual(progressive.status(self.db, visual_hints=False)["state"], "empty")
        hits = progressive.retrieve_dense(self.db, "lighthouse", self.model_path)
        self.assertEqual([(item["id"], item["text"]) for item in hits], [(row["id"], "")])
        with patch("me4_voice.__main__.complete") as complete:
            result = ask(self.db, "lighthouse", self.model_path)
        complete.assert_not_called()
        self.assertEqual(result["status"], "abstained")

    def test_incomplete_index_can_search_imported_hints_but_cannot_quote_them(self):
        self.index("Service interval is 12 days.")
        self.import_hints(self.hint(2, "Purple lighthouse."))
        with self.db:
            self.db.execute("DELETE FROM progressive_vectors")
        self.load.reset_mock()
        with patch("me4_voice.__main__.complete") as complete:
            result = ask(self.db, "lighthouse", self.model_path)
        self.load.assert_not_called()
        complete.assert_not_called()
        self.assertEqual(result["index"]["retrieval"], "bge")
        self.assertEqual(result["index"]["state"], "enriching")
        self.assertEqual(result["reason"], "no_retrieval_matches")

    def test_rejects_invalid_provenance_before_import_or_embedding(self):
        self.index("Service interval is 12 days.")
        row = self.hint(1, "Useful caption.")
        for invalid in (self.hint(8, "Missing page."), self.hint(2, "Old digest.") | {"digest": "old"},
                        self.hint(2, "Wrong ID.") | {"id": row["id"]}, row):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "visual provenance"):
                self.import_hints(row, invalid)
        self.load.assert_not_called()
        self.assertFalse(table_exists(self.db, "progressive_visual_hints"))

    def test_source_revision_invalidates_hints(self):
        self.index("Service interval is 12 days.")
        self.import_hints(self.hint(2, "Purple lighthouse."))
        self.index("Service interval is 14 days.")
        self.assertEqual(self.db.execute("SELECT count(*) FROM progressive_visual_pages").fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM progressive_visual_hints").fetchone()[0], 0)

    def test_portable_hints_remap_to_unchanged_original_and_skip_invalid_page(self):
        self.index("Service interval is 12 days.")
        original = self.hint(2, "Purple lighthouse.")
        self.import_hints(original)
        package = self.root / "package.sqlite"
        progressive.export_package(self.db_path, package)
        with closing(sqlite3.connect(package)) as damaged, damaged:
            damaged.execute("INSERT INTO package_visual_hints SELECT digest, 'page 99', description, vector "
                            "FROM package_visual_hints")
        moved = self.root / "moved"
        moved.mkdir()
        path = moved / "renamed.pdf"
        path.write_bytes(self.path.read_bytes())
        with closing(sqlite3.connect(self.root / "moved.sqlite")) as db:
            db.row_factory = sqlite3.Row
            progressive.publish_native(db, moved, self.settings | {"root": str(moved)})
            self.assertEqual(progressive.adopt_enrichment(db, package), (1, 1))
            result = progressive.retrieve_dense(db, "lighthouse", self.model_path)
            self.assertEqual((result[0]["path"], result[0]["locator"], result[0]["text"]), (str(path), "page 2", ""))
            self.assertEqual(result[0]["id"], evidence_id(moved, path, original["digest"], "page 2"))
            self.assertEqual(db.execute("SELECT count(*) FROM progressive_visual_hints").fetchone()[0], 1)

    def test_linked_reference_requires_anchor_and_a_different_file(self):
        (self.root / "record.txt").write_text("Item Otter-21 uses authorization CP-49 for inspections.\n")
        (self.root / "duty.txt").write_text("Alex Rivera holds authority CP-49.\n")
        (self.root / "decoy.txt").write_text("Case CP-490 is closed. CP 49 is a spacing example.\n")
        progressive.publish_native(self.db, self.root, self.settings)
        anchor = retrieve(self.db, "Otter-21")[:1]
        question = "Who holds authorization for Otter-21?"
        self.assertEqual(Path(progressive.linked_passage(self.db, question, anchor)["path"]).name, "duty.txt")
        self.assertIsNone(progressive.linked_passage(self.db, "Who holds authorization for Finch-98?", anchor))
