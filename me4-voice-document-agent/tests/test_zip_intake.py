import stat
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import pytest

from me4_voice import zip_intake


def make_zip(path, files, compression=ZIP_DEFLATED):
    with ZipFile(path, "w", compression=compression) as archive:
        for name, data in files:
            archive.writestr(name, data)
    return path


def test_streams_nested_sources_and_reports_unsupported_files(tmp_path, monkeypatch):
    monkeypatch.setattr(zip_intake, "CHUNK_SIZE", 3)
    archive = make_zip(tmp_path / "intake.zip", [
        ("Manuals/Note.MD", "check the meter"), ("Tables/Readings.csv", "batch,units\n8,15"),
        ("Office/log.xlsx", "skip"), ("Office/note.docx", "skip"), (".hidden/skip.txt", "skip"),
    ])
    output = tmp_path / "docs"
    result = zip_intake.extract_zip(archive, output)
    assert (output / "Manuals/Note.MD").read_text() == "check the meter"
    assert (output / "Tables/Readings.csv").read_text() == "batch,units\n8,15"
    assert not (output / "Office").exists()
    assert [item["status"] for item in result["files"]] == [
        "ready_for_ingest", "ready_for_csv_calculation", "unsupported_format", "unsupported_format",
        "skipped_hidden",
    ]
    with pytest.raises(FileExistsError):
        zip_intake.extract_zip(archive, output)
    assert (output / "Manuals/Note.MD").is_file()


@pytest.mark.parametrize("other", ["../escape.txt", "/absolute.txt", "C:\\escape.txt",
                                   "sub/../escape.txt", "NOTE.TXT", "note.txt/child.txt"])
def test_rejects_bad_paths_before_writing(tmp_path, other):
    archive = make_zip(tmp_path / "intake.zip", [("note.txt", "ok"), (other, "bad")])
    with pytest.raises(ValueError):
        zip_intake.extract_zip(archive, tmp_path / "docs")
    assert not (tmp_path / "docs").exists()


def test_rejects_symlink_and_expanded_limit(tmp_path, monkeypatch):
    link = ZipInfo("link.txt")
    link.create_system = 3
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    archive = make_zip(tmp_path / "bad.zip", [(link, "elsewhere")])
    with pytest.raises(ValueError, match="entry type"):
        zip_intake.extract_zip(archive, tmp_path / "docs")
    monkeypatch.setattr(zip_intake, "MAX_TOTAL", 5)
    archive = make_zip(tmp_path / "large.zip", [("a.txt", "aaa"), ("b.txt", "bbb")])
    with pytest.raises(ValueError, match="expanded size"):
        zip_intake.extract_zip(archive, tmp_path / "docs")
    assert not (tmp_path / "docs").exists()


def test_discards_partial_output_after_bad_crc(tmp_path):
    archive = make_zip(tmp_path / "bad.zip", [("a.txt", "first"), ("b.txt", "original payload")], 0)
    archive.write_bytes(archive.read_bytes().replace(b"original payload", b"modified payload"))
    with pytest.raises(ValueError, match="CRC"):
        zip_intake.extract_zip(archive, tmp_path / "docs")
    assert not (tmp_path / "docs").exists()
