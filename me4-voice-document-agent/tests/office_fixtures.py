"""Minimal but standard DOCX and XLSX packages written with zipfile, shaped like Word and Excel output."""

from io import BytesIO
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" ' \
    'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" ' \
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" ' \
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def paragraph(text, style=None, alt=None, deleted=None):
    props = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    drawing = (f'<w:r><w:drawing><wp:inline><wp:docPr id="1" name="Picture 1" descr="{escape(alt)}"/></wp:inline>'
               f'</w:drawing></w:r>') if alt else ""
    removed = f'<w:del><w:r><w:delText>{escape(deleted)}</w:delText></w:r></w:del>' if deleted else ""
    return f'<w:p>{props}{drawing}{removed}<w:r><w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:p>'


def table(rows):
    cells = "".join("<w:tr>" + "".join(f"<w:tc>{paragraph(c)}</w:tc>" for c in row) + "</w:tr>" for row in rows)
    return f"<w:tbl>{cells}</w:tbl>"


def docx(body_xml, doctype=False):
    styles = (f'<w:styles {W}><w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/></w:style>'
              '<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/></w:style>'
              '<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/></w:style></w:styles>')
    document = (('<!DOCTYPE x [<!ENTITY a "aaaa">]>' if doctype else "")
                + f'<w:document {W}><w:body>{body_xml}<w:sectPr/></w:body></w:document>')
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as package:
        package.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        package.writestr("word/document.xml", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' + document)
        package.writestr("word/styles.xml", styles)
    return buffer.getvalue()


def column(index):
    name = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        name = chr(65 + rest) + name
    return name


def xlsx(sheets, date1904=False, hidden=()):
    """sheets: {name: [(row_number, [value, ...])]}; values: str, int/float, ("date", serial), bool, ("error", "#DIV/0!"),
    ("inline", text). Strings go to the shared string table like Excel."""
    shared, index = [], {}

    def cell(ref, value):
        if value is None:
            return ""
        if isinstance(value, bool):
            return f'<c r="{ref}" t="b"><v>{int(value)}</v></c>'
        if isinstance(value, (int, float)):
            return f'<c r="{ref}"><v>{value!r}</v></c>'
        if isinstance(value, tuple) and value[0] == "date":
            return f'<c r="{ref}" s="1"><v>{value[1]}</v></c>'
        if isinstance(value, tuple) and value[0] == "error":
            return f'<c r="{ref}" t="e"><v>{value[1]}</v></c>'
        if isinstance(value, tuple) and value[0] == "inline":
            return f'<c r="{ref}" t="inlineStr"><is><t>{escape(value[1])}</t></is></c>'
        if value not in index:
            index[value] = len(shared)
            shared.append(value)
        return f'<c r="{ref}" t="s"><v>{index[value]}</v></c>'

    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as package:
        entries, rels = [], []
        for number, (name, rows) in enumerate(sheets.items(), 1):
            state = ' state="hidden"' if name in hidden else ""
            entries.append(f'<sheet name="{escape(name)}" sheetId="{number}" r:id="rId{number}"{state}/>')
            rels.append(f'<Relationship Id="rId{number}" Type="{REL}/worksheet" Target="worksheets/sheet{number}.xml"/>')
            data = "".join(f'<row r="{r}">' + "".join(cell(f"{column(i)}{r}", v) for i, v in enumerate(values)) + "</row>"
                           for r, values in rows)
            package.writestr(f"xl/worksheets/sheet{number}.xml", f"<worksheet {S}><sheetData>{data}</sheetData></worksheet>")
        package.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        pr = '<workbookPr date1904="1"/>' if date1904 else "<workbookPr/>"
        package.writestr("xl/workbook.xml", f"<workbook {S}>{pr}<sheets>{''.join(entries)}</sheets></workbook>")
        package.writestr("xl/_rels/workbook.xml.rels",
                         '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                         + "".join(rels) + "</Relationships>")
        package.writestr("xl/sharedStrings.xml", f'<sst {S.split(" ")[0]}>' + "".join(
            f"<si><t>{escape(s)}</t></si>" for s in shared) + "</sst>")
        package.writestr("xl/styles.xml", f'<styleSheet {S.split(" ")[0]}><numFmts count="1"><numFmt numFmtId="164" '
                         'formatCode="yyyy\\-mm\\-dd"/></numFmts><cellXfs count="2"><xf numFmtId="0"/>'
                         '<xf numFmtId="164" applyNumberFormat="1"/></cellXfs></styleSheet>')
    return buffer.getvalue()
