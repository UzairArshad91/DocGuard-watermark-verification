"""Email alerts for suspicious activity, sent through Resend.

Alerts are driven by the activity log: anything listed in ALERTS that was recorded after the
last alert is emailed. If sending fails, the position does not move, so nothing is lost while
the PC is offline or DocGuard is closed.
"""

import json
import logging
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from types import SimpleNamespace

from .accounts import Accounts, User, valid_email
from .audit import AuditLog
from .crypto import KeyProtector
from .database import Database
from .documents import Documents
from .errors import DocGuardError, InvalidInput

log = logging.getLogger(__name__)

ALERTS = {
    "tampering_detected": "Stored data was altered",
    "account_locked": "Account locked after repeated wrong PINs",
    "exported": "Unprotected copy exported",
}
SENDER = "DocGuard <onboarding@resend.dev>"
POLL_SECONDS = 5
RETRY_SECONDS = 60
SCAN_SECONDS = 600
SYSTEM = SimpleNamespace(id=None, name="DocGuard")


def send_with_resend(key: str, recipient: str, subject: str, text: str) -> None:
    body = {"from": SENDER, "to": [recipient], "subject": subject, "text": text}
    request = urllib.request.Request(
        "https://api.resend.com/emails",
        data=json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": "docguard",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=15):
            pass
    except urllib.error.HTTPError as exc:
        try:
            reason = json.loads(exc.read())["message"]
        except (ValueError, KeyError, TypeError):
            reason = f"error {exc.code}"
        raise DocGuardError(f"Resend refused the email: {reason}") from exc
    except OSError as exc:
        raise DocGuardError("Resend could not be reached. Check the internet connection.") from exc


class Alerts:
    def __init__(
        self,
        database: Database,
        audit: AuditLog,
        accounts: Accounts,
        documents: Documents,
        protector: KeyProtector,
        send: Callable[[str, str, str, str], None] = send_with_resend,
    ):
        self._db = database
        self._audit = audit
        self._accounts = accounts
        self._documents = documents
        self._protector = protector
        self._send = send
        self._known_problems: set[str] = set()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_error = ""

    # Settings

    def _get(self, name: str) -> str:
        row = self._db.one("SELECT value FROM settings WHERE name=?", (name,))
        return row["value"] if row else ""

    @staticmethod
    def _set(connection: sqlite3.Connection, name: str, value: str) -> None:
        connection.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (name, value))

    def _key(self) -> str:
        stored = self._get("resend_key")
        if stored:
            return self._protector.unprotect(bytes.fromhex(stored)).decode()
        return os.environ.get("RESEND_API_KEY", "")

    def recipient(self, actor: User) -> str:
        self._accounts.require(actor, admin=True)
        return self._get("alert_email")

    def has_key(self) -> bool:
        return bool(self._get("resend_key") or os.environ.get("RESEND_API_KEY"))

    def configure(self, actor: User, recipient: str, key: str = "") -> None:
        """Save the settings. An empty recipient turns alerts off; an empty key keeps the old."""
        actor = self._accounts.require(actor, admin=True)
        recipient, key = recipient.strip(), key.strip()
        if recipient and not valid_email(recipient):
            raise InvalidInput("Enter a valid email address")
        if recipient and not key and not self.has_key():
            raise InvalidInput("Enter your Resend API key")
        with self._db.transaction() as connection:
            if key:
                protected = self._protector.protect(key.encode()).hex()
                self._set(connection, "resend_key", protected)
            if recipient and not self._get("alert_email"):
                # Start from now instead of emailing everything that ever happened.
                last = connection.execute("SELECT COALESCE(MAX(id), 0) FROM events").fetchone()[0]
                self._set(connection, "last_alerted", str(last))
            self._set(connection, "alert_email", recipient)
            detail = f"To {recipient}" if recipient else "Turned off"
            self._audit.record(connection, actor, "alerts_changed", detail)
        self.last_error = ""

    def send_test(self, actor: User) -> None:
        self._accounts.require(actor, admin=True)
        recipient = self._get("alert_email")
        if not recipient:
            raise InvalidInput("Save an email address first")
        self._send(self._key(), recipient, "DocGuard test", "DocGuard email alerts are working.")

    # Background work

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="docguard-alerts", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        next_scan = next_send = 0.0
        while True:
            try:
                if time.monotonic() >= next_scan:
                    next_scan = time.monotonic() + SCAN_SECONDS
                    self.scan()
                if time.monotonic() >= next_send:
                    self.deliver()
                    self.last_error = ""
            except Exception as exc:  # This thread must survive anything, such as a full disk.
                self.last_error = str(exc) if isinstance(exc, DocGuardError) else "Alerts failed"
                log.warning("Alerts: %s", exc)
                next_send = time.monotonic() + RETRY_SECONDS
            if self._stop.wait(POLL_SECONDS):
                return

    def scan(self) -> None:
        """Look for tampering, and log each problem once while it lasts."""
        problems = self._documents.find_problems()
        for problem in problems:
            if problem not in self._known_problems:
                with self._db.transaction() as connection:
                    self._audit.record(connection, SYSTEM, "tampering_detected", problem)
        self._known_problems = set(problems)

    def deliver(self) -> None:
        """Email everything new in one message."""
        recipient = self._get("alert_email")
        if not recipient:
            return
        marks = ",".join("?" * len(ALERTS))
        events = self._db.all(
            f"SELECT * FROM events WHERE id > ? AND action IN ({marks}) ORDER BY id LIMIT 50",
            (int(self._get("last_alerted") or 0), *ALERTS),
        )
        if not events:
            return
        lines = []
        for event in events:
            lines.append(f"{ALERTS[event['action']]}\n  When: {event['at']}")
            lines.append(f"  Who: {event['user_name']}")
            if event["document_title"]:
                lines.append(f"  Document: {event['document_title']}")
            # Export details hold a folder on this PC, which does not belong in an email.
            if event["detail"] and event["action"] != "exported":
                lines.append(f"  Detail: {event['detail']}")
            lines.append("")
        count = len(events)
        subject = ALERTS[events[0]["action"]] if count == 1 else f"{count} alerts"
        self._send(self._key(), recipient, f"DocGuard: {subject}", "\n".join(lines))
        with self._db.transaction() as connection:
            self._set(connection, "last_alerted", str(events[-1]["id"]))
