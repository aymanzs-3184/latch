"""run_check logs one line per stage (job id, stage, ms), including the stage that fails.

No database: the queue and repo calls are replaced with fakes that always succeed.
"""

import logging
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from latch.contracts import Stage
from latch.db import repo
from latch.jobs import pipeline, queue, stages


async def _ok(*_args: object, **_kw: object) -> bool:
    return True


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    monkeypatch.setattr(queue, "checkpoint", _ok)
    monkeypatch.setattr(queue, "succeed", _ok)
    monkeypatch.setattr(queue, "pause", _ok)
    monkeypatch.setattr(repo, "set_document_meta", _ok)
    job = SimpleNamespace(id=uuid4(), stage=Stage.CLASSIFY)
    doc = SimpleNamespace(document_id=uuid4())
    return SimpleNamespace(job=job, doc=doc, sm=None, worker_id="w1")


def _stages(monkeypatch: pytest.MonkeyPatch, **fns: object) -> None:
    table = dict(pipeline.STAGES)
    for name, fn in fns.items():
        table[Stage(name)] = fn  # type: ignore[assignment]  # test fakes
    monkeypatch.setattr(pipeline, "STAGES", table)


def _lines(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == "latch.jobs.pipeline"]


def _x(r: logging.LogRecord, key: str) -> Any:
    """A field passed through `extra=`."""
    return r.__dict__[key]


def _goes_to(nxt: Stage):
    """A fake stage that just hands over to `nxt`."""

    async def fn(_ctx: object) -> Stage:
        return nxt

    return fn


async def test_each_stage_logged_with_job_stage_and_ms(ctx, monkeypatch, caplog):
    _stages(
        monkeypatch,
        classify=_goes_to(Stage.RULES),
        rules=_goes_to(Stage.REPORT),
        report=_goes_to(Stage.DONE),
    )
    caplog.set_level(logging.INFO)
    await pipeline.run_check(ctx)

    lines = _lines(caplog)
    assert [r.getMessage() for r in lines] == ["stage done"] * 3
    assert [_x(r, "stage") for r in lines] == ["classify", "rules", "report"]
    assert all(_x(r, "job_id") == str(ctx.job.id) for r in lines)
    assert all(isinstance(_x(r, "ms"), int) and _x(r, "ms") >= 0 for r in lines)


async def test_failing_stage_logged_then_reraised(ctx, monkeypatch, caplog):
    async def boom(_ctx: object) -> Stage:
        raise RuntimeError("John Citizen")  # message must not reach the log line

    _stages(monkeypatch, classify=boom)
    caplog.set_level(logging.INFO)
    with pytest.raises(RuntimeError):
        await pipeline.run_check(ctx)

    [line] = _lines(caplog)
    assert line.getMessage() == "stage failed"
    assert (_x(line, "stage"), _x(line, "error")) == ("classify", "RuntimeError")
    assert isinstance(_x(line, "ms"), int)
    assert "John Citizen" not in str(line.__dict__)


async def test_pause_logged_with_timing(ctx, monkeypatch, caplog):
    async def pause(_ctx: object) -> Stage:
        raise stages.Pause

    ctx.job.stage = Stage.GATE
    _stages(monkeypatch, gate=pause)
    caplog.set_level(logging.INFO)
    await pipeline.run_check(ctx)

    [line] = _lines(caplog)
    assert line.getMessage() == "job paused"
    assert _x(line, "stage") == "gate" and isinstance(_x(line, "ms"), int)
