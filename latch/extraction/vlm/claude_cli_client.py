"""Live client through the Claude Code CLI in print mode (`claude -p`), one process per sample.

For a machine with a Claude login but no API key (IMPLEMENTATION_PHASES P5.2, 2026-10-18), the
same idea as rulegen's route A `ClaudeCliClient`. Each sample is a fresh, non-persisted session
with **no tools**, no MCP servers, the extraction prompt as its whole system prompt and the
extraction schema as its structured output, run from an empty temporary folder so no project
file or memory is read. The page images go in as base64 image blocks over `--input-format
stream-json`, exactly the parts `OpenAIClient` sends.

`model_id` must be `claude-cli:<model>` (e.g. `claude-cli:claude-opus-5-5`): the prefix names
the route in every cassette, the rest is passed to `--model`.

What the CLI cannot do, and how that is kept honest:
- **Temperature.** The CLI has no temperature flag; the model samples at its default, 1.0. The
  cassette key includes the temperature, so this client refuses any other value rather than
  write a cassette that says 0.20 about a 1.0 sample: set `LATCH_EXTRACTION__TEMPERATURE=1.0`.
- **Output cap.** `max_output_tokens` is not applied (no flag); the schema bounds the answer.

Logs model id, latency, token counts and cost only — never prompt, page text, images or
response content.
"""

import asyncio
import base64
import json
import logging
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Final

from latch.config.extraction import ExtractionSettings

from ..errors import VlmUnavailable
from .base import page_text_block

log = logging.getLogger(__name__)

CLI_PREFIX: Final = "claude-cli:"
CLI_TEMPERATURE: Final = 1.0  # the model's default; the CLI cannot change it
TIMEOUT_S: Final = 900

# (argv, stdin, cwd) -> (returncode, stdout, stderr); swapped out in tests.
Runner = Callable[[list[str], str, str], tuple[int, str, str]]


def _run(argv: list[str], stdin: str, cwd: str) -> tuple[int, str, str]:
    done = subprocess.run(  # noqa: S603 — fixed argv, our own prompt
        argv, input=stdin, capture_output=True, text=True, encoding="utf-8",
        cwd=cwd, timeout=TIMEOUT_S, check=False,
    )  # fmt: skip
    return done.returncode, done.stdout, done.stderr


class ClaudeCliClient:
    """Implements VLMClient."""

    def __init__(
        self,
        s: ExtractionSettings,
        *,
        executable: str | None = None,
        runner: Runner | None = None,
    ) -> None:
        if not s.model_id.startswith(CLI_PREFIX) or s.model_id == CLI_PREFIX:
            raise ValueError(
                "LATCH_EXTRACTION__MODEL_ID must be 'claude-cli:<model>' for provider claude-cli"
            )
        found = executable or shutil.which("claude")
        if not found:
            raise ValueError("provider claude-cli needs `claude` on PATH")
        self.model_id = s.model_id
        self._model = s.model_id.removeprefix(CLI_PREFIX)
        self._exe = found
        self._run = runner or _run

    async def complete_json(
        self,
        *,
        images_png: Sequence[bytes],
        page_texts: Sequence[str | None],
        prompt: str,
        schema: dict[str, Any],
        temperature: float,
        sample_index: int,
        document_sha256: str,
    ) -> dict[str, Any]:
        if temperature != CLI_TEMPERATURE:
            raise ValueError(
                f"the claude CLI samples at temperature {CLI_TEMPERATURE}; set "
                f"LATCH_EXTRACTION__TEMPERATURE={CLI_TEMPERATURE} (got {temperature})"
            )
        argv = [
            self._exe, "-p", "--input-format", "stream-json", "--output-format", "stream-json",
            "--verbose", "--model", self._model, "--tools", "", "--no-session-persistence",
            "--strict-mcp-config", "--json-schema", json.dumps(schema),
        ]  # fmt: skip
        message = {"type": "user", "message": {"role": "user",
                   "content": _user_content(images_png, page_texts)}}  # fmt: skip
        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="latch-cli-") as empty:
            prompt_file = write_system_prompt(empty, prompt)
            argv += ["--system-prompt-file", prompt_file]
            code, out, _err = await asyncio.to_thread(
                self._run, argv, json.dumps(message) + "\n", empty
            )
        result = _result_event(out)
        if result is None:
            log.warning("vlm_unavailable", extra={"model_id": self.model_id, "exit": code})
            raise VlmUnavailable(f"{self.model_id}: the CLI gave no result (exit {code})")
        usage = result.get("usage") or {}
        log.info(
            "vlm_call",
            extra={
                "model_id": self.model_id,
                "sample_index": sample_index,
                "latency_ms": round((time.monotonic() - started) * 1000),
                "input_tokens": (usage.get("input_tokens") or 0)
                + (usage.get("cache_creation_input_tokens") or 0)
                + (usage.get("cache_read_input_tokens") or 0),
                "output_tokens": usage.get("output_tokens"),
                "cost_usd": result.get("total_cost_usd"),
            },
        )
        if result.get("api_error_status") is not None:
            # Rate limit, overload, auth: transient, so no cassette is written for it.
            raise VlmUnavailable(f"{self.model_id}: API error {result.get('api_error_status')}")
        if result.get("is_error"):
            return {}  # e.g. no valid structured output: an invalid sample, as the port says
        structured = result.get("structured_output")
        return structured if isinstance(structured, dict) else {}


def write_system_prompt(folder: str, prompt: str) -> str:
    """Write the system prompt to a file in `folder`, for `--system-prompt-file`.

    Not `--system-prompt <text>`: on Windows `claude` is an npm `claude.cmd` shim, and cmd.exe
    cuts its arguments at the first newline, so a multi-line prompt silently lost every flag
    after it, `--json-schema` included, and the model answered in prose (2026-10-20).
    """
    path = Path(folder) / "system-prompt.md"
    path.write_text(prompt, encoding="utf-8")
    return str(path)


def _user_content(
    images_png: Sequence[bytes], page_texts: Sequence[str | None]
) -> list[dict[str, Any]]:
    """The same parts, in the same order, as `OpenAIClient` sends, in Anthropic's block shape."""
    parts: list[dict[str, Any]] = []
    for i, png in enumerate(images_png):
        page_no = i + 1
        parts.append({"type": "text", "text": f"Page {page_no}:"})
        data = base64.b64encode(png).decode("ascii")
        parts.append(
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}}
        )
        text = page_texts[i] if i < len(page_texts) else None
        if text:
            parts.append({"type": "text", "text": page_text_block(page_no, text)})
    return parts


def _result_event(stdout: str) -> dict[str, Any] | None:
    """The stream's final `result` event, or None when the CLI never got that far."""
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and event.get("type") == "result":
            found = event
    return found
