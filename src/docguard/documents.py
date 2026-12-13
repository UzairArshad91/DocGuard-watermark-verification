"""The encrypted document vault and its version history."""

import hashlib
import sqlite3
import uuid
from pathlib import Path

from . import formats
from .accounts import Accounts, User, valid_email
from .audit import AuditLog
from .crypto import Cipher, write_atomic
from .database import Database, now
from .errors import DocumentBusy, IntegrityError, InvalidInput

MAX_SIZE = 100 * 1024 * 1024


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Documents:
    def __init__(
        self, folder: Path, database: Database, cipher: Cipher, audit: AuditLog, accounts: Accounts
    ):
        self._folder = folder
        self._db = database
        self._cipher = cipher
        self._audit = audit
        self._accounts = accounts

    # Reading

    def list_all(self, actor: User) -> list[sqlite3.Row]:
        self._accounts.require(actor)
        return self._db.all(
            "SELECT d.*, v.saved_at, v.size, a.name AS author, e.user_id AS editor_id,"
            " u.name AS editor FROM documents d"
            " JOIN versions v ON v.document_id=d.id AND v.number=d.current_version"
            " JOIN users a ON a.id=v.author_id"
            " LEFT JOIN edit_sessions e ON e.document_id=d.id"
            " LEFT JOIN users u ON u.id=e.user_id ORDER BY d.title COLLATE NOCASE, d.id"
        )

    def get(self, document_id: int) -> sqlite3.Row:
        row = self._db.one("SELECT * FROM documents WHERE id=?", (document_id,))
        if row is None:
            raise InvalidInput("Document not found")
        return row

    def view(self, actor: User, document_id: int) -> bytes:
        """Decrypt the current version into memory for viewing inside DocGuard."""
        actor = self._accounts.require(actor)
        document = self.get(document_id)
        data = self.read_version(document, document["current_version"])
        with self._db.transaction() as connection:
            self._audit.record(connection, actor, "viewed", document=document)
        return data

    def read_version(self, document: sqlite3.Row, number: int) -> bytes:
        version = self._db.one(
            "SELECT * FROM versions WHERE document_id=? AND number=?", (document["id"], number)
        )
        if version is None:
            raise InvalidInput("Version not found")
        try:
            blob = (self._folder / version["blob"]).read_bytes()
        except FileNotFoundError as exc:
            raise IntegrityError("A stored file is missing from the vault") from exc
        data = self._cipher.decrypt(blob, document["uid"], f"version:{number}")
        if digest(data) != version["content_hash"]:
            raise IntegrityError("This stored file does not match its recorded hash")
        return data

    # Adding and changing

    def add(self, actor: User, path: Path) -> int:
        """Encrypt a file into the vault. The original is left where it is."""
        actor = self._accounts.require(actor)
        kind = path.suffix.lower()
        if kind not in formats.SUPPORTED:
            raise InvalidInput("DocGuard supports .docx, .xlsx and .pdf files")
        try:
            if path.stat().st_size > MAX_SIZE:
                raise InvalidInput("The file is larger than 100 MB")
            data = path.read_bytes()
        except PermissionError as exc:
            raise DocumentBusy(f"{path.name} is open in another program") from exc
        except OSError as exc:
            raise InvalidInput(f"{path.name} could not be read") from exc
        return self.add_bytes(actor, path.stem, kind, data)

    def add_bytes(self, actor: User, title: str, kind: str, data: bytes) -> int:
        """Like add(), for callers that already checked the user."""
        if not formats.is_valid(data, kind):
            raise InvalidInput(f"{title}{kind} is damaged, password-protected or not a {kind} file")
        uid = uuid.uuid4().hex
        with self._db.transaction() as connection:
            document_id = connection.execute(
                "INSERT INTO documents (uid, title, kind, current_version, created_at)"
                " VALUES (?,?,?,0,?)",
                (uid, title, kind, now()),
            ).lastrowid
            document = connection.execute(
                "SELECT * FROM documents WHERE id=?", (document_id,)
            ).fetchone()
            self._store(connection, document, actor, data, None, "Added to DocGuard")
            self._audit.record(connection, actor, "added", document=document)
        return document_id

    def save_version(self, author: User, document_id: int, data: bytes, opened_at: str) -> int:
        """Store an edit. Called by the editing code, which holds the document's edit lock.

        The author's account may have been disabled meanwhile; their work is still recorded.
        """
        document = self.get(document_id)
        previous = self.read_version(document, document["current_version"])
        summary = formats.summarize(previous, data, document["kind"])
        with self._db.transaction() as connection:
            number = self._store(connection, document, author, data, opened_at, summary)
            self._audit.record(
                connection, author, "edited", f"Version {number}: {summary}", document
            )
        return number

    def _store(self, connection, document, author, data, opened_at, summary) -> int:
        current = connection.execute(
            "SELECT current_version FROM documents WHERE id=?", (document["id"],)
        ).fetchone()[0]
        number = current + 1
        name = f"{uuid.uuid4().hex}.dgv"
        write_atomic(
            self._folder / name, self._cipher.encrypt(data, document["uid"], f"version:{number}")
        )
        connection.execute(
            "INSERT INTO versions VALUES (?,?,?,?,?,?,?,?,?)",
            (document["id"], number, author.id, opened_at, now(), len(data), digest(data), name,
             summary),
        )
        connection.execute(
            "UPDATE documents SET current_version=? WHERE id=?", (number, document["id"])
        )
        return number

    # Administration

    def history(self, actor: User, document_id: int) -> list[sqlite3.Row]:
        self._accounts.require(actor, admin=True)
        return self._db.all(
            "SELECT v.*, u.name AS author FROM versions v JOIN users u ON u.id=v.author_id"
            " WHERE v.document_id=? ORDER BY v.number DESC",
            (document_id,),
        )

    def changes(self, actor: User, document_id: int, number: int) -> list[str]:
        """What a version changed compared with the one before it."""
        self._accounts.require(actor, admin=True)
        document = self.get(document_id)
        if number <= 1:
            return []
        return formats.compare(
            self.read_version(document, number - 1),
            self.read_version(document, number),
            document["kind"],
        )

    def restore(self, actor: User, document_id: int, number: int) -> int:
        """Bring back an old version as a new one, so nothing is ever overwritten."""
        actor = self._accounts.require(actor, admin=True)
        document = self.get(document_id)
        data = self.read_version(document, number)
        with self._db.transaction() as connection:
            if connection.execute(
                "SELECT 1 FROM edit_sessions WHERE document_id=?", (document_id,)
            ).fetchone():
                raise DocumentBusy("Someone is editing this document. Try again when they finish.")
            summary = f"Restored version {number}"
            created = self._store(connection, document, actor, data, None, summary)
            self._audit.record(connection, actor, "restored", summary, document)
        return created

    def export(self, actor: User, document_id: int, target: Path) -> None:
        """Write an unprotected copy outside the vault. Administrators only, always logged."""
        actor = self._accounts.require(actor, admin=True)
        document = self.get(document_id)
        data = self.read_version(document, document["current_version"])
        with self._db.transaction() as connection:
            self._audit.record(connection, actor, "exported", str(target), document)
        write_atomic(target, data)

    def check_integrity(self, actor: User) -> list[str]:
        """Run find_problems() for an administrator and record that they did."""
        actor = self._accounts.require(actor, admin=True)
        problems = self.find_problems()
        with self._db.transaction() as connection:
            detail = f"{len(problems)} problems found" if problems else "No problems found"
            self._audit.record(connection, actor, "integrity_checked", detail)
        return problems

    def find_problems(self) -> list[str]:
        """Decrypt every version and verify the log."""
        problems = []
        for row in self._db.all(
            "SELECT d.*, v.number FROM versions v JOIN documents d ON d.id=v.document_id"
            " ORDER BY d.id, v.number"
        ):
            try:
                self.read_version(row, row["number"])
            except IntegrityError as exc:
                problems.append(f"{row['title']}{row['kind']}, version {row['number']}: {exc}")
        broken = self._audit.first_broken_entry()
        if broken is not None:
            problems.append(f"Activity log: entries were altered from entry {broken} onwards")
        return problems

    # Recipients and sending

    def recipients(self, actor: User) -> list[str]:
        self._accounts.require(actor)
        rows = self._db.all("SELECT email FROM recipients ORDER BY email")
        return [row["email"] for row in rows]

    def add_recipient(self, actor: User, email: str) -> None:
        actor = self._accounts.require(actor, admin=True)
        email = email.strip()
        if not valid_email(email):
            raise InvalidInput("Enter a valid email address")
        with self._db.transaction() as connection:
            try:
                connection.execute("INSERT INTO recipients VALUES (?)", (email,))
            except sqlite3.IntegrityError as exc:
                raise InvalidInput("That recipient is already approved") from exc
            self._audit.record(connection, actor, "recipient_added", email)

    def remove_recipient(self, actor: User, email: str) -> None:
        actor = self._accounts.require(actor, admin=True)
        with self._db.transaction() as connection:
            if not connection.execute("DELETE FROM recipients WHERE email=?", (email,)).rowcount:
                raise InvalidInput("Recipient not found")
            self._audit.record(connection, actor, "recipient_removed", email)

    def send(self, actor: User, document_id: int, recipient: str, pin: str) -> None:
        """Prepare a watermarked, encrypted copy for an approved recipient and log it.

        Delivery is intentionally not implemented yet.
        """
        actor = self._accounts.require(actor)
        self._accounts.confirm_pin(actor, pin)
        if self._db.one("SELECT 1 FROM recipients WHERE email=?", (recipient,)) is None:
            raise InvalidInput("Choose an approved recipient")
        document = self.get(document_id)
        version = document["current_version"]
        data = self.read_version(document, version)
        uid = uuid.uuid4().hex
        stamped = formats.watermark(
            data, document["kind"], f"Sent by {actor.name} ({actor.email}) | Ref {uid[:8]}"
        )
        blob = self._cipher.encrypt(stamped, document["uid"], f"send:{uid}")
        write_atomic(self._folder / f"{uid}.dgs", blob)
        with self._db.transaction() as connection:
            connection.execute(
                "INSERT INTO sends (uid, document_id, version, user_id, recipient, created_at)"
                " VALUES (?,?,?,?,?,?)",
                (uid, document_id, version, actor.id, recipient, now()),
            )
            self._audit.record(
                connection, actor, "sent", f"Version {version} to {recipient}", document
            )
