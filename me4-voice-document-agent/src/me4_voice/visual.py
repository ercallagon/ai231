"""Prepare exact original-page pixels for an explicitly enabled visual answer."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
from zipfile import BadZipFile

from .index import table_exists
from .progressive import slide_picture


MAX_IMAGE_BYTES = 6 * 1024 * 1024


class SourceChanged(ValueError):
    pass


def candidates(db, hits):
    if not table_exists(db, "progressive_visual_pages"):
        return []
    # A textless figure can leave a couple of stray OCR tokens. Restrict visual
    # answers to low-text pages that have a registered original visual locator.
    low_text = [row for row in hits if len(row["text"].split()) <= 2]
    if not low_text:
        return []
    placeholders = ",".join("?" for _ in low_text)
    originals = {tuple(row) for row in db.execute(
        f"SELECT id, path, locator, digest FROM progressive_visual_pages WHERE id IN ({placeholders})",
        [row["id"] for row in low_text],
    )}
    return [row for row in low_text if (row["id"], row["path"], row["locator"], row["digest"]) in originals]


def original_pixels(row):
    import pymupdf

    path = Path(row["path"])
    suffix = path.suffix.lower()
    unit = {".pdf": "page", ".pptx": "slide"}.get(suffix)
    match = re.fullmatch(rf"{unit} ([1-9][0-9]*)", row["locator"]) if unit else None
    if not match:
        raise ValueError("Unsupported visual locator.")
    position = int(match[1]) - 1
    if path.resolve(strict=True) != path:
        raise SourceChanged
    data = path.read_bytes()
    if sha256(data).hexdigest() != row["digest"]:
        raise SourceChanged

    if suffix == ".pdf":
        with pymupdf.open(stream=data, filetype="pdf") as pdf:
            if position >= len(pdf):
                raise ValueError("PDF page is out of range.")
            page = pdf[position]
            scale = min(2, 2048 / max(page.rect.width, page.rect.height))
            return page.get_pixmap(matrix=pymupdf.Matrix(scale, scale)).tobytes("png")

    from pptx import Presentation

    deck = Presentation(BytesIO(data))
    if position >= len(deck.slides):
        raise ValueError("PPTX slide is out of range.")
    picture = slide_picture(deck.slides[position], deck.slide_width * deck.slide_height)
    if picture is None:
        raise ValueError("PPTX slide has no supported raster picture.")
    return pymupdf.Pixmap(picture.image.blob).tobytes("png")


def prepare(rows):
    from pptx.exc import PackageNotFoundError

    images = {}
    remaining = MAX_IMAGE_BYTES
    for row in rows:
        try:
            pixels = original_pixels(row)
        except SourceChanged:
            raise
        except (OSError, ValueError, RuntimeError, BadZipFile, PackageNotFoundError):
            continue
        if len(pixels) <= remaining:
            remaining -= len(pixels)
            images[f"I{len(images) + 1}"] = (row, pixels)
    return images
