"""The in-memory PDF viewer and the version history."""

from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtPdf import QPdfDocument
from PySide6.QtPdfWidgets import QPdfView
from PySide6.QtWidgets import QDialog, QHBoxLayout, QPlainTextEdit, QVBoxLayout

from ..accounts import User
from ..application import Application
from .common import Table, button, label, local_time, message_for


class PdfViewer(QDialog):
    """Shows a PDF straight from memory, so no readable copy touches the disk."""

    def __init__(self, parent, title: str, data: bytes):
        super().__init__(parent)
        self.setWindowTitle(f"{title} (view only)")
        self.resize(820, 800)
        self._bytes = QByteArray(data)
        self._buffer = QBuffer(self._bytes, self)
        self._buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        self._document = QPdfDocument(self)
        self._document.load(self._buffer)
        view = QPdfView(self)
        view.setPageMode(QPdfView.PageMode.MultiPage)
        view.setZoomMode(QPdfView.ZoomMode.FitToWidth)
        view.setDocument(self._document)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(view)


class HistoryDialog(QDialog):
    """Who changed a document, when, and what they changed."""

    def __init__(self, parent, app: Application, user: User, document):
        super().__init__(parent)
        self._app, self._user, self._document = app, user, document
        self._latest = 0
        self.setWindowTitle(f"History of {document['title']}")
        self.resize(1000, 640)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(12)
        layout.addWidget(label(f"{document['title']}{document['kind']}", "title"))
        self.table = Table(["Version", "Edited by", "Opened", "Saved", "What changed"], stretch=4)
        self.table.itemSelectionChanged.connect(self._show_changes)
        layout.addWidget(self.table, 1)
        layout.addWidget(label("Changes in the selected version", "muted"))
        self.changes = QPlainTextEdit()
        self.changes.setReadOnly(True)
        layout.addWidget(self.changes, 1)
        row = QHBoxLayout()
        self.restore_button = button("Restore this version", self._restore)
        row.addWidget(self.restore_button)
        self.error = label("", "error", wrap=True)
        row.addWidget(self.error, 1)
        row.addWidget(button("Close", self.accept))
        layout.addLayout(row)
        self._load()

    def _load(self):
        versions = self._app.documents.history(self._user, self._document["id"])
        self._latest = versions[0]["number"]
        self.table.fill([
            (v["number"], [
                str(v["number"]), v["author"], local_time(v["opened_at"]) or "-",
                local_time(v["saved_at"]), v["summary"],
            ])
            for v in versions
        ])
        self.table.selectRow(0)

    def _show_changes(self):
        number = self.table.selected_id()
        self.restore_button.setEnabled(number is not None and number != self._latest)
        if number is None:
            self.changes.clear()
            return
        if number == 1:
            self.changes.setPlainText("This is the first version.")
            return
        try:
            lines = self._app.documents.changes(self._user, self._document["id"], number)
            self.changes.setPlainText("\n".join(lines) or "The text did not change.")
        except Exception as exc:
            self.changes.setPlainText(message_for(exc))

    def _restore(self):
        number = self.table.selected_id()
        try:
            self._app.documents.restore(self._user, self._document["id"], number)
        except Exception as exc:
            self.error.setText(message_for(exc))
            return
        self.error.clear()
        self._load()
