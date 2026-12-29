import json
from typing import Any

import pytest

from latch.extraction.prompts import PROMPTS_DIR, REGISTRY, load_prompt, prompt_sha256
from latch.extraction.schema import SCHEMA, SCHEMAS, VlmLeaseOutput, json_schema


def _objects(node: Any):
    if isinstance(node, dict):
        if node.get("type") == "object":
            yield node
        for v in node.values():
            yield from _objects(v)
    elif isinstance(node, list):
        for v in node:
            yield from _objects(v)


@pytest.mark.parametrize("version", sorted(SCHEMAS))
def test_schema_is_openai_strict_compatible(version: str):
    """Strict Structured Outputs: every property required, no additional properties."""
    schema = json_schema(version)
    objs = list(_objects(schema))
    assert len(objs) >= 2  # top level + RawField
    for o in objs:
        assert o.get("additionalProperties") is False, o.get("title")
        assert set(o["required"]) == set(o["properties"]), o.get("title")
    assert "default" not in json.dumps(schema)


def test_every_registered_prompt_has_a_schema():
    registry = json.loads(REGISTRY.read_text(encoding="utf-8"))
    assert set(registry) == set(SCHEMAS)
    assert json_schema("extract_v1") == SCHEMA


def test_schema_round_trips_a_sample():
    raw = {
        "is_residential_rental_agreement": True,
        "rent_amount": {"as_printed": "$2,686.67", "page": 1},
        "rent_period": "calendar_month",
        "bond_amount": {"as_printed": "$3,500.00", "page": 1},
        "agreement_date": {"as_printed": "1 March 2024", "page": 1},
        "start_date": {"as_printed": "15/03/2024", "page": 1},
        "end_date": {"as_printed": None, "page": None},
    }
    assert VlmLeaseOutput.model_validate(raw).model_dump() == raw


def test_prompts_immutable():
    """A released prompt's bytes never change. Edit → new file + registry entry."""
    registry = json.loads(REGISTRY.read_text(encoding="utf-8"))
    assert registry
    for version, sha in registry.items():
        text = (PROMPTS_DIR / f"{version}.md").read_text(encoding="utf-8")
        assert prompt_sha256(text) == sha, f"{version} changed after release"


def test_load_prompt():
    assert "copy values exactly as printed" in load_prompt("extract_v1")
    assert "other_security_amounts" in load_prompt("extract_v2")
    with pytest.raises(KeyError):
        load_prompt("extract_v999")
