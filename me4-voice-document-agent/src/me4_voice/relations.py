"""Questions answered by following indexed relationships to closure: no model call, every link cited."""

import re
import sqlite3

from . import tables
from .index import source_current

CHAIN = re.compile(r"\b(?:full|whole|complete|entire|all)\b[^.?!]{0,40}\bpre-?requisit\w*|"
                   r"\bpre-?requisit\w*\s+chain\b|\bchain\s+of\s+(?:\w+\s+){0,2}pre-?requisit\w*", re.I)
CODE = re.compile(r"\b[A-Z]{2,5} ?\d{2,4}[A-Z]?\b")
HEADER = re.compile(r"pre-?requisit", re.I)


def records(text):
    """(code, requirement cell, quote) rows of a requirement table, piped or one cell per line."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    column = None
    for i, line in enumerate(lines):
        cells = [c.strip() for c in line.split("|")]
        if len(cells) > 1:
            if found := [n for n, c in enumerate(cells) if HEADER.search(c)]:
                column = found[0]
            elif column is not None and column < len(cells) and CODE.fullmatch(cells[0]):
                yield cells[0], cells[column], line
        elif CODE.fullmatch(line):
            for j in range(i + 2, min(i + 5, len(lines) - 1)):  # title line(s), then the units, then the requirement
                if re.fullmatch(r"\d{1,2}", lines[j]):
                    if any(CODE.fullmatch(title) for title in lines[i + 1:j]):
                        break
                    cell, end = lines[j + 1], j + 1
                    while cell.endswith(",") and end + 1 < len(lines):
                        end += 1
                        cell += " " + lines[end]
                    yield line, cell, " ".join(lines[i:end + 1])
                    break


def prerequisite_chain(db, question):
    """The closure of one course's requirements, or None when the question or the index does not fit."""
    targets = set(CODE.findall(question))
    if not CHAIN.search(question) or len(targets) != 1:
        return None
    target, = targets
    cursor = db.execute("SELECT * FROM evidence ORDER BY rowid")
    names = [c[0] for c in cursor.description]
    pages = {}
    for values in cursor:
        row = dict(zip(names, values))
        pages.setdefault((row["path"], row["locator"]), []).append(row)
    graphs = {}
    for (path, locator), rows in pages.items():
        text = "\n".join(r["text"] for r in rows)
        if HEADER.search(text):
            for code, cell, quote in records(text):
                graphs.setdefault(path, {}).setdefault(code, {})[cell] = (locator, quote, rows[0])
    holding = [path for path, graph in graphs.items() if target in graph]
    if len(holding) != 1:
        return None
    graph, queue, seen, lines, sources = graphs[holding[0]], [target], set(), [], []
    while queue:
        code = queue.pop(0)
        if code in seen:
            continue
        seen.add(code)
        if code not in graph or len(graph[code]) != 1:
            why = "no requirement row" if code not in graph else "conflicting requirement rows"
            return tables.outcome("abstained", f"I found {why} for {code}, so I can't give the complete chain.",
                                  "incomplete_chain")
        (cell, (locator, quote, row)), = graph[code].items()
        if not source_current(row):
            return tables.outcome("abstained", "The original document changed. Reindex first.", "source_changed_reingest")
        needs = CODE.findall(cell)
        queue += needs
        if needs:
            extra = CODE.sub("", cell).strip(" ,;.")
            lines.append(f"{code} requires {', '.join(needs)}" + (f" (the table also says: {cell})"
                         if re.search(r"\b(?:or|units?|consent|standing)\b", extra, re.I) else "") + ".")
        else:
            lines.append(f"{code}: " + ("no prerequisite." if cell.casefold() == "none" else f"requirement: {cell}."))
        sources.append({"path": holding[0], "locator": locator, "quote": quote})
    required = sorted(seen - {target})
    unit = "course" if len(required) == 1 else "courses"
    head = (f"Before {target} you need {len(required)} {unit}: {', '.join(required)}." if required
            else f"{target} has no course prerequisites.")
    return tables.outcome("answered", "\n".join([head, *lines])) | {"sources": sources}


DIRECTORY_FIELDS = {
    "code": (re.compile(r"\b(?:store|branch|location|site) code\b", re.I),
             {"store code", "branch code", "location code", "site code"}),
    "manager": (re.compile(r"\b(?:who manages|(?:store|branch|location|site) manager)\b", re.I),
                {"branch manager", "store manager", "location manager", "site manager"}),
}
DIRECTORY_COUNT = re.compile(r"\bhow many (?:named )?(?:branch|store|location|site) rows\b", re.I)
DIRECTORY_KEY = {"branch name", "store name", "location name", "site name"}


def directory_lookup(db, question):
    """Read an exact named row from an original Word directory, with no inferred relationships."""
    from hashlib import sha256
    from pathlib import Path
    from xml.etree.ElementTree import ParseError
    from zipfile import BadZipFile

    from . import ooxml

    fields = [key for key, (cue, _) in DIRECTORY_FIELDS.items() if cue.search(question)]
    if not fields:
        return None
    normalize = lambda text: " ".join(re.findall(r"[^\W_]+", text.casefold()))
    asked = f" {normalize(question)} "
    matches = []
    for path, digest in db.execute("SELECT DISTINCT path, digest FROM evidence WHERE lower(path) LIKE '%.docx' "
                                   "AND locator LIKE '%table %'"):
        try:
            original = Path(path)
            data = original.read_bytes()
            if original.resolve(strict=True) != original or sha256(data).hexdigest() != digest:
                continue
            documents = list(ooxml.docx_chunks(data))
        except (OSError, BadZipFile, ParseError, ValueError):
            continue
        groups = {}
        for locator, text in documents:
            table = re.search(r"\btable (\d+), rows", locator)
            if not table or "|" not in text:
                continue
            header, *rows = text.splitlines()
            columns = [normalize(value) for value in header.split("|")]
            key_index = [i for i, column in enumerate(columns) if column in DIRECTORY_KEY]
            output = [[i for i, column in enumerate(columns) if column in DIRECTORY_FIELDS[field][1]]
                      for field in fields]
            if len(key_index) != 1 or any(len(slot) != 1 for slot in output):
                continue
            group = groups.setdefault(table[1], [])
            for line in rows:
                values = [cell.strip() for cell in line.split("|")]
                if len(values) == len(columns) and values[key_index[0]]:
                    group.append((locator, line, values[key_index[0]], [values[i[0]] for i in output]))
        for group in groups.values():
            for locator, line, name, values in group:
                if f" {normalize(name)} " in asked and all(values):
                    matches.append((path, locator, line, name, values, len(group)))
    if len(matches) != 1:
        return None
    path, locator, quote, name, values, count = matches[0]
    breakdown = "; ".join(f"{field}: {value}" for field, value in zip(fields, values))
    count_text = f" The directory table lists {count:,} named rows." if DIRECTORY_COUNT.search(question) else ""
    return tables.outcome("answered", f"{name} — {breakdown}.{count_text}",
                          sources=[{"path": path, "locator": locator, "quote": quote}])
