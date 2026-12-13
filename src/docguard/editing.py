"""Controlled editing in Word and Excel.

Opening a document takes its edit lock and writes one temporary working copy. Every save
becomes an encrypted version. When the program closes the file, the copy is deleted and
the lock released. Sessions are stored in the database, so a crash loses nothing: the
next start saves what was left and cleans up.
"""

import logging
import os
import shutil
import sqlite3
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import formats
from .accounts import Accounts, User
from .audit import AuditLog
from .database import Database, now
from .documents import Documents, digest
from .errors import DocGuardError, DocumentBusy, InvalidInput

log = logging.getLogger(__name__)

POLL_SECONDS = 1.0
# Word briefly releases the file while saving, so one unlocked moment is not a close.
CLOSED_AFTER_POLLS = 3


@dataclass
class Session:
    document_id: int
    user: User
    path: Path
    opened_at: str
    saved_hash: str
    last_stat: tuple | None = None
    was_locked: bool = False
    unlocked_polls: int = 0
    problem: str = ""


def safe_name(title: str) -> str:
    cleaned = "".join("_" if c in '<>:"/\\|?*' or ord(c) < 32 else c for c in title)
    return cleaned.strip(" .")[:100] or "document"


def is_locked(path: Path) -> bool:
    """True while another program holds the file against writing, as Word and Excel do."""
    try:
        with open(path, "r+b"):
            return False
    except FileNotFoundError:
        return False
    except PermissionError:
        return True


class Editing:
    def __init__(
        self,
        folder: Path,
        database: Database,
        audit: AuditLog,
        accounts: Accounts,
        documents: Documents,
        launch: Callable[[Path], None] | None = None,
    ):
        self._folder = folder
        self._db = database
        self._audit = audit
        self._accounts = accounts
        self._documents = documents
        self._launch = launch or (lambda path: os.startfile(path))
        self._sessions: dict[int, Session] = {}
        self._guard = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # Opening

    def open(self, actor: User, document_id: int) -> Path:
        actor = self._accounts.require(actor)
        document = self._documents.get(document_id)
        if document["kind"] not in formats.EDITABLE:
            raise InvalidInput("This file type can only be viewed")
        with self._guard:
            data = self._documents.read_version(document, document["current_version"])
            folder = self._folder / uuid.uuid4().hex
            path = folder / (safe_name(document["title"]) + document["kind"])
            opened_at = now()
            with self._db.transaction() as connection:
                try:
                    connection.execute(
                        "INSERT INTO edit_sessions VALUES (?,?,?,?,?)",
                        (document_id, actor.id, folder.name, path.name, opened_at),
                    )
                except sqlite3.IntegrityError as exc:
                    raise DocumentBusy("This document is already open for editing") from exc
                self._audit.record(connection, actor, "opened", document=document)
            session = Session(document_id, actor, path, opened_at, digest(data))
            self._sessions[document_id] = session
            try:
                folder.mkdir()
                path.write_bytes(data)
                self._launch(path)
            except OSError as exc:
                shutil.rmtree(folder, ignore_errors=True)
                self._release(session, "Could not be opened")
                raise InvalidInput(
                    f"Windows could not open the document. Is a program for {document['kind']}"
                    " files installed?"
                ) from exc
        return path

    # Watching

    def start(self) -> None:
        self._recover()
        self._thread = threading.Thread(target=self._run, name="docguard-editing", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=10)

    def _run(self) -> None:
        while not self._stop.wait(POLL_SECONDS):
            self.poll()

    def poll(self) -> None:
        """Save new changes and finish sessions whose file was closed."""
        with self._guard:
            for session in list(self._sessions.values()):
                try:
                    self._poll(session)
                except (DocGuardError, OSError, sqlite3.Error):
                    log.exception("Could not update the session for document %s",
                                  session.document_id)

    def _poll(self, session: Session) -> None:
        locked = is_locked(session.path)
        self._save_if_changed(session)
        if locked:
            session.was_locked = True
            session.unlocked_polls = 0
            session.problem = ""
        elif session.was_locked:
            session.unlocked_polls += 1
            if session.unlocked_polls >= CLOSED_AFTER_POLLS:
                # Try once per close. If it fails, the user decides what to do.
                session.was_locked = False
                try:
                    self._finish(session)
                except DocGuardError as exc:
                    session.problem = str(exc)

    def _save_if_changed(self, session: Session, final: bool = False) -> None:
        """Store the working copy if it differs from the last saved version."""
        try:
            info = session.path.stat()
            stat = (info.st_mtime_ns, info.st_size)
            if not final and stat != session.last_stat:
                session.last_stat = stat  # Still being written; look again next time.
                return
            data = session.path.read_bytes()
        except FileNotFoundError:
            return
        except PermissionError:
            if final:
                raise DocumentBusy("Close the document in Word or Excel first") from None
            return
        if digest(data) == session.saved_hash:
            return
        if not formats.is_valid(data, session.path.suffix):
            if final:
                raise InvalidInput(
                    "The edited file is damaged or password-protected, so it was not saved."
                    " Fix it, or discard the changes."
                )
            return
        self._documents.save_version(session.user, session.document_id, data, session.opened_at)
        session.saved_hash = digest(data)

    # Finishing

    def finish(self, actor: User, document_id: int) -> None:
        with self._guard:
            session = self._owned(actor, document_id)
            if is_locked(session.path):
                raise DocumentBusy("Close the document in Word or Excel first")
            self._finish(session)

    def discard(self, actor: User, document_id: int) -> None:
        """Drop changes made since the last save that DocGuard stored."""
        with self._guard:
            session = self._owned(actor, document_id)
            if is_locked(session.path):
                raise DocumentBusy("Close the document in Word or Excel first")
            self._remove_copy(session)
            self._release(session, "Unsaved changes discarded")

    def _owned(self, actor: User, document_id: int) -> Session:
        actor = self._accounts.require(actor)
        session = self._sessions.get(document_id)
        if session is None:
            raise InvalidInput("This document is not open for editing")
        if session.user.id != actor.id and not actor.is_admin:
            raise DocumentBusy(f"{session.user.name} is editing this document")
        return session

    def _finish(self, session: Session, detail: str = "") -> None:
        self._save_if_changed(session, final=True)
        self._keep_extra_files(session)
        self._remove_copy(session)
        self._release(session, detail)

    def _keep_extra_files(self, session: Session) -> None:
        """A "Save As" next to the working copy becomes a new document instead of being lost."""
        if not session.path.parent.is_dir():
            return
        for path in session.path.parent.iterdir():
            if path == session.path or path.name.startswith(("~", ".")):
                continue
            if path.suffix.lower() in formats.SUPPORTED:
                data = path.read_bytes()
                if formats.is_valid(data, path.suffix.lower()):
                    self._documents.add_bytes(
                        session.user, path.stem, path.suffix.lower(), data
                    )
                    path.unlink()

    @staticmethod
    def _remove_copy(session: Session) -> None:
        folder = session.path.parent
        if folder.exists():
            try:
                shutil.rmtree(folder)
            except OSError as exc:
                raise DocumentBusy("The temporary copy is still in use") from exc

    def _release(self, session: Session, detail: str = "") -> None:
        document = self._documents.get(session.document_id)
        with self._db.transaction() as connection:
            connection.execute(
                "DELETE FROM edit_sessions WHERE document_id=?", (session.document_id,)
            )
            self._audit.record(connection, session.user, "closed", detail, document)
        self._sessions.pop(session.document_id, None)

    def problems(self) -> dict[int, str]:
        """Sessions that could not be finished, by document."""
        return {key: s.problem for key, s in list(self._sessions.items()) if s.problem}

    def close_all(self) -> list[str]:
        """Finish every session that can be. Returns the files that are still open."""
        remaining = []
        with self._guard:
            for session in list(self._sessions.values()):
                try:
                    if is_locked(session.path):
                        raise DocumentBusy("Still open")
                    self._finish(session)
                except (DocGuardError, OSError):
                    remaining.append(session.path.name)
        return remaining

    # Recovery

    def _recover(self) -> None:
        with self._guard:
            for row in self._db.all(
                "SELECT e.*, u.name, u.email, u.role, v.content_hash FROM edit_sessions e"
                " JOIN users u ON u.id=e.user_id JOIN documents d ON d.id=e.document_id"
                " JOIN versions v ON v.document_id=d.id AND v.number=d.current_version"
            ):
                session = Session(
                    row["document_id"],
                    User(row["user_id"], row["name"], row["email"], row["role"]),
                    self._folder / row["folder"] / row["filename"],
                    row["opened_at"],
                    row["content_hash"],
                )
                self._sessions[session.document_id] = session
                if is_locked(session.path):
                    continue  # Still open in Word; keep watching it.
                try:
                    self._finish(session, "Recovered after DocGuard stopped unexpectedly")
                except (DocGuardError, OSError):
                    log.exception("Could not recover document %s", session.document_id)
            known = {session.path.parent.name for session in self._sessions.values()}
            for folder in self._folder.iterdir():
                if folder.is_dir() and folder.name not in known:
                    shutil.rmtree(folder, ignore_errors=True)
