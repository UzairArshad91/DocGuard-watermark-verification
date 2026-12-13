"""Activity, users and recipients."""

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from ..accounts import User
from ..application import Application
from ..errors import DocGuardError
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

ACTIONS = {
    "opened": "Opened for editing",
    "edited": "Saved changes",
    "closed": "Closed document",
    "viewed": "Viewed document",
    "added": "Added document",
    "sent": "Prepared to send",
    "restored": "Restored version",
    "exported": "Exported unprotected copy",
    "signed_in": "Signed in",
    "signed_out": "Signed out",
    "sign_in_failed": "Wrong PIN at sign-in",
    "pin_check_failed": "Wrong PIN when sending",
    "user_created": "Created user",
    "user_enabled": "Enabled user",
    "user_disabled": "Disabled user",
    "pin_changed": "Changed PIN",
    "recipient_added": "Approved recipient",
    "recipient_removed": "Removed recipient",
    "integrity_checked": "Checked integrity",
    "tampering_detected": "Tampering detected",
    "account_locked": "Account locked",
    "alerts_changed": "Changed email alerts",
}


class Page(QWidget):
    def __init__(self, app: Application, user: User, title: str):
        super().__init__()
        self._app, self._user = app, user
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(32, 28, 32, 24)
        self.body.setSpacing(14)
        self.top = QHBoxLayout()
        self.top.addWidget(label(title, "title"))
        self.top.addStretch()
        self.body.addLayout(self.top)
        self.status = label(" ", "muted", wrap=True)

    def attempt(self, work, success: str) -> bool:
        try:
            work()
        except Exception as exc:
            show_status(self.status, message_for(exc), error=True)
            return False
        show_status(self.status, success)
        self.refresh()
        return True


class ActivityPage(Page):
    """Everyone's activity for administrators, their own for employees."""

    def __init__(self, app: Application, user: User):
        super().__init__(app, user, "Activity" if user.is_admin else "My activity")
        filters = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter by person, document or detail")
        self.search.textChanged.connect(lambda _: self._show())
        self.action = QComboBox()
        self.action.addItem("All actions", None)
        for key, text in ACTIONS.items():
            self.action.addItem(text, key)
        self.action.currentIndexChanged.connect(lambda _: self._show())
        filters.addWidget(self.search, 1)
        filters.addWidget(self.action)
        self.body.addLayout(filters)
        self.table = Table(["When", "Who", "Action", "Document", "Detail"], stretch=4)
        self.body.addWidget(self.table, 1)
        self.body.addWidget(self.status)
        if user.is_admin:
            self.check_button = button("Check integrity", self.check)
            self.top.addWidget(self.check_button)
        self._events = []
        timer = QTimer(self)
        timer.timeout.connect(self._refresh_if_visible)
        timer.start(3000)
        self.refresh()

    def _refresh_if_visible(self):
        if self.isVisible():
            self.refresh()

    def refresh(self):
        events = self._app.audit.entries(None if self._user.is_admin else self._user.id)
        if [e["id"] for e in events] != [e["id"] for e in self._events]:
            self._events = events
            self._show()

    def _show(self):
        words, action = self.search.text().casefold().split(), self.action.currentData()
        rows = []
        for event in self._events:
            title = event["document_title"] or ""
            text = f"{event['user_name']} {title} {event['detail']}".casefold()
            if (action and event["action"] != action) or not all(word in text for word in words):
                continue
            name = ACTIONS.get(event["action"], event["action"])
            cells = [local_time(event["at"]), event["user_name"], name, title, event["detail"]]
            rows.append((event["id"], cells))
        self.table.fill(rows)

    def check(self):
        self.check_button.setEnabled(False)
        show_status(self.status, "Checking every stored version...")

        def done(problems):
            self.check_button.setEnabled(True)
            text = "\n".join(problems[:10]) or "All stored versions and the log are intact."
            show_status(self.status, text, error=bool(problems))
            self.refresh()

        def failed(error):
            self.check_button.setEnabled(True)
            show_status(self.status, message_for(error), error=True)

        in_background(lambda: self._app.documents.check_integrity(self._user), done, failed)


class UsersPage(Page):
    def __init__(self, app: Application, user: User):
        super().__init__(app, user, "Users")
        self._rows = {}
        self.top.addWidget(button("Add user", self.add, "primary"))
        self.table = Table(["Name", "Email", "Role", "Status"], stretch=1)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.body.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.pin_button = button("Change PIN", self.change_pin)
        self.toggle_button = button("Disable", self.toggle)
        row.addWidget(self.pin_button)
        row.addWidget(self.toggle_button)
        row.addStretch()
        self.body.addLayout(row)
        self.body.addWidget(self.status)
        self.refresh()

    def refresh(self):
        try:
            self._rows = {row["id"]: row for row in self._app.accounts.list_all(self._user)}
        except DocGuardError as exc:
            show_status(self.status, str(exc), error=True)
            return
        self.table.fill([
            (row["id"], [
                row["name"], row["email"],
                "Administrator" if row["role"] == "admin" else "Employee",
                "Active" if row["active"] else "Disabled",
            ])
            for row in self._rows.values()
        ])

    def _update_buttons(self):
        row = self._rows.get(self.table.selected_id())
        self.pin_button.setEnabled(row is not None)
        self.toggle_button.setEnabled(row is not None)
        self.toggle_button.setText("Disable" if row is None or row["active"] else "Enable")

    def add(self):
        dialog = FormDialog(self, "Add user", "Add user")
        name, email = dialog.field("Name"), dialog.field("Email")
        pin = dialog.field("PIN", secret=True)
        role = QComboBox()
        role.addItem("Employee", "employee")
        role.addItem("Administrator", "admin")
        dialog.form.addRow("Role", role)
        dialog.on_submit = lambda: self._app.accounts.create(
            self._user, name.text(), email.text(), pin.text(), role.currentData()
        )
        if dialog.exec():
            show_status(self.status, f"{name.text().strip()} was added.")
            self.refresh()

    def change_pin(self):
        row = self._rows[self.table.selected_id()]
        dialog = FormDialog(self, f"Change PIN for {row['name']}", "Change PIN")
        pin = dialog.field("New PIN", secret=True)
        dialog.on_submit = lambda: self._app.accounts.set_pin(self._user, row["id"], pin.text())
        if dialog.exec():
            show_status(self.status, f"The PIN for {row['name']} was changed.")

    def toggle(self):
        row = self._rows[self.table.selected_id()]
        active = not row["active"]
        self.attempt(
            lambda: self._app.accounts.set_active(self._user, row["id"], active),
            f"{row['name']} was {'enabled' if active else 'disabled'}.",
        )


class RecipientsPage(Page):
    def __init__(self, app: Application, user: User):
        super().__init__(app, user, "Approved recipients")
        row = QHBoxLayout()
        self.email = QLineEdit()
        self.email.setPlaceholderText("name@company.com")
        self.email.returnPressed.connect(self.add)
        row.addWidget(self.email, 1)
        row.addWidget(button("Approve", self.add, "primary"))
        self.body.addLayout(row)
        self.remove_button = button("Remove", self.remove, "danger")
        self.table = Table(["Email"], stretch=0)
        self.table.itemSelectionChanged.connect(
            lambda: self.remove_button.setEnabled(self.table.selected_id() is not None)
        )
        self.body.addWidget(self.table, 1)
        actions = QHBoxLayout()
        actions.addWidget(self.remove_button)
        actions.addStretch()
        self.body.addLayout(actions)
        self.body.addWidget(self.status)
        self.refresh()

    def refresh(self):
        try:
            emails = self._app.documents.recipients(self._user)
        except DocGuardError as exc:
            show_status(self.status, str(exc), error=True)
            return
        self.table.fill([(email, [email]) for email in emails])

    def add(self):
        email = self.email.text().strip()
        if self.attempt(
            lambda: self._app.documents.add_recipient(self._user, email), f"{email} was approved."
        ):
            self.email.clear()

    def remove(self):
        email = self.table.selected_id()
        answer = QMessageBox.question(self, "Remove recipient?", f"Stop approving {email}?")
        if answer == QMessageBox.StandardButton.Yes:
            self.attempt(
                lambda: self._app.documents.remove_recipient(self._user, email),
                f"{email} was removed.",
            )


class AlertsPage(Page):
    def __init__(self, app: Application, user: User):
        super().__init__(app, user, "Email alerts")
        text = (
            "DocGuard emails you through Resend when stored data was altered, an account is locked"
            " after wrong PINs, or an unprotected copy is exported. Emails include names and"
            " document titles, never document contents."
        )
        self.body.addWidget(label(text, "muted", wrap=True))
        form = QFormLayout()
        form.setSpacing(12)
        self.email = QLineEdit()
        self.email.setPlaceholderText("Leave empty to turn alerts off")
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Send alerts to", self.email)
        form.addRow("Resend API key", self.key)
        self.body.addLayout(form)
        row = QHBoxLayout()
        row.addWidget(button("Save", self.save, "primary"))
        self.test_button = button("Send test email", self.test)
        row.addWidget(self.test_button)
        row.addStretch()
        self.body.addLayout(row)
        self.body.addWidget(self.status)
        self.body.addStretch()
        self.refresh()

    def refresh(self):
        try:
            recipient = self._app.alerts.recipient(self._user)
        except DocGuardError as exc:
            show_status(self.status, str(exc), error=True)
            return
        self.email.setText(recipient)
        saved = self._app.alerts.has_key()
        self.key.setPlaceholderText("Saved. Type here to replace it." if saved else "re_...")
        self.test_button.setEnabled(bool(recipient))
        if self._app.alerts.last_error:
            show_status(self.status, self._app.alerts.last_error, error=True)

    def save(self):
        email, key = self.email.text(), self.key.text()
        success = "Alerts are on." if email.strip() else "Alerts are off."
        if self.attempt(lambda: self._app.alerts.configure(self._user, email, key), success):
            self.key.clear()

    def test(self):
        self.test_button.setEnabled(False)
        show_status(self.status, "Sending...")

        def done(_):
            self.test_button.setEnabled(True)
            show_status(self.status, "Resend accepted the test email. Check your inbox.")

        def failed(error):
            self.test_button.setEnabled(True)
            show_status(self.status, message_for(error), error=True)

        in_background(lambda: self._app.alerts.send_test(self._user), done, failed)
