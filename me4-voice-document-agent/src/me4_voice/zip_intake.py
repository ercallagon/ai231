"""Extract a demo ZIP into a new local directory for the existing folder ingest."""

import argparse
import io
import json
import os
from pathlib import Path
import shutil
import stat
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile

from .index import SUFFIXES

MIB = 1024 ** 2
MAX_ARCHIVE = 2048 * MIB
PACKAGE_NAME, PACKAGE_FILE = ".swift-index.sqlite", "package.sqlite"
MAX_TOTAL = 4096 * MIB
MAX_FILE = 256 * MIB
MAX_ENTRIES = 10_000
DISK_RESERVE = 512 * MIB
CHUNK_SIZE = MIB


class BoundedArchive(io.BufferedReader):
    def read(self, size=-1):
        if size < 0:
            size = os.fstat(self.fileno()).st_size - self.tell()
        if size > 8 * MIB:
            raise ValueError("ZIP metadata exceeds 8 MiB.")
        return super().read(size)


def plan_members(archive):
    entries = archive.infolist()
    if len(entries) > MAX_ENTRIES:
        raise ValueError("ZIP has more than 10,000 entries.")

    files, seen, parents = [], set(), set()
    total = 0
    for entry in entries:
        name = entry.orig_filename
        directory = entry.is_dir()
        parts = name.removesuffix("/").split("/")
        if (len(parts) > 32 or any(part in {"", ".", ".."} or len(os.fsencode(part)) > 255 for part in parts)
                or any(char in name for char in ("\\", ":")) or any(ord(char) < 32 for char in name)):
            raise ValueError(f"Unsafe ZIP path: {name!r}")
        key = tuple(part.casefold() for part in parts)
        ancestors = {key[:depth] for depth in range(1, len(key))}
        if key in seen or any(parent in seen and parent not in parents for parent in ancestors):
            raise ValueError(f"Duplicate or conflicting ZIP path: {name!r}")
        if not directory and key in parents:
            raise ValueError(f"File conflicts with a ZIP directory: {name!r}")
        seen.add(key)
        parents.update(ancestors)
        if directory:
            parents.add(key)

        kind = stat.S_IFMT(entry.external_attr >> 16)
        if kind not in {0, stat.S_IFDIR if directory else stat.S_IFREG}:
            raise ValueError(f"Unsupported ZIP entry type: {name!r}")
        if directory:
            continue
        total += entry.file_size
        if entry.file_size > MAX_FILE or total > MAX_TOTAL:
            raise ValueError(f"ZIP expanded size limit exceeded at {name!r}")
        suffix = Path(parts[-1]).suffix.lower()
        if parts == [PACKAGE_NAME]:
            status = "knowledge_package"  # precomputed OCR and vectors (progressive.export_package); never indexed
        elif any(part.startswith(".") for part in parts):
            status = "skipped_hidden"
        elif system_metadata(parts):
            status = "skipped_system"
        elif suffix in SUFFIXES:
            status = "ready_for_ingest"
        else:
            status = "unsupported_format"
        if status in {"ready_for_ingest", "knowledge_package"} and (entry.flag_bits & 1 or entry.compress_type not in {ZIP_STORED, ZIP_DEFLATED}):
            raise ValueError(f"Unsupported ZIP encryption or compression for {name!r}")
        files.append((entry, parts, status))
    return files


def system_metadata(parts):
    """Operating-system and Office leftovers that carry a document suffix but are not documents."""
    return (any(part.casefold() in {"__macosx", "$recycle.bin", "system volume information"} for part in parts[:-1])
            or parts[-1].startswith("~$") or parts[-1].casefold() in {"thumbs.db", "desktop.ini"})


def extract_zip(source, destination):
    source = Path(source)
    destination = Path(destination)
    with BoundedArchive(io.FileIO(source, "r")) as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_ARCHIVE:
            raise ValueError("Use a regular ZIP file no larger than 2 GiB.")
        try:
            with ZipFile(stream) as archive:
                files = plan_members(archive)
                needed = sum(entry.file_size for entry, _, status in files if status.startswith("ready_"))
                if not any(status == "ready_for_ingest" for _, _, status in files):
                    raise ValueError("ZIP contains no supported document files to index.")
                if shutil.disk_usage(destination.parent).free < needed + DISK_RESERVE:
                    raise ValueError("Insufficient free space to extract ZIP while reserving 512 MiB.")
                destination.mkdir(mode=0o700)
                try:
                    for entry, parts, status in files:
                        if status == "knowledge_package":
                            path = destination.with_name(PACKAGE_FILE)  # beside the originals, not among them
                        elif not status.startswith("ready_"):
                            continue
                        else:
                            path = destination.joinpath(*parts)
                        path.parent.mkdir(parents=True, exist_ok=True)
                        with archive.open(entry) as original, path.open("xb") as extracted:
                            remaining = entry.file_size
                            while block := original.read(CHUNK_SIZE):
                                remaining -= len(block)
                                if remaining < 0:
                                    raise ValueError(f"ZIP member exceeds declared size: {entry.filename!r}")
                                extracted.write(block)
                            if remaining != 0:
                                raise ValueError(f"ZIP member does not match declared size: {entry.filename!r}")
                except BaseException:
                    shutil.rmtree(destination)
                    destination.with_name(PACKAGE_FILE).unlink(missing_ok=True)
                    raise
        except BadZipFile as error:
            raise ValueError(f"Invalid ZIP: {error}") from error
    return {"folder": str(destination.resolve()), "extracted_bytes": needed,
            "files": [{"path": entry.filename, "bytes": entry.file_size, "status": status}
                      for entry, _, status in files]}


def main():
    parser = argparse.ArgumentParser(description=__doc__, epilog="Run folder ingest after extraction succeeds.")
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path, help="new directory whose parent already exists")
    args = parser.parse_args()
    try:
        result = extract_zip(args.archive, args.output)
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"zip_intake: {error}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
