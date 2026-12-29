"""Where document-derived data goes for model processing, and whether that is allowed (APP 8).

D26 (`docs/plans/phase-8-plan.md`): Latch does not claim that lease data stays in Australia. The
default model endpoints process overseas, and PRIVACY.md §6 and the web privacy line say so.
`privacy.overseas_model_processing = "forbidden"` turns that around: every endpoint that will
receive redacted text or painted images must then be listed in `privacy.in_region_model_hosts`,
and `latch.jobs.wiring.build_deps` refuses to start in prod otherwise. A team that changes the
copy to "stays in Australia" therefore cannot run against an overseas endpoint by accident.

Pure functions over `Settings`; nothing here opens a connection.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit

from latch.config import Settings

# The `claude` CLI talks to Anthropic's API; it has no base URL setting of its own.
CLAUDE_CLI_HOST = "api.anthropic.com"


@dataclass(frozen=True, slots=True)
class ModelEndpoint:
    """One place the configured pipeline sends document-derived data to."""

    purpose: str  # "extraction" | "classifier"
    host: str


def model_endpoints(s: Settings) -> list[ModelEndpoint]:
    """Every model endpoint that would receive redacted text or painted page images.

    Stub and replay modes send nothing. The classifier's `llm` mode calls out only with a key
    and without `llm_offline` (otherwise it replays cassettes).
    """
    out: list[ModelEndpoint] = []
    x = s.extraction
    if x.mode in ("live", "record"):
        host = CLAUDE_CLI_HOST if x.provider == "claude-cli" else _host(x.base_url)
        out.append(ModelEndpoint("extraction", host))
    c = s.classifier
    key = c.llm_api_key or x.api_key
    if c.mode == "llm" and not c.llm_offline and key is not None and key.get_secret_value():
        out.append(ModelEndpoint("classifier", _host(c.llm_base_url)))
    return out


def residency_problems(s: Settings) -> list[str]:
    """Endpoints that break the configured policy; empty when overseas processing is disclosed."""
    if s.privacy.overseas_model_processing == "disclosed":
        return []
    allowed = {h.lower() for h in s.privacy.in_region_model_hosts}
    return [
        f"{e.purpose} sends to {e.host}, which is not in privacy.in_region_model_hosts"
        for e in model_endpoints(s)
        if e.host.lower() not in allowed
    ]


def _host(url: str) -> str:
    return (urlsplit(url).hostname or url).lower()


__all__ = ["ModelEndpoint", "model_endpoints", "residency_problems"]
