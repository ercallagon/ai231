"""Bounded DOCX and XLSX readers on the standard library (zipfile + expat), with no new Pi dependency.

Only the parts needed for text, cell values, formulas and native spreadsheet charts are read. Each part has a size
limit, DTDs are refused (no entity expansion), and every element is matched by local name, so Transitional and Strict
OOXML both work. Embedded images and macros are not read. A formula's value is its saved result, or one that
xlsx_formula can reproduce; otherwise it is marked unavailable, never left blank.
"""

from datetime import date, datetime, timedelta
from decimal import Context, Decimal, InvalidOperation
from io import BytesIO
import posixpath
import re
from xml.etree.ElementTree import XMLParser, iterparse
from zipfile import ZipFile

from . import xlsx_formula

MIB = 1024 ** 2
MAX_PART = 64 * MIB
MAX_SHEETS = 20
MAX_CHARTS = 40
PRECISION = Context(prec=15)  # the significant digits a spreadsheet holds and shows: 569.40999999999997 is 569.41
UNAVAILABLE = "#UNAVAILABLE"  # a formula or error cell with no trustworthy value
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
                if chunk and first:  # later groups would otherwise be values without column names
                    chunk = [f"{rows[0]}", *chunk]
                if chunk:
                    locator = f"table {tables}, rows {first + 1}–{first + len(rows[first:first + 25])}"
                    yield (f"{section()} ({locator})" if section() else locator), "\n".join(chunk)
    yield from flush()


# ---------- XLSX ----------
def date_format(code):
    code = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", code or "").lower()
    return bool(re.search(r"[dmyhs]", code)) and "general" not in code


def original_formula(data, sheet_name, reference):
    """Read an explicit cell formula in its own worksheet. Shared or array formulas need separate provenance."""
    with ZipFile(BytesIO(data)) as archive:
        source = "xl/workbook.xml"
        workbook = part(archive, source, 4 * MIB)
        sheet_id = next((attribute(element, "id") for element in elements(workbook) if local(element.tag) == "sheet"
                         and element.get("name") == sheet_name), None) if workbook else None
        path = relationships(archive, source).get(sheet_id) if sheet_id else None
        data = part(archive, path) if path else None
        if data is None:
            return None
        for cell in elements(data):
            if local(cell.tag) == "c" and cell.get("r") == reference:
                item = next((item for item in cell if local(item.tag) == "f"), None)
                if item is not None and item.get("t", "normal") == "normal":
                    return item.text
                return None
    return None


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


def number_text(number, style, dates, epoch_1904):
    if style < len(dates) and dates[style]:
        return excel_date(number, epoch_1904)
    return format(number.normalize(), "f") if number == number.to_integral() else format(number, "f")


def read_sheet(sheet, shared, max_rows, max_columns):
    """(rows, truncated): rows are (sheet row number, {column: (typed value, style, formula or None, error)}). A typed
    value is Decimal, str, bool or None; formula is (kind, text, shared index, reference)."""
    rows, truncated = [], False
    count = 0
    for element in elements(sheet):
        if local(element.tag) != "row":
            continue
        values, position = {}, 0
        for cell in element:
            if local(cell.tag) != "c":
                continue
            index = column_index(cell.get("r"))
            index = position if index is None else index
            position = index + 1
            if index >= max_columns:
                truncated = True
                continue
            kind, error = cell.get("t", "n"), False
            raw = next((v.text for v in cell if local(v.tag) == "v"), None)
            formula = next(((f.get("t", ""), f.text or "", f.get("si"), cell.get("r")) for f in cell
                            if local(f.tag) == "f"), None)
            if kind == "inlineStr":
                value = "".join(t.text or "" for t in cell.iter() if local(t.tag) == "t")
            elif kind == "e":
                value, error = None, True  # an error value such as #DIV/0!
            elif raw is None:
                value = None
            elif kind == "s":
                value = shared[int(raw)] if raw.isdigit() and int(raw) < len(shared) else None
            elif kind == "b":
                value = raw == "1"
            elif kind in {"str", "d"}:
                value = raw
            else:
                try:
                    value = Decimal(raw)
                    if value.is_finite() and len(value.as_tuple().digits) > 15 and value != value.to_integral():
                        value = PRECISION.plus(value)
                except InvalidOperation:
                    value = raw
            if isinstance(value, str) and not value.strip():
                value = None
            if value is not None or formula or error:
                values[index] = (value, int(cell.get("s", "0")), formula, error)
        count += 1
        number = int(element.get("r") or count)  # read before clear() drops attributes
        element.clear()
        if values:
            if len(rows) >= max_rows:
                truncated = True
                break
            rows.append((number, values))
    return rows, truncated


def xlsx_sheets(data, max_rows, max_columns, notes=None, *, evaluation_datetime=None):
    """Yield (sheet name, rows, truncated): rows are (sheet row number, [cell text or None]). A formula or error cell
    without a trustworthy value reads as UNAVAILABLE. notes, when given, receives "states" {sheet: {(row, column):
    "cached", "computed" or "unavailable"}} for formula cells and "charts" [(sheet, number, text)]."""
    notes = {} if notes is None else notes
    notes.setdefault("states", {})
    notes.setdefault("charts", [])
    with ZipFile(BytesIO(data)) as archive:
        workbook = part(archive, "xl/workbook.xml", 4 * MIB)
        if workbook is None:
            raise ValueError("Not an Excel workbook (xl/workbook.xml is missing).")
        epoch_1904, full_calculation, sheets = False, False, []
        for element in elements(workbook):
            name = local(element.tag)
            if name == "workbookPr":
                epoch_1904 = attribute(element, "date1904") in {"1", "true"}
            elif name == "calcPr":  # the writer saved formulas without calculating them
                full_calculation = element.get("fullCalcOnLoad") in {"1", "true"}
            elif name == "sheet":
                sheets.append((element.get("name"), attribute(element, "id"),
                               attribute(element, "state") in {"hidden", "veryHidden"}))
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
        visible = [name for name, _, hidden in sheets if not hidden][:MAX_SHEETS]
        read, sources, cut_anywhere = {}, {}, False
        for name, rel, _ in sheets[:MAX_SHEETS * 2]:  # hidden sheets are read only as formula inputs
            source = targets.get(rel)
            sheet = part(archive, source) if source else None
            if sheet is None:
                continue
            read[name], cut = read_sheet(sheet, shared, max_rows, max_columns)
            sources[name] = (source, cut)
            cut_anywhere |= cut
        cells, formulas, saved, masters = {}, {}, {}, {}
        for name, rows in read.items():
            found = cells[name] = {}
            for row, values in rows:
                for column, (value, style, formula, error) in values.items():
                    if not formula:
                        found[row, column] = value
                        if error:
                            formulas[name, row, column] = "?"
                        continue
                    kind, text, index, reference = formula
                    if kind == "shared" and index is not None:
                        if text:
                            masters[name, index] = (text, row, column)
                        elif master := masters.get((name, index)):
                            text = xlsx_formula.shifted(master[0], row - master[1], column - master[2])
                    formulas[name, row, column] = "?" if kind in {"array", "dataTable"} or not text else text
                    if error:  # the file's own result is an error: a different value computed here is not trusted
                        formulas[name, row, column] = "?"
                    # A zero saved by a writer that asked for recalculation is a placeholder, not a result.
                    if value is not None and not (full_calculation and value == 0):
                        saved[name, row, column] = value
        book = xlsx_formula.Workbook(cells, formulas, saved, evaluation_datetime=evaluation_datetime)
        results = {}
        for key in formulas:
            if cut_anywhere:  # inputs may lie past the limit: only the file's own results can be used
                results[key] = ("cached", saved[key]) if key in saved else ("unavailable", None)
            else:
                results[key] = book.result(key)
            if results[key][0] != "unavailable":
                book.done.setdefault(key, results[key][1])
        for name, row, column in book.text_dates:
            notes.setdefault("text_dates", {}).setdefault(name, set()).add((row, column))
        shown = {name: dict(found) for name, found in cells.items()}  # charts read formula results, never placeholders
        for (name, row, column), (state, value) in results.items():
            shown[name][row, column] = UNAVAILABLE if state == "unavailable" else (
                PRECISION.plus(value).normalize() if isinstance(value, Decimal) and value != value.to_integral() else value)
        for name in visible:
            if name not in read:
                continue
            states = notes["states"].setdefault(name, {})
            out = []
            for row, values in read[name]:
                texts = {}
                for column, (value, style, formula, error) in values.items():
                    if formula or error:
                        state, value = results[name, row, column]
                        states[row, column] = state
                        if state == "unavailable":
                            texts[column] = UNAVAILABLE
                            continue
                    if isinstance(value, bool):
                        value = "TRUE" if value else "FALSE"
                    elif isinstance(value, Decimal):
                        if formula and value != value.to_integral():
                            value = PRECISION.plus(value).normalize()
                        value = number_text(value, style, dates, epoch_1904)
                    if isinstance(value, str) and value.strip():
                        texts[column] = value
                if texts:
                    width = max(texts) + 1
                    out.append((row, [texts.get(i) for i in range(width)]))
            source, cut = sources[name]
            try:
                for text in sheet_charts(archive, source, shown, name):
                    if len(notes["charts"]) < MAX_CHARTS:
                        notes["charts"].append((name, sum(c[0] == name for c in notes["charts"]) + 1, text))
            except (ValueError, KeyError, IndexError, TypeError):
                pass  # an unusual chart part keeps the workbook's cells
            yield name, out, cut


def sheet_charts(archive, source, cells, sheet):
    """Each native chart on a sheet as text: title, then each series pairing categories with values. Values come from
    the referenced cells when Swift has them, else from the copy saved in the chart, and each says which."""
    for drawing in relationships(archive, source).values():
        if "drawing" not in posixpath.basename(drawing) or not drawing.endswith(".xml"):
            continue
        for chart in relationships(archive, drawing).values():
            if "chart" not in posixpath.basename(chart) or not (data := part(archive, chart, 8 * MIB)):
                continue
            root = None
            for root in elements(data):
                pass
            title = next((e for e in root.iter() if local(e.tag) == "title"), None)
            lines = []
            if title is not None:
                words = "".join(t.text or "" for t in title.iter() if local(t.tag) in {"t", "v"}).strip()
                if words:
                    lines.append(f"Chart: {words}")
            for series in (e for e in root.iter() if local(e.tag) == "ser"):
                fields = {local(c.tag): c for c in series}
                name = series_points(fields.get("tx"), cells, sheet)[0]
                categories = series_points(fields.get("cat", fields.get("xVal")), cells, sheet)[0]
                values, origin = series_points(fields.get("val", fields.get("yVal")), cells, sheet)
                pairs = [f"{categories[i] if i < len(categories) and categories[i] else i + 1}: "
                         f"{'unavailable' if v in ('', UNAVAILABLE) else v}"
                         for i, v in enumerate(values[:200])]
                if pairs:
                    lines.append(f"{name[0] if name and name[0] else 'Series'} ({origin}) — " + "; ".join(pairs))
            if lines:
                yield "\n".join(lines)


def series_points(node, cells, current):
    """([text or ""], origin) for a chart's name, categories or values."""
    if node is None:
        return [], ""
    reference = next((e.text for e in node.iter() if local(e.tag) == "f"), None)
    if reference:
        name, _, span = reference.rpartition("!")
        found = cells.get(name.strip("'").replace("''", "'") or current)
        first, _, last = span.replace("$", "").partition(":")
        a, z = xlsx_formula.REFERENCE.fullmatch(first), xlsx_formula.REFERENCE.fullmatch(last or first)
        if found is not None and a and z:
            keys = [(r, c) for r in range(int(a[4]), int(z[4]) + 1)
                    for c in range(xlsx_formula.column_number(a[2]), xlsx_formula.column_number(z[2]) + 1)][:200]
            values = [found.get(k) for k in keys]
            if any(v is not None for v in values):
                return [format(v, "f") if isinstance(v, Decimal) else str(v) if v is not None else "" for v in values
                        ], "read from cells"
    points = {int(p.get("idx", "0")): next((v.text for v in p if local(v.tag) == "v"), "")
              for p in node.iter() if local(p.tag) == "pt"}
    if points:
        return [points.get(i, "") for i in range(min(max(points) + 1, 200))], "saved in the chart"
    direct = [v.text or "" for v in node if local(v.tag) == "v"]
    return direct, "saved in the chart" if direct else "no values"


def parse_date(text):
    try:
        return date.fromisoformat(text[:10]) if re.fullmatch(r"\d{4}-\d{2}-\d{2}(T[\d:]{8})?", text) else None
    except ValueError:
        return None
