"""P5 — scrub: error reports and logs carry no document content."""

from __future__ import annotations

import logging
from typing import Any

import pytest

from latch.privacy.scrub import ScrubFilter, sentry_before_send


def _event() -> dict[str, Any]:
    frame = {"function": "redact", "vars": {"pages": "Renter: Alex Example"}}
    return {
        "request": {
            "url": "https://latch.example/v1/jobs",
            "data": {"answers": "x"},
            "cookies": {"latch_case": "secret"},
            "headers": {"Cookie": "latch_case=s", "User-Agent": "ua"},
        },
        "exception": {"values": [{"type": "ValueError", "stacktrace": {"frames": [frame]}}]},
        "threads": {"values": [{"stacktrace": {"frames": [dict(frame)]}}]},
        "breadcrumbs": {"values": [{"message": "GET /v1/jobs"}, {"message": "x" * 201}]},
    }


class TestSentry:
    def test_request_body_and_cookies_are_dropped(self) -> None:
        out = sentry_before_send(_event(), {})
        assert out is not None
        assert "data" not in out["request"] and "cookies" not in out["request"]
        assert out["request"]["headers"] == {"User-Agent": "ua"}
        assert out["request"]["url"] == "https://latch.example/v1/jobs"

    def test_frame_locals_are_dropped_everywhere(self) -> None:
        out = sentry_before_send(_event(), {})
        assert out is not None
        assert "Alex Example" not in repr(out)
        assert out["exception"]["values"][0]["stacktrace"]["frames"][0]["function"] == "redact"

    def test_long_breadcrumbs_are_dropped_short_ones_kept(self) -> None:
        out = sentry_before_send(_event(), {})
        assert out is not None
        assert out["breadcrumbs"]["values"] == [{"message": "GET /v1/jobs"}]

    def test_an_event_without_those_sections_passes(self) -> None:
        assert sentry_before_send({"message": "hi"}, {}) == {"message": "hi"}


class TestScrubFilter:
    @pytest.mark.parametrize("key", ["text", "body", "words", "value", "values", "content"])
    def test_a_content_bearing_extra_is_rejected(self, key: str) -> None:
        record = logging.LogRecord("t", logging.INFO, __file__, 1, "msg", None, None)
        setattr(record, key, "Renter: Alex Example")
        assert ScrubFilter().filter(record) is False

    def test_ids_and_hashes_pass(self, caplog: pytest.LogCaptureFixture) -> None:
        log = logging.getLogger("latch.privacy.tests.scrub")
        log.addFilter(ScrubFilter())
        try:
            with caplog.at_level(logging.INFO, logger=log.name):
                log.info("purged", extra={"document_id": "abc", "sha256": "f00"})
                log.info("oops", extra={"text": "Renter: Alex Example"})
        finally:
            log.filters.clear()
        assert [r.getMessage() for r in caplog.records] == ["purged"]
