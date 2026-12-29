"""Rule engine — the ONLY place that decides legality. See docs/plans/rules.md.

Factories are frozen (name + signature). Replace what they return, never rename them.
"""

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from latch.config import Settings
from latch.contracts.ports import DeterminationStore, RuleEngine

from ._stub import StubEngine
from .engine import Engine
from .loader import load_pack
from .store import SqlDeterminationStore


def build_engine(s: Settings) -> RuleEngine:
    """ "stub" = the Phase 0 stub; "real" = the engine over the YAML pack at s.rules.pack_dir.

    Loading the pack validates it, so a bad pack fails here, at startup (PackError).
    """
    if s.rules.mode == "stub":
        return StubEngine()
    pack = load_pack(s.rules.pack_dir, env=s.core.env, require_certified=s.rules.require_certified)
    return Engine(pack)


def build_determination_store(sm: async_sessionmaker[AsyncSession]) -> DeterminationStore:
    return SqlDeterminationStore(sm)


__all__ = ["build_determination_store", "build_engine"]
