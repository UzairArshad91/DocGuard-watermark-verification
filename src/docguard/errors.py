"""Errors whose message is safe to show to the user."""


class DocGuardError(Exception):
    """Base class for every expected failure."""


class AccessDenied(DocGuardError):
    """The user may not do this."""


class InvalidInput(DocGuardError):
    """The request is missing something or malformed."""


class DocumentBusy(DocGuardError):
    """The document, or its working copy, is in use."""


class IntegrityError(DocGuardError):
    """Stored data was altered, or cannot be decrypted with this key."""
