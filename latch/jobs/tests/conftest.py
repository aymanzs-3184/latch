"""Fixtures for the jobs tests. DB tests use `clean_db` / `settings` from latch.testing.db."""

import dataclasses

import pytest

from latch.config import Settings
from latch.jobs.wiring import Deps, build_deps

from .helpers import MemoryStore


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def deps(settings: Settings, store: MemoryStore) -> Deps:
    """Phase 0 stubs as wired, with the in-memory store. Tests swap in fakes per port."""
    return dataclasses.replace(build_deps(settings), store=store)
