"""JSON logs and Sentry, for the worker and the API. Both entrypoints call `setup()`.

Privacy rule (CLAUDE.md): never log document text, extracted values or names. Messages and
`extra` here are ids, counts and timings by convention; what this module adds is a guard
for the one place text sneaks in: exception messages. A pydantic error or a KeyError can
quote its input, so exceptions go out as type + stack frames only, in logs and in Sentry.
"""

import json
import logging
import traceback
from datetime import UTC, datetime
from typing import Any, Final

import sentry_sdk
from sentry_sdk.integrations.logging import LoggingIntegration

import latch
from latch.config import Settings
from latch.privacy.scrub import ScrubFilter, sentry_before_send

SCRUBBED: Final = "[scrubbed]"

# Attributes every LogRecord has; anything else on a record came from `extra=`.
_STANDARD_ATTRS: Final = frozenset(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {
    "message",
    "asctime",
}


class JsonFormatter(logging.Formatter):
    """One JSON object per line: ts, level, logger, msg, every `extra` key, and for an
    exception its type and stack (never its message)."""

    def format(self, record: logging.LogRecord) -> str:
        out: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in _STANDARD_ATTRS and not key.startswith("_"):
                out[key] = (
                    value if isinstance(value, str | int | float | bool | None) else str(value)
                )
        if record.exc_info and record.exc_info[1] is not None:
            exc = record.exc_info[1]
            out["exc_type"] = type(exc).__name__
            out["stack"] = "".join(traceback.format_tb(exc.__traceback__))
        return json.dumps(out)


def configure_logging(level: int = logging.INFO) -> None:
    """Route the root logger through JsonFormatter on stderr. Safe to call twice."""
    root = logging.getLogger()
    if any(isinstance(h.formatter, JsonFormatter) for h in root.handlers):
        return
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    # Privacy's filter (I-015) drops records with content-bearing `extra` keys. It goes on the
    # handler: a logger's own filters never see records propagated from child loggers.
    handler.addFilter(ScrubFilter())
    root.handlers = [handler]
    root.setLevel(level)


def scrub_event(event: dict[str, Any], _hint: dict[str, Any] | None = None) -> dict[str, Any]:
    """Sentry before_send: keep the trace, drop anything that could hold document text."""
    for exc in (event.get("exception") or {}).get("values") or []:
        exc["value"] = SCRUBBED
        for frame in (exc.get("stacktrace") or {}).get("frames") or []:
            frame.pop("vars", None)
    logentry = event.get("logentry")
    if logentry:
        logentry.pop("params", None)
        logentry.pop("formatted", None)
    request = event.get("request")
    if request:
        # method + path only: no body, cookies (the case token), headers or query
        url = str(request.get("url", "")).split("?", 1)[0]
        event["request"] = {"method": request.get("method"), "url": url}
    for crumb in (event.get("breadcrumbs") or {}).get("values") or []:
        _scrub_breadcrumb(crumb)
    return event


def _scrub_breadcrumb(crumb: dict[str, Any]) -> dict[str, Any]:
    """Presigned object-store URLs carry signatures in the query string; drop it."""
    data = crumb.get("data") or {}
    if "url" in data:
        data["url"] = str(data["url"]).split("?", 1)[0]
    return crumb


def _before_send(event: dict[str, Any], hint: dict[str, Any]) -> dict[str, Any] | None:
    """Our exception scrub first, then privacy's (I-015). Either may drop the event."""
    return sentry_before_send(scrub_event(event, hint), hint)


def init_sentry(s: Settings) -> bool:
    """Start Sentry when a DSN is configured. Returns whether it did."""
    if s.core.sentry_dsn is None:
        return False
    sentry_sdk.init(
        dsn=s.core.sentry_dsn.get_secret_value(),
        environment=s.core.env,
        release=latch.__version__,
        send_default_pii=False,
        include_local_variables=False,
        max_request_body_size="never",
        before_send=_before_send,  # type: ignore[arg-type]  # sentry's Event is a TypedDict
        before_breadcrumb=lambda crumb, _hint: _scrub_breadcrumb(crumb),
        integrations=[LoggingIntegration(level=logging.INFO, event_level=logging.ERROR)],
    )
    return True


def setup(s: Settings) -> None:
    """Everything an entrypoint needs: JSON logs, then Sentry if configured."""
    configure_logging()
    init_sentry(s)
