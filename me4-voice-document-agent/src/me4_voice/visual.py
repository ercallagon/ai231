"""Prepare exact original-page pixels for an explicitly enabled visual answer."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
from zipfile import BadZipFile

from .index import IMAGE_SUFFIXES, image_size, table_exists
from .progressive import IMAGE_COVERAGE, slide_picture


MAX_IMAGE_BYTES = 6 * 1024 * 1024
RASTER_TYPES = {"image/png", "image/jpeg", "image/gif", "image/bmp", "image/tiff"}


class SourceChanged(ValueError):
    pass


def candidates(db, hits):
    if not table_exists(db, "progressive_visual_pages"):
        return []
    possible = hits  # Storage is the eligibility list. An opt-in PDF chart can also have native labels.
    if not possible:
        return []
    placeholders = ",".join("?" for _ in possible)
    originals = {tuple(row) for row in db.execute(
        f"SELECT id, path, locator, digest FROM progressive_visual_pages WHERE id IN ({placeholders})",
        [row["id"] for row in possible],
    )}
    return [row for row in possible if (row["id"], row["path"], row["locator"], row["digest"]) in originals
            and (Path(row["path"]).suffix.lower() != ".pptx" or len(row["text"].split()) <= 2
                 or title_raster_slide(row))]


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


def page_pixels(page, long_side=2048):
    import pymupdf

    scale = min(2, long_side / max(page.rect.width, page.rect.height))
    return page.get_pixmap(matrix=pymupdf.Matrix(scale, scale)).tobytes("png")


def selected_images(path, data, known):
    """Yield bounded, original visual candidates without re-rendering known positions."""
    import pymupdf
    from pptx import Presentation

    suffix = path.suffix.lower()
    if suffix in IMAGE_SUFFIXES:
        if "image" not in known:
            image_size(data)
            yield "image", photo_pixels(data, 1280)
    elif suffix == ".pdf":
        with pymupdf.open(stream=data, filetype="pdf") as pdf:
            for number, page in enumerate(pdf, 1):
                locator = f"page {number}"
                if locator in known:
                    continue
                page_area = abs(page.rect)
                raster = any(abs(pymupdf.Rect(item["bbox"]) & page.rect) >= page_area * IMAGE_COVERAGE
                             for item in page.get_image_info())
                if raster or vector_figure(page, page_area):
                    yield locator, page_pixels(page, 1280)
    elif suffix == ".pptx":
        deck = Presentation(BytesIO(data))
        area = deck.slide_width * deck.slide_height
        for number, slide in enumerate(deck.slides, 1):
            locator = f"slide {number}"
            if locator not in known and (picture := slide_picture(slide, area)):
                if picture.image.content_type in {"image/png", "image/jpeg"}:
                    blob = picture.image.blob
                    image_size(blob)
                    yield locator, photo_pixels(blob, 1280)


def figure_rows(rows, limit=2):
    """Retrieved PDF pages and PPTX slides whose original is a picture or chart, by the same local test the caption
    step uses to choose pages (no caption needed): text retrieval already found them, so their pixels can answer a
    visual question. Live round 4: a chart page whose text layer lists values out of order could not be read."""
    import pymupdf
    from pptx.exc import PackageNotFoundError

    out = []
    for row in rows:
        suffix = Path(row["path"]).suffix.lower()
        try:
            if suffix == ".pdf":
                position = position_for(row["locator"], "page")
                with pymupdf.open(stream=verified_data(row), filetype="pdf") as pdf:
                    page = pdf[position]
                    area = abs(page.rect)
                    figure = (any(abs(pymupdf.Rect(item["bbox"]) & page.rect) >= area * IMAGE_COVERAGE
                                  for item in page.get_image_info()) or vector_figure(page, area))
            elif suffix == ".pptx":  # as candidates(): a slide whose native text goes beyond a title answers in text
                slide, area = exact_slide(verified_data(row), position_for(row["locator"], "slide"))
                figure = slide_picture(slide, area) is not None and (
                    len(row["text"].split()) <= 2 or title_raster_slide(row))
            else:
                figure = False
        except (OSError, ValueError, RuntimeError, IndexError, BadZipFile, PackageNotFoundError):
            figure = False
        if figure:
            out.append(row)
        if len(out) == limit:
            break
    return out


def vector_figure(page, page_area):
    # Multiple substantial marks are a useful signal on sparse native vector charts and diagrams.
    if not page_area or len(page.get_text().split()) > 100:
        return False
    return sum(abs(path["rect"][2] - path["rect"][0]) * abs(path["rect"][3] - path["rect"][1]) >= page_area * .003
               for path in page.get_cdrawings() if path.get("rect")) >= 3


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
            return page_pixels(pdf[position])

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
