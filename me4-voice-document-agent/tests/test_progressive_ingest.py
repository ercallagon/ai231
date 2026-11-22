from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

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
