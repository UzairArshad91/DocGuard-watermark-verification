"""Append-only audit log.

Each entry carries an HMAC over its own content and the previous entry's HMAC. Editing,
removing or reordering an entry breaks the chain from that point on. Removing the newest
entries cannot be detected from the log alone.
"""

import hashlib
import hmac
import json
import sqlite3

from .crypto import derive_key
from .database import Database, now

FIELDS = ("at", "user_id", "user_name", "document_id", "document_title", "action", "detail")


class AuditLog:
    def __init__(self, database: Database, master: bytes):
        self._db = database
        self._key = derive_key(master, "audit-log")

    def _mac(self, previous: str, entry: dict) -> str:
        message = json.dumps([previous, *(entry[name] for name in FIELDS)], ensure_ascii=False)
        return hmac.new(self._key, message.encode(), hashlib.sha256).hexdigest()

    def record(
        self, connection: sqlite3.Connection, user, action: str, detail: str = "", document=None
    ) -> None:
        """Add an entry inside the caller's transaction, so it commits with the action."""
        last = connection.execute("SELECT mac FROM events ORDER BY id DESC LIMIT 1").fetchone()
        entry = {
            "at": now(),
            "user_id": user.id if user else None,
            "user_name": user.name if user else "Unknown",
            "document_id": document["id"] if document else None,
            "document_title": document["title"] if document else None,
            "action": action,
            "detail": detail,
        }
        mac = self._mac(last["mac"] if last else "", entry)
        connection.execute(
            f"INSERT INTO events ({', '.join(FIELDS)}, mac) VALUES (?,?,?,?,?,?,?,?)",
            (*entry.values(), mac),
        )

    def entries(self, user_id: int | None = None, document_id: int | None = None, limit=1000):
        return self._db.all(
            "SELECT * FROM events WHERE (?1 IS NULL OR user_id = ?1)"
            " AND (?2 IS NULL OR document_id = ?2) ORDER BY id DESC LIMIT ?3",
            (user_id, document_id, limit),
        )

    def first_broken_entry(self) -> int | None:
        """Return the id of the first entry that fails verification, or None if intact."""
        previous = ""
        for row in self._db.all("SELECT * FROM events ORDER BY id"):
            if not hmac.compare_digest(row["mac"], self._mac(previous, dict(row))):
                return row["id"]
            previous = row["mac"]
        return None
