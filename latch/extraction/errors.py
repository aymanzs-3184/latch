"""Extraction errors. `latch.jobs.errors` maps these by class NAME, so never rename them."""


class UnreadableDocument(Exception):
    """The file can't be turned into pages (corrupt, encrypted, too many pages, unsupported)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class NotALease(Exception):
    """A majority of samples say this is not a residential rental agreement."""


class VlmUnavailable(Exception):
    """The model provider failed after retries. Transient: the job is retried."""


class CassetteMissing(Exception):
    """Replay mode found no recorded response for this key. Never falls through to network."""

    def __init__(self, key: str) -> None:
        super().__init__(key)
        self.key = key


class ConverterUnavailable(Exception):
    """The Gotenberg server can't be reached, so a .docx can't be converted. A deployment
    fault, not the student's file: not in `latch.jobs.errors.ERROR_MAP`, so the job retries, then
    fails as `internal`."""
