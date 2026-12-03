"""Offline contracts for source-bound raster evidence through the benchmark adapter."""

from hashlib import sha256
import json

from me4_voice import bench_adapter, structural_evidence


def sidecar(tmp_path, monkeypatch):
    markdown = "Ordinary source text. " * 11
    image = tmp_path / "report__p1.png"
    image.write_bytes(b"original raster")
    row = "| Manufacturing | Product development |"
    record = {
        "version": 1,
        "page": image.stem,
        "size": [100, 100],
        "markdown_sha256": sha256(markdown.encode()).hexdigest(),
        "image_sha256": sha256(image.read_bytes()).hexdigest(),
        "rows": [{"text": row, "boxes": [[5, 5, 60, 20], [7, 29, 59, 40]]}],
    }
    path = image.with_suffix(".json")
    path.write_text(json.dumps(record))
    monkeypatch.setenv("ME4_STRUCTURAL_ROWS_DIR", str(tmp_path))
    return markdown, image, path, record, row


def test_structural_rows_keep_original_page_ids_and_ordinary_packing(
    tmp_path, monkeypatch
):
    markdown, image, _, _, row = sidecar(tmp_path, monkeypatch)
    other = "A separate original source. " * 10
    question = "What does the manufacturing unit do?"
    pages = [(image.stem, markdown, image), ("report__p2", other, None)]
    budget = len(markdown.strip()) + len(other.strip())
    packed = bench_adapter.page_evidence(question, pages, budget)
    assert list(packed.passages) == ["report__p1", "report__p2"]
    assert packed.passages[image.stem]["text"] == markdown.strip() + "\n" + row
    assert packed.passages["report__p2"]["text"] == other.strip()

    monkeypatch.delenv("ME4_STRUCTURAL_ROWS_DIR")
    ordinary = bench_adapter.page_evidence(question, pages, budget)
    assert ordinary.passages[image.stem]["text"] == markdown.strip()
    assert ordinary.passages["report__p2"] == packed.passages["report__p2"]


def test_changed_source_or_malformed_region_invalidates_cached_sidecar(
    tmp_path, monkeypatch
):
    markdown, image, path, record, row = sidecar(tmp_path, monkeypatch)
    lookup = structural_evidence.rows_for_page
    assert lookup(image.stem, markdown, image) == (row,)
    assert lookup(image.stem, markdown + "new", image) == ()
    image.write_bytes(b"updated raster!")
    assert lookup(image.stem, markdown, image) == ()

    image.write_bytes(b"original raster")
    assert lookup(image.stem, markdown, image) == (row,)
    record["rows"][0]["boxes"][1][2] = 101
    path.write_text(json.dumps(record))
    assert lookup(image.stem, markdown, image) == ()
    path.write_text('{"version":1,"rows":["not a row"]}')
    assert lookup(image.stem, markdown, image) == ()


def test_context_allowance_never_splits_a_structural_row():
    first = "| category | series | 7% |"
    second = "| category | period | 2023 |"
    assert (
        structural_evidence.append_rows("source", (first, second), len(first) + 1)
        == "source\n" + first
    )
