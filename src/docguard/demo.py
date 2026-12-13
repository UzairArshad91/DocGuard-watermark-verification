"""Sample people and documents, kept apart from real data."""

import io

import openpyxl
from docx import Document

from .application import Application
from .database import now

# These accounts exist only in the separate demo folder.
ACCOUNTS = {"Amina": "demo-admin", "Bilal": "demo-bilal", "Sara": "demo-sara"}
HINT = "Demo accounts (name / PIN):\n" + "\n".join(f"{n} / {p}" for n, p in ACCOUNTS.items())


def _report(*paragraphs: str) -> bytes:
    document = Document()
    document.add_heading("Quarterly report", 1)
    for text in paragraphs:
        document.add_paragraph(text)
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()


def _budget(travel: int) -> bytes:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Budget"
    for row in (("Item", "Amount"), ("Salaries", 420000), ("Travel", travel)):
        sheet.append(row)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def _policy() -> bytes:
    from reportlab.pdfgen import canvas

    output = io.BytesIO()
    page = canvas.Canvas(output)
    page.setFont("Helvetica-Bold", 20)
    page.drawString(72, 760, "Document handling policy")
    page.setFont("Helvetica", 12)
    page.drawString(72, 730, "Sample document. Share company documents through DocGuard only.")
    page.save()
    return output.getvalue()


def fill(app: Application) -> None:
    """Create the demo data once."""
    if not app.accounts.is_empty():
        return
    accounts, documents = app.accounts, app.documents
    admin = accounts.create_first_admin("Amina", "amina@example.com", ACCOUNTS["Amina"])
    bilal = accounts.create(admin, "Bilal", "bilal@example.com", ACCOUNTS["Bilal"], "employee")
    sara = accounts.create(admin, "Sara", "sara@example.com", ACCOUNTS["Sara"], "employee")
    documents.add_recipient(admin, "auditor@example.com")
    documents.add_recipient(admin, "partner@example.com")
    report = documents.add_bytes(
        admin, "Quarterly report", ".docx", _report("Revenue grew by 4 percent.", "Costs fell.")
    )
    changed = _report("Revenue grew by 6 percent.", "Costs fell.")
    documents.save_version(bilal, report, changed, now())
    budget = documents.add_bytes(admin, "Budget 2027", ".xlsx", _budget(18000))
    documents.save_version(sara, budget, _budget(24500), now())
    documents.add_bytes(admin, "Document handling policy", ".pdf", _policy())
