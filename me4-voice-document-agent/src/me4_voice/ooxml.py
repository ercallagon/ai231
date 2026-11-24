"""Bounded DOCX and XLSX readers on the standard library (zipfile + expat), with no new Pi dependency.

Only the parts needed for text and cell values are read. Each part has a size limit, DTDs are refused
(no entity expansion), and every element is matched by local name, so Transitional and Strict OOXML both
work. Unsupported content (charts, embedded images, macros, formulas without cached values) is not read.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from io import BytesIO
import posixpath
import re
from xml.etree.ElementTree import XMLParser, iterparse
from zipfile import ZipFile

MIB = 1024 ** 2
MAX_PART = 64 * MIB
MAX_SHEETS = 20
BUILTIN_DATES = {14, 15, 16, 17, 18, 19, 20, 21, 22, 27, 30, 36, 45, 46, 47, 50, 57}


def local(tag):
    return tag.rsplit("}", 1)[-1]


def attribute(element, name):
    for key, value in element.attrib.items():
        if local(key) == name:
            return value
    return None


def part(archive, name, limit=MAX_PART):
    try:
        info = archive.getinfo(name)
    except KeyError:
        return None
    if info.file_size > limit:
        raise ValueError(f"{name} is larger than {limit // MIB} MiB.")
    data = archive.read(info)
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise ValueError("XML document type declarations are refused.")
    return data


def elements(data):
    parser = XMLParser()
    for _, element in iterparse(BytesIO(data), events=("end",), parser=parser):
        yield element


def relationships(archive, source):
    folder, name = posixpath.split(source)
    data = part(archive, posixpath.join(folder, "_rels", name + ".rels"), MIB)
    targets = {}
    for element in elements(data or b"<Relationships/>"):
        if local(element.tag) == "Relationship" and element.get("TargetMode") != "External":
            target = element.get("Target", "")
            path = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join(folder, target))
            targets[element.get("Id")] = path
    return targets


# ---------- DOCX ----------
def docx_chunks(data, group=12):
    """Sections by heading: (locator, text). Tables become "a | b" rows; image alt text is kept."""
    with ZipFile(BytesIO(data)) as archive:
        document = part(archive, "word/document.xml")
        if document is None:
            raise ValueError("Not a Word document (word/document.xml is missing).")
        heading_styles = {}
        if styles := part(archive, "word/styles.xml", 8 * MIB):
            for style in elements(styles):
                if local(style.tag) == "style" and attribute(style, "type") == "paragraph":
                    name = next((attribute(c, "val") for c in style if local(c.tag) == "name"), "") or ""
                    level = re.fullmatch(r"(?i)heading\s*(\d)|(title)", name.strip())
                    if level:
                        heading_styles[attribute(style, "styleId")] = int(level[1] or 0)
    body = next((e for e in elements(document) if local(e.tag) == "body"), None)
    headings, block, start, last, paragraph, tables, images = [], [], None, 0, 0, 0, 0

    def text_of(node):
        out = []
        for item in node.iter():
            name = local(item.tag)
            if name == "t":  # deleted text (delText) and field codes (instrText) are not content
                out.append(item.text or "")
            elif name == "tab":
                out.append("\t")
            elif name in {"br", "cr"}:
                out.append("\n")
        return "".join(out).strip()

    def section():
        return " / ".join(title for _, title in headings)

    def flush():
        nonlocal block, start
        end = last
        if block:
            span = f"paragraphs {start}–{end}" if start != end else f"paragraph {start}"
            yield (f"{section()} ({span})" if section() else span), "\n".join(block)
        block, start = [], None

    for child in list(body) if body is not None else []:
        name = local(child.tag)
        if name == "p":
            paragraph += 1
            style = next((attribute(s, "val") for s in child.iter() if local(s.tag) == "pStyle"), None)
            outline = next((attribute(s, "val") for s in child.iter() if local(s.tag) == "outlineLvl"), None)
            level = heading_styles.get(style)
            if level is None and outline is not None and outline.isdigit():
                level = int(outline) + 1
            for drawing in child.iter():
                if local(drawing.tag) == "docPr" and (alt := (attribute(drawing, "descr") or attribute(drawing, "title") or "").strip()):
                    images += 1
                    yield f"{section() + ' / ' if section() else ''}image {images} (paragraph {paragraph})", f"Image description: {alt}"
            text = text_of(child)
            if not text:
                continue
            if level is not None:
                yield from flush()
                headings = [(lvl, title) for lvl, title in headings if lvl < level] + [(level, text)]
                continue
            if start is None:
                start = paragraph
            block.append(text)
            last = paragraph
            if len(block) >= group:
                yield from flush()
        elif name == "tbl":
            yield from flush()
            tables += 1
            rows = [" | ".join(text_of(cell) for cell in row if local(cell.tag) == "tc")
                    for row in child if local(row.tag) == "tr"]
            for first in range(0, len(rows), 25):
                chunk = [r for r in rows[first:first + 25] if r.strip(" |")]
                if chunk:
                    locator = f"table {tables}, rows {first + 1}–{first + len(rows[first:first + 25])}"
                    yield (f"{section()} ({locator})" if section() else locator), "\n".join(chunk)
    yield from flush()


# ---------- XLSX ----------
def date_format(code):
    code = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", code or "").lower()
    return bool(re.search(r"[dmyhs]", code)) and "general" not in code


def excel_date(serial, epoch_1904):
    base = datetime(1904, 1, 1) if epoch_1904 else datetime(1899, 12, 30)
    moment = base + timedelta(days=float(serial))
    return moment.date().isoformat() if moment.time() == datetime.min.time() else moment.isoformat(timespec="seconds")


def column_index(reference):
    letters = re.match(r"[A-Z]+", reference or "")
    if not letters:
        return None
    number = 0
    for char in letters[0]:
        number = number * 26 + ord(char) - 64
    return number - 1


def xlsx_sheets(data, max_rows, max_columns):
    """Yield (sheet name, rows, truncated): rows are (sheet row number, [cell text or None])."""
    with ZipFile(BytesIO(data)) as archive:
        workbook = part(archive, "xl/workbook.xml", 4 * MIB)
        if workbook is None:
            raise ValueError("Not an Excel workbook (xl/workbook.xml is missing).")
        epoch_1904, sheets = False, []
        for element in elements(workbook):
            name = local(element.tag)
            if name == "workbookPr":
                epoch_1904 = attribute(element, "date1904") in {"1", "true"}
            elif name == "sheet" and attribute(element, "state") not in {"hidden", "veryHidden"}:
                sheets.append((element.get("name"), attribute(element, "id")))
        targets = relationships(archive, "xl/workbook.xml")
        shared = []
        if strings := part(archive, "xl/sharedStrings.xml"):
            for element in elements(strings):
                if local(element.tag) == "si":
                    runs = [c for c in element if local(c.tag) in {"t", "r"}]  # rPh (phonetic hints) excluded
                    shared.append("".join(t.text or "" for run in runs for t in run.iter() if local(t.tag) == "t"))
                    element.clear()
        dates = []
        if styles := part(archive, "xl/styles.xml", 8 * MIB):
            custom, in_xfs = {}, False
            for event, element in iterparse(BytesIO(styles), events=("start", "end")):
                name = local(element.tag)
                if event == "start" and name == "cellXfs":
                    in_xfs = True
                elif event == "end" and name == "cellXfs":
                    in_xfs = False
                elif event == "end" and name == "numFmt":
                    custom[int(element.get("numFmtId", "0"))] = element.get("formatCode", "")
                elif event == "end" and name == "xf" and in_xfs:
                    number = int(element.get("numFmtId", "0"))
                    dates.append(number in BUILTIN_DATES or date_format(custom.get(number)))
        for name, rel in sheets[:MAX_SHEETS]:
            source = targets.get(rel)
            sheet = part(archive, source) if source else None
            if sheet is None:
                continue
            rows, truncated = [], False
            for element in elements(sheet):
                if local(element.tag) != "row":
                    continue
                values = {}
                for cell in element:
                    if local(cell.tag) != "c":
                        continue
                    index = column_index(cell.get("r"))
                    index = len(values) if index is None else index
                    if index >= max_columns:
                        truncated = True
                        continue
                    kind = cell.get("t", "n")
                    raw = next((v.text for v in cell if local(v.tag) == "v"), None)
                    if kind == "inlineStr":
                        value = "".join(t.text or "" for t in cell.iter() if local(t.tag) == "t")
                    elif raw is None or kind == "e":
                        value = None  # empty, or an error value such as #DIV/0!
                    elif kind == "s":
                        value = shared[int(raw)] if raw.isdigit() and int(raw) < len(shared) else None
                    elif kind == "b":
                        value = "TRUE" if raw == "1" else "FALSE"
                    elif kind in {"str", "d"}:
                        value = raw
                    else:
                        try:
                            number = Decimal(raw)
                        except InvalidOperation:
                            value = raw
                        else:
                            style = int(cell.get("s", "0"))
                            if style < len(dates) and dates[style]:
                                value = excel_date(number, epoch_1904)
                            else:
                                value = format(number.normalize(), "f") if number == number.to_integral() \
                                    else format(number, "f")
                    if isinstance(value, str) and not value.strip():
                        value = None
                    values[index] = value
                row_number = int(element.get("r") or len(rows) + 1)  # read before clear() drops attributes
                element.clear()
                if any(v is not None for v in values.values()):
                    if len(rows) >= max_rows:
                        truncated = True
                        break
                    width = max(values) + 1
                    rows.append((row_number, [values.get(i) for i in range(width)]))
            yield name, rows, truncated


def parse_date(text):
    try:
        return date.fromisoformat(text[:10]) if re.fullmatch(r"\d{4}-\d{2}-\d{2}(T[\d:]{8})?", text) else None
    except ValueError:
        return None
