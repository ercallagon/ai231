from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from me4_voice import progressive
from me4_voice.__main__ import ask
from me4_voice.index import ingest, retrieve
from me4_voice.progressive import publish_native, status


class ProgressiveCheckpointTest(unittest.TestCase):
    def test_rescan_keeps_unchanged_ids_and_invalidates_changed_or_removed_sources(self):
        with TemporaryDirectory() as directory, closing(sqlite3.connect(":memory:")) as db:
            root = Path(directory)
            db.row_factory = sqlite3.Row
            settings = {"root": directory}
            keep, change, remove = (root / name for name in ("stable.txt", "edited.txt", "deleted.txt"))
            for path in (keep, change, remove):
                path.write_text(f"Test probe passage from {path.stem}.")
            self.assertEqual(publish_native(db, root, settings), (0, 3))
            indexed = {row["path"]: row["id"] for row in retrieve(db, "probe")}
            with db:
                db.executemany("INSERT INTO progressive_vectors VALUES (?, ?)",
                               [(identity, b"vector") for identity in indexed.values()])
            self.assertEqual(status(db)["state"], "ready")
            self.assertEqual(publish_native(db, root, settings), (3, 0))

            change.write_text("Test probe passage has a revised value.")
            remove.unlink()
            self.assertEqual(publish_native(db, root, settings), (1, 1))
            result = {row["path"]: row["id"] for row in retrieve(db, "probe")}
            self.assertEqual(result[str(keep)], indexed[str(keep)])
            self.assertNotEqual(result[str(change)], indexed[str(change)])
            self.assertNotIn(str(remove), result)
            self.assertEqual([row[0] for row in db.execute("SELECT id FROM progressive_vectors")],
                             [result[str(keep)]])
            self.assertEqual(status(db)["state"], "enriching")
            self.assertEqual(status(db)["passages"], 2)

    def test_a_spreadsheet_from_an_older_table_parser_is_parsed_again_and_nothing_else_is(self):
        from me4_voice import tables

        with TemporaryDirectory() as directory, closing(sqlite3.connect(":memory:")) as db:
            root = Path(directory)
            db.row_factory = sqlite3.Row
            settings = {"root": directory}
            (root / "memo.txt").write_text("Test probe passage.")
            (root / "statement.csv").write_text("Statement of income\nItem,2024,2023\nNet income,19965,19029\n")
            self.assertEqual(publish_native(db, root, settings), (0, 2))
            self.assertEqual(dict(db.execute("SELECT path, parser FROM progressive_sources")),
                             {str(root / "memo.txt"): None, str(root / "statement.csv"): tables.PARSER})
            self.assertEqual(publish_native(db, root, settings), (2, 0), "a current parse is reused")
            memo = db.execute("SELECT id FROM evidence WHERE path LIKE '%memo.txt'").fetchone()[0]
            with db:  # an index written before the stamp: no parser column, and the old header row
                db.execute("ALTER TABLE progressive_sources DROP COLUMN parser")
                db.execute("UPDATE data_tables SET header_row=1")
            self.assertEqual(publish_native(db, root, settings), (1, 1), "only the spreadsheet is parsed again")
            self.assertEqual(db.execute("SELECT header_row FROM data_tables").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT id FROM evidence WHERE path LIKE '%memo.txt'").fetchone()[0], memo)
            self.assertEqual(publish_native(db, root, settings), (2, 0))

    def test_default_ingest_preserves_existing_progressive_checkpoint(self):
        with TemporaryDirectory() as directory, closing(sqlite3.connect(":memory:")) as db:
            root = Path(directory)
            db.row_factory = sqlite3.Row
            (root / "memo.txt").write_text("The original probe.")
            publish_native(db, root, {"root": directory})
            before = retrieve(db, "probe")
            with self.assertRaisesRegex(ValueError, "--progressive"):
                ingest(db, root)
            self.assertEqual(retrieve(db, "probe"), before)


class ProgressiveRetrievalTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        self.db.row_factory = sqlite3.Row
        self.model_path = self.root / "model"
        self.model_path.mkdir()
        for name in progressive.MODEL_FILES:
            (self.model_path / name).write_bytes(b"test model asset")
        self.settings = {"model": progressive.asset_digest(self.model_path, progressive.MODEL_FILES)}

    def index(self, documents, semantic_order=()):
        for name, body in documents.items():
            (self.root / name).write_text(body)
        publish_native(self.db, self.root, self.settings)
        rows = {Path(row["path"]).name: dict(row) for row in self.db.execute("SELECT id,path,locator,digest,text FROM evidence")}
        if semantic_order:
            try:
                import numpy as np
            except ImportError:
                self.skipTest("BGE retrieval requires NumPy")
            query = np.zeros(progressive.DIMENSIONS, dtype="<f4")
            query[0] = 1
            with self.db:
                for rank, name in enumerate(semantic_order):
                    vector = query * (len(semantic_order) - rank)
                    self.db.execute("INSERT INTO progressive_vectors VALUES (?, ?)",
                                    (rows[name]["id"], vector.tobytes()))
            model = self.enterContext(patch.object(progressive, "load_model")).return_value
            model.query_embed.side_effect = lambda question: iter([query])
        return rows

    def test_score_fusion_strengthens_overlap_and_deduplicates_before_limiting(self):
        lexical = "lexical.txt"
        shared = "shared.txt"
        dense = [f"dense-{number}.txt" for number in range(5)]
        order = [dense[0], shared, *dense[1:], lexical]  # cosine 7, 6, 5, 4, 3, 2, 1
        rows = self.index({name: name for name in order}, order)
        asked = []
        model = progressive.load_model.return_value
        query_vector = next(model.query_embed.side_effect("x"))
        model.query_embed.side_effect = lambda question: asked.append(question) or iter([query_vector])
        scored = [(rows[lexical], 10.0), (rows[shared], 9.0), (rows[lexical], 10.0), (rows[dense[4]], 5.0)]
        with patch.object(progressive, "lexical_scored", return_value=scored):
            hits = progressive.retrieve_dense(self.db, "test", self.model_path)
        # shared: 0.5 * 5/6 + 0.5 * 0.8 leads; lexical and dense-0 tie at 0.5 and FTS5 order breaks the tie
        self.assertEqual([hit["id"] for hit in hits],
                         [rows[name]["id"] for name in [shared, lexical, dense[0], dense[1], dense[2], dense[3]]])
        self.assertEqual(hits[0], rows[shared])
        self.assertEqual(asked, [progressive.QUERY_INSTRUCTION + "test"])  # BGE's query instruction, passages bare

    def test_fts_recovers_second_document_outside_bge_top_six(self):
        delegation = "delegation.txt"
        assignment = "assignment.txt"
        distractors = {f"extra-{n}.txt": "An unrelated dock procedure." for n in range(5)}
        order = [delegation, *distractors, assignment]
        rows = self.index({delegation: "The Orion inspection uses authorization DA-91.",
                           assignment: "Iona Bell is the Orion inspection approver.", **distractors}, order)
        hits = progressive.retrieve_dense(self.db, "Who may approve the Orion inspection?", self.model_path)
        self.assertEqual(hits[0], rows[delegation])
        self.assertIn(rows[assignment], hits)
        self.assertEqual(len({hit["id"] for hit in hits}), 6)

    def test_incomplete_index_uses_fts_and_preserves_no_match_abstention(self):
        rows = self.index({"runbook.txt": "The Orion service window."})
        with patch.object(progressive, "retrieve_dense") as dense, patch("me4_voice.__main__.complete") as complete:
            result = ask(self.db, "Quasar", self.model_path)
            complete.assert_not_called()
            complete.return_value = ({}, 1)
            matching = ask(self.db, "Orion", self.model_path)
            complete.assert_called_once_with("Orion", [rows["runbook.txt"]])
        dense.assert_not_called()
        self.assertEqual(result["index"]["retrieval"], "fts5")
        self.assertEqual(matching["index"]["retrieval"], "fts5")
        self.assertEqual(result["index"]["state"], "enriching")
        self.assertEqual(result["status"], "abstained")
        self.assertEqual(result["reason"], "no_retrieval_matches")
        self.assertEqual(result["sources"], [])
        self.assertIn("Index coverage is incomplete", result["answer"])

    def test_the_model_is_loaded_once_and_a_changed_model_is_still_refused(self):
        self.index({"runbook.txt": "The Orion service window."}, ["runbook.txt"])
        progressive._MODELS.clear()
        self.addCleanup(progressive._MODELS.clear)
        load = progressive.load_model
        for _ in range(3):
            progressive.retrieve_dense(self.db, "Orion", self.model_path)
        self.assertEqual(load.call_count, 1, "one load for repeated questions")
        changed = self.model_path / progressive.MODEL_FILES[0]
        changed.write_bytes(changed.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "differ from the model"):
            progressive.retrieve_dense(self.db, "Orion", self.model_path)

    def test_the_vector_matrix_is_reused_until_vectors_change(self):
        import numpy as np

        self.db = self.enterContext(closing(sqlite3.connect(self.root / "index.sqlite")))  # memory DBs are not cached
        self.db.row_factory = sqlite3.Row
        rows = self.index({"runbook.txt": "The Orion service window."}, ["runbook.txt"])
        progressive._MATRICES.clear()
        self.addCleanup(progressive._MATRICES.clear)
        reads = []
        self.db.set_trace_callback(lambda sql: reads.append(sql) if "SELECT id, vector" in sql else None)
        for _ in range(3):
            self.assertEqual(progressive.retrieve_dense(self.db, "Orion", self.model_path)[0]["id"],
                             rows["runbook.txt"]["id"])
        self.assertEqual(len(reads), 1, "vectors are read once for repeated questions")
        (self.root / "late.txt").write_text("A late Orion addendum.")
        publish_native(self.db, self.root, self.settings)
        late = self.db.execute("SELECT id FROM evidence WHERE path LIKE '%late.txt'").fetchone()[0]
        strongest = np.zeros(progressive.DIMENSIONS, dtype="<f4")
        strongest[0] = 9
        with self.db:
            self.db.execute("INSERT INTO progressive_vectors VALUES (?, ?)", (late, strongest.tobytes()))
        with patch.object(progressive, "retrieve", return_value=[]):
            hits = progressive.retrieve_dense(self.db, "Orion", self.model_path)
        self.assertEqual((hits[0]["id"], len(reads)), (late, 2), "a new vector reloads the matrix")

    def test_a_file_that_failed_alone_does_not_keep_the_rest_off_bge(self):
        rows = self.index({"runbook.txt": "The Orion service window.", "broken.pdf": "not a PDF"}, ["runbook.txt"])
        index = progressive.status(self.db)
        self.assertEqual((index["state"], index["failures"][0]["native_error"] is not None), ("incomplete", True))
        with patch("me4_voice.__main__.complete", return_value=({}, 1)) as complete:
            result = ask(self.db, "Orion", self.model_path)
        self.assertEqual(result["index"]["retrieval"], "bge")
        complete.assert_called_once_with("Orion", [rows["runbook.txt"]])
        with self.db:
            self.db.execute("DELETE FROM progressive_vectors")  # still enriching: FTS5, as before
        self.assertFalse(progressive.dense_ready(progressive.status(self.db)))

    def test_ready_index_preserves_insufficient_evidence_abstention(self):
        self.index({"runbook.txt": "The Orion service window."}, ["runbook.txt"])
        response = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({
            "abstain": True, "quotes": [],
        })}}]}
        with patch("me4_voice.__main__.complete", return_value=(response, 1)):
            result = ask(self.db, "What is the Orion serial number?", self.model_path)
        self.assertEqual(result["index"]["state"], "ready")
        self.assertEqual(result["status"], "abstained")
        self.assertEqual(result["reason"], "insufficient_evidence")
        self.assertEqual(result["sources"], [])
