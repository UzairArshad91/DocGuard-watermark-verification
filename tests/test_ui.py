import os
import time

import pytest
from conftest import PIN, docx

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from docguard.ui.document_dialogs import HistoryDialog  # noqa: E402
from docguard.ui.window import MainWindow  # noqa: E402


@pytest.fixture(scope="session")
def qt():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(qt, world):
    window = MainWindow(world.app)
    window.show()
    yield window
    window.close()


def sign_in(window, name, pin=PIN):
    page = window.centralWidget()
    page.name.setText(name)
    page.pin.setText(pin)
    page.submit()
    return window.centralWidget()


def wait_for(qt, condition):
    deadline = time.time() + 10
    while not condition():
        assert time.time() < deadline, "timed out"
        qt.processEvents()
        time.sleep(0.01)


def test_wrong_pin_stays_on_the_sign_in_page(window):
    page = sign_in(window, "Emp", "wrong")
    assert "not correct" in page.error.text()


def test_employee_edits_and_admin_sees_it(qt, window, world):
    documents = sign_in(window, "Emp").pages.widget(0)
    assert window.centralWidget().pages.count() == 2
    assert not documents.history_button.isVisible()
    documents.table.selectRow(0)
    documents.open()
    wait_for(qt, lambda: world.launched and not documents._busy)
    assert documents.table.item(0, 5).text() == "You are editing"
    world.launched[0].write_bytes(docx("Salary: 5"))
    documents.finish()
    wait_for(qt, lambda: not documents._busy)
    assert documents.table.item(0, 5).text() == "Protected"
    window._sign_out()

    workspace = sign_in(window, "Admin")
    assert workspace.pages.count() == 4
    history = HistoryDialog(window, world.app, world.admin, world.app.documents.get(world.doc))
    assert history.table.item(0, 1).text() == "Emp"
    assert "+ Salary: 5" in history.changes.toPlainText()


def test_activity_filter(window, world):
    activity = sign_in(window, "Admin").pages.widget(1)
    total = activity.table.rowCount()
    activity.search.setText("plan")
    assert 0 < activity.table.rowCount() < total
