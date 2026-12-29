"""ClaudeCliClient: argv, stdin message shape, result parsing, temperature honesty (no CLI run)."""

import base64
import json
from pathlib import Path
from typing import Any

import pytest

from latch.config import Settings
from latch.config.extraction import ExtractionSettings
from latch.extraction import build_extractor
from latch.extraction.errors import VlmUnavailable
from latch.extraction.extractor import VlmExtractor
from latch.extraction.schema import SCHEMA
from latch.extraction.vlm import ClaudeCliClient, RecordingClient

SETTINGS = ExtractionSettings(
    mode="live", provider="claude-cli", model_id="claude-cli:claude-opus-5-5", temperature=1.0
)
OUT = {"is_residential_rental_agreement": True}


class FakeCli:
    def __init__(self, *events: dict[str, Any], code: int = 0) -> None:
        self.stdout = "\n".join(json.dumps(e) for e in events)
        self.code = code
        self.calls: list[tuple[list[str], str, str]] = []

        self.prompts: list[str] = []

    def __call__(self, argv: list[str], stdin: str, cwd: str) -> tuple[int, str, str]:
        self.calls.append((argv, stdin, cwd))
        # Read now: the file lives in the call's temporary folder, gone once the call returns.
        self.prompts.append(Path(argv[argv.index("--system-prompt-file") + 1]).read_text("utf-8"))
        return self.code, self.stdout, ""


def _result(**kw: Any) -> dict[str, Any]:
    base = {"type": "result", "subtype": "success", "is_error": False, "structured_output": OUT,
            "usage": {"input_tokens": 2, "cache_creation_input_tokens": 5000, "output_tokens": 90},
            "total_cost_usd": 0.04}  # fmt: skip
    return base | kw


async def _call(
    cli: FakeCli, *, temperature: float = 1.0, texts=("PAGE ONE", None)
) -> dict[str, Any]:
    c = ClaudeCliClient(SETTINGS, executable="claude", runner=cli)
    return await c.complete_json(
        images_png=[b"\x89PNG-1", b"\x89PNG-2"],
        page_texts=list(texts),
        prompt="SYSTEM PROMPT",
        schema=SCHEMA,
        temperature=temperature,
        sample_index=0,
        document_sha256="abc",
    )


async def test_request_shape_matches_the_openai_parts():
    cli = FakeCli({"type": "system", "model": "claude-opus-5-5"}, _result())
    assert await _call(cli) == OUT
    argv, stdin, cwd = cli.calls[0]
    assert argv[argv.index("--model") + 1] == "claude-opus-5-5"
    assert argv[argv.index("--tools") + 1] == ""
    assert cli.prompts == ["SYSTEM PROMPT"]
    assert json.loads(argv[argv.index("--json-schema") + 1]) == SCHEMA
    assert {"--no-session-persistence", "--strict-mcp-config"} <= set(argv)
    content = json.loads(stdin)["message"]["content"]
    assert [p["type"] for p in content] == ["text", "image", "text", "text", "image"]
    assert base64.b64decode(content[1]["source"]["data"]) == b"\x89PNG-1"
    assert content[2]["text"] == '<page_text page="1">\nPAGE ONE\n</page_text>'
    assert content[3]["text"] == "Page 2:"  # page 2 is image-only: no text block
    assert cwd  # an empty temporary folder, not the repo


async def test_a_multi_line_prompt_never_goes_on_the_command_line():
    """On Windows `claude` is a .cmd shim, and cmd.exe drops everything after the first
    newline in its arguments: `--json-schema` with it, so the model answered in prose."""
    cli = FakeCli(_result())
    c = ClaudeCliClient(SETTINGS, executable="claude", runner=cli)
    await c.complete_json(images_png=[b"\x89PNG-1"], page_texts=[None],
                          prompt="Line one.\nLine two.", schema=SCHEMA, temperature=1.0,
                          sample_index=0, document_sha256="abc")  # fmt: skip
    argv = cli.calls[0][0]
    assert not any("\n" in a for a in argv)
    assert "--system-prompt" not in argv
    assert cli.prompts == ["Line one.\nLine two."]


async def test_temperature_other_than_the_cli_default_is_refused():
    with pytest.raises(ValueError, match=r"TEMPERATURE=1\.0"):
        await _call(FakeCli(_result()), temperature=0.2)


async def test_api_error_is_transient():
    with pytest.raises(VlmUnavailable):
        await _call(FakeCli(_result(is_error=True, subtype="success", api_error_status=429)))


async def test_no_result_event_is_transient():
    with pytest.raises(VlmUnavailable):
        await _call(FakeCli({"type": "system"}, code=1))


async def test_failed_structured_output_is_an_invalid_sample():
    cli = FakeCli(_result(is_error=True, subtype="error_max_structured_output_retries",
                          structured_output=None))  # fmt: skip
    assert await _call(cli) == {}


def test_model_id_must_name_the_cli_route():
    with pytest.raises(ValueError, match="claude-cli:<model>"):
        ClaudeCliClient(SETTINGS.model_copy(update={"model_id": "claude-opus-5-5"}),
                        executable="claude")  # fmt: skip


def test_factory_builds_it_in_record_mode(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda _name: "claude")
    ex = build_extractor(Settings(extraction=SETTINGS.model_copy(update={"mode": "record"})))
    assert isinstance(ex, VlmExtractor)
    assert isinstance(ex.client, RecordingClient)
    assert isinstance(ex.client.inner, ClaudeCliClient)
    assert ex.client.model_id == "claude-cli:claude-opus-5-5"
