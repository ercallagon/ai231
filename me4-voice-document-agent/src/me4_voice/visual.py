"""Prepare exact original-page pixels for an explicitly enabled visual answer."""

from contextlib import contextmanager
from hashlib import file_digest, sha256
from io import BytesIO
from pathlib import Path
import re
from zipfile import BadZipFile

from .index import IMAGE_SUFFIXES, STOP_WORDS, evidence_id, image_size, question_tokens, table_exists
from .progressive import IMAGE_COVERAGE, slide_picture


MAX_IMAGE_BYTES = 6 * 1024 * 1024
RASTER_TYPES = {"image/png", "image/jpeg", "image/gif", "image/bmp", "image/tiff"}


EXPLICIT_POSITION = re.compile(r"\b(page|slide)\s+([0-9]{1,9})\b", re.I)
FILENAME_REFERENCE = re.compile(r"[^\s/]+\.(?:pdf|pptx)\b", re.I)
POSITION_RANGE = re.compile(r"\s*(?:[-–,]\s*|(?:to|through|and|or)\s+)[0-9]", re.I)
MAX_NAMED_PDF_PAGES = 4
MAX_COVER_PDF_BYTES = 8 * 1024 * 1024
MAX_ANSWER_IMAGES = 2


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


def caption_candidate(db, question):
    """One lexical slot for caption matches. Return only the original provenance and native/OCR evidence."""
    tokens = question_tokens(question)
    if not tokens or not table_exists(db, "progressive_visual_fts"):
        return None
    query = " OR ".join(f'"{token}"' for token in tokens)
    rows = db.execute(
        "SELECT p.*, coalesce(e.text, '') AS text FROM progressive_visual_fts f "
        "JOIN progressive_visual_hints h ON h.rowid=f.rowid JOIN progressive_visual_pages p USING (id) "
        "JOIN progressive_sources s ON s.path=p.path AND s.digest=p.digest "
        "LEFT JOIN progressive_passages passage ON passage.id=p.id LEFT JOIN evidence e ON e.rowid=passage.fts "
        "WHERE progressive_visual_fts MATCH ? ORDER BY bm25(progressive_visual_fts), f.rowid LIMIT 3", (query,))
    return next(iter(candidates(db, [dict(row) for row in rows])), None)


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


def file_stamp(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def verified_stamp(row):
    path = Path(row["path"])
    if path.resolve(strict=True) != path:
        raise SourceChanged
    stamp = file_stamp(path)
    with path.open("rb") as original:
        if file_digest(original, "sha256").hexdigest() != row["digest"]:
            raise SourceChanged
    if file_stamp(path) != stamp:
        raise SourceChanged
    return stamp


def source_current(row):
    try:
        verified_stamp(row)
        return True
    except (OSError, SourceChanged):
        return False


@contextmanager
def verified_pdf(row):
    import pymupdf

    path = Path(row["path"])
    stamp = verified_stamp(row)
    with pymupdf.open(path) as pdf:
        yield pdf
    if file_stamp(path) != stamp:
        raise SourceChanged


def source_words(value):
    return " ".join(re.findall(r"[^\W_]+", re.sub(r"[’']s\b", "", value.casefold())))


def named_sources(db, question):
    """Resolve only filenames registered in this progressive corpus, with exact relative paths for collisions."""
    if db is None or not table_exists(db, "progressive_sources"):
        return []
    root = Path(db.execute("SELECT value FROM progressive_config WHERE key='root'").fetchone()[0])
    query = f" {source_words(question)} "
    explicit = EXPLICIT_POSITION.search(question)
    matches, relative_matches = [], []
    for name, digest in db.execute("SELECT path, digest FROM progressive_sources WHERE native_error IS NULL "
                                   "AND digest IS NOT NULL"):
        path = Path(name)
        if path.suffix.casefold() not in {".pdf", ".pptx"} or not path.is_relative_to(root):
            continue
        row = (root, path, digest)
        relative = path.relative_to(root)
        if len(relative.parts) > 1 and f" {source_words(str(relative))} " in query:
            relative_matches.append(row)
        stem = source_words(path.stem)
        if (f" {source_words(path.name)} " in query
                or stem and (explicit or " " in stem) and f" {stem} " in query):
            matches.append(row)
    if len(relative_matches) == 1 and all(path.name == relative_matches[0][1].name for _, path, _ in matches):
        return relative_matches
    return matches


def named_pages(db, question):
    """None means ordinary retrieval. An empty list means the requested scope cannot be served safely."""
    sources = named_sources(db, question)
    positions = list(EXPLICIT_POSITION.finditer(question))
    if not sources:
        return [] if positions and FILENAME_REFERENCE.search(question) else None
    if len(sources) != 1:
        return [] if positions else None
    root, path, digest = sources[0]
    suffix = path.suffix.casefold()
    unit = "page" if suffix == ".pdf" else "slide"

    def row(locator):
        return {"id": evidence_id(root, path, digest, locator), "path": str(path), "digest": digest,
                "locator": locator, "text": ""}

    if positions:
        match = positions[0]
        if (len(positions) != 1 or match[1].casefold() != unit or int(match[2]) == 0
                or POSITION_RANGE.match(question[match.end():])):
            return []
        return [row(f"{unit} {int(match[2])}")]
    if suffix != ".pdf":
        return None
    return short_pdf_pages(root, path, digest)


def short_pdf_pages(root, path, digest, *, cover_phrases=()):
    with verified_pdf({"path": str(path), "digest": digest}) as pdf:
        if not len(pdf) or len(pdf) > MAX_NAMED_PDF_PAGES:
            return None
        guide = " ".join(pdf[0].get_text().split())[:600]
        if cover_phrases and (len(pdf) < 2 or has_figure(pdf[0]) or not (phrases(guide) & cover_phrases)):
            return None
        rows = []
        for number, page in enumerate(pdf, 1):
            if len(pdf) == 1 or has_figure(page):
                locator = f"page {number}"
                rows.append({"id": evidence_id(root, path, digest, locator), "path": str(path), "digest": digest,
                             "locator": locator, "text": ""})
        if len(rows) == MAX_ANSWER_IMAGES and rows[0]["locator"] != "page 1" and guide:
            # Original native text maps otherwise unlabelled plates to the physical pages.
            rows[0]["navigation"] = guide
        return rows if 0 < len(rows) <= MAX_ANSWER_IMAGES else None


def phrases(text):
    tokens = source_words(text).split()
    return {(a, b) for a, b in zip(tokens, tokens[1:])
            if len(a) >= 3 and len(b) >= 3 and a not in STOP_WORDS and b not in STOP_WORDS}


def cover_pages(db, question, evidence):
    """Expand one strongly matched, native cover into a short visual document's complete figure set."""
    if (db is None or not evidence or EXPLICIT_POSITION.search(question)
            or not table_exists(db, "progressive_config")):
        return []
    wanted = phrases(question)
    root = Path(db.execute("SELECT value FROM progressive_config WHERE key='root'").fetchone()[0])
    for hit in evidence[:4]:
        path = Path(hit["path"])
        if (hit["locator"] != "page 1" or path.suffix.lower() != ".pdf" or not path.is_relative_to(root)
                or not (wanted & phrases(hit["text"]))):
            continue
        try:
            if path.stat().st_size <= MAX_COVER_PDF_BYTES:
                if pages := short_pdf_pages(root, path, hit["digest"], cover_phrases=wanted):
                    return pages
        except (OSError, ValueError, RuntimeError, IndexError):
            continue
    return []


def facing_pages(db, question, evidence):
    """Resolve one native caption and propose original images on immediately adjacent pages."""
    if db is None or EXPLICIT_POSITION.search(question) or not evidence or not table_exists(db, "progressive_config"):
        return []
    wanted = phrases(question)
    anchors = [row for row in evidence[:4] if Path(row["path"]).suffix.lower() == ".pdf"
               and re.fullmatch(r"page [1-9][0-9]*", row["locator"]) and wanted & phrases(row["text"])]
    if not anchors or len({row["path"] for row in anchors}) != 1:
        return []
    anchor = anchors[0]
    matched = wanted & phrases(anchor["text"])
    match_query = " OR ".join(f'"{first} {second}"' for first, second in sorted(matched))
    matching = db.execute(
        "SELECT id,path,locator FROM evidence WHERE evidence MATCH ? AND lower(path) LIKE '%.pdf' LIMIT 5",
        (match_query,),
    ).fetchall()
    if (not 1 <= len(matching) <= 4 or anchor["id"] not in {row[0] for row in matching}
            or any(row[1] != anchor["path"] for row in matching)):
        return []
    path = Path(anchor["path"])
    root = Path(db.execute("SELECT value FROM progressive_config WHERE key='root'").fetchone()[0])
    if not path.is_relative_to(root):
        return []
    try:
        with verified_pdf(anchor) as pdf:
            proposals = []
            query = f" {source_words(question)} "
            for _, _, caption_locator in matching:
                position = position_for(caption_locator, "page")
                caption = pdf[position]
                native = caption.get_text()
                guide = " ".join(native.split())
                if not matched & phrases(guide):
                    continue
                # Repeated book titles are often contents or credits entries. In that case require a
                # standalone native title present in the question and a figure on an adjacent page.
                if len(matching) > 1 and not any(
                    matched & phrases(line) and f" {source_words(line)} " in query for line in native.splitlines()
                ):
                    continue
                if has_figure(caption):
                    continue
                rows = []
                for adjacent in (position - 1, position + 1):
                    if 0 <= adjacent < len(pdf) and has_figure(pdf[adjacent]):
                        locator = f"page {adjacent + 1}"
                        rows.append({"id": evidence_id(root, path, anchor["digest"], locator), "path": str(path),
                                     "digest": anchor["digest"], "locator": locator, "text": ""})
                if rows:
                    rows[0].update(navigation=guide[:600], navigation_locator=caption_locator)
                    proposals.append(rows)
            return proposals[0] if len(proposals) == 1 else []
    except SourceChanged:
        raise
    except (OSError, ValueError, RuntimeError, IndexError):
        return []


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


def page_pixels(page, long_side=2048, max_bytes=None):
    import pymupdf

    scale = min(2, long_side / max(page.rect.width, page.rect.height))
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale))
    png = pixmap.tobytes("png")
    if max_bytes is not None and len(png) > max_bytes:
        return pixmap.tobytes("jpeg", jpg_quality=90)
    return png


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
                if has_figure(page):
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


def figure_rows(rows, limit=MAX_ANSWER_IMAGES):
    """Retrieved PDF pages and PPTX slides whose original is a picture or chart, by the same local test the caption
    step uses to choose pages (no caption needed): text retrieval already found them, so their pixels can answer a
    visual question. Live round 4: a chart page whose text layer lists values out of order could not be read."""
    from pptx.exc import PackageNotFoundError

    out = []
    for row in rows:
        suffix = Path(row["path"]).suffix.lower()
        try:
            if suffix == ".pdf":
                position = position_for(row["locator"], "page")
                with verified_pdf(row) as pdf:
                    figure = has_figure(pdf[position])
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


def has_figure(page):
    import pymupdf

    area = abs(page.rect)
    return (any(abs(pymupdf.Rect(item["bbox"]) & page.rect) >= area * IMAGE_COVERAGE
                for item in page.get_image_info()) or vector_figure(page, area) or bool(diagram_labels(page)))


# Questions about how named things are joined. Used only together with a retrieved page whose drawn connectors join
# a box the question names, so the wording alone never sends a page to vision.
RELATION_QUESTION = re.compile(
    r"\b(?:report(?:s|ing)?\s+(?:\w+\s+)?(?:to|into)|reporting\s+(?:line|chain|structure)|chain\s+of\s+command|manag\w*|supervis\w*|oversee\w*|depend\w*|requir\w*|"
    r"prerequisit\w*|upstream|downstream|connect\w*|link(?:s|ed)?|feed\w*|flows?|lead(?:s|ing)?\s+to|path|route[sd]?|reach\w*|"
    r"after|before|next|previous|between|above|below|under|hierarchy|relationship|affect\w*|goes|happens)\b", re.I)
EXPLICIT_RELATION_DIAGRAM = re.compile(
    r"\b(?:flow[- ]?charts?|(?:org|organi[sz]ation(?:al)?) charts?|dependency (?:graphs?|diagrams?))\b", re.I)
MAX_CONNECTOR_SEGMENTS = 400


def diagram_labels(page):
    """Labels of the boxes a native vector page joins with drawn connectors, or an empty list. At least three separate
    labelled shapes must be joined, whatever else is on the page, so prose beside a diagram does not hide it. Table
    cells share edges and ruled lines join no separate boxes, so neither counts."""
    import pymupdf

    area = abs(page.rect)
    boxes, segments = [], []
    for path in page.get_cdrawings():
        items = path.get("items") or []
        rect = pymupdf.Rect(path["rect"]) if path.get("rect") else None
        lines = [(pymupdf.Point(item[1]), pymupdf.Point(item[-1])) for item in items if item[0] in ("l", "c")]
        shapes = [pymupdf.Rect(item[1]) for item in items if item[0] == "re"]
        shapes += [pymupdf.Quad(item[1]).rect for item in items if item[0] == "qu"]  # four-sided outlines
        closed = len(lines) >= 3 and (path.get("closePath") or abs(lines[0][0] - lines[-1][1]) <= 1)
        if closed and rect is not None:  # a rounded box or a decision diamond
            shapes, lines = [*shapes, rect], []
        for shape in shapes:
            if shape.width >= 20 and shape.height >= 12 and abs(shape) <= area / 4:
                if not any(max(abs(a - b) for a, b in zip(shape, other)) <= 1 for other in boxes):
                    boxes.append(shape)
            elif min(shape.width, shape.height) <= 2 < max(shape.width, shape.height):  # a line drawn as a thin bar
                lines.append((shape.tl, shape.br))
        segments.extend(lines)
        if len(segments) > MAX_CONNECTOR_SEGMENTS or len(boxes) > MAX_CONNECTOR_SEGMENTS:
            return []
    if len(boxes) < 3 or len(segments) < 2:
        return []
    boxes = [box for box in boxes
             if not any(other is not box and (box + (-1.5, -1.5, 1.5, 1.5)).intersects(other) for other in boxes)]

    def touches(point, a, b):
        span = b - a
        length = span.x * span.x + span.y * span.y
        along = max(0, min(1, ((point - a).x * span.x + (point - a).y * span.y) / length)) if length else 0
        return abs(point - (a + span * along)) <= 2.5

    group = list(range(len(segments)))

    def find(index):
        while group[index] != index:
            group[index] = index = group[group[index]]
        return index

    for first, (a, b) in enumerate(segments):
        for second in range(first + 1, len(segments)):
            c, d = segments[second]
            if touches(a, c, d) or touches(b, c, d) or touches(c, a, b) or touches(d, a, b):
                group[find(second)] = find(first)
    reached = {}
    for index, ends in enumerate(segments):
        for point in ends:
            for number, box in enumerate(boxes):
                if (box + (-8, -8, 8, 8)).contains(point):
                    reached.setdefault(find(index), set()).add(number)
    joined = set().union(*(members for members in reached.values() if len(members) > 1))
    labels = [" ".join(page.get_textbox(boxes[number]).split()) for number in sorted(joined)]
    labels = [label for label in labels if label]
    return labels if len(labels) >= 3 else []


# Native dependency flowcharts can carry both an explicit arrow legend and numbered node labels.
# For a single direct-prerequisite query over that format, read the connected paths, including the case
# where the target is printed but no arrow reaches it. Free-form diagrams still use the vision path.
PREREQUISITE = re.compile(r"\bprerequisites?\b", re.I)
NODE_CODE = re.compile(r"\b[A-Z]{1,6}[ -]?\d{2,5}[A-Z]?\b", re.I)
ARROW_LEGEND = re.compile(
    r"\b[A-Z]\s*(?:->|→)\s*[A-Z]\s*[:=].{0,60}\b(?:before|prerequisite)\b", re.I)


def dependency_answer(question, rows):
    if not PREREQUISITE.search(question) or re.search(r"\b(?:chain|indirect|transitive|all the way)\b", question, re.I):
        return None

    def code(text):
        return re.sub(r"[ -]", "", text).upper()

    asked = {code(m[0]) for m in NODE_CODE.finditer(question)}
    if len(asked) != 1 or not re.search(r"\b(?:what|which)\b", question, re.I):
        return None
    target_code, = asked
    for row in rows:
        if Path(row["path"]).suffix.casefold() != ".pdf":
            continue
        with verified_pdf(row) as pdf:
            page = pdf[position_for(row["locator"], "page")]
            text = " ".join(page.get_text().split())
            if not ARROW_LEGEND.search(text):
                continue
            if found := dependency_edges(page, code, target_code):
                target, prerequisites = found
                answer = (f"The flowchart shows {', '.join(prerequisites)} as "
                          f"{'a direct prerequisite' if len(prerequisites) == 1 else 'direct prerequisites'} for {target}."
                          if prerequisites else f"The flowchart shows no incoming prerequisite arrow for {target}.")
                if not prerequisites and re.search(r"non[- ]course prerequisites?.{0,100}curriculum tables?", text, re.I):
                    answer += " Its legend directs readers to the curriculum tables for non-course prerequisites."
                source = {key: row[key] for key in ("id", "path", "locator")} | {"evidence_kind": "pixels"}
                return {"status": "answered", "answer": answer, "sources": [source], "reason": None,
                        "model": "local PDF connectors"}
    return None


def dependency_edges(page, normalize, target_code):
    """Read arrowed native paths between non-overlapping labelled nodes in a vector-only PDF page."""
    paths = page.get_drawings()
    if page.get_image_info() or len(paths) > 3 * MAX_CONNECTOR_SEGMENTS:
        return None
    nodes, strokes, arrowheads = {}, [], []
    textpage = page.get_textpage()
    for path in paths:
        items, rect = path["items"], path["rect"]
        if (path["type"] in {"s", "fs", "f"} and rect.width >= 22 and rect.height >= 12
                and (path.get("closePath") or len(items) == 1 and items[0][0] == "re"
                     or len(items) >= 3 and items[0][1] == items[-1][-1])):
            if label := NODE_CODE.match(page.get_textbox(rect, textpage=textpage).lstrip()):
                key = normalize(label[0])
                if key in nodes and nodes[key][1] != rect:
                    return None
                nodes[key] = (label[0], rect)
        elif path["type"] == "s" and items and all(i[0] in {"l", "c"} for i in items):
            strokes.append((items[0][1], items[-1][-1]))
        elif path["type"] == "f" and len(items) in {2, 3} and all(i[0] == "l" for i in items):
            arrowheads.append(rect)
    if target_code not in nodes or len(nodes) < 3:
        return None

    def within(point, rect, tolerance):
        return (rect.x0 - tolerance <= point.x <= rect.x1 + tolerance
                and rect.y0 - tolerance <= point.y <= rect.y1 + tolerance)

    def near(point):
        matches = [key for key, (_, rect) in nodes.items() if within(point, rect, 3)]
        return matches[0] if len(matches) == 1 else None

    edges = set()
    for start, end in strokes:
        left, right = near(start), near(end)
        if left and right and left != right:
            head_at_start = any(within(start, rect, 2) for rect in arrowheads)
            head_at_end = any(within(end, rect, 2) for rect in arrowheads)
            if head_at_start != head_at_end:
                edges.add((left, right) if head_at_end else (right, left))
                continue
        if target_code in {left, right} and left != right:
            return None
    if not edges:
        return None
    return nodes[target_code][0], sorted(nodes[left][0] for left, right in edges if right == target_code)


def names_box(label, query):
    """The question names a box: its whole label, or the three words its label opens with. Boxes often carry a title
    followed by a person and credentials that nobody repeats ("Dean, School of X Dr. ... Ph.D. ...")."""
    words = source_words(label)
    if len(words) >= 3 and f" {words} " in f" {source_words(query)} ":
        return True
    filler = {"of", "the", "a", "an", "and", "for"}
    title = [w for w in words.split() if w not in filler][:3]
    asked = [w for w in source_words(query).split() if w not in filler]
    return len(title) == 3 and f" {' '.join(title)} " in f" {' '.join(asked)} "


def diagram_rows(question, rows, limit=MAX_ANSWER_IMAGES):
    """Retrieved PDF pages whose drawn connectors join a box that a relationship question names."""
    if not RELATION_QUESTION.search(question):
        return []
    out = []
    for row in rows:
        if Path(row["path"]).suffix.lower() != ".pdf":
            continue
        try:
            position = position_for(row["locator"], "page")
            with verified_pdf(row) as pdf:
                labels = diagram_labels(pdf[position])
        except (OSError, ValueError, RuntimeError, IndexError):
            continue
        if any(names_box(label, question) for label in labels):
            out.append(row)
        if len(out) == limit:
            break
    return out


FIGURE_CAPTION = re.compile(r"^\s*(?:Figure|Chart|Graph|Exhibit)\s+[0-9][0-9A-Za-z.\-]*[.:]?\s", re.M)


def vector_figure(page, page_area):
    # Multiple substantial marks are a useful signal on sparse native vector charts and diagrams.
    if not page_area:
        return False
    text = page.get_text()
    marks = sum(abs(path["rect"][2] - path["rect"][0]) * abs(path["rect"][3] - path["rect"][1]) >= page_area * .003
                for path in page.get_cdrawings() if path.get("rect"))
    if len(text.split()) <= 100:
        return marks >= 3
    # Overnight 2026-12-04 (D03): report pages put a captioned vector chart beside prose (Fed SHED page 9: 318 words,
    # a "Figure 1." caption, two substantial marks), so the sparse-page test never chose it and the chart question
    # abstained. A line-start figure caption plus a drawn mark identifies such a page.
    return marks >= 1 and bool(FIGURE_CAPTION.search(text))


def original_pixels(row):
    import pymupdf

    suffix = Path(row["path"]).suffix.lower()
    if is_photo(row):
        return photo_pixels(verified_data(row))
    position = position_for(row["locator"], {".pdf": "page", ".pptx": "slide"}.get(suffix))
    if suffix == ".pdf":
        with verified_pdf(row) as pdf:
            if position >= len(pdf):
                raise ValueError("PDF page is out of range.")
            return page_pixels(pdf[position], max_bytes=MAX_IMAGE_BYTES // MAX_ANSWER_IMAGES)

    slide, area = exact_slide(verified_data(row), position)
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
        except (OSError, ValueError, RuntimeError, IndexError, BadZipFile, PackageNotFoundError):
            continue
        if len(pixels) <= remaining:
            remaining -= len(pixels)
            images[f"I{len(images) + 1}"] = (row, pixels)
    return images
