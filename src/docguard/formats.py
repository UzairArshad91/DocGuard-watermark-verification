"""What DocGuard knows about each file type: validation, text extraction, watermarks."""

import io
import zipfile
from difflib import SequenceMatcher, unified_diff

import openpyxl
from docx import Document
from openpyxl.comments import Comment
from pypdf import PdfReader, PdfWriter

EDITABLE = {".docx", ".xlsx"}
SUPPORTED = EDITABLE | {".pdf"}
_REQUIRED_PART = {".docx": "word/document.xml", ".xlsx": "xl/workbook.xml"}


def is_valid(data: bytes, kind: str) -> bool:
    """True if the bytes are a complete, readable file of this type."""
    if kind == ".pdf":
        return data[:1024].find(b"%PDF-") >= 0
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return _REQUIRED_PART[kind] in archive.namelist() and archive.testzip() is None
    except (zipfile.BadZipFile, OSError, EOFError):
        return False


def text_lines(data: bytes, kind: str) -> list[str]:
    """The document's text, one paragraph or cell per line."""
    stream = io.BytesIO(data)
    if kind == ".docx":
        document = Document(stream)
        lines = [paragraph.text for paragraph in document.paragraphs]
        for table in document.tables:
            for row in table.rows:
                lines.append(" | ".join(cell.text for cell in row.cells))
        return lines
    if kind == ".xlsx":
        workbook = openpyxl.load_workbook(stream)
        return [
            f"{sheet.title}!{cell.coordinate}: {cell.value}"
            for sheet in workbook.worksheets
            for row in sheet.iter_rows()
            for cell in row
            if cell.value is not None
        ]
    return []


def compare(old: bytes, new: bytes, kind: str) -> list[str]:
    """Lines removed ("- ") and added ("+ ") between two versions."""
    difference = unified_diff(text_lines(old, kind), text_lines(new, kind), lineterm="", n=0)
    return [f"{line[0]} {line[1:]}" for line in list(difference)[2:] if line[0] in "+-"]


def summarize(old: bytes, new: bytes, kind: str) -> str:
    """Describe a change in a few words, such as "2 cells changed, 1 added"."""
    try:
        before, after = text_lines(old, kind), text_lines(new, kind)
    except Exception:  # A file the library cannot parse must still be saved.
        return "Content changed"
    changed = added = removed = 0
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, before, after, False).get_opcodes():
        if tag == "equal":
            continue
        both = min(i2 - i1, j2 - j1)
        changed += both
        added += j2 - j1 - both
        removed += i2 - i1 - both
    counts = [("changed", changed), ("added", added), ("removed", removed)]
    parts = [(word, count) for word, count in counts if count]
    if not parts:
        return "Formatting or metadata changed"
    unit = "cell" if kind == ".xlsx" else "paragraph"
    word, count = parts[0]
    first = f"{count} {unit}{'' if count == 1 else 's'} {word}"
    return ", ".join([first, *(f"{count} {word}" for word, count in parts[1:])])


def watermark(data: bytes, kind: str, text: str) -> bytes:
    """Return a copy of the document with a visible watermark."""
    output = io.BytesIO()
    if kind == ".docx":
        document = Document(io.BytesIO(data))
        for index, section in enumerate(document.sections):
            footers = [section.footer]
            if section.different_first_page_header_footer:
                footers.append(section.first_page_footer)
            if document.settings.odd_and_even_pages_header_footer:
                footers.append(section.even_page_footer)
            for footer in footers:
                # A linked footer repeats the previous section's, which is already marked.
                if index == 0 or not footer.is_linked_to_previous:
                    footer.add_paragraph(text)
        document.save(output)
    elif kind == ".xlsx":
        workbook = openpyxl.load_workbook(io.BytesIO(data))
        for sheet in workbook.worksheets:
            sheet.oddFooter.center.text = text.replace("&", "&&")
            existing = sheet["A1"].comment
            note = f"{existing.text}\n{text}" if existing else text
            sheet["A1"].comment = Comment(note, "DocGuard")
        workbook.save(output)
    else:
        writer = PdfWriter(clone_from=PdfReader(io.BytesIO(data)))
        for page in writer.pages:
            page.transfer_rotation_to_content()
            page.merge_page(_stamp(page, text))
        writer.write(output)
    return output.getvalue()


def _stamp(page, text: str):
    from reportlab.pdfgen import canvas  # Slow to import and only needed here.

    box = page.mediabox
    buffer = io.BytesIO()
    drawing = canvas.Canvas(buffer, pagesize=(float(box.right), float(box.top)))
    drawing.setFont("Helvetica", 8)
    drawing.setFillGray(0.35)
    middle = (float(box.left) + float(box.right)) / 2
    drawing.drawCentredString(middle, float(box.bottom) + 18, text)
    drawing.save()
    buffer.seek(0)
    return PdfReader(buffer).pages[0]
