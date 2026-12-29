"""Rate limits. A check costs real money (3 VLM calls), so these are the spend guard.

- Per client IP: token bucket in memory on document creation. One API machine, so memory
  is enough; it resets on deploy, which is acceptable.
- Per case: checks started in the last hour, counted in SQL from `jobs` (survives restarts).
- Global: checks started in the last 24 h, also from `jobs`. A circuit breaker, not a
  fairness rule: when it trips, everyone gets 503 until the window rolls on.

The SQL counts are soft limits: two requests racing can both pass the last slot. Fine for
a spend guard; not a billing system.
"""

import math
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from latch.config.api import ApiSettings
from latch.db.session import transaction

from .errors import ApiError

HOUR_S = 3600.0
PRUNE_ABOVE = 10_000  # tracked IPs before idle (full) buckets are dropped


class IpBucket:
    """Token bucket per key: `per_hour` tokens, refilled evenly over the hour."""

    def __init__(self, per_hour: int, clock: Callable[[], float] = time.monotonic) -> None:
        self.capacity = float(per_hour)
        self.rate = per_hour / HOUR_S  # tokens per second
        self.clock = clock
        self._buckets: dict[str, tuple[float, float]] = {}  # key -> (tokens, last seen)

    def take(self, key: str) -> float | None:
        """Spend one token. None if allowed, else seconds until the next token."""
        now = self.clock()
        tokens, last = self._buckets.get(key, (self.capacity, now))
        tokens = min(self.capacity, tokens + (now - last) * self.rate)
        if tokens >= 1:
            self._buckets[key] = (tokens - 1, now)
            self._prune(now)
            return None
        self._buckets[key] = (tokens, now)
        return (1 - tokens) / self.rate

    def _prune(self, now: float) -> None:
        """Keep memory bounded: forget keys whose bucket has refilled (nothing to remember)."""
        if len(self._buckets) <= PRUNE_ABOVE:
            return
        full = [
            k
            for k, (tokens, last) in self._buckets.items()
            if tokens + (now - last) * self.rate >= self.capacity
        ]
        for k in full:
            del self._buckets[k]


def client_ip(request: Request, s: ApiSettings) -> str:
    """The configured proxy header if set (first entry of a list), else the TCP peer."""
    if s.client_ip_header:
        value = request.headers.get(s.client_ip_header, "")
        first = value.split(",", 1)[0].strip()
        if first:
            return first
    return request.client.host if request.client else "unknown"


def too_many(retry_after_s: float, code: str = "rate_limited") -> ApiError:
    """429 with Retry-After in whole seconds (at least 1)."""
    seconds = max(1, math.ceil(retry_after_s))
    return ApiError(
        429,
        code,
        "Too many requests",
        f"Try again in {seconds} seconds.",
        headers={"Retry-After": str(seconds)},
    )


async def enforce_check_limits(
    sm: async_sessionmaker[AsyncSession], case_id: UUID, s: ApiSettings
) -> None:
    """Raise 503 over_budget (global, rolling 24 h) or 429 rate_limited (this case, 1 h)."""
    async with transaction(sm) as session:
        day = await session.execute(
            text(
                "SELECT count(*) FROM jobs "
                "WHERE kind = 'check' AND created_at > now() - interval '24 hours'"
            )
        )
        if day.scalar_one() >= s.daily_check_budget:
            raise ApiError(
                503,
                "over_budget",
                "Latch is at capacity",
                "Too many checks today. Please try again tomorrow.",
            )

        hour = await session.execute(
            text(
                "SELECT count(*), min(j.created_at) FROM jobs j "
                "JOIN documents d ON d.id = j.document_id "
                "WHERE d.case_id = :case AND j.kind = 'check' "
                "  AND j.created_at > now() - interval '1 hour'"
            ),
            {"case": case_id},
        )
        count, oldest = hour.one()
    if count >= s.rate_limit_checks_per_hour:
        # the slot frees up when the oldest check in the window turns an hour old
        frees_at = oldest + timedelta(hours=1)
        raise too_many((frees_at - datetime.now(UTC)).total_seconds())
