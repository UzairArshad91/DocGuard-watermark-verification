"""Wires the services together around one data folder."""

import os
from collections.abc import Callable
from pathlib import Path

from .accounts import Accounts
from .alerts import Alerts
from .audit import AuditLog
from .crypto import Cipher, KeyProtector, WindowsProtector, load_master_key
from .database import Database
from .documents import Documents
from .editing import Editing


def default_home() -> Path:
    if override := os.environ.get("DOCGUARD_HOME"):
        return Path(override)
    return Path(os.environ["LOCALAPPDATA"]) / "DocGuard"


def load_env(path: Path) -> None:
    """Read NAME=value lines into the environment. Variables that are already set win."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name, separator, value = line.partition("=")
        if separator and not line.lstrip().startswith("#"):
            os.environ.setdefault(name.strip(), value.strip().strip("\"'"))


class Application:
    def __init__(
        self,
        home: Path,
        protector: KeyProtector | None = None,
        launch: Callable[[Path], None] | None = None,
    ):
        self.home = home
        vault, work = home / "vault", home / "work"
        for folder in (vault, work):
            folder.mkdir(parents=True, exist_ok=True)
        self.database = Database(home / "docguard.db")
        unused = not self.database.one("SELECT 1 FROM users UNION SELECT 1 FROM events LIMIT 1")
        master = load_master_key(home / "master.key", protector or WindowsProtector(), unused)
        self.audit = AuditLog(self.database, master)
        self.accounts = Accounts(self.database, self.audit)
        self.documents = Documents(
            vault, self.database, Cipher(master), self.audit, self.accounts
        )
        self.editing = Editing(
            work, self.database, self.audit, self.accounts, self.documents, launch
        )
        self.alerts = Alerts(
            self.database, self.audit, self.accounts, self.documents
        )
