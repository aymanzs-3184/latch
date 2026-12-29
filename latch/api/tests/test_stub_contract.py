"""ObjectStore port + OpenAPI snapshot. Route behaviour is covered by tests/integration."""

import json
from uuid import uuid4

import pytest

from latch import api
from latch.api.openapi import SNAPSHOT, render
from latch.config import Settings
from latch.contracts import PresignedUpload
from latch.contracts.ports import ObjectStore


def test_object_store_satisfies_port():
    store = api.build_object_store(Settings())
    assert isinstance(store, ObjectStore)
    up = store.presign_put("raw/a/b", "application/pdf", 123)
    PresignedUpload.model_validate(up.model_dump())
    assert up.headers["Content-Type"] == "application/pdf"
    assert "raw/a/b" in up.url


def test_openapi_snapshot_in_sync():
    assert SNAPSHOT.read_text(encoding="utf-8") == render(), "run `make api-openapi`"


def test_openapi_has_exactly_the_contract_and_comparison_routes():
    paths = json.loads(render())["paths"]
    got = {(m.upper(), p) for p, ops in paths.items() for m in ops}
    assert got == {
        ("POST", "/v1/comparisons"),
        ("GET", "/v1/comparisons/risk"),
        ("POST", "/v1/documents"),
        ("POST", "/v1/documents/{document_id}/checks"),
        ("DELETE", "/v1/documents/{document_id}"),
        ("GET", "/v1/jobs/{job_id}"),
        ("GET", "/v1/jobs/{job_id}/review"),
        ("POST", "/v1/jobs/{job_id}/answers"),
        ("GET", "/v1/reports/{determination_id}"),
        ("GET", "/healthz"),
    }


@pytest.mark.db
async def test_object_store_roundtrip_against_minio():
    store = api.build_object_store(Settings())
    prefix = f"test/{uuid4()}/"
    await store.put_bytes(prefix + "a.txt", b"hello", "text/plain")
    assert await store.head(prefix + "a.txt") == 5
    assert await store.get_bytes(prefix + "a.txt") == b"hello"
    assert await store.head(prefix + "missing") is None
    assert await store.delete_prefix(prefix) == 1
    assert await store.head(prefix + "a.txt") is None
