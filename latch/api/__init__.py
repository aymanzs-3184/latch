"""HTTP surface (FastAPI). Thin: validates, checks ownership, enqueues, reads results.

The ObjectStore port lives here because presigning is an API concern; the worker reuses
it via Deps. Factory name + signature are frozen.
"""

from latch.config import Settings
from latch.contracts.ports import ObjectStore

from .storage import S3ObjectStore


def build_object_store(s: Settings) -> ObjectStore:
    return S3ObjectStore(s.core, s.api.presign_expiry_s)


__all__ = ["build_object_store"]
