import ctypes
import io
from contextlib import contextmanager

import openpyxl
import pytest
from docx import Document

from docguard.application import Application

PIN = "correct-pin"


class PlainProtector:
    """Stands in for Windows DPAPI, so tests do not depend on the account running them."""

    def protect(self, data):
        return data

    def unprotect(self, data):
        return data


def docx(*paragraphs):
    document = Document()
    for text in paragraphs:
        document.add_paragraph(text)
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()


def xlsx(**cells):
    workbook = openpyxl.Workbook()
    for name, value in cells.items():
        workbook.active[name] = value
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


@contextmanager
def held_open(path):
    """Hold a file the way Word does: others may read it, nobody else may write it."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = ctypes.c_void_p
    read_write, share_read, open_existing = 0xC0000000, 0x1, 3
    handle = kernel.CreateFileW(str(path), read_write, share_read, None, open_existing, 0, None)
    assert handle != ctypes.c_void_p(-1).value, ctypes.get_last_error()
    try:
        yield
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


class World:
    """An application with an admin, two employees and one document."""

    def __init__(self, home):
        self.home = home
        self.launched = []
        self.app = self.start()
        accounts = self.app.accounts
        self.admin = accounts.create_first_admin("Admin", "admin@example.com", PIN)
        self.emp = accounts.create(self.admin, "Emp", "emp@example.com", PIN, "employee")
        self.other = accounts.create(self.admin, "Other", "other@example.com", PIN, "employee")
        self.doc = self.app.documents.add_bytes(self.admin, "Plan", ".docx", docx("Salary: 1000"))

    def start(self):
        return Application(self.home, PlainProtector(), self.launched.append)

    def current(self, document_id=None):
        document = self.app.documents.get(document_id or self.doc)
        return self.app.documents.read_version(document, document["current_version"])

    def version(self):
        return self.app.documents.get(self.doc)["current_version"]

    def actions(self, document_id=None):
        return [e["action"] for e in reversed(self.app.audit.entries(document_id=document_id))]

    def poll(self, times=2):
        for _ in range(times):
            self.app.editing.poll()


@pytest.fixture
def world(tmp_path):
    return World(tmp_path / "home")
