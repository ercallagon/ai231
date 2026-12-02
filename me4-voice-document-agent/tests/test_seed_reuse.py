"""A re-uploaded corpus reuses OCR and vectors only for files whose bytes, and text, did not change."""
from contextlib import closing
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from me4_voice import progressive


def pdf(path, text):
    import pymupdf

    with pymupdf.open() as document:
        document.new_page().insert_text((50, 50), text)
        document.new_page()  # an image-only page: OCR adds a passage there
        path.write_bytes(document.tobytes())


class SeedReuseTests(unittest.TestCase):
    def setUp(self):
        try:
            import numpy  # noqa: F401
            import pymupdf  # noqa: F401
        except ImportError:
            self.skipTest("needs NumPy and PyMuPDF")
        self.base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.settings = {"version": progressive.VERSION, "ocr": "o", "model": "m"}

    def corpus(self, name, files):
        root = self.base / name
        root.mkdir()
        for file, text in files.items():
            (root / file).parent.mkdir(parents=True, exist_ok=True)
            pdf(root / file, text)
        db = self.enterContext(closing(sqlite3.connect(self.base / f"{name}.sqlite")))
        db.row_factory = sqlite3.Row
        progressive.publish_native(db, root, self.settings | {"root": str(root)})
        return root, db

    def enrich(self, db):  # what enrich_ocr and enrich_bge would store, deterministically
        import numpy as np

        with db:
            for path, digest in db.execute("SELECT path, digest FROM progressive_sources").fetchall():
                root = Path(dict(db.execute("SELECT key, value FROM progressive_config"))["root"])
                progressive.add_passage(db, progressive.evidence_id(root, Path(path), digest, "page 2"), path,
                                        "page 2", digest, f"scanned notice for {Path(path).name}")
                db.execute("UPDATE evidence SET text = text || ? WHERE path=? AND locator='page 1'",
                           ("\nOCR margin note", path))
            db.execute("UPDATE progressive_sources SET ocr_done=1")
            for number, (identity,) in enumerate(db.execute("SELECT id FROM progressive_passages").fetchall()):
                db.execute("INSERT INTO progressive_vectors VALUES (?, ?)",
                           (identity, np.full(progressive.DIMENSIONS, number, dtype="<f4").tobytes()))

    def texts(self, db):
        return {(Path(r["path"]).name, r["locator"]): r["text"] for r in db.execute("SELECT * FROM evidence")}

    def test_unchanged_and_moved_files_reuse_ocr_and_vectors_and_changed_ones_do_not(self):
        _, seed = self.corpus("old", {"pump.pdf": "Pump restart waits 40 s.", "valve.pdf": "Valve B closes first."})
        self.enrich(seed)
        old_root = self.base / "old"
        new = self.base / "new"
        new.mkdir()
        shutil.copy(old_root / "pump.pdf", new / "pump.pdf")
        (new / "moved").mkdir()
        shutil.copy(old_root / "valve.pdf", new / "moved" / "valve.pdf")  # same bytes, new path
        pdf(new / "dock.pdf", "Dock gate code changed.")  # new file
        db = self.enterContext(closing(sqlite3.connect(self.base / "new.sqlite")))
        db.row_factory = sqlite3.Row
        progressive.publish_native(db, new, self.settings | {"root": str(new)})
        ocr, vectors = progressive.adopt_enrichment(db, self.base / "old.sqlite")
        self.assertEqual(ocr, 2, "pump.pdf and the moved valve.pdf")
        texts = self.texts(db)
        self.assertEqual(texts[("pump.pdf", "page 1")], "Pump restart waits 40 s.\nOCR margin note")
        self.assertEqual(texts[("valve.pdf", "page 2")], "scanned notice for valve.pdf")
        self.assertNotIn(("dock.pdf", "page 2"), texts, "a new file is OCR'd here")
        pending = dict(db.execute("SELECT path, ocr_done FROM progressive_sources").fetchall())
        self.assertEqual(sorted(Path(p).name for p, done in pending.items() if not done), ["dock.pdf"])
        self.assertEqual(vectors, 4, "two passages each for pump.pdf and valve.pdf")
        moved_id = db.execute("SELECT id FROM evidence WHERE path LIKE '%moved/valve.pdf' AND locator='page 1'"
                              ).fetchone()[0]
        self.assertNotEqual(moved_id, seed.execute("SELECT id FROM evidence WHERE path LIKE '%valve.pdf' "
                                                   "AND locator='page 1'").fetchone()[0], "a new evidence ID")
        self.assertEqual(progressive.adopt_enrichment(db, self.base / "old.sqlite"), (0, 0), "idempotent")

    def test_different_assets_or_altered_seed_text_are_not_adopted(self):
        _, seed = self.corpus("old", {"pump.pdf": "Pump restart waits 40 s."})
        self.enrich(seed)
        with seed:  # a seed whose native text was altered cannot supply OCR for the real file
            seed.execute("UPDATE evidence SET text='Pump restart waits 4 s.\nOCR margin note' WHERE locator='page 1'")
        new = self.base / "new"
        new.mkdir()
        shutil.copy(self.base / "old" / "pump.pdf", new / "pump.pdf")
        db = self.enterContext(closing(sqlite3.connect(self.base / "new.sqlite")))
        db.row_factory = sqlite3.Row
        progressive.publish_native(db, new, self.settings | {"root": str(new)})
        self.assertEqual(progressive.adopt_enrichment(db, self.base / "old.sqlite"), (0, 0))
        other = self.base / "other"
        other.mkdir()
        shutil.copy(self.base / "old" / "pump.pdf", other / "pump.pdf")
        db2 = self.enterContext(closing(sqlite3.connect(self.base / "other.sqlite")))
        progressive.publish_native(db2, other, self.settings | {"root": str(other), "model": "another model"})
        self.assertEqual(progressive.adopt_enrichment(db2, self.base / "old.sqlite"), (0, 0))


    def test_a_knowledge_package_in_the_zip_seeds_a_fresh_device(self):
        from io import BytesIO
        from zipfile import ZipFile

        from me4_voice import zip_intake

        root, seed = self.corpus("laptop", {"pump.pdf": "Pump restart waits 40 s.", "dock/gate.pdf": "Gate 4 opens."})
        self.enrich(seed)
        package = self.base / "package.sqlite"
        counts = progressive.export_package(self.base / "laptop.sqlite", package)
        self.assertEqual((counts["ocr_files"], counts["vectors"]), (2, 4))
        self.assertLess(counts["bytes"], 64 * 1024, "no native text, tables or FTS5 in the package")
        archive = self.base / "upload.zip"
        with ZipFile(archive, "w") as out:
            for path in sorted(root.rglob("*.pdf")):
                out.write(path, path.relative_to(root).as_posix())
            out.write(package, zip_intake.PACKAGE_NAME)
            out.writestr("dock/.swift-index.sqlite", b"only the root entry is a package")
        upload = self.base / "upload"
        upload.mkdir()
        report = zip_intake.extract_zip(archive, upload / "originals")
        statuses = {f["path"]: f["status"] for f in report["files"]}
        self.assertEqual((statuses[".swift-index.sqlite"], statuses["dock/.swift-index.sqlite"]),
                         ("knowledge_package", "skipped_hidden"))
        self.assertFalse(list((upload / "originals").rglob("*.sqlite")), "never indexed as a document")
        db = self.enterContext(closing(sqlite3.connect(upload / "documents.sqlite")))
        db.row_factory = sqlite3.Row
        progressive.publish_native(db, upload / "originals", self.settings | {"root": str(upload / "originals")})
        self.assertEqual(progressive.adopt_enrichment(db, upload / zip_intake.PACKAGE_FILE), (2, 4))
        index = progressive.status(db)
        self.assertEqual((index["state"], index["ocr_pending"], index["vectors"]), ("ready", 0, 4))
        self.assertEqual(self.texts(db)[("gate.pdf", "page 2")], "scanned notice for gate.pdf")

    def test_a_package_with_triggers_is_refused(self):
        _, seed = self.corpus("old", {"pump.pdf": "Pump restart waits 40 s."})
        self.enrich(seed)
        package = self.base / "package.sqlite"
        progressive.export_package(self.base / "old.sqlite", package)
        with closing(sqlite3.connect(package)) as tampered, tampered:
            tampered.execute("CREATE TRIGGER t AFTER INSERT ON package_ocr BEGIN SELECT 1; END")
        new = self.base / "new"
        new.mkdir()
        shutil.copy(self.base / "old" / "pump.pdf", new / "pump.pdf")
        db = self.enterContext(closing(sqlite3.connect(self.base / "new.sqlite")))
        db.row_factory = sqlite3.Row
        progressive.publish_native(db, new, self.settings | {"root": str(new)})
        self.assertEqual(progressive.adopt_enrichment(db, package), (0, 0))

    def test_incompatible_recipe_and_corrupt_vector_do_not_seed_work(self):
        import numpy as np

        old, seed = self.corpus("old", {"pump.pdf": "Pump restart waits 40 s."})
        self.enrich(seed)
        package = self.base / "package.sqlite"
        progressive.export_package(self.base / "old.sqlite", package)
        new = self.base / "new"
        shutil.copytree(old, new)
        db = self.enterContext(closing(sqlite3.connect(self.base / "new.sqlite")))
        db.row_factory = sqlite3.Row
        progressive.publish_native(db, new, self.settings | {"root": str(new)})
        with closing(sqlite3.connect(package)) as altered, altered:
            for key in ("version", "ocr", "model"):
                altered.execute("UPDATE package_config SET value='different' WHERE key=?", (key,))
                altered.commit()
                self.assertEqual(progressive.adopt_enrichment(db, package), (0, 0))
                altered.execute("UPDATE package_config SET value=? WHERE key=?", (self.settings[key], key))
            altered.execute("UPDATE package_vectors SET vector=? WHERE locator='page 2'",
                            (np.full(progressive.DIMENSIONS, np.nan, dtype="<f4").tobytes(),))
        self.assertEqual(progressive.adopt_enrichment(db, package), (1, 1))
        self.assertEqual(progressive.status(db)["state"], "enriching")


class EmptySeedOCRTests(SeedReuseTests):
    def test_an_image_the_seed_left_unread_is_ocred_again_not_adopted_as_empty(self):
        import pymupdf

        old, new = self.base / "old", self.base / "new"
        for root in (old, new):
            root.mkdir()
            pixmap = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 16, 16), 0)  # a greyscale scan
            pixmap.clear_with(200)
            (root / "permit_scan.png").write_bytes(pixmap.tobytes("png"))
        seed = self.enterContext(closing(sqlite3.connect(self.base / "old.sqlite")))
        progressive.publish_native(seed, old, self.settings | {"root": str(old)})
        with seed:  # 1.3.8 marked a greyscale image done with no OCR text (Corvane on the Pi, 2026-12-02)
            seed.execute("UPDATE progressive_sources SET ocr_done=1, ocr_error=NULL")
        db = self.enterContext(closing(sqlite3.connect(self.base / "new.sqlite")))
        progressive.publish_native(db, new, self.settings | {"root": str(new)})
        self.assertEqual(progressive.adopt_enrichment(db, self.base / "old.sqlite")[0], 0)
        self.assertEqual(db.execute("SELECT ocr_done FROM progressive_sources").fetchone()[0], 0,
                         "the image stays pending, so this release OCRs it")
