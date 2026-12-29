import json
import logging
from collections.abc import Iterator
from typing import Any

import pytest
import sentry_sdk
from pydantic import SecretStr
from sentry_sdk.transport import Transport

from latch.config import Settings
from latch.config.core import CoreSettings
from latch.jobs.observability import (
    SCRUBBED,
    JsonFormatter,
    configure_logging,
    init_sentry,
    scrub_event,
)

SECRET_TEXT = "John Citizen owes $3,500.00"  # stands in for document text


def _record(**extra: Any) -> logging.LogRecord:
    record = logging.LogRecord(
        "latch.jobs.test", logging.INFO, __file__, 1, "stage done", None, None
    )
    record.__dict__.update(extra)
    return record


def _raised() -> BaseException:
    try:
        raise ValueError(SECRET_TEXT)
    except ValueError as e:
        return e


# --- JSON logs ------------------------------------------------------------------------


def test_json_line_has_message_and_extras():
    out = json.loads(JsonFormatter().format(_record(job_id="j1", stage="extract", ms=42)))
    assert out["msg"] == "stage done"
    assert out["level"] == "INFO"
    assert out["logger"] == "latch.jobs.test"
    assert (out["job_id"], out["stage"], out["ms"]) == ("j1", "extract", 42)
    assert "lineno" not in out and "args" not in out  # LogRecord internals stay out


def test_exception_logged_as_type_and_stack_never_message():
    e = _raised()
    record = _record(job_id="j1")
    record.exc_info = (type(e), e, e.__traceback__)
    line = JsonFormatter().format(record)
    assert SECRET_TEXT not in line
    out = json.loads(line)
    assert out["exc_type"] == "ValueError"
    assert "_raised" in out["stack"]


def test_non_json_extras_become_strings():
    out = json.loads(JsonFormatter().format(_record(ids=("a", "b"))))
    assert out["ids"] == "('a', 'b')"


def test_configure_logging_is_idempotent():
    root = logging.getLogger()
    saved, level = root.handlers[:], root.level
    try:
        configure_logging()
        configure_logging()
        json_handlers = [h for h in root.handlers if isinstance(h.formatter, JsonFormatter)]
        assert len(json_handlers) == 1
    finally:
        root.handlers, root.level = saved, level


def test_configured_handler_drops_content_extras():
    # I-015: privacy's ScrubFilter sits on the handler, so child loggers are covered too.
    root = logging.getLogger()
    saved, level = root.handlers[:], root.level
    try:
        root.handlers = []
        configure_logging()
        (handler,) = root.handlers
        assert handler.filter(_record(job_id="j1"))
        assert not handler.filter(_record(text=SECRET_TEXT))
    finally:
        root.handlers, root.level = saved, level


# --- Sentry scrubbing -----------------------------------------------------------------


def test_scrub_event_keeps_trace_drops_text():
    event: dict[str, Any] = {
        "exception": {
            "values": [
                {
                    "type": "ValidationError",
                    "value": SECRET_TEXT,
                    "stacktrace": {"frames": [{"function": "extract", "vars": {"t": SECRET_TEXT}}]},
                }
            ]
        },
        "logentry": {"message": "failed %s", "params": [SECRET_TEXT], "formatted": SECRET_TEXT},
        "request": {
            "method": "POST",
            "url": "http://api/v1/jobs/1/answers?x=1",
            "data": {"answers": {"rent_amount": "3500.00"}},
            "cookies": {"latch_case": "token"},
            "headers": {"Cookie": "latch_case=token"},
        },
        "breadcrumbs": {"values": [{"data": {"url": "http://minio/raw/x?X-Amz-Signature=abc"}}]},
    }
    out = scrub_event(event)
    dumped = json.dumps(out)
    assert SECRET_TEXT not in dumped
    assert "3500.00" not in dumped and "token" not in dumped and "Signature" not in dumped
    exc = out["exception"]["values"][0]
    assert exc["type"] == "ValidationError" and exc["value"] == SCRUBBED
    assert exc["stacktrace"]["frames"][0]["function"] == "extract"
    assert out["request"] == {"method": "POST", "url": "http://api/v1/jobs/1/answers"}
    assert out["logentry"] == {"message": "failed %s"}


def test_scrub_event_tolerates_a_bare_event():
    assert scrub_event({"message": "hi"}) == {"message": "hi"}


def test_no_dsn_no_sentry():
    assert init_sentry(Settings(core=CoreSettings(sentry_dsn=None))) is False


class _Capture(Transport):
    def __init__(self) -> None:
        super().__init__()
        self.events: list[dict[str, Any]] = []

    def capture_envelope(self, envelope: Any) -> None:
        for item in envelope.items:
            if item.type == "event":
                self.events.append(item.payload.json)


@pytest.fixture
def sentry_capture() -> Iterator[_Capture]:
    s = Settings(core=CoreSettings(sentry_dsn=SecretStr("https://k@o0.ingest.sentry.io/1")))
    assert init_sentry(s)
    capture = _Capture()
    sentry_sdk.get_client().transport = capture
    try:
        yield capture
    finally:
        sentry_sdk.get_client().close()
        sentry_sdk.init()  # back to a client that sends nothing


def test_logged_error_reaches_sentry_without_document_text(sentry_capture: _Capture):
    e = _raised()
    logging.getLogger("latch.jobs.runner").error(
        "job failed", extra={"job_id": "j1", "error": "ValueError"}, exc_info=e
    )
    sentry_sdk.flush()
    assert sentry_capture.events, "the error should have been sent"
    dumped = json.dumps(sentry_capture.events)
    assert SECRET_TEXT not in dumped
    assert "ValueError" in dumped
