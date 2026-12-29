"""Transient vs permanent failures. Mapped by exception class NAME so jobs never imports
other packages' exception modules."""

from typing import Final, Literal

ErrorKind = Literal["transient", "permanent"]


class Transient(Exception):
    """Retry with backoff."""


class Permanent(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class LostLock(Exception):
    """Another worker owns the job now; stop quietly."""


ERROR_MAP: Final[dict[str, tuple[ErrorKind, str | None]]] = {
    "VlmUnavailable": ("transient", None),
    "OperationalError": ("transient", None),
    "UnreadableDocument": ("permanent", "unreadable_document"),
    "NotALease": ("permanent", "not_a_lease"),
    "CassetteMissing": ("permanent", "internal"),
}


def classify(exc: BaseException) -> tuple[ErrorKind, str | None]:
    """(kind, error_code). Unknown exceptions are transient until max_attempts."""
    if isinstance(exc, Permanent):
        return "permanent", exc.code
    if isinstance(exc, Transient):
        return "transient", None
    return ERROR_MAP.get(type(exc).__name__, ("transient", None))
