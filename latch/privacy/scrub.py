"""Keep document content out of error reports and logs. See docs/plans/privacy.md "scrub.py".

`api` and `jobs` install both at startup; this module never edits theirs:

    sentry_sdk.init(..., before_send=sentry_before_send)
    logging.getLogger().addFilter(ScrubFilter())   # or on each handler

A stack frame's local variables are where document text ends up in an error report (the
`pages` a redactor was holding when it raised), so frame `vars` are always dropped, along
with request bodies and cookies.
"""

from __future__ import annotations

import logging
from typing import Any, Final

# Breadcrumb messages longer than this are dropped: a short "GET /v1/jobs/…" is useful, a
# long one is probably carrying a payload.
MAX_BREADCRUMB_CHARS: Final = 200

# `extra=` keys that would carry document content into a log record.
FORBIDDEN_EXTRA: Final[frozenset[str]] = frozenset(
    {"text", "body", "words", "value", "values", "content"}
)


def sentry_before_send(event: dict[str, Any], hint: dict[str, Any]) -> dict[str, Any] | None:
    """Sentry `before_send`: drop request data and cookies, every frame's local variables,
    and any breadcrumb whose message exceeds MAX_BREADCRUMB_CHARS. Returns the event."""
    request = event.get("request")
    if isinstance(request, dict):
        request.pop("data", None)
        request.pop("cookies", None)
        headers = request.get("headers")
        if isinstance(headers, dict):
            for name in [h for h in headers if h.lower() == "cookie"]:
                headers.pop(name)
    for section in ("exception", "threads"):
        container = event.get(section)
        values = container.get("values") if isinstance(container, dict) else None
        for value in values or ():
            _drop_frame_vars(value)
    _drop_frame_vars(event)  # a bare top-level stacktrace (capture_message with stack)
    crumbs = event.get("breadcrumbs")
    if isinstance(crumbs, dict) and isinstance(crumbs.get("values"), list):
        crumbs["values"] = [c for c in crumbs["values"] if _short_crumb(c)]
    elif isinstance(crumbs, list):
        event["breadcrumbs"] = [c for c in crumbs if _short_crumb(c)]
    return event


def _drop_frame_vars(holder: object) -> None:
    if not isinstance(holder, dict):
        return
    stack = holder.get("stacktrace")
    frames = stack.get("frames") if isinstance(stack, dict) else None
    for frame in frames or ():
        if isinstance(frame, dict):
            frame.pop("vars", None)


def _short_crumb(crumb: object) -> bool:
    message = crumb.get("message") if isinstance(crumb, dict) else None
    return not (isinstance(message, str) and len(message) > MAX_BREADCRUMB_CHARS)


class ScrubFilter(logging.Filter):
    """Rejects a log record that carries a content-bearing `extra` key (FORBIDDEN_EXTRA).

    `logging` copies `extra={...}` onto the record as attributes, so the check is on the
    record itself. Rejecting the whole record — rather than blanking the field — makes the
    offending call site obvious in development instead of silently half-logging.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        return not any(key in record.__dict__ for key in FORBIDDEN_EXTRA)


__all__ = ["FORBIDDEN_EXTRA", "MAX_BREADCRUMB_CHARS", "ScrubFilter", "sentry_before_send"]
