"""ChatClient through the Claude Code CLI in print mode (`claude -p`), for the llm classifier.

For a machine with a Claude login but no API key, the same route extraction's
`ClaudeCliClient` takes: a fresh, non-persisted session with **no tools**, no MCP servers, the
classifier prompt as the whole system prompt and `SCHEMA` as its structured output, run from
an empty temporary folder so no project file or memory is read.

Selected by `LATCH_CLASSIFIER__LLM_MODEL=claude-cli:<model>` (e.g.
`claude-cli:claude-sonnet-5-5`); the prefix stays in the label `model_id` and the cassette
key, the rest is passed to `--model`. The CLI has no temperature flag, so the request's
`temperature: 0` is not applied.

`post` answers in the Chat Completions shape `LlmClassifier` already parses, so the cassettes,
the strict label checks and the keyword fallback are unchanged. Any CLI failure raises
`ValueError`, which the classifier turns into the keyword fallback.

Logs model id, latency and token counts only — never prompt or clause text.
"""

import json
import logging
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

log = logging.getLogger(__name__)

CLI_PREFIX: Final = "claude-cli:"
TIMEOUT_S: Final = 600

# (argv, stdin, cwd) -> (returncode, stdout, stderr); swapped out in tests.
Runner = Callable[[list[str], str, str], tuple[int, str, str]]


def _run(argv: list[str], stdin: str, cwd: str) -> tuple[int, str, str]:
    try:
        done = subprocess.run(  # noqa: S603 — fixed argv, our own prompt
            argv, input=stdin, capture_output=True, text=True, encoding="utf-8",
            cwd=cwd, timeout=TIMEOUT_S, check=False,
        )  # fmt: skip
    except subprocess.TimeoutExpired as e:
        raise ValueError(f"the claude CLI timed out after {TIMEOUT_S}s") from e
    return done.returncode, done.stdout, done.stderr


class ClaudeCliChat:
    """Implements `ChatClient` for a `claude-cli:<model>` model id."""

    def __init__(
        self, model_id: str, *, executable: str | None = None, runner: Runner | None = None
    ) -> None:
        if not model_id.startswith(CLI_PREFIX) or model_id == CLI_PREFIX:
            raise ValueError("the claude CLI classifier needs a 'claude-cli:<model>' model id")
        found = executable or shutil.which("claude")
        if not found:
            raise ValueError("a claude-cli classifier model needs `claude` on PATH")
        self._model = model_id.removeprefix(CLI_PREFIX)
        self._exe = found
        self._run = runner or _run

    def post(self, body: dict[str, Any]) -> dict[str, Any]:
        system = next(m["content"] for m in body["messages"] if m["role"] == "system")
        user = next(m["content"] for m in body["messages"] if m["role"] == "user")
        schema = body["response_format"]["json_schema"]["schema"]
        argv = [
            self._exe, "-p", "--output-format", "json", "--model", self._model,
            "--tools", "", "--no-session-persistence", "--strict-mcp-config",
            "--json-schema", json.dumps(schema),
        ]  # fmt: skip
        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="latch-cli-") as empty:
            # The prompt goes in a file, not `--system-prompt <text>`: on Windows `claude` is an
            # npm `claude.cmd` shim, and cmd.exe cuts its arguments at the first newline, so a
            # multi-line prompt silently lost `--json-schema` and the model answered in prose.
            prompt_file = Path(empty) / "system-prompt.md"
            prompt_file.write_text(system, encoding="utf-8")
            argv += ["--system-prompt-file", str(prompt_file)]
            code, out, _err = self._run(argv, user, empty)
        try:
            result = json.loads(out)
        except json.JSONDecodeError as e:
            raise ValueError(f"the claude CLI gave no result (exit {code})") from e
        if not isinstance(result, dict):
            raise ValueError(f"the claude CLI gave no result (exit {code})")
        usage = result.get("usage") or {}
        input_tokens = sum(
            int(usage.get(k) or 0)
            for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
        )
        log.info(
            "classifier_cli_call",
            extra={
                "model_id": self._model,
                "latency_ms": round((time.monotonic() - started) * 1000),
                "input_tokens": input_tokens,
                "output_tokens": usage.get("output_tokens"),
            },
        )
        if result.get("api_error_status") is not None:
            raise ValueError(f"claude CLI API error {result.get('api_error_status')}")
        structured = result.get("structured_output")
        if result.get("is_error") or not isinstance(structured, dict):
            raise ValueError("the claude CLI returned no structured output")
        return {
            "choices": [{"message": {"content": json.dumps(structured)}, "finish_reason": "stop"}],
            "usage": {
                "prompt_tokens": input_tokens,
                "completion_tokens": int(usage.get("output_tokens") or 0),
            },
        }
