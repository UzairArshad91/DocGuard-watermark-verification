"""The main window: sign-in, then the workspace with its navigation."""

from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QMainWindow,
    QMessageBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..accounts import User
from ..application import Application
from .admin_pages import ActivityPage, AlertsPage, RecipientsPage, UsersPage
from .common import button, label
from .documents_page import DocumentsPage
from .sign_in import SignInPage
from .theme import stylesheet


class Workspace(QWidget):
    def __init__(self, app: Application, user: User, sign_out, toggle_theme):
        super().__init__()
        self.setObjectName("page")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(220)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(16, 28, 16, 20)
        side.setSpacing(4)
        side.addWidget(label("DOCGUARD", "brand"))
        side.addSpacing(20)
        layout.addWidget(sidebar)
        self.pages = QStackedWidget()
        layout.addWidget(self.pages, 1)

        pages = [("Documents", DocumentsPage(app, user))]
        if user.is_admin:
            pages += [
                ("Activity", ActivityPage(app, user)),
                ("Users", UsersPage(app, user)),
                ("Recipients", RecipientsPage(app, user)),
                ("Alerts", AlertsPage(app, user)),
            ]
        else:
            pages.append(("My activity", ActivityPage(app, user)))
        group = QButtonGroup(self)
        for index, (name, page) in enumerate(pages):
            self.pages.addWidget(page)
            item = button(name, lambda index=index: self.show_page(index), "nav")
            item.setCheckable(True)
            item.setChecked(index == 0)
            group.addButton(item)
            side.addWidget(item)
        side.addStretch()
        side.addWidget(label(user.name))
        side.addWidget(label("Administrator" if user.is_admin else "Employee", "muted"))
        side.addSpacing(8)
        side.addWidget(button("Switch theme", toggle_theme))
        side.addWidget(button("Sign out", sign_out))

    def show_page(self, index: int):
        self.pages.setCurrentIndex(index)
        self.pages.currentWidget().refresh()


class MainWindow(QMainWindow):
    def __init__(self, app: Application, hint: str = ""):
        super().__init__()
        self._app, self._hint = app, hint
        self._user: User | None = None
        self._dark = True
        self.setWindowTitle("DocGuard")
        self.setMinimumSize(1000, 640)
        self.resize(1180, 740)
        self._apply_theme()
        self._show_sign_in()

    def _apply_theme(self):
        QApplication.instance().setStyleSheet(stylesheet(self._dark))

    def _toggle_theme(self):
        self._dark = not self._dark
        self._apply_theme()

    def _show_sign_in(self):
        page = SignInPage(self._app, self._hint)
        page.signed_in.connect(self._signed_in)
        self.setCentralWidget(page)
        page.name.setFocus()

    def _signed_in(self, user: User):
        self._user = user
        self.setCentralWidget(Workspace(self._app, user, self._sign_out, self._toggle_theme))

    def _sign_out(self):
        # Open documents stay watched, and are still recorded under the person who opened them.
        self._app.accounts.sign_out(self._user)
        self._user = None
        self._show_sign_in()

    def closeEvent(self, event):
        buttons = QMessageBox.StandardButton
        while remaining := self._app.editing.close_all():
            answer = QMessageBox.warning(
                self,
                "Documents are still open",
                "Close these in Word or Excel, then choose Retry:\n\n"
                + "\n".join(remaining)
                + "\n\nIf you ignore this, readable copies stay on this PC until DocGuard is"
                " started again.",
                buttons.Retry | buttons.Ignore | buttons.Cancel,
                buttons.Retry,
            )
            if answer == buttons.Cancel:
                event.ignore()
                return
            if answer == buttons.Ignore:
                break
        if self._user:
            self._app.accounts.sign_out(self._user)
        event.accept()
