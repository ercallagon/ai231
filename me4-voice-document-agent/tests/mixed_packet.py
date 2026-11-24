"""An unfamiliar mixed ZIP: every supported format, nested and non-ASCII names, malformed files and an unsupported one."""

from io import BytesIO
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))

from office_fixtures import docx, paragraph, table, xlsx  # noqa: E402

LEDGER = "batch,site,litres,inspector\nB-101,Harbour,1250,Okafor\nB-102,Ridge,980,Lindqvist\nB-103,Harbour,1430,Okafor\n"
TRIAL = {"Trials": [(1, ["Trial", "Site", "Yield", "Passed"]), (2, ["T1", "Harbour", 61.5, True]),
                    (3, ["T2", "Ridge", 47.25, False]), (4, ["T3", "Harbour", 70, True])]}


def picture(text, fmt="png"):
    """A photo-like raster of one line of text (no text layer)."""
    import pymupdf

    document = pymupdf.open()
    page = document.new_page(width=900, height=260)
    page.insert_text((40, 120), text, fontsize=30)
    return page.get_pixmap(dpi=150).tobytes("jpeg" if fmt == "jpg" else fmt)


def pdf(pages, scanned_text=None):
    import pymupdf

    document = pymupdf.open()
    for text in pages:
        document.new_page().insert_text((72, 72), text, fontsize=12)
    if scanned_text:  # an image-only page, like a scan: OCR only
        page = document.new_page()
        page.insert_image(page.rect, stream=picture(scanned_text))
    return document.tobytes()


def pptx(slides):
    from pptx import Presentation

    deck = Presentation()
    for title, body in slides:
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text = title
        slide.placeholders[1].text = body
    buffer = BytesIO()
    deck.save(buffer)
    return buffer.getvalue()


def packet(images=True):
    files = {
        "Packet/Reports/annual-review.pdf": pdf(["Annual review. Overview of the year.",
                                                 "Commissioning pressure for the Kestrel line is 4.2 bar."]),
        "Packet/Präsentation.pptx": pptx([("Agenda", "Introductions"),
                                          ("Escalation", "Escalate to the duty engineer after three failed restarts.")]),
        "Packet/handbook.docx": docx(paragraph("Safety", style="Heading1")
                                     + paragraph("Wear class 2 insulated gloves near the Kestrel pumps.")
                                     + table([["Tool", "Torque"], ["Valve wrench", "35 Nm"]])),
        "Packet/data/ledger.csv": LEDGER.encode(),
        "Packet/data/trials.xlsx": xlsx(TRIAL),
        "Packet/notes.md": b"# Notes\n\nThe spare impeller is stored in bay 7.\n",
        "Packet/broken/corrupt.pdf": b"%PDF-1.7\nnot really a pdf",
        "Packet/broken/empty.pptx": b"PK\x05\x06" + b"\x00" * 18,
        "Packet/broken/truncated.xlsx": xlsx(TRIAL)[:300],
        "Packet/broken/bad.png": b"\x89PNG\r\n\x1a\nnot an image",
        "Packet/video.mp4": b"\x00\x00\x00\x18ftypmp42",
        "Packet/.DS_Store": b"\x00",
    }
    if images:
        files["Packet/photos/whiteboard.png"] = picture("Hydrant flush is due on 14 March")
        files["Packet/photos/receipt.jpg"] = picture("Filter cartridge order 8842", "jpg")
        files["Packet/Reports/scanned.pdf"] = pdf(["Cover page"], scanned_text="Lockout key is kept in cabinet C")
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()
