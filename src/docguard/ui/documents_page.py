"""The document list and everything a user can do with a document."""

from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from .. import formats
from ..accounts import User
from ..application import Application
from ..errors import DocGuardError, IntegrityError
from .common import (
    FormDialog,
    Table,
    button,
    in_background,
    label,
    local_time,
    message_for,
    show_status,
)
from .document_dialogs import HistoryDialog, PdfViewer


class DocumentsPage(QWidget):
    def __init__(self, app: Application, user: User):
        super().__init__()
        self._app, self._user = app, user
        self._rows: dict[int, object] = {}
        self._problems: dict[int, str] = {}
        self._shown = None
        self._busy = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 28, 32, 24)
        layout.setSpacing(14)
        top = QHBoxLayout()
        top.addWidget(label("Documents", "title"))
        top.addStretch()
        self.add_button = button("Add document", self.add, "primary")
        top.addWidget(self.add_button)
        layout.addLayout(top)
        note = "Documents are encrypted on this PC. Open them here; saved changes are recorded."
        layout.addWidget(label(note, "muted", wrap=True))

        headers = ["Name", "Type", "Version", "Last changed", "Changed by", "Status"]
        self.table = Table(headers, stretch=0)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.table.itemDoubleClicked.connect(lambda _: self.open())
        layout.addWidget(self.table, 1)

        actions = QHBoxLayout()
        self.open_button = button("Open to edit", self.open, "primary")
        self.finish_button = button("Finish editing", self.finish)
        self.discard_button = button("Discard changes", self.discard, "danger")
        self.send_button = button("Send", self.send)
        self.history_button = button("History", self.history)
        self.export_button = button("Export copy", self.export)
        for widget in (
            self.open_button, self.finish_button, self.discard_button, self.send_button
        ):
            actions.addWidget(widget)
        actions.addStretch()
        if user.is_admin:
            actions.addWidget(self.history_button)
            actions.addWidget(self.export_button)
        layout.addLayout(actions)
        self.status = label(" ", "muted", wrap=True)
        layout.addWidget(self.status)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.start(1500)
        self.refresh()

    # Display

    def refresh(self):
        try:
            rows = self._app.documents.list_all(self._user)
        except DocGuardError as exc:
            self._timer.stop()
            show_status(self.status, str(exc), error=True)
            return
        problems = self._app.editing.problems()
        current = ([tuple(row) for row in rows], problems)
        if current == self._shown:
            return
        self._shown, self._problems = current, problems
        self._rows = {row["id"]: row for row in rows}
        self.table.fill([(row["id"], self._cells(row)) for row in rows])

    def _cells(self, row) -> list[str]:
        if row["id"] in self._problems:
            status = "Needs attention"
        elif row["editor_id"] == self._user.id:
            status = "You are editing"
        elif row["editor_id"]:
            status = f"{row['editor']} is editing"
        else:
            status = "Protected"
        return [
            row["title"], row["kind"][1:].upper(), str(row["current_version"]),
            local_time(row["saved_at"]), row["author"], status,
        ]

    def _selected(self):
        return self._rows.get(self.table.selected_id())

    def _update_buttons(self):
        row = self._selected()
        ready = row is not None and not self._busy
        editing = ready and row["editor_id"] is not None
        view_only = row is not None and row["kind"] not in formats.EDITABLE
        self.open_button.setText("View" if view_only else "Open to edit")
        self.open_button.setEnabled(ready and not editing)
        may_finish = editing and (row["editor_id"] == self._user.id or self._user.is_admin)
        self.finish_button.setVisible(may_finish)
        self.discard_button.setVisible(may_finish)
        for widget in (self.send_button, self.history_button, self.export_button):
            widget.setEnabled(ready)
        if row is not None and row["id"] in self._problems:
            show_status(self.status, self._problems[row["id"]], error=True)

    def _run(self, progress: str, work, success):
        """Run an action off the interface thread and report the outcome."""
        self._set_busy(True)
        show_status(self.status, progress)

        def done(value):
            self._set_busy(False)
            show_status(self.status, success(value) if callable(success) else success)

        def failed(error):
            self._set_busy(False)
            show_status(self.status, message_for(error), error=True)

        in_background(work, done, failed)

    def _set_busy(self, busy: bool):
        self._busy = busy
        self.add_button.setEnabled(not busy)
        self.refresh()
        self._update_buttons()

    # Actions

    def add(self):
        name, _ = QFileDialog.getOpenFileName(
            self, "Add document", "", "Documents (*.docx *.xlsx *.pdf)"
        )
        if not name:
            return
        path = Path(name)

        def work():
            document_id = self._app.documents.add(self._user, path)
            # Prove the vault copy can be read back before offering to delete the original.
            document = self._app.documents.get(document_id)
            if self._app.documents.read_version(document, 1) != path.read_bytes():
                raise IntegrityError(f"{path.name} changed while it was being added")

        self._run(f"Encrypting {path.name}...", work, lambda _: self._offer_delete(path))

    def _offer_delete(self, path: Path) -> str:
        answer = QMessageBox.question(
            self,
            "Delete the unprotected original?",
            f"{path.name} is now encrypted in DocGuard.\n\nThe original is still readable and"
            f" can be uploaded or copied:\n{path}\n\nDelete the original permanently?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return f"{path.name} was added. The unprotected original was kept."
        try:
            path.unlink()
        except OSError:
            return f"{path.name} was added, but the original could not be deleted."
        return f"{path.name} was added and the original was deleted."

    def open(self):
        row = self._selected()
        if row is None or not self.open_button.isEnabled():
            return
        if row["kind"] in formats.EDITABLE:
            self._run(
                f"Opening {row['title']}...",
                lambda: self._app.editing.open(self._user, row["id"]),
                "Opened. Save as usual; DocGuard locks the document again when you close it.",
            )
            return

        def show(data: bytes) -> str:
            viewer = PdfViewer(self, row["title"], data)
            viewer.exec()
            viewer.deleteLater()
            return f"{row['title']} was viewed."

        self._run("Opening...", lambda: self._app.documents.view(self._user, row["id"]), show)

    def finish(self):
        document_id = self.table.selected_id()
        self._run(
            "Saving...",
            lambda: self._app.editing.finish(self._user, document_id),
            "Changes saved and the document is locked again.",
        )

    def discard(self):
        document_id = self.table.selected_id()
        answer = QMessageBox.question(
            self, "Discard changes?", "Changes that DocGuard has not stored yet will be lost."
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._run(
                "Discarding...",
                lambda: self._app.editing.discard(self._user, document_id),
                "Unsaved changes were discarded.",
            )

    def send(self):
        row = self._selected()
        recipients = self._app.documents.recipients(self._user)
        if not recipients:
            text = "No approved recipients yet. An administrator can add them."
            show_status(self.status, text, error=True)
            return
        dialog = FormDialog(
            self, f"Send {row['title']}", "Confirm",
            "DocGuard prepares a watermarked copy and records it. Delivery is not connected yet,"
            " so nothing leaves this PC.",
        )
        recipient = QComboBox()
        recipient.addItems(recipients)
        dialog.form.addRow("Recipient", recipient)
        pin = dialog.field("Your PIN", secret=True)
        dialog.on_submit = lambda: self._app.documents.send(
            self._user, row["id"], recipient.currentText(), pin.text()
        )
        if dialog.exec():
            text = "Watermarked copy prepared and recorded. Nothing was delivered."
            show_status(self.status, text)

    def history(self):
        HistoryDialog(self, self._app, self._user, self._selected()).exec()
        self.refresh()

    def export(self):
        row = self._selected()
        name, _ = QFileDialog.getSaveFileName(
            self, "Export unprotected copy", f"{row['title']}{row['kind']}", f"*{row['kind']}"
        )
        if name:
            self._run(
                "Exporting...",
                lambda: self._app.documents.export(self._user, row["id"], Path(name)),
                "Exported an unprotected copy. This was recorded.",
            )
