"""Versioned extraction prompts. A released prompt is immutable: a change is a new file, a
new `registry.json` entry, a `settings.extraction.prompt_version` bump and a full eval run."""

import hashlib
import json
from functools import cache
from pathlib import Path
from typing import Final

PROMPTS_DIR: Final = Path(__file__).parent
REGISTRY: Final = PROMPTS_DIR / "registry.json"


def prompt_sha256(text: str) -> str:
    """Hash with line endings normalised, so a CRLF checkout on Windows hashes the same."""
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


@cache
def load_prompt(version: str) -> str:
    """The prompt text for `version`. Raises if unregistered or its hash has changed."""
    registry: dict[str, str] = json.loads(REGISTRY.read_text(encoding="utf-8"))
    if version not in registry:
        raise KeyError(f"prompt {version!r} not in registry.json")
    text = (PROMPTS_DIR / f"{version}.md").read_text(encoding="utf-8").replace("\r\n", "\n")
    if prompt_sha256(text) != registry[version]:
        raise RuntimeError(f"prompt {version!r} changed after release; add a new version")
    return text
