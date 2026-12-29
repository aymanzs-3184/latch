import json
from typing import Any

import pytest

from latch.extraction.errors import CassetteMissing
from latch.extraction.vlm.cassette import (
    RecordingClient,
    ReplayClient,
    cassette_key,
    cassette_path,
)

KW: dict[str, Any] = {
    "images_png": [b"png"],
    "page_texts": [None],
    "prompt": "p",
    "schema": {},
    "temperature": 0.2,
}


class FakeLive:
    model_id = "gpt-test-2025-01-01"

    def __init__(self) -> None:
        self.calls = 0

    async def complete_json(self, **kw):
        self.calls += 1
        return {"sample": kw["sample_index"]}


async def test_record_then_replay(tmp_path):
    live = FakeLive()
    rec = RecordingClient(live, tmp_path, "extract_v1")
    for i in range(3):
        assert await rec.complete_json(**KW, sample_index=i, document_sha256="d1") == {"sample": i}
    assert live.calls == 3

    key = cassette_key("gpt-test-2025-01-01", "extract_v1", "d1", 0.2, 1)
    stored = json.loads(cassette_path(tmp_path, key).read_text())
    assert stored == {
        "model_id": "gpt-test-2025-01-01",
        "prompt_version": "extract_v1",
        "response": {"sample": 1},
    }

    replay = ReplayClient(tmp_path, "gpt-test-2025-01-01", "extract_v1")
    assert await replay.complete_json(**KW, sample_index=2, document_sha256="d1") == {"sample": 2}


async def test_replay_missing_never_falls_through(tmp_path):
    replay = ReplayClient(tmp_path, "gpt-test-2025-01-01", "extract_v1")
    with pytest.raises(CassetteMissing):
        await replay.complete_json(**KW, sample_index=0, document_sha256="unknown")


@pytest.mark.parametrize("cls", ["record", "replay"])
async def test_empty_document_hash_refused(tmp_path, cls):
    c = (
        RecordingClient(FakeLive(), tmp_path, "extract_v1")
        if cls == "record"
        else ReplayClient(tmp_path, "m", "extract_v1")
    )
    with pytest.raises(ValueError, match="sha256"):
        await c.complete_json(**KW, sample_index=0, document_sha256="")


def test_key_depends_on_every_part():
    base = ("m", "extract_v1", "d", 0.2, 0)
    keys = {
        cassette_key(*base),
        cassette_key("m2", *base[1:]),
        cassette_key(base[0], "extract_v2", *base[2:]),
        cassette_key(*base[:2], "d2", *base[3:]),
        cassette_key(*base[:3], 0.3, base[4]),
        cassette_key(*base[:4], 1),
    }
    assert len(keys) == 6
