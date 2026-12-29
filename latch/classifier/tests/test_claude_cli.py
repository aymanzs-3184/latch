"""The claude-cli route for the llm classifier: argv, response shape, fallback, factory."""

import json
from pathlib import Path

import pytest

from latch.classifier import build_classifier
from latch.classifier.claude_cli import ClaudeCliChat
from latch.classifier.llm import SCHEMA, LlmClassifier
from latch.classifier.tests.test_llm import GOOD, _clauses
from latch.config import Settings


class FakeRunner:
    def __init__(self, stdout: str, code: int = 0) -> None:
        self.stdout, self.code = stdout, code
        self.calls: list[tuple[list[str], str, str]] = []

        self.prompts: list[str] = []

    def __call__(self, argv: list[str], stdin: str, cwd: str) -> tuple[int, str, str]:
        self.calls.append((argv, stdin, cwd))
        # Read now: the file lives in the call's temporary folder, gone once the call returns.
        self.prompts.append(Path(argv[argv.index("--system-prompt-file") + 1]).read_text("utf-8"))
        return self.code, self.stdout, ""


def _result(**over: object) -> str:
    usage = {"input_tokens": 10, "cache_read_input_tokens": 5, "output_tokens": 7}
    event = {"type": "result", "is_error": False, "structured_output": {"labels": GOOD}}
    event["usage"] = usage
    event.update(over)
    return json.dumps(event)


def _chat(runner: FakeRunner) -> ClaudeCliChat:
    return ClaudeCliChat("claude-cli:claude-sonnet-5-5", executable="claude", runner=runner)


def test_labels_come_from_the_structured_output_with_no_tools():
    runner = FakeRunner(_result())
    clf = LlmClassifier(_chat(runner), model="claude-cli:claude-sonnet-5-5")
    labels = clf.classify(_clauses())
    assert all(lb.model_id == "llm-claude-cli:claude-sonnet-5-5@classify_v2" for lb in labels)
    argv, stdin, _cwd = runner.calls[0]
    assert argv[argv.index("--model") + 1] == "claude-sonnet-5-5"
    assert argv[argv.index("--tools") + 1] == ""
    assert json.loads(argv[argv.index("--json-schema") + 1]) == SCHEMA
    assert "--no-session-persistence" in argv and "--strict-mcp-config" in argv
    assert stdin.startswith("Clauses:\n")
    # The multi-line prompt goes in a file: on Windows cmd.exe (the `claude.cmd` shim) cuts
    # arguments at the first newline, which dropped `--json-schema`.
    assert not any("\n" in a for a in argv)
    assert "--system-prompt" not in argv
    assert "\n" in runner.prompts[0]
    assert clf.usage == {"calls": 1, "input_tokens": 15, "output_tokens": 7}


@pytest.mark.parametrize(
    "stdout",
    [
        "",
        "not json",
        _result(is_error=True),
        _result(structured_output=None),
        _result(api_error_status=429),
    ],
)
def test_any_cli_failure_falls_back_to_keywords(stdout):
    clf = LlmClassifier(_chat(FakeRunner(stdout, code=1)), model="claude-cli:claude-sonnet-5-5")
    assert all(lb.model_id.startswith("keywords-") for lb in clf.classify(_clauses()))


def test_a_bare_model_id_is_refused():
    with pytest.raises(ValueError, match="claude-cli:<model>"):
        ClaudeCliChat("claude-sonnet-5-5", executable="claude")


def test_factory_picks_the_cli_from_the_extraction_model(monkeypatch):
    monkeypatch.setattr("latch.classifier.claude_cli.shutil.which", lambda _: "claude")
    s = Settings(
        _env_file=None,
        classifier={"mode": "llm"},
        extraction={"provider": "claude-cli", "model_id": "claude-cli:claude-sonnet-5-5"},
    )
    clf = build_classifier(s)
    assert isinstance(clf, LlmClassifier) and isinstance(clf.client, ClaudeCliChat)
    replay_only = s.classifier.model_copy(update={"llm_offline": True})
    offline = s.model_copy(update={"classifier": replay_only})
    replayed = build_classifier(offline)
    assert isinstance(replayed, LlmClassifier) and replayed.client is None
