"""Small shared building blocks for the interface."""

import logging
from collections.abc import Callable
from datetime import datetime

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal, Slot
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..errors import DocGuardError

log = logging.getLogger(__name__)


def label(text: str, name: str = "", wrap: bool = False) -> QLabel:
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setObjectName(name)
    widget.setWordWrap(wrap)
    return widget


def button(text: str, action: Callable[[], object], name: str = "") -> QPushButton:
    widget = QPushButton(text)
    widget.setObjectName(name)
    widget.clicked.connect(lambda: action())
    return widget


def show_status(target: QLabel, text: str, error: bool = False) -> None:
    target.setObjectName("error" if error else "success")
    target.style().polish(target)
    target.setText(text)


def local_time(value: str | None) -> str:
    if not value:
        return ""
    return datetime.fromisoformat(value).astimezone().strftime("%d %b %Y, %H:%M:%S")


def message_for(error: Exception) -> str:
    if isinstance(error, DocGuardError):
        return str(error)
    log.error("Unexpected error", exc_info=error)
    return "Something went wrong. The details are in docguard.log."


class Table(QTableWidget):
    """A read-only table that selects whole rows and remembers an id for each."""

    def __init__(self, headers: list[str], stretch: int):
        super().__init__(0, len(headers))
        self.setHorizontalHeaderLabels(headers)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(40)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        header = self.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setHighlightSections(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(stretch, QHeaderView.ResizeMode.Stretch)

    def fill(self, rows: list[tuple[object, list[str]]]) -> None:
        """Show rows of (id, cells), keeping the selected id selected."""
        selected = self.selected_id()
        self.blockSignals(True)
        self.clearSelection()
        self.setCurrentCell(-1, -1)
        self.setRowCount(len(rows))
        for index, (row_id, cells) in enumerate(rows):
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                item.setData(Qt.ItemDataRole.UserRole, row_id)
                self.setItem(index, column, item)
            if row_id == selected:
                self.selectRow(index)
        self.blockSignals(False)
        self.itemSelectionChanged.emit()

    def selected_id(self):
        items = self.selectedItems()
        return items[0].data(Qt.ItemDataRole.UserRole) if items else None


class _Signals(QObject):
    done = Signal(object)
    failed = Signal(object)


class _Receiver(QObject):
    """Lives on the interface thread, so Qt delivers the results there."""

    def __init__(self, done: Callable, failed: Callable):
        super().__init__()
        self._done, self._failed = done, failed

    @Slot(object)
    def on_done(self, value):
        self._done(value)

    @Slot(object)
    def on_failed(self, error):
        self._failed(error)


class _Job(QRunnable):
    def __init__(self, work: Callable[[], object], receiver: _Receiver):
        super().__init__()
        self.setAutoDelete(False)
        self.work, self.receiver, self.signals = work, receiver, _Signals()
        self.signals.done.connect(receiver.on_done)
        self.signals.failed.connect(receiver.on_failed)

    def run(self):
        try:
            result = self.work()
        except Exception as exc:
            self.signals.failed.emit(exc)
        else:
            self.signals.done.emit(result)


_running: set[_Job] = set()


def in_background(
    work: Callable[[], object],
    done: Callable[[object], None],
    failed: Callable[[Exception], None],
) -> None:
    """Run slow work off the interface thread; the callbacks run back on it."""

    def finish(callback, value):
        _running.discard(job)
        callback(value)

    job = _Job(work, _Receiver(lambda v: finish(done, v), lambda e: finish(failed, e)))
    _running.add(job)
    QThreadPool.globalInstance().start(job)


class FormDialog(QDialog):
    """A titled form whose submit handler may raise; the error is shown in place."""

    def __init__(self, parent, title: str, submit_text: str, note: str = ""):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(440)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(14)
        layout.addWidget(label(title, "title", wrap=True))
        if note:
            layout.addWidget(label(note, "muted", wrap=True))
        self.form = QFormLayout()
        self.form.setSpacing(12)
        layout.addLayout(self.form)
        self.error = label("", "error", wrap=True)
        self.error.hide()
        layout.addWidget(self.error)
        row = QHBoxLayout()
        row.addStretch()
        cancel = button("Cancel", self.reject)
        cancel.setAutoDefault(False)
        row.addWidget(cancel)
        submit = button(submit_text, self._submit, "primary")
        submit.setDefault(True)
        row.addWidget(submit)
        layout.addLayout(row)
        self.on_submit: Callable[[], object] = lambda: None

    def field(self, name: str, secret: bool = False) -> QLineEdit:
        widget = QLineEdit()
        if secret:
            widget.setEchoMode(QLineEdit.EchoMode.Password)
        self.form.addRow(name, widget)
        return widget

    def _submit(self):
        try:
            self.on_submit()
        except Exception as exc:
            self.error.setText(message_for(exc))
            self.error.show()
        else:
            self.accept()
