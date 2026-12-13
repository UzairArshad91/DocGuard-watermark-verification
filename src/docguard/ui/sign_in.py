"""First-run setup and sign-in."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QLineEdit, QVBoxLayout, QWidget

from ..accounts import MIN_PIN_LENGTH
from ..application import Application
from ..errors import InvalidInput
from .common import button, label, message_for


class SignInPage(QWidget):
    signed_in = Signal(object)

    def __init__(self, app: Application, hint: str = ""):
        super().__init__()
        self.setObjectName("page")
        self._app = app
        self._setup = app.accounts.is_empty()

        outer = QVBoxLayout(self)
        outer.addStretch()
        panel = QFrame()
        panel.setObjectName("panel")
        panel.setFixedWidth(400)
        outer.addWidget(panel, alignment=Qt.AlignmentFlag.AlignHCenter)
        outer.addStretch()

        layout = QVBoxLayout(panel)
        layout.setContentsMargins(32, 32, 32, 32)
        layout.setSpacing(10)
        layout.addWidget(label("DOCGUARD", "brand"))
        layout.addWidget(label("Create administrator" if self._setup else "Sign in", "title"))
        if self._setup:
            text = "This is the first start. Create the account that manages DocGuard."
            layout.addWidget(label(text, "muted", wrap=True))
        layout.addSpacing(8)

        self.name = self._field(layout, "Name")
        self.email = self._field(layout, "Email") if self._setup else None
        self.pin = self._field(layout, "PIN", secret=True)
        self.repeat = self._field(layout, "Repeat PIN", secret=True) if self._setup else None
        if self._setup:
            layout.addWidget(label(f"At least {MIN_PIN_LENGTH} characters", "muted"))

        self.error = label("", "error", wrap=True)
        layout.addWidget(self.error)
        text = "Create account" if self._setup else "Sign in"
        layout.addWidget(button(text, self.submit, "primary"))
        if hint and not self._setup:
            layout.addSpacing(6)
            layout.addWidget(label(hint, "muted", wrap=True))

    def _field(self, layout, text: str, secret: bool = False) -> QLineEdit:
        field = QLineEdit()
        field.setAccessibleName(text)
        if secret:
            field.setEchoMode(QLineEdit.EchoMode.Password)
        field.returnPressed.connect(self.submit)
        layout.addWidget(label(text, "muted"))
        layout.addWidget(field)
        return field

    def submit(self):
        try:
            if self._setup:
                if self.pin.text() != self.repeat.text():
                    raise InvalidInput("The two PINs do not match")
                self._app.accounts.create_first_admin(
                    self.name.text(), self.email.text(), self.pin.text()
                )
            user = self._app.accounts.sign_in(self.name.text(), self.pin.text())
        except Exception as exc:
            self.error.setText(message_for(exc))
            self.pin.selectAll()
            return
        self.signed_in.emit(user)
