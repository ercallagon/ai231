"""Build source-local evidence from saved HTML. No fetches, scripts or remote resources."""
from contextlib import closing
from pathlib import Path
import re
import sqlite3

from lxml import etree, html

from . import grounded, index

MAX_HTML = 3_000_000
CHUNK = 1_600
PAGE_BUDGET = 9_600
NOISE = ".//script|.//style|.//noscript|.//template|.//svg|.//nav|.//footer|.//form|.//button|.//*[@hidden or @aria-hidden='true']"
BLOCKS = {"article", "aside", "blockquote", "br", "dd", "div", "dl", "dt", "h1", "h2", "h3", "h4", "h5",
          "h6", "li", "main", "ol", "p", "pre", "section", "ul"}
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
SPACE = re.compile(r"\s+")
BOUNDARY = re.compile(r"(?<=[.!?])\s+")
INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200e\u200f\u2060\ufeff"))
TABLE_CONTEXT = 360


def normalize(value):
    return SPACE.sub(" ", value.translate(INVISIBLE)).strip()


def cell_text(node):
    return normalize(" ".join(text for text in node.itertext() if normalize(text)))


def table_rows(table):
    """Retain labels and preceding headers. Leave irregular column grids in their original order."""
    headers = ""
    for row in table.xpath(".//tr"):
        if next(row.iterancestors("table"), None) is not table:
            continue
        cells = list(row.iterchildren("th", "td"))
        values = [cell_text(cell) for cell in cells]
        if not any(values):
            continue
        line = "| " + " | ".join(values) + " |"
        if all(cell.tag == "th" for cell in cells):
            headers = line[:TABLE_CONTEXT]
        elif headers:
            yield "Columns " + headers
        yield line


def block_text(root):
    parts = []

    def flush():
        if parts:
            line = normalize("".join(parts))
            parts.clear()
            if line:
                yield line

    def walk(node):
        if not isinstance(node.tag, str):
            return
        if node.tag == "table":
            yield from flush()
            if (caption := node.find("caption")) is not None:
                yield cell_text(caption)
            yield from table_rows(node)
            return
        if node.tag in BLOCKS:
            yield from flush()
        if node.tag in HEADINGS:
            if title := cell_text(node):
                yield "## " + title
            return
        parts.append(node.text or "")
        for child in node:
            yield from walk(child)
            parts.append(child.tail or "")
        if node.tag in BLOCKS:
            yield from flush()

    yield from walk(root)
    yield from flush()


def extract(path):
    """Decode a bounded local HTML payload with tolerant libxml2 and retain readable block boundaries."""
    with Path(path).open("rb") as handle:
        data = handle.read(MAX_HTML)
    try:
        data = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass  # let libxml2 use the document's declared encoding for non-UTF-8 snapshots
    root = html.document_fromstring(data, parser=html.HTMLParser(no_network=True, recover=True))
    title = normalize(root.findtext(".//title", ""))
    body = root.find("body")
    if body is None:
        return title, []
    for node in body.xpath(NOISE):
        node.drop_tree()
    return title, list(block_text(body))


def windows(blocks):
    """Whole blocks where possible, with the current heading carried into continuation windows."""
    group, heading, length = [], "", 0
    for block in blocks:
        pieces = BOUNDARY.split(block) if len(block) > CHUNK else [block]
        for piece in pieces:
            if not piece:
                continue
            if group and (length + len(piece) > CHUNK or piece.startswith("## ")):
                yield "\n".join(group)
                group, length = [], 0
            if piece.startswith("## "):
                heading = piece[:TABLE_CONTEXT]
            elif not group and heading:
                group, length = [heading], len(heading) + 1
            group.append(piece)
            length += len(piece) + 1
    if group:
        yield "\n".join(group)


def pack(question, pages):
    """A balanced per-snapshot packet: short pages in full, long pages via query hits with adjacent context."""
    packets, seen = [], set()
    for number, page in enumerate(pages):
        path = page.get("path")
        try:
            title, blocks = extract(path) if path else ("", [])
        except (OSError, etree.LxmlError, ValueError):
            title, blocks = "", []
        snippet = normalize(page.get("page_snippet") or "")
        # Keep snippets as separate evidence. The snapshot and search-result summary may have different dates.
        label = " · ".join(dict.fromkeys(str(value) for value in (
            title, page.get("page_name"), page.get("page_url"),
            f"last modified {page['page_last_modified']}" if page.get("page_last_modified") else "",
        ) if value))
        key = (title, tuple(blocks))
        if blocks and key not in seen:
            seen.add(key)
            chunks = list(windows(blocks))
        else:
            chunks = []
        packet = [{"id": f"W{number}-{i}", "text": text, "label": label, "document": f"W{number}"}
                  for i, text in enumerate(chunks)]
        if snippet and snippet not in seen:
            seen.add(snippet)
            packet.insert(0, {"id": f"W{number}-snippet", "text": snippet[:CHUNK],
                              "label": f"Search snippet · {label}", "document": f"W{number}"})
        if packet:
            packets.append(packet)
    hits = {}
    chunks = [row for packet in packets for row in packet]
    if any(sum(len(row["text"]) for row in packet) > PAGE_BUDGET for packet in packets):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute(index.EVIDENCE_SCHEMA)
            db.executemany("INSERT INTO evidence (id,path,locator,digest,text) VALUES (?,?,'','',?)",
                           ((row["id"], row["document"], row["text"]) for row in chunks))
            # Retrieve every matching window so one noisy domain cannot monopolize the per-page allocations.
            hits = {row["id"]: n for n, row in enumerate(index.retrieve(db, question, len(chunks)))}
    chosen = []
    for packet in packets:
        if sum(len(row["text"]) for row in packet) <= PAGE_BUDGET:
            chosen.extend(packet)
            continue
        first = 1 if packet[0]["id"].endswith("-snippet") and len(packet) > 1 else 0
        priorities = {i: (-1, i) for i in range(first + 1)}
        for i, row in enumerate(packet):
            if row["id"] in hits:
                rank = hits[row["id"]]
                for offset in (0, -1, 1):
                    neighbor = i + offset
                    if first <= neighbor < len(packet):
                        priority = (rank * 2 + abs(offset), neighbor)
                        priorities[neighbor] = min(priorities.get(neighbor, priority), priority)
        budget, keep = PAGE_BUDGET, set()
        for i in sorted(priorities, key=priorities.get):
            length = len(packet[i]["text"])
            if length <= budget:
                keep.add(i)
                budget -= length
        chosen.extend(row for i, row in enumerate(packet) if i in keep)
    return grounded.Evidence(chosen)
