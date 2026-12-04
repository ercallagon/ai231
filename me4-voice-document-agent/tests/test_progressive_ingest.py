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

    def test_partial_fusion_reserves_sparse_evidence_and_keeps_semantic_results(self):
        from me4_voice.__main__ import retrieve_evidence

        dense = [f"dense-{i}.txt" for i in range(12)]
        sparse = [f"sparse-{i}.txt" for i in range(3)]
        rows = self.index({name: "A semantic match." for name in dense} |
                          {name: "Exact target term." for name in sparse}, dense)
        scored = [(rows[name], score) for name, score in zip(sparse, (10., 9., 4.))]
        with patch.object(progressive, "lexical_scored", return_value=scored):
            hits, coverage, _ = retrieve_evidence(self.db, "target", self.model_path)
        semantic, _, _ = retrieve_evidence(self.db, "unrelated wording", self.model_path)
        self.assertLess(coverage["vectors"], coverage["embeddable"])
        self.assertEqual(len({hit["id"] for hit in hits}), 6)
        self.assertTrue({rows[name]["id"] for name in sparse} <= {hit["id"] for hit in hits})
        self.assertEqual(semantic[0]["id"], rows[dense[0]]["id"])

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


class ModelFingerprintTest(unittest.TestCase):
    """The FP16 and INT8 folders: an index is read and extended only with the model that built it."""

    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory())).resolve()
        for folder in progressive.MODEL_FOLDERS:
            (self.base / folder).mkdir()
            for name in progressive.MODEL_FILES:
                (self.base / folder / name).write_text(f"{folder}:{name}" if name.endswith("onnx") else name)
        self.digests = {folder: progressive.asset_digest(self.base / folder, progressive.MODEL_FILES)
                        for folder in progressive.MODEL_FOLDERS}
        self.enterContext(patch.dict(progressive._MODELS, clear=True))
        self.enterContext(patch.object(progressive, "load_model", lambda folder: folder.name))

    def index(self, model):
        db = self.enterContext(closing(sqlite3.connect(":memory:")))
        db.execute("CREATE TABLE progressive_config (key TEXT PRIMARY KEY, value TEXT)")
        db.execute("INSERT INTO progressive_config VALUES ('model', ?)", (model,))
        return db

    def test_each_index_is_read_with_the_model_that_built_it(self):
        self.assertNotEqual(self.digests["bge"], self.digests["bge-int8"])
        for configured in progressive.MODEL_FOLDERS:
            for built in progressive.MODEL_FOLDERS:
                self.assertEqual(progressive.indexed_model(self.index(self.digests[built]), self.base / configured),
                                 built)

    def test_an_unknown_or_altered_model_is_refused(self):
        with self.assertRaisesRegex(ValueError, "differ"):
            progressive.indexed_model(self.index("another model"), self.base / "bge")
        (self.base / "bge-int8" / "model_optimized.onnx").write_text("tampered")
        with self.assertRaisesRegex(ValueError, "differ"):
            progressive.indexed_model(self.index(self.digests["bge-int8"]), self.base / "bge")

    def test_an_index_cannot_be_extended_with_the_other_model(self):
        root = self.base / "originals"
        root.mkdir()
        (root / "note.txt").write_text("Pump restart waits 40 s.")
        db = self.enterContext(closing(sqlite3.connect(self.base / "index.sqlite")))
        db.row_factory = sqlite3.Row
        settings = {"root": str(root), "version": progressive.VERSION, "ocr": "o"}
        publish_native(db, root, settings | {"model": self.digests["bge"]})
        with self.assertRaisesRegex(ValueError, "settings changed"):
            publish_native(db, root, settings | {"model": self.digests["bge-int8"]})


class ProgressiveEnrichmentTest(unittest.TestCase):
    def test_native_semantic_search_and_page_checkpoints_during_ocr(self):
        import os
        from time import monotonic

        import pymupdf

        from me4_voice.__main__ import retrieve_evidence
        from me4_voice.index import source_current

        model = Path(os.environ.get("ME4_TEST_BGE_MODEL", "/nonexistent"))
        tessdata = Path(os.environ.get("ME4_TEST_TESSDATA", "/nonexistent"))
        if not (model / "model_optimized.onnx").is_file() or not (tessdata / "eng.traineddata").is_file():
            self.skipTest("local ME4_TEST_BGE_MODEL and ME4_TEST_TESSDATA required")

        base = Path(self.enterContext(TemporaryDirectory()))
        root = base / "originals"
        root.mkdir()
        db_path = base / "documents.sqlite"
        (root / "manual.txt").write_text("The automobile requires gasoline.")
        (root / "distractor.txt").write_text("The orchard grows peaches and pears.")

        def make_pdf(name, labels):
            with pymupdf.open() as dst, pymupdf.open() as raster:
                for label in labels:
                    image = raster.new_page(width=420, height=180)
                    image.insert_text((32, 90), label, fontsize=21)
                    page = dst.new_page(width=420, height=180)
                    page.insert_image(page.rect, pixmap=image.get_pixmap())
                # Mixed content needs OCR for the raster-only label despite its searchable text layer.
                if len(labels) > 1:
                    dst[0].insert_text((32, 20), "Page header")
                    dst[-1].insert_text((12, 15), ("archived notes " * 8 + "\n") * 4, fontsize=8)
                dst.save(root / name)

        make_pdf("a_book.pdf", ["Orchid permit", "Violet permit", "Garden appendix"])
        make_pdf("z_notice.pdf", ["Pump approval"])
        real = progressive.pdf_visual_pages
        order = []
        started = monotonic()
        early = {}

        def observe(document, start, end):
            name = Path(document.name).name
            order.append((name, start))
            if not early:
                with closing(sqlite3.connect(db_path)) as reader:
                    hits, index, _ = retrieve_evidence(reader, "What fuel does a car need?", model)
                    self.assertEqual((index["retrieval"], index["vectors"], index["ocr_pending"]), ("bge", 4, 2))
                    self.assertEqual(Path(hits[0]["path"]).name, "manual.txt")
                    self.assertTrue(source_current(hits[0]))
                    self.assertEqual(retrieve(reader, "What fuel does a car need?"), [])
                    early["seconds"] = monotonic() - started
            if (name, start) == ("a_book.pdf", 1):
                raise KeyboardInterrupt("simulate stopping between committed page ranges")
            yield from real(document, start, end)

        with patch.object(progressive, "OCR_PAGE_BATCH", 1), \
                patch.object(progressive, "pdf_visual_pages", side_effect=observe), \
                self.assertRaises(KeyboardInterrupt):
            progressive.ingest(db_path, root, tessdata, model)
        self.assertEqual(order, [("z_notice.pdf", 0), ("a_book.pdf", 0), ("a_book.pdf", 1)])
        with closing(sqlite3.connect(db_path)) as reader:
            reader.row_factory = sqlite3.Row
            orchid = retrieve(reader, "orchid")[0]
            self.assertEqual(orchid["locator"], "page 1")
            self.assertTrue(source_current(orchid))
            snapshot = progressive.status(reader)
            self.assertEqual(snapshot["ocr"], {"examined": 2, "attempted": 2})
            self.assertEqual(snapshot["vectors"], 3)
            self.assertIsNone(reader.execute("SELECT 1 FROM progressive_vectors WHERE id=?",
                                             (orchid["id"],)).fetchone())

        resumed = []

        def remaining(document, start, end):
            resumed.append((Path(document.name).name, start))
            yield from real(document, start, end)

        resume_start = monotonic()
        with patch.object(progressive, "OCR_PAGE_BATCH", 1), \
                patch.object(progressive, "pdf_visual_pages", side_effect=remaining):
            final = progressive.ingest(db_path, root, tessdata, model)
        resume_s = monotonic() - resume_start
        self.assertEqual(resumed, [("a_book.pdf", 1), ("a_book.pdf", 2)])
        self.assertEqual((final["native_reused"], final["native_processed"], final["ocr_pages_processed"]), (4, 0, 2))
        self.assertEqual(final["ocr"], {"examined": 4, "attempted": 4})
        self.assertEqual((final["state"], final["passages"], final["vectors"]), ("ready", 6, 6))
        with closing(sqlite3.connect(db_path)) as reader:
            reader.row_factory = sqlite3.Row
            self.assertEqual(retrieve(reader, "orchid")[0]["id"], orchid["id"])
            mixed = retrieve(reader, "Garden appendix")[0]
            self.assertEqual(mixed["locator"], "page 3")
            self.assertIn("Garden appendix", mixed["text"])
            self.assertIn("archived notes", mixed["text"])
            self.assertTrue(source_current(mixed))
            self.assertEqual(reader.execute("SELECT count(DISTINCT id) FROM evidence").fetchone()[0], 6)
        unchanged = progressive.ingest(db_path, root, tessdata, model)
        self.assertEqual((unchanged["native_processed"], unchanged["ocr_pages_processed"],
                          unchanged["vectors_processed"]), (0, 0, 0))
        print(f"Enrichment smoke: semantic query by {early['seconds']:.3f}s, resume {resume_s:.3f}s, "
              f"{final['vectors']} final vectors")


def test_priority_ocr_checkpoint_defers_large_sources_and_resumes(tmp_path, monkeypatch):
    import pymupdf

    root = tmp_path / "originals"
    root.mkdir()
    for name, trailing in (("small.pdf", 0), ("large.pdf", 4096)):
        with pymupdf.open() as pdf:
            for _ in range(3):
                pdf.new_page(width=80, height=80)
            (root / name).write_bytes(pdf.tobytes() + b" " * trailing)
    visited = []

    def observe(pdf, start, end):
        visited.extend((Path(pdf.name).name, n + 1) for n in range(start, end))
        return []

    monkeypatch.setattr(progressive, "pdf_visual_pages", observe)
    monkeypatch.setattr(progressive, "PRIORITY_OCR_MAX_BYTES", 2048)
    monkeypatch.setattr(progressive, "PRIORITY_OCR_PAGES", 2)
    idx = tmp_path / "index.sqlite"
    with closing(sqlite3.connect(idx)) as db:
        db.row_factory = sqlite3.Row
        publish_native(db, root, {"root": str(root)})
        assert progressive.enrich_ocr(db, root, tmp_path, priority=True) == (0, 0)
        assert visited == [("small.pdf", 1), ("small.pdf", 2)]
        assert status(db)["ocr"]["examined"] == 2
    with closing(sqlite3.connect(idx)) as db:
        db.row_factory = sqlite3.Row
        assert progressive.enrich_ocr(db, root, tmp_path) == (2, 0)
        assert visited == [("small.pdf", 1), ("small.pdf", 2), ("small.pdf", 3),
                           ("large.pdf", 1), ("large.pdf", 2), ("large.pdf", 3)]
        assert status(db)["ocr_pending"] == 0


def test_bulk_vectors_share_committed_ocr_checkpoints_and_resume(tmp_path, monkeypatch):
    import numpy as np
    import pymupdf
    import pytest

    root = tmp_path / "originals"
    root.mkdir()
    for i in range(8):
        (root / f"source-{i}.txt").write_text(f"Unique evidence {i}")
    with pymupdf.open() as pdf:
        for _ in range(3):
            pdf.new_page(width=80, height=80)
        pdf.save(root / "scan.pdf")
    for name in (*progressive.MODEL_FILES, "eng.traineddata"):
        (tmp_path / name).write_bytes(b"test")

    class Model:
        def passage_embed(self, texts, **kwargs):
            return (np.ones(progressive.DIMENSIONS) for _ in texts)

    monkeypatch.setattr(progressive, "load_model", lambda _, **kwargs: Model())
    monkeypatch.setattr(progressive, "BATCH_SIZE", 2)
    monkeypatch.setattr(progressive, "NATIVE_BGE_HEAD_START", 1)
    monkeypatch.setattr(progressive, "PRIORITY_OCR_PAGES", 0)
    monkeypatch.setattr(progressive, "OCR_PAGE_BATCH", 1)
    db_path = tmp_path / "documents.sqlite"
    visited = []

    def pages(pdf, start, end):
        visited.append(start)
        with closing(sqlite3.connect(db_path)) as reader:
            snapshot = status(reader)
            if start == 0:
                assert (snapshot["vectors"], snapshot["ocr_pending"]) == (4, 1)
            if start == 1 and visited == [0, 1]:
                assert (snapshot["vectors"], snapshot["ocr"]["examined"]) == (6, 1)
                raise KeyboardInterrupt
        return []

    monkeypatch.setattr(progressive, "pdf_visual_pages", pages)
    with pytest.raises(KeyboardInterrupt):
        progressive.ingest(db_path, root, tmp_path, tmp_path)
    result = progressive.ingest(db_path, root, tmp_path, tmp_path)
    assert visited == [0, 1, 1, 2]
    assert (result["vectors_reused"], result["vectors_processed"], result["vectors"]) == (6, 2, 8)
    assert result["ocr"]["examined"] == 3


def test_scoped_ingestion_threads_keep_query_default_and_allow_override(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import sys

    monkeypatch.setitem(sys.modules, "fastembed", SimpleNamespace(TextEmbedding=lambda **kw: kw["threads"]))
    monkeypatch.delenv("ME4_BGE_THREADS", raising=False)
    monkeypatch.delenv("ME4_INGEST_SCOPE", raising=False)
    assert progressive.load_model(tmp_path, ingestion=True) == 2
    monkeypatch.setenv("ME4_INGEST_SCOPE", "1")
    assert progressive.load_model(tmp_path, ingestion=True) == 3
    assert progressive.load_model(tmp_path) == 2
    monkeypatch.setenv("ME4_BGE_THREADS", "4")
    assert progressive.load_model(tmp_path, ingestion=True) == 4


def test_ocr_keeps_a_vector_whose_bge_input_was_already_full(tmp_path):
    import os
    import pymupdf

    root = tmp_path / "originals"
    root.mkdir()
    with pymupdf.open() as pdf:
        for words in (700, 20):
            page = pdf.new_page(width=600, height=4000)
            page.insert_textbox(pymupdf.Rect(10, 10, 590, 3990), " ".join(f"word{i}" for i in range(words)), fontsize=6)
        pdf.save(root / "book.pdf")
    with pymupdf.open() as label:
        label.new_page().insert_text((20, 40), "Figure label Kestrel")
        ocr_pdf = label.tobytes()

    class Raster:
        def pdfocr_tobytes(self, **kwargs):
            return ocr_pdf

    with closing(sqlite3.connect(tmp_path / "index.sqlite")) as db, \
            patch.object(progressive, "pdf_visual_pages", lambda doc, start, end: [
                (f"page {n + 1}", Raster()) for n in range(start, end)]):
        db.row_factory = sqlite3.Row
        publish_native(db, root, {"root": str(root)})
        ids = {row["locator"]: row["id"] for row in db.execute("SELECT id, locator FROM progressive_passages")}
        with db:
            db.executemany("INSERT INTO progressive_vectors VALUES (?, ?)", [(i, b"v") for i in ids.values()])
        progressive.enrich_ocr(db, root, tmp_path, input_full=lambda text: len(text.split()) >= 500)
        kept = {row[0] for row in db.execute("SELECT id FROM progressive_vectors")}
        assert kept == {ids["page 1"]}  # the full page keeps its vector; the short page is re-embedded
        assert [row[0] for row in db.execute("SELECT count(*) FROM evidence WHERE text LIKE '%Kestrel%'")] == [2]
    assert progressive.input_limit(tmp_path) is None  # no tokenizer: every OCR change re-embeds, as before
    assets = os.getenv("ME4_TEST_PI_ASSETS")
    if assets and (Path(assets) / "bge-small/tokenizer.json").is_file():
        full = progressive.input_limit(Path(assets) / "bge-small")
        assert full(" ".join(["astronomy"] * 600)) and not full("A short caption about Saturn.")


def test_a_transparent_slide_picture_is_ocr_ready_and_a_mupdf_error_fails_only_its_file(tmp_path):
    from io import BytesIO
    import pymupdf
    from PIL import Image
    from pptx import Presentation
    from pptx.util import Inches

    root = tmp_path / "originals"
    root.mkdir()
    picture = BytesIO()
    Image.new("RGBA", (400, 300), (200, 40, 40, 128)).save(picture, "PNG")  # matplotlib-style transparent chart
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    slide.shapes.add_picture(BytesIO(picture.getvalue()), 0, 0, width=deck.slide_width, height=deck.slide_height)
    deck.save(root / "briefing.pptx")
    (root / "notes.txt").write_text("Corvane notes stay searchable.")
    [(locator, pixmap)] = list(progressive.visual_pages(root / "briefing.pptx", (root / "briefing.pptx").read_bytes()))
    assert (locator, pixmap.alpha, pixmap.n) == ("slide 1", 0, 3)

    def broken(*args, **kwargs):
        raise pymupdf.mupdf.FzErrorArgument("PDFOCR cannot write alpha channel")

    with closing(sqlite3.connect(tmp_path / "index.sqlite")) as db, \
            patch.object(pymupdf.Pixmap, "pdfocr_tobytes", broken):
        db.row_factory = sqlite3.Row
        publish_native(db, root, {"root": str(root)})
        progressive.enrich_ocr(db, root, tmp_path)  # must not raise
        errors = dict(db.execute("SELECT path, ocr_error FROM progressive_sources"))
    assert errors[str(root / "briefing.pptx")] == "FzErrorArgument"
    assert errors[str(root / "notes.txt")] is None


def test_any_parser_or_ocr_error_fails_only_its_file_is_reported_and_resume_continues(tmp_path):
    """One file's failure of any exception type never stops the import or blocks a resume, and is listed."""
    import zlib

    import pymupdf

    root = tmp_path / "originals"
    root.mkdir()
    (root / "broken.docx").write_bytes(b"not really a docx")
    (root / "notes.txt").write_text("Kestrel notes stay searchable.")
    (root / "later.txt").write_text("Osprey arrives after the failures.")
    for name in ("scan.png", "photo.png"):
        pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 30), 0)
        pixmap.clear_with(255)
        pixmap.save(root / name)
    real_extract = progressive.extract

    def extract(path, data, found):  # an lxml-style error type that no whitelist named
        if path.name == "broken.docx":
            raise SyntaxError("malformed XML part")
        return real_extract(path, data, found)

    def raster(self, *args, **kwargs):
        raise zlib.error("corrupt image stream")

    with closing(sqlite3.connect(tmp_path / "index.sqlite")) as db, patch.object(progressive, "extract", extract):
        db.row_factory = sqlite3.Row
        publish_native(db, root, {"root": str(root)})
        with patch.object(pymupdf.Pixmap, "pdfocr_tobytes", raster):
            progressive.enrich_ocr(db, root, tmp_path)  # must not raise
        first = status(db)
        with patch.object(pymupdf.Pixmap, "pdfocr_tobytes", raster):
            progressive.enrich_ocr(db, root, tmp_path)  # the resume retries, records again, and finishes
        failures = {Path(row["path"]).name: (row["native_error"], row["ocr_error"]) for row in status(db)["failures"]}
        searchable = {Path(row[0]).name for row in db.execute("SELECT path FROM evidence")}
    assert first["state"] == "incomplete"
    assert failures == {"broken.docx": ("SyntaxError", None), "scan.png": (None, "error"),
                        "photo.png": (None, "error")}
    assert {"notes.txt", "later.txt"} <= searchable


def test_a_greyscale_scan_is_ocred_as_rgb(tmp_path):
    """Corvane 2026-12-02: MuPDF's OCR writer returned empty text for a greyscale PNG scan; RGB read every line."""
    import os

    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("L", (1200, 400), 246)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 48)
    except OSError:
        font = ImageFont.load_default(48)
    ImageDraw.Draw(image).text((60, 150), "Approved by Inspector Okafor", fill=25, font=font)
    path = tmp_path / "permit.png"
    image.save(path)
    [(locator, pixmap)] = list(progressive.visual_pages(path, path.read_bytes()))
    assert (locator, pixmap.n, pixmap.alpha) == ("image", 3, 0)
    if assets := os.environ.get("ME4_TEST_PI_ASSETS"):
        import pymupdf

        with pymupdf.open("pdf", pixmap.pdfocr_tobytes(language="eng", tessdata=str(Path(assets) / "tessdata"))) as d:
            assert "Okafor" in d[0].get_text()


def test_a_question_naming_an_uploaded_file_stays_local_unless_it_asks_for_outside_sources(tmp_path):
    from me4_voice import agent

    root = tmp_path / "originals"
    root.mkdir()
    (root / "Darwin_Origin_of_Species_scan.txt").write_text("This preservation of favourable variations I call Natural Selection.")
    (root / "Harbor_notes.txt").write_text("Harbor opens at nine.")
    db_path = tmp_path / "index.sqlite"
    with closing(sqlite3.connect(db_path)) as db:
        db.row_factory = sqlite3.Row
        publish_native(db, root, {"root": str(root)})
    question = "In the scanned Origin of Species, what does Darwin call this preservation?"
    assert agent.named_sources(db_path, question) == ["Darwin_Origin_of_Species_scan.txt"]
    assert agent.named_sources(db_path, "What time does the harbor open?") == []  # one name word is not a name

    def router(route, web_clause=0):
        def provider(prompt, content, name, schema, max_tokens=1024, **_):
            if name == "swift_route":
                return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({
                    "route": route, "answer": "Which document?" if route == "clarify" else "", "document_query": "",
                    "web_clause": web_clause, "task_goal": "", "task_publish": False, "task_edit": False})}}]}, 4.0
            raise RuntimeError("no further model call in this test")
        return provider

    seen = []
    with patch.object(agent.openrouter, "request_completion", side_effect=router("clarify")), \
            patch.object(agent, "fast_documents", return_value=None), \
            patch.object(agent, "ask_sync", side_effect=lambda db, q, bge: seen.append(q) or {
                "status": "answered", "answer": "Natural Selection", "reason": None, "sources": []}):
        assert agent.turn(db_path, question, web=True)["route"] == "documents"
    assert seen == [question]
    with patch.object(agent.openrouter, "request_completion", side_effect=router("agent")), \
            patch.object(agent, "fast_documents", return_value=None), \
            patch.object(agent, "compose", side_effect=lambda *a, **k: {"status": "answered", "answer": str(a[4]),
                                                                         "reason": None, "sources": []}) as compose:
        agent.turn(db_path, question, web=True)
        assert compose.call_args[0][4] is False, "the agent gets no web tool for a named local source"
        agent.turn(db_path, "Search online for what Darwin's Origin of Species scan is famous for.", web=True)
        assert compose.call_args[0][4] is True, "an explicit outside request keeps web research"


def test_a_question_naming_only_a_table_file_skips_the_router(tmp_path):
    from me4_voice import agent

    root = tmp_path / "originals"
    root.mkdir()
    (root / "Harbor_capital_plan.csv").write_text("project,district,budget\nPier,North,420\nDock,South,690\n")
    (root / "Harbor_board_minutes.txt").write_text("The harbor board approved the pier project.")
    db_path = tmp_path / "index.sqlite"
    with closing(sqlite3.connect(db_path)) as db:
        db.row_factory = sqlite3.Row
        publish_native(db, root, {"root": str(root)})
    assert agent.fast_documents(db_path, "What is the total North budget in the Harbor capital plan?", [])["kind"] == "data"
    for question in ("What did the Harbor board minutes approve?",  # names prose
                     "Compare the Harbor capital plan with the latest news on harbor funding.",  # outside request
                     "Compare the Harbor capital plan with the Harbor board minutes."):  # names prose too
        assert (agent.fast_documents(db_path, question, []) or {}).get("kind") != "data", question
    assert agent.fast_documents(db_path, "And the South budget in the Harbor capital plan?",
                                [{"user": "x", "swift": "y"}]) is None  # a follow-up keeps the router path
