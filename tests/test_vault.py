import io
import os

import pytest
from conftest import PIN, PlainProtector, docx, xlsx
from docx import Document
from pypdf import PdfReader
from reportlab.pdfgen import canvas

from docguard import formats
from docguard.application import Application
from docguard.crypto import Cipher, WindowsProtector
from docguard.errors import AccessDenied, DocumentBusy, IntegrityError, InvalidInput


def blob_of(world, number):
    row = world.app.database.one(
        "SELECT blob FROM versions WHERE document_id=? AND number=?", (world.doc, number)
    )
    return world.home / "vault" / row["blob"]


def test_stored_file_is_unreadable_outside_docguard(world):
    secret = docx("Salary: 1000")
    blob = blob_of(world, 1).read_bytes()
    assert not formats.is_valid(blob, ".docx")
    assert b"word/document.xml" not in blob
    assert secret[:2] not in blob[:2]
    assert "Salary: 1000" in formats.text_lines(world.current(), ".docx")


def test_windows_protector_round_trip():
    protector = WindowsProtector()
    secret = os.urandom(32)
    wrapped = protector.protect(secret)
    assert secret not in wrapped
    assert protector.unprotect(wrapped) == secret
    with pytest.raises(IntegrityError):
        protector.unprotect(wrapped[:-1] + bytes([wrapped[-1] ^ 1]))


def test_documents_survive_a_restart(world):
    before = world.current()
    world.app = world.start()
    assert world.current() == before


def test_missing_key_is_never_replaced(world):
    (world.home / "master.key").unlink()
    with pytest.raises(IntegrityError):
        Application(world.home, PlainProtector())
    assert not (world.home / "master.key").exists()


def test_changed_blob_is_detected(world):
    path = blob_of(world, 1)
    data = bytearray(path.read_bytes())
    data[len(data) // 2] ^= 1
    path.write_bytes(data)
    with pytest.raises(IntegrityError):
        world.current()
    assert len(world.app.documents.check_integrity(world.admin)) == 1


def test_swapping_versions_is_detected(world):
    world.app.documents.save_version(world.emp, world.doc, docx("Salary: 2000"), "t")
    first, second = blob_of(world, 1), blob_of(world, 2)
    old = first.read_bytes()
    first.write_bytes(second.read_bytes())
    second.write_bytes(old)
    assert len(world.app.documents.check_integrity(world.admin)) == 2


def test_truncated_blob_is_an_integrity_error():
    cipher = Cipher(b"k" * 32)
    with pytest.raises(IntegrityError):
        cipher.decrypt(b"DGV1", "a", "b")


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE events SET user_name='Someone else' WHERE id=3",
        "DELETE FROM events WHERE id=3",
        "UPDATE events SET at='2001-01-01T00:00:00+00:00' WHERE id=3",
    ],
)
def test_changing_the_log_is_detected(world, statement):
    assert world.app.audit.first_broken_entry() is None
    with world.app.database.transaction() as connection:
        connection.execute(statement)
    assert world.app.audit.first_broken_entry() is not None


def test_history_shows_who_changed_what(world):
    changed = docx("Salary: 9000", "New line")
    world.app.documents.save_version(world.emp, world.doc, changed, "2026-01-01T10:00:00+00:00")
    latest = world.app.documents.history(world.admin, world.doc)[0]
    assert (latest["author"], latest["number"]) == ("Emp", 2)
    assert latest["opened_at"] and latest["saved_at"]
    assert world.app.documents.changes(world.admin, world.doc, 2) == [
        "- Salary: 1000", "+ Salary: 9000", "+ New line",
    ]


def test_excel_changes_name_the_cell():
    assert formats.compare(xlsx(A1=1, B2="x"), xlsx(A1=5, B2="x"), ".xlsx") == [
        "- Sheet!A1: 1", "+ Sheet!A1: 5",
    ]


def test_summaries_read_naturally():
    old = docx("a", "b", "c")
    new = docx("a", "x", "c", "d")
    assert formats.summarize(old, new, ".docx") == "1 paragraph changed, 1 added"
    assert formats.summarize(old, docx("a"), ".docx") == "2 paragraphs removed"
    assert formats.summarize(xlsx(A1=1), xlsx(A1=2), ".xlsx") == "1 cell changed"
    assert formats.summarize(old, old, ".docx") == "Formatting or metadata changed"


def test_restore_adds_a_version_and_keeps_the_rest(world):
    world.app.documents.save_version(world.emp, world.doc, docx("Wrong"), "t")
    assert world.app.documents.restore(world.admin, world.doc, 1) == 3
    assert "Salary: 1000" in formats.text_lines(world.current(), ".docx")
    assert len(world.app.documents.history(world.admin, world.doc)) == 3


def test_restore_waits_for_the_editor(world):
    world.app.documents.save_version(world.emp, world.doc, docx("Wrong"), "t")
    world.app.editing.open(world.emp, world.doc)
    with pytest.raises(DocumentBusy):
        world.app.documents.restore(world.admin, world.doc, 1)


def test_employees_cannot_use_admin_functions(world, tmp_path):
    documents = world.app.documents
    for attempt in (
        lambda: documents.history(world.emp, world.doc),
        lambda: documents.changes(world.emp, world.doc, 1),
        lambda: documents.restore(world.emp, world.doc, 1),
        lambda: documents.export(world.emp, world.doc, tmp_path / "leak.docx"),
        lambda: documents.check_integrity(world.emp),
        lambda: documents.add_recipient(world.emp, "me@example.com"),
        lambda: world.app.accounts.list_all(world.emp),
        lambda: world.app.accounts.set_pin(world.emp, world.admin.id, "stolen-pin"),
    ):
        with pytest.raises(AccessDenied):
            attempt()
    assert not (tmp_path / "leak.docx").exists()


def test_export_is_logged(world, tmp_path):
    world.app.documents.export(world.admin, world.doc, tmp_path / "copy.docx")
    assert (tmp_path / "copy.docx").read_bytes() == world.current()
    assert world.actions(world.doc)[-1] == "exported"


@pytest.mark.parametrize("name", ["notes.txt", "old.xls", "fake.docx"])
def test_unsupported_and_fake_files_are_refused(world, tmp_path, name):
    path = tmp_path / name
    path.write_bytes(b"not really a document")
    with pytest.raises(InvalidInput):
        world.app.documents.add(world.emp, path)


def test_adding_keeps_the_original(world, tmp_path):
    path = tmp_path / "Offer.docx"
    path.write_bytes(docx("Offer"))
    document_id = world.app.documents.add(world.emp, path)
    assert path.exists()
    assert world.current(document_id) == path.read_bytes()


def test_send_needs_the_pin_and_an_approved_recipient(world):
    documents = world.app.documents
    with pytest.raises(InvalidInput):
        documents.send(world.emp, world.doc, "stranger@example.com", PIN)
    documents.add_recipient(world.admin, "partner@example.com")
    with pytest.raises(AccessDenied):
        documents.send(world.emp, world.doc, "partner@example.com", "wrong-pin")
    documents.send(world.emp, world.doc, "partner@example.com", PIN)
    assert world.actions(world.doc)[-1] == "sent"
    assert world.version() == 1  # The watermark goes on a copy, never on the document.


def test_recipients_must_be_plain_addresses(world):
    for bad in ('a"]; import os #', "5", "a b@example.com", ""):
        with pytest.raises(InvalidInput):
            world.app.documents.add_recipient(world.admin, bad)


def test_watermarks_are_visible_in_every_format():
    footer = Document(io.BytesIO(formats.watermark(docx("x"), ".docx", "Sent by E"))).sections[0]
    assert "Sent by E" in [p.text for p in footer.footer.paragraphs]
    import openpyxl

    sheet = openpyxl.load_workbook(
        io.BytesIO(formats.watermark(xlsx(A1=7), ".xlsx", "Sent by E"))
    ).active
    assert sheet["A1"].value == 7 and "Sent by E" in sheet["A1"].comment.text
    assert sheet.oddFooter.center.text == "Sent by E"
    buffer = io.BytesIO()
    page = canvas.Canvas(buffer)
    for text in ("one", "two"):
        page.drawString(100, 700, text)
        page.showPage()
    page.save()
    stamped = PdfReader(io.BytesIO(formats.watermark(buffer.getvalue(), ".pdf", "Sent by E")))
    assert all("Sent by E" in p.extract_text() for p in stamped.pages)
