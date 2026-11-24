"""Prepare exact original-page pixels for an explicitly enabled visual answer."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
from zipfile import BadZipFile

from .index import IMAGE_SUFFIXES, table_exists
from .progressive import slide_picture


MAX_IMAGE_BYTES = 6 * 1024 * 1024
RASTER_TYPES = {"image/png", "image/jpeg", "image/gif", "image/bmp", "image/tiff"}


class SourceChanged(ValueError):
    pass


def candidates(db, hits):
    if not table_exists(db, "progressive_visual_pages"):
        return []
    possible = [row for row in hits if len(row["text"].split()) <= 2 or Path(row["path"]).suffix.lower() == ".pptx"]
    if not possible:
        return []
    placeholders = ",".join("?" for _ in possible)
    originals = {tuple(row) for row in db.execute(
        f"SELECT id, path, locator, digest FROM progressive_visual_pages WHERE id IN ({placeholders})",
        [row["id"] for row in possible],
    )}
    return [row for row in possible if (row["id"], row["path"], row["locator"], row["digest"]) in originals
            and (len(row["text"].split()) <= 2 or title_raster_slide(row))]


def position_for(locator, unit):
    match = re.fullmatch(rf"{unit} ([1-9][0-9]*)", locator) if unit else None
    if not match:
        raise ValueError("Unsupported visual locator.")
    return int(match[1]) - 1


def verified_data(row):
    path = Path(row["path"])
    if path.resolve(strict=True) != path:
        raise SourceChanged
    data = path.read_bytes()
    if sha256(data).hexdigest() != row["digest"]:
        raise SourceChanged
    return data


def exact_slide(data, position):
    from pptx import Presentation

    deck = Presentation(BytesIO(data))
    if position >= len(deck.slides):
        raise ValueError("PPTX slide is out of range.")
    return deck.slides[position], deck.slide_width * deck.slide_height


def title_raster_slide(row):
    from pptx.exc import PackageNotFoundError

    try:
        slide, area = exact_slide(verified_data(row), position_for(row["locator"], "slide"))
        title = slide.shapes.title
        if title is None or not title.text.strip():
            return False
        # DrawingML text includes text inside grouped shapes and native tables.
        if any(shape.has_chart or shape.element.xpath(".//a:t[normalize-space()]")
               for shape in slide.shapes if shape.shape_id != title.shape_id):
            return False
        picture = slide_picture(slide, area)
        return picture is not None and picture.image.content_type in RASTER_TYPES
    except (OSError, ValueError, RuntimeError, BadZipFile, PackageNotFoundError):
        return False


def is_photo(row):
    """A photo or scan indexed as one image: its text is OCR, and its pixels are the original."""
    return Path(row["path"]).suffix.lower() in IMAGE_SUFFIXES and row["locator"] == "image"


def photo_pixels(data, long_side=2048):
    import pymupdf

    pixmap = pymupdf.Pixmap(data)
    if pixmap.alpha:
        pixmap = pymupdf.Pixmap(pixmap, 0)
    if pixmap.colorspace is None or pixmap.colorspace.n not in {1, 3}:
        pixmap = pymupdf.Pixmap(pymupdf.csRGB, pixmap)
    steps = 0
    while max(pixmap.width, pixmap.height) >> steps > long_side:
        steps += 1
    if steps:
        pixmap.shrink(steps)
    # A detailed photo can exceed the per-question image budget as PNG: send high-quality JPEG instead, halving
    # at most twice more, so two photos always fit rather than one being silently dropped.
    for _ in range(3):
        if len(encoded := pixmap.tobytes("png")) <= MAX_IMAGE_BYTES // 2:
            return encoded
        if len(encoded := pixmap.tobytes("jpeg", jpg_quality=90)) <= MAX_IMAGE_BYTES // 2:
            return encoded
        pixmap.shrink(1)
    raise ValueError("The photo is too detailed to send within the image budget.")


def original_pixels(row):
    import pymupdf

    suffix = Path(row["path"]).suffix.lower()
    if is_photo(row):
        return photo_pixels(verified_data(row))
    position = position_for(row["locator"], {".pdf": "page", ".pptx": "slide"}.get(suffix))
    data = verified_data(row)

    if suffix == ".pdf":
        with pymupdf.open(stream=data, filetype="pdf") as pdf:
            if position >= len(pdf):
                raise ValueError("PDF page is out of range.")
            page = pdf[position]
            scale = min(2, 2048 / max(page.rect.width, page.rect.height))
            return page.get_pixmap(matrix=pymupdf.Matrix(scale, scale)).tobytes("png")

    slide, area = exact_slide(data, position)
    picture = slide_picture(slide, area)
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
