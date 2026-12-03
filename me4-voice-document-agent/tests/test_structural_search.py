"""Source-bound FTS5 discovery and packing regression checks."""

from hashlib import sha256
import json

from me4_voice import bench_adapter, structural_search


def write_page(root, folder, name, rows):
    markdown = "Printed table and source notes. " * 12
    md = root / f"{name}.md"
    image = md.with_suffix(".png")
    md.write_text(markdown)
    pixels = b"original raster"
    image.write_bytes(pixels)
    record = {
        "version": 1,
        "page": name,
        "size": [100, 100],
        "markdown_sha256": sha256(markdown.encode()).hexdigest(),
        "image_sha256": sha256(pixels).hexdigest(),
        "rows": [
            {"text": row, "boxes": [[2, 4, 25, 10], [32, 8, 60, 20]]} for row in rows
        ],
    }
    (folder / f"{name}.json").write_text(json.dumps(record))
    return md, image


def test_parent_lookup_uses_only_same_document_alias_and_current_source(
    tmp_path, monkeypatch
):
    root, folder = tmp_path / "pages", tmp_path / "sidecars"
    root.mkdir()
    folder.mkdir()
    row = "| Table 1 Inflows | DE | Employment | 2022: 100 |"
    _, img = write_page(root, folder, "one__p2", [row])
    write_page(root, folder, "two__p2", [row])
    (root / "one__p1.md").write_text(
        "Country codes\n| DE | Germany | NL | Netherlands |\n"
    )
    monkeypatch.setenv("ME4_STRUCTURAL_ROWS_DIR", str(folder))
    search = structural_search.Search()
    try:
        assert search.hits(root, "Germany employment") == []
        monkeypatch.setenv("ME4_STRUCTURAL_SEARCH", "1")
        assert search.hits(root, "Germany employment") == [("one__p2", (row,))]
        assert search.hits(root, "employment only") == []
        img.write_bytes(b"changed pixels")
        assert search.hits(root, "Germany employment") == []
    finally:
        search.reset()


def test_structural_parents_fit_the_shared_budget_and_leave_hybrid_pages_intact(
    tmp_path, monkeypatch
):
    root = tmp_path
    folder = tmp_path / "sidecars"
    folder.mkdir()
    baseline_row = "| Original structural evidence | 20 |"
    addition = "| Table 2 | Manufacturing | 40 |"
    md, image = write_page(root, folder, "existing__p0", [baseline_row])
    monkeypatch.setenv("ME4_STRUCTURAL_ROWS_DIR", str(folder))
    monkeypatch.setattr(bench_adapter.structural_evidence, "MAX_EXTRA_CHARS", 125)
    text = md.read_text()
    question = "How much was manufactured?"
    base = bench_adapter.page_evidence(
        question, [("existing__p0", text, image)], budget=len(text)
    )
    enriched = bench_adapter.page_evidence(
        question,
        [("existing__p0", text, image)],
        budget=len(text),
        structural_hits=(("existing__p0", (addition,)), ("extra__p1", (addition,) * 5)),
    )
    assert list(enriched.passages) == ["existing__p0", "extra__p1"]
    assert enriched.passages["existing__p0"] == base.passages["existing__p0"]
    assert enriched.images == base.images
    assert set(enriched.passages["extra__p1"]["text"].splitlines()) == {addition}
    delta = (
        len(enriched.passages["extra__p1"]["text"])
        + len(base.passages["existing__p0"]["text"])
        - len(text.strip())
    )
    assert 0 < delta <= 125
