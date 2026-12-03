"""Prepare structure sidecars from selected PNG/Markdown pairs, with optional local OCR.

Run in a separate process with the headless OpenCV and RapidOCR dependencies.
The benchmark adapter only reads the resulting cache.
"""

import argparse
from collections import defaultdict
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import time

import cv2
import numpy as np
from PIL import Image

from . import structural_evidence
from . import structure_regions as geometry
from .structure_regions import Box

NUM = re.compile(r"[+−-]?(?:\d{1,3}(?: \d{3})+|\d+)(?:[.,]\d+)?\s*%?$")
CAPTION = re.compile(r"^(?:Table\s+[^|]{1,180}|\d+:\s*Composition[^|]{1,160})$", re.I)
PERIOD = re.compile(r"(?:19|20)\d{2}")
CODE = re.compile(r"[A-Z]{2,3}(?:-\d+)?")


def clean(text):
    return re.sub(r"[^\w%.-]", "", text.casefold()).replace("−", "-")


class Reader:
    def __init__(self, threads):
        from onnxruntime import GraphOptimizationLevel, InferenceSession, SessionOptions
        from rapidocr_onnxruntime.ch_ppocr_v3_rec.text_recognize import TextRecognizer
        from rapidocr_onnxruntime.ch_ppocr_v3_rec.utils import CTCLabelDecode
        from rapidocr_onnxruntime.utils import concat_model_path, read_yaml, root_dir

        config = concat_model_path(read_yaml(str(root_dir / "config.yaml")))["Rec"]
        options = SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        options.enable_cpu_mem_arena = False
        options.graph_optimization_level = GraphOptimizationLevel.ORT_ENABLE_ALL
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        session = InferenceSession(
            config["model_path"],
            sess_options=options,
            providers=[
                ("CPUExecutionProvider", {"arena_extend_strategy": "kSameAsRequested"})
            ],
        )
        input_name = session.get_inputs()[0].name

        class BoundedRecognizer(TextRecognizer):
            def __init__(self):
                self.rec_batch_num = config["rec_batch_num"]
                self.rec_image_shape = config["rec_img_shape"]
                characters = session.get_modelmeta().custom_metadata_map["character"]
                self.postprocess_op = CTCLabelDecode(characters.splitlines())

            @staticmethod
            def session(batch):
                return session.run(None, {input_name: batch})

        self.engine = BoundedRecognizer()

    def read(self, img, requests):
        if len(requests) > 750:
            raise ValueError("table exceeds the cell recognition limit")
        pending, slices = {}, []
        for box, light, rotate in requests:
            keys = []
            for glyph in geometry.glyphs(img, box, light=light, rotation=rotate):
                key = (glyph.shape, glyph.tobytes())
                keys.append(key)
                pending[key] = glyph
            slices.append((box, keys))
        results, _ = self.engine(list(pending.values())) if pending else ([], 0)
        by_key = dict(zip(pending, results))
        return {
            box: (
                " ".join(by_key[k][0] for k in keys),
                min((by_key[k][1] for k in keys), default=0),
            )
            for box, keys in slices
        }


def make_record(parts, boxes):
    return {
        "text": "| " + " | ".join(parts) + " |",
        "boxes": [b.json() for b in dict.fromkeys(boxes)],
    }


def parse_caption(reader, img, box, md):
    requests = []
    # OCR text from the full-width caption immediately above the raster table.
    if box.y1 - box.y0 >= 14:
        requests.append((box, False, False))
    if not requests:
        return ""
    text, score = reader.read(img, requests)[box]
    # Caption is optional on continuations, which repeat the headers.
    if score > 0.70 and re.search(r"\bTable\s+(?:[A-Z]\d*\.)?\s*\d+", text, re.I):
        title = text[text.lower().find("table") :]
        return (
            title
            if len(title) <= 150
            else title[:75].rsplit(" ", 1)[0] + " … " + title[-69:].split(" ", 1)[-1]
        )
    matches = [
        line.strip() for line in md.splitlines() if CAPTION.fullmatch(line.strip())
    ]
    match = matches[0] if len(matches) == 1 else ""
    # Markdown is a transcription cross-check; visible title words must agree.
    overlap = len(
        set(re.findall(r"[a-z]{4,}", match.lower()))
        & set(re.findall(r"[a-z]{4,}", text.lower()))
    )
    return match if overlap >= 4 else ""


def filled(reader, img, markdown, layout):
    rows, paths = layout
    heads = tuple(dict.fromkeys(box for path in paths for box in path))
    answers = reader.read(
        img,
        [(b, True, False) for b in heads]
        + [(b, False, False) for row in rows for b in row],
    )
    caption_box = Box(
        rows[0][0].x0,
        max(0, min(b.y0 for b in heads) - 60),
        rows[0][-1].x1,
        min(b.y0 for b in heads) - 2,
    )
    caption = parse_caption(reader, img, caption_box, markdown)
    markdown_rows = defaultdict(list)
    for line in markdown.splitlines():
        if line.strip().startswith("|"):
            cells = [x.strip() for x in line.strip().strip("|").split("|")]
            if cells and len(cells) == len(rows[0]):
                markdown_rows[clean(cells[0])].append(cells)
    explicit_units = any(
        len(path) >= 3
        and (
            answers[path[1]][0] == "%"
            or re.fullmatch(r"[1lI]\s?000s", answers[path[1]][0], re.I)
        )
        for path in paths
    )
    if not explicit_units:
        if not caption:
            top = min(box.y0 for box in heads)
            caption_box = Box(rows[0][0].x0, max(0, top - 115), rows[0][-1].x1, top - 2)
            caption = parse_caption(reader, img, caption_box, markdown)
        return explicit_paths(
            rows,
            paths,
            answers,
            markdown_rows,
            caption,
            caption_box,
            markdown,
        )
    result = []
    for row in rows:
        label, conf = answers[row[0]]
        if (
            not CODE.fullmatch(label)
            or conf < 0.45
            or len(markdown_rows[clean(label)]) != 1
        ):
            continue
        mdrow = markdown_rows[clean(label)][0]
        grouped = {}
        for value_box, path, mdval in zip(row[1:], paths, mdrow[1:]):
            val, score = answers[value_box]
            val = val.replace("−", "-")
            labels = [answers[b][0] for b in path]
            if score < 0.20 or not NUM.fullmatch(val) or clean(val) != clean(mdval):
                continue
            if (
                len(labels) < 2
                or answers[path[0]][1] < 0.64
                or min(answers[b][1] for b in path[1:]) < 0.38
            ):
                continue
            group, step, *years = labels
            group = re.sub(r"(\d)\s*to\s*(\d)", r"\1 to \2", group)
            if re.fullmatch(r"[1lI]\s?000s", step, re.I):
                step = "1 000s"
            if (
                not years
                or not PERIOD.fullmatch(years[0])
                or step not in ("1 000s", "%")
            ):
                continue
            period = years[0]
            if not re.search(r"[a-zA-Z]", group) or (
                clean(group) not in clean(markdown)
                and not all(word in clean(markdown) for word in group.lower().split())
            ):
                continue
            values, boxes = grouped.setdefault(
                group, (defaultdict(list), [row[0], path[0]])
            )
            values[period].append(val + (" (1 000s)" if step == "1 000s" else "%"))
            boxes.extend([*path[1:], value_box])
        for group, (periods, boxes) in grouped.items():
            data = "; ".join(
                f"{period}: " + ", ".join(cells)
                for period, cells in sorted(periods.items())
            )
            prefix = [caption] if caption else []
            result.append(
                make_record(
                    prefix + [label, group, data],
                    ([caption_box] if caption else []) + boxes,
                )
            )
    return result


def explicit_paths(rows, paths, answers, markdown_rows, caption, caption_box, markdown):
    """Keep exact printed header paths for other captioned, multi-level tables."""
    if not caption or not any(len(path) >= 2 for path in paths):
        return []
    top = min(path[0].y0 for path in paths)
    if any(abs(path[0].y0 - top) > 4 for path in paths):
        return []
    content = clean(markdown)
    eligible = {}
    for i, path in enumerate(paths):
        fields = tuple(answers[box][0] for box in path)
        if (
            len(fields) >= 2
            and all(len(field) >= 2 and clean(field) in content for field in fields)
            and min(answers[box][1] for box in path) >= 0.59
        ):
            eligible[i] = fields
    if len(eligible) < 3 or len(set(eligible.values())) != len(eligible):
        return []
    # A printed share in a percent column cannot be outside 0–100. Leave
    # mixed-scale source anomalies in the original evidence for review.
    for i, fields in eligible.items():
        if fields[0].endswith("(%)") and PERIOD.fullmatch(fields[-1]):
            for row in rows:
                literal = answers[row[i + 1]][0]
                numeric = (
                    literal.replace("−", "-")
                    .replace(" ", "")
                    .replace(",", ".")
                    .strip("()%")
                )
                if (
                    NUM.fullmatch(literal.strip("()"))
                    and not 0 <= float(numeric) <= 100
                ):
                    return []
    result = []
    for row in rows:
        label, conf = answers[row[0]]
        if (
            not CODE.fullmatch(label)
            or conf < 0.45
            or len(markdown_rows[clean(label)]) != 1
        ):
            continue
        mdrow = markdown_rows[clean(label)][0]
        grouped = {}
        for i, fields in eligible.items():
            box, path = row[i + 1], paths[i]
            value, score = answers[box]
            if (
                score < 0.20
                or not NUM.fullmatch(value.strip("()"))
                or clean(value) != clean(mdrow[i + 1])
                or (value.startswith("("), value.endswith(")"))
                != (mdrow[i + 1].startswith("("), mdrow[i + 1].endswith(")"))
            ):
                continue
            entries, boxes = grouped.setdefault(
                fields[0], ([], [caption_box, row[0], path[0]])
            )
            entries.append(f"{' / '.join(fields[1:])}: {value}")
            boxes.extend([*path[1:], box])
        result.extend(
            make_record([caption, label, group, "; ".join(entries)], boxes)
            for group, (entries, boxes) in grouped.items()
        )
    return result


def cards(reader, img, md, layout):
    if not layout:
        return []
    answers = reader.read(
        img,
        [(b, False, False) for label, children in layout for b in (label, *children)],
    )
    content = clean(md)
    out = []
    for label, children in layout:
        title, score = answers[label]
        if not title or score < 0.69 or clean(title) not in content:
            continue
        for child in children:
            text, score = answers[child]
            if len(text) >= 3 and score >= 0.69 and clean(text) in content:
                out.append(make_record([title, text], [label, child]))
    return out


def ruled(reader, img, md, layout):
    heads, rows = layout
    header_boxes = [(b, False, i > 0) for i, b in enumerate(heads)]
    answers = reader.read(
        img, header_boxes + [(b, False, False) for row in rows for b in row]
    )
    caption_box = Box(
        max(0, heads[0].x0 - 60),
        max(0, heads[0].y0 - 110),
        min(img.shape[1], heads[-1].x1 + 260),
        heads[0].y0 - 2,
    )
    caption = parse_caption(reader, img, caption_box, md)
    if not caption or not PERIOD.search(caption):
        return []
    numbers = {clean(m.group()) for m in re.finditer(r"\d+[.,]\d+\s*%", md)}
    out = []
    for i, head in enumerate(heads[1:], 1):
        header, hscore = answers[head]
        if hscore < 0.58 or len(header) < 4:
            continue
        values, boxes = [], [caption_box, head]
        for row in rows:
            label, lscore = answers[row[0]]
            label = label.upper()
            value, score = answers[row[i]]
            if (
                not CODE.fullmatch(label)
                or lscore < 0.39
                or not re.search(r"\b" + label + r"\b", md)
            ):
                continue
            if not value and not geometry.glyphs(img, row[i]):
                value = "blank"
            elif (
                not NUM.fullmatch(value)
                or "%" not in value
                or clean(value) not in numbers
                or score < 0.38
            ):
                continue
            values.append(f"{label} {value}")
            boxes.extend([row[0], row[i]])
            if len(values) == 9:
                out.append(make_record([caption, header, ", ".join(values)], boxes))
                values, boxes = [], [caption_box, head]
        if values:
            out.append(make_record([caption, header, ", ".join(values)], boxes))
    return out


TABLE_LINE = re.compile(r"^\s*\|[^\n]*\|", re.M)
FIGURE = re.compile(r"\b(?:figure|fig\.)\s+\d", re.I)
MAX_IMAGE_BYTES = 24 * 1024 * 1024
MAX_IMAGE_PIXELS = 12_000_000
MAX_IMAGE_EDGE = 4096


def page_gate(markdown):
    """Look for a numeric Markdown table or a figure caption before decoding pixels."""
    numeric_rows = 0
    for match in TABLE_LINE.finditer(markdown):
        row = match.group()
        if row.count("|") >= 6 and sum(char.isdecimal() for char in row) >= 4:
            numeric_rows += 1
            if numeric_rows == 4:
                break
    return numeric_rows >= 4, bool(FIGURE.search(markdown))


def extract(image, markdown, table_candidate, figure_candidate, recognizer):
    table = geometry.filled_tables(image) if table_candidate else None
    if table:
        return "filled", filled(recognizer(), image, markdown, table)
    table = geometry.ruled_tables(image) if table_candidate else None
    if table:
        return "ruled", ruled(recognizer(), image, markdown, table)
    groups = geometry.groups(image) if figure_candidate else []
    if groups:
        return "cards", cards(recognizer(), image, markdown, groups)
    return "reject", []


def prepare_page(page, output, recognizer):
    if page.suffix.lower() != ".png" or not structural_evidence.PAGE_ID.fullmatch(
        page.stem
    ):
        raise ValueError("expected a PNG page with a safe page identifier")
    markdown = page.with_suffix(".md").read_text(encoding="utf-8", errors="replace")
    table_candidate, figure_candidate = page_gate(markdown)
    if not (table_candidate or figure_candidate):
        return "skip", 0

    sidecar = output / f"{page.stem}.json"
    cached = structural_evidence.cached_page(sidecar, page.stem, markdown, page)
    if cached is not None:
        return "cached", len(cached)

    with page.open("rb") as handle:
        raster = handle.read(MAX_IMAGE_BYTES + 1)
    if len(raster) > MAX_IMAGE_BYTES:
        raise ValueError("raster exceeds the byte limit")
    with Image.open(BytesIO(raster)) as original:
        if (
            original.width * original.height > MAX_IMAGE_PIXELS
            or max(original.size) > MAX_IMAGE_EDGE
            or min(original.size) < 400
        ):
            raise ValueError("raster outside the supported size range")
        width, height = original.size
        rgb = np.asarray(original.convert("RGB"))
        image = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    route, rows = extract(
        image, markdown, table_candidate, figure_candidate, recognizer
    )
    rows = [
        r
        for r in rows
        if len(r["text"]) <= structural_evidence.MAX_ROW_CHARS
        and r["text"].isprintable()
    ]
    rows = rows[: structural_evidence.MAX_ROWS_PER_PAGE]
    record = {
        "version": 1,
        "page": page.stem,
        "markdown_sha256": sha256(markdown.encode()).hexdigest(),
        "image_sha256": sha256(raster).hexdigest(),
        "size": [width, height],
        "rows": rows,
    }
    output.mkdir(exist_ok=True, parents=True)
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=output, delete=False
    ) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(record, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
            temporary.replace(sidecar)
        finally:
            temporary.unlink(missing_ok=True)
    return route, len(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--seconds",
        type=float,
        required=True,
        help="stop admitting pages after this many seconds",
    )
    parser.add_argument("--threads", type=int, choices=(1, 2), default=1)
    parser.add_argument("pages", type=Path, nargs="+")
    options = parser.parse_args()
    if not 0 < options.seconds < float("inf"):
        parser.error("--seconds must be a positive finite time budget")
    cv2.setNumThreads(1)
    reader = None

    def recognizer():
        nonlocal reader
        if reader is None:
            reader = Reader(options.threads)
        return reader

    end = time.monotonic() + options.seconds
    for page in options.pages:
        started = time.monotonic()
        if started >= end:
            return 2
        try:
            route, count = prepare_page(page, options.output, recognizer)
        except (OSError, ValueError) as error:
            print(json.dumps({"page": page.stem, "error": str(error)}), flush=True)
            continue
        print(
            json.dumps(
                {
                    "page": page.stem,
                    "route": route,
                    "rows": count,
                    "seconds": round(time.monotonic() - started, 4),
                }
            ),
            flush=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
