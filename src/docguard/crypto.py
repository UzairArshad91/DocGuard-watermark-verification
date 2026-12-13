"""Master key storage and authenticated encryption.

Every blob is encrypted with AES-256-GCM under a key derived for one document, and is
bound to a context string (document and version). A blob that is edited, or swapped for
another one, therefore fails to decrypt instead of returning wrong data.
"""

import ctypes
import os
import sys
from pathlib import Path
from typing import Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .errors import IntegrityError

MAGIC = b"DGV1"
NONCE_SIZE = 12


class KeyProtector(Protocol):
    def protect(self, data: bytes) -> bytes: ...
    def unprotect(self, data: bytes) -> bytes: ...


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_ulong), ("data", ctypes.POINTER(ctypes.c_char))]


class WindowsProtector:
    """Wraps the key with Windows DPAPI, so only this Windows account can unwrap it."""

    _NO_UI = 0x1

    def __init__(self):
        if sys.platform != "win32":
            raise RuntimeError("DocGuard needs Windows to protect its encryption key")

    def _call(self, name: str, data: bytes) -> bytes:
        function = getattr(ctypes.WinDLL("crypt32", use_last_error=True), name)
        function.argtypes = [
            ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(_Blob),
        ]
        function.restype = ctypes.c_int
        buffer = ctypes.create_string_buffer(data, len(data))
        source = _Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
        result = _Blob()
        if not function(source, None, None, None, None, self._NO_UI, result):
            raise IntegrityError(
                "Windows could not unlock the DocGuard key. It can only be used by the "
                "Windows account that created it."
            )
        try:
            return ctypes.string_at(result.data, result.size)
        finally:
            free = ctypes.WinDLL("kernel32").LocalFree
            free.argtypes = [ctypes.c_void_p]
            free(result.data)

    def protect(self, data: bytes) -> bytes:
        return self._call("CryptProtectData", data)

    def unprotect(self, data: bytes) -> bytes:
        return self._call("CryptUnprotectData", data)


def load_master_key(path: Path, protector: KeyProtector, may_create: bool) -> bytes:
    """Return the master key, creating it only for a brand new vault.

    Silently replacing a lost key would make every stored document unreadable.
    """
    if path.exists():
        key = protector.unprotect(path.read_bytes())
        if len(key) != 32:
            raise IntegrityError("The DocGuard key file is damaged")
        return key
    if not may_create:
        raise IntegrityError(f"The DocGuard key is missing: {path}. Restore it from a backup.")
    key = AESGCM.generate_key(bit_length=256)
    write_atomic(path, protector.protect(key))
    return key


def derive_key(master: bytes, purpose: str) -> bytes:
    return HKDF(algorithm=SHA256(), length=32, salt=None, info=purpose.encode()).derive(master)


class Cipher:
    def __init__(self, master: bytes):
        self._master = master

    def encrypt(self, data: bytes, scope: str, context: str) -> bytes:
        nonce = os.urandom(NONCE_SIZE)
        key = derive_key(self._master, f"document:{scope}")
        return MAGIC + nonce + AESGCM(key).encrypt(nonce, data, context.encode())

    def decrypt(self, blob: bytes, scope: str, context: str) -> bytes:
        if blob[:4] != MAGIC:
            raise IntegrityError("This stored file is damaged or is not a DocGuard file")
        nonce, body = blob[4 : 4 + NONCE_SIZE], blob[4 + NONCE_SIZE :]
        key = derive_key(self._master, f"document:{scope}")
        try:
            return AESGCM(key).decrypt(nonce, body, context.encode())
        except (InvalidTag, ValueError) as exc:
            raise IntegrityError("This stored file was altered outside DocGuard") from exc


def write_atomic(path: Path, data: bytes) -> None:
    """Write fully or not at all, so a crash never leaves half a file."""
    temporary = path.with_name(path.name + ".tmp")
    with open(temporary, "wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
    os.replace(temporary, path)
