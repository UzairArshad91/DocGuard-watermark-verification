"""Users, PINs and permissions."""

import hashlib
import hmac
import os
import re
import sqlite3
import time
from dataclasses import dataclass

from .audit import AuditLog
from .database import Database, now
from .errors import AccessDenied, InvalidInput

MIN_PIN_LENGTH = 6
MAX_ATTEMPTS = 5
LOCK_SECONDS = 60
_SCRYPT = {"n": 2**15, "r": 8, "p": 1, "maxmem": 64 * 1024 * 1024}


@dataclass(frozen=True)
class User:
    id: int
    name: str
    email: str
    role: str

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


def hash_pin(pin: str) -> str:
    salt = os.urandom(16)
    return f"{salt.hex()}:{hashlib.scrypt(pin.encode(), salt=salt, **_SCRYPT).hex()}"


def pin_matches(pin: str, stored: str) -> bool:
    salt, expected = stored.split(":")
    actual = hashlib.scrypt(pin.encode(), salt=bytes.fromhex(salt), **_SCRYPT)
    return hmac.compare_digest(actual, bytes.fromhex(expected))


# Checked when the name is unknown, so timing does not reveal which names exist.
_DUMMY_HASH = f"{'00' * 16}:{'00' * 64}"


def valid_email(email: str) -> bool:
    return re.fullmatch(r"[^@\s\"'<>]+@[^@\s\"'<>]+\.[^@\s\"'<>]+", email) is not None


def _user(row: sqlite3.Row) -> User:
    return User(row["id"], row["name"], row["email"], row["role"])


class Accounts:
    def __init__(self, database: Database, audit: AuditLog):
        self._db = database
        self._audit = audit

    # Permissions

    def require(self, actor: User, admin: bool = False) -> User:
        """Check against the database, not the caller's copy, so changes apply at once."""
        row = self._db.one("SELECT * FROM users WHERE id=? AND active=1", (actor.id,))
        if row is None:
            raise AccessDenied("This account is no longer active")
        if admin and row["role"] != "admin":
            raise AccessDenied("Only an administrator can do this")
        return _user(row)

    # Signing in

    def is_empty(self) -> bool:
        return self._db.one("SELECT 1 FROM users LIMIT 1") is None

    def sign_in(self, name: str, pin: str) -> User:
        user = self._check_pin("name = ?", name.strip(), pin, "sign_in_failed")
        with self._db.transaction() as connection:
            self._audit.record(connection, user, "signed_in")
        return user

    def confirm_pin(self, actor: User, pin: str) -> None:
        self._check_pin("id = ?", actor.id, pin, "pin_check_failed")

    def sign_out(self, user: User) -> None:
        with self._db.transaction() as connection:
            self._audit.record(connection, user, "signed_out")

    def _check_pin(self, where: str, value, pin: str, failure: str) -> User:
        row = self._db.one(f"SELECT * FROM users WHERE {where} AND active=1", (value,))
        if row is not None and row["locked_until"] > time.time():
            wait = int(row["locked_until"] - time.time()) + 1
            raise AccessDenied(f"Too many wrong attempts. Try again in {wait} seconds.")
        correct = pin_matches(pin, row["pin_hash"] if row else _DUMMY_HASH)
        locked = False
        with self._db.transaction() as connection:
            if row is not None and correct:
                connection.execute(
                    "UPDATE users SET failed_attempts=0, locked_until=0 WHERE id=?", (row["id"],)
                )
                return _user(row)
            if row is not None:
                connection.execute(
                    "UPDATE users SET failed_attempts=failed_attempts+1 WHERE id=?", (row["id"],)
                )
                attempts = connection.execute(
                    "SELECT failed_attempts FROM users WHERE id=?", (row["id"],)
                ).fetchone()[0]
                locked = attempts >= MAX_ATTEMPTS
                if locked:
                    connection.execute(
                        "UPDATE users SET failed_attempts=0, locked_until=? WHERE id=?",
                        (time.time() + LOCK_SECONDS, row["id"]),
                    )
            self._audit.record(connection, _user(row) if row else None, failure)
            if locked:
                detail = f"{MAX_ATTEMPTS} wrong PINs"
                self._audit.record(connection, _user(row), "account_locked", detail)
        raise AccessDenied("The name or PIN is not correct")

    # Managing users

    def create_first_admin(self, name: str, email: str, pin: str) -> User:
        return self._insert(None, name, email, pin, "admin", first=True)

    def create(self, actor: User, name: str, email: str, pin: str, role: str) -> User:
        return self._insert(self.require(actor, admin=True), name, email, pin, role)

    def _insert(self, actor, name, email, pin, role, first=False) -> User:
        name, email = name.strip(), email.strip()
        if not name:
            raise InvalidInput("Enter a name")
        if not valid_email(email):
            raise InvalidInput("Enter a valid email address")
        if role not in ("admin", "employee"):
            raise InvalidInput("Choose a role")
        pin_hash = self._new_pin_hash(pin)
        with self._db.transaction() as connection:
            if first and connection.execute("SELECT 1 FROM users LIMIT 1").fetchone():
                raise AccessDenied("DocGuard is already set up")
            try:
                cursor = connection.execute(
                    "INSERT INTO users (name, email, pin_hash, role, created_at)"
                    " VALUES (?,?,?,?,?)",
                    (name, email, pin_hash, role, now()),
                )
            except sqlite3.IntegrityError as exc:
                raise InvalidInput("That name or email is already in use") from exc
            user = User(cursor.lastrowid, name, email, role)
            self._audit.record(connection, actor or user, "user_created", f"{name} ({role})")
        return user

    def set_pin(self, actor: User, user_id: int, pin: str) -> None:
        actor = self.require(actor, admin=True)
        pin_hash = self._new_pin_hash(pin)
        with self._db.transaction() as connection:
            target = self._find(connection, user_id)
            connection.execute(
                "UPDATE users SET pin_hash=?, failed_attempts=0, locked_until=0 WHERE id=?",
                (pin_hash, user_id),
            )
            self._audit.record(connection, actor, "pin_changed", target["name"])

    def set_active(self, actor: User, user_id: int, active: bool) -> None:
        """Accounts are disabled, never deleted, so the history keeps pointing at them."""
        actor = self.require(actor, admin=True)
        with self._db.transaction() as connection:
            target = self._find(connection, user_id)
            others = connection.execute(
                "SELECT COUNT(*) FROM users WHERE role='admin' AND active=1 AND id<>?", (user_id,)
            ).fetchone()[0]
            if not active and target["role"] == "admin" and others == 0:
                raise InvalidInput("The last active administrator cannot be disabled")
            connection.execute("UPDATE users SET active=? WHERE id=?", (int(active), user_id))
            action = "user_enabled" if active else "user_disabled"
            self._audit.record(connection, actor, action, target["name"])

    def list_all(self, actor: User) -> list[sqlite3.Row]:
        self.require(actor, admin=True)
        return self._db.all("SELECT id, name, email, role, active FROM users ORDER BY name")

    @staticmethod
    def _find(connection, user_id: int) -> sqlite3.Row:
        row = connection.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if row is None:
            raise InvalidInput("User not found")
        return row

    @staticmethod
    def _new_pin_hash(pin: str) -> str:
        if len(pin) < MIN_PIN_LENGTH:
            raise InvalidInput(f"The PIN needs at least {MIN_PIN_LENGTH} characters")
        return hash_pin(pin)
