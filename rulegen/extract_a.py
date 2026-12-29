"""Stage 5, route A — ask a Claude model to fill the value slots for one interval.

Spec: `docs/plans/rule_authoring.md` §3 stage 5. Three samples per interval, majority vote per
value, every response cached in a cassette so a re-run is offline and byte-identical (V13).

## The two clients

`extract_a` never calls a model directly. It asks a `Client` for `n` samples, and there are two:

- `AnthropicClient` — the real API, through the official `anthropic` SDK, with the model pinned
  in `MODEL_ROUTE_A`. Used when a credential is available.
- `OpenAIClient` — the same job through OpenAI's Chat Completions with strict Structured
  Outputs, pinned in `MODEL_ROUTE_A_OPENAI` (D18: the team's key is OpenAI). Chosen with
  `LATCH_RULEGEN_ROUTE_A_PROVIDER=openai`; the default provider stays Anthropic.
- `SessionClient` — replay only. It serves cassettes and **raises** when one is missing,
  naming the file to write. This is the "urgent shortcut" §3 stage 5 allows: route A is run as
  a Claude Code session, which writes the cassettes by reading the same section texts the API
  would have been sent.

Both go through the same cassette store, the same schema and the same checks, so the pack does
not know or care which produced it. What it *does* record, in every cassette and every evidence
file, is the `model` string — `claude-opus-5-5` for the API, `claude-code-session:<model>` for
the session route. A cassette never claims to be something it is not.

## Two deviations from the plan, both forced by the current API

1. **No `temperature`.** §3 stage 5 says "three samples (temperature ~ 0.3)". Current Claude
   models reject `temperature` outright (HTTP 400); depth is controlled by
   `output_config.effort` instead. The three samples therefore measure the model's own
   sampling variation at a pinned effort rather than variation induced by a temperature. V4
   still does what it is for — catching a reading that is not stable — but it is a weaker
   signal than a deliberately warmed sample would be, and `independence.md` in the evidence
   file says so.
2. **Structured outputs, not a tool call.** The schema is enforced with
   `output_config.format`, because forced tool use (`tool_choice: any`) is rejected on current
   models.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Protocol

from pydantic import ValidationError

from rulegen.corpus import Corpus, Section
from rulegen.discover import RuleTargetSpec
from rulegen.intervals import Interval
from rulegen.schema import ParamValue, RouteResult, RuleExtraction

log = logging.getLogger(__name__)

ROOT: Final = Path(__file__).resolve().parent.parent

# The model route A is pinned to. Changing it changes every cassette key, so the pack is
# regenerated from scratch — which is the point: a different model is different evidence.
MODEL_ROUTE_A: Final = "claude-opus-5-5"
# A cheaper pin for a bulk re-run; not the default, and recorded when used.
MODEL_ROUTE_A_CHEAP: Final = "claude-sonnet-5-5"
# Route A on OpenAI (D18). A dated snapshot, never an alias, for the same reason as above.
MODEL_ROUTE_A_OPENAI: Final = "gpt-5.5-2026-04-23"

# Which company answers route A: "anthropic" (default) or "openai".
PROVIDER_ENV: Final = "LATCH_RULEGEN_ROUTE_A_PROVIDER"
PROVIDERS: Final = ("anthropic", "openai", "claude-cli")
# How a reading through the `claude` CLI names itself (ClaudeCliClient).
CLI_PREFIX: Final = "claude-cli:"
# The model a replay (no key) looks for in the cassettes. Unset: the session-route name. Set it
# to the model the committed cassettes were recorded with (e.g. gpt-5.5-2026-04-23) to rebuild
# the pack offline from them.
REPLAY_MODEL_ENV: Final = "LATCH_RULEGEN_REPLAY_MODEL"
# An OpenAI-compatible server other than OpenAI (an Ollama or vLLM server on Google Colab, see
# docs/notes/colab-model-server.md): its model id and base URL. The model id is recorded in every
# cassette, so a reading by an open model never passes for one by GPT.
ROUTE_A_MODEL_ENV: Final = "LATCH_RULEGEN_ROUTE_A_MODEL"
ROUTE_A_BASE_URL_ENV: Final = "LATCH_RULEGEN_ROUTE_A_BASE_URL"
ROUTE_A_API_KEY_ENV: Final = "LATCH_RULEGEN_ROUTE_A_API_KEY"

PROMPT_VERSION: Final = "route_a_v1"
PROMPT_PATH: Final = ROOT / "rulegen" / "prompts" / f"{PROMPT_VERSION}.md"

SAMPLES: Final = 3
OPEN_MODEL_TEMPERATURE: Final = 0.3
EFFORT: Final = "high"
MAX_TOKENS: Final = 16000

# Plain-language descriptions of each rule's shape. The model is given one of these, never the
# template, so it cannot copy a value out of the shape it is supposed to be reading from the
# Act. Kept here rather than in targets.yaml because they are prompt text, and prompt text is
# versioned with the prompt.
RULE_DESCRIPTIONS: Final[Mapping[str, str]] = {
    "vic.bond.maximum": (
        "A bond may not exceed a set number of months' rent, unless the weekly rent exceeds "
        "a threshold amount, in which case the limit does not apply."
    ),
    "vic.rent_increase.notice_period": (
        "A rental provider must give the renter at least a minimum number of days' notice "
        "before a rent increase takes effect."
    ),
    "vic.rent_increase.frequency": (
        "Rent may not be increased more often than once in a minimum number of months."
    ),
    "vic.bond.lodgement": (
        "A rental provider who receives a bond must pay it to the Residential Tenancies Bond "
        "Authority within a maximum number of business days."
    ),
    # D32 (2026-10-21): rules on what the lease's own terms say.
    "vic.rent.advance": (
        "A rental provider may not require rent more than a set number of months in advance, "
        "unless the weekly rent exceeds a threshold amount; where rent is payable weekly or more "
        "often, not more than a set number of weeks in advance."
    ),
    "vic.rent_increase.term_frequency": (
        "Rent may not be increased more often than once in a minimum number of months."
    ),
    "vic.rent_increase.term_notice": (
        "A rental provider must give the renter at least a minimum number of days' notice "
        "before a rent increase takes effect."
    ),
}


class ExtractionError(Exception):
    """Route A could not produce a usable reading."""


class MissingCassette(ExtractionError):
    """No recorded response for this request, and no client that could produce one."""


# ---- the request ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Request:
    """Everything one sample is asked. The cassette key is a hash of exactly this."""

    rule_id: str
    interval_id: str
    description: str
    params: tuple[tuple[str, str], ...]  # (name, unit), in targets.yaml order
    sections: tuple[Section, ...]  # in (act_id, section_id) order
    start: str  # the interval's first day, ISO — context only, never a value source
    end: str | None

    def prompt(self) -> str:
        """The user message: the rule's shape, the interval, and the full text of each source."""
        lines = [
            f"rule: {self.rule_id}",
            f"description: {self.description}",
            f"interval: {self.start} to {self.end or 'still in force'} (end exclusive)",
            "",
            "params to fill:",
        ]
        lines += [f"  - {name} (unit: {unit})" for name, unit in self.params]
        lines += ["", "sections (the only text you may quote):", ""]
        for section in self.sections:
            lines += [
                f"[{section.act_id} s{section.section_id} v{section.version_label}]",
                f"{section.heading}",
                section.body,
                "",
            ]
        return "\n".join(lines)

    def key(self, *, model: str, prompt_sha: str, sample_ix: int) -> str:
        """`sha256(model, prompt version, input texts, sample index)` — §3 stage 5.

        The section **text** is hashed, not its id, so re-running after a corpus fix produces a
        new key rather than silently reusing a reading of the old wording.
        """
        digest = hashlib.sha256()
        for part in (
            model,
            PROMPT_VERSION,
            prompt_sha,
            self.rule_id,
            self.interval_id,
            json.dumps(self.params, sort_keys=True),
            self.prompt(),
            str(sample_ix),
        ):
            digest.update(part.encode("utf-8"))
            digest.update(b"\0")
        return digest.hexdigest()

    def section_index(self) -> list[dict[str, str]]:
        """What the cassette records about its input: labels and shas, never the full text."""
        return [
            {"label": s.label, "text_sha": s.text_sha, "heading": s.heading} for s in self.sections
        ]


def build_request(spec: RuleTargetSpec, interval: Interval, corpus: Corpus) -> Request:
    """The request for one rule over one interval, with the text as it stood at `interval.start`."""
    sections: list[Section] = []
    for target in interval.targets:
        section = corpus.section_on(target.act_id, target.section_id, interval.start)
        if section is None:
            raise ExtractionError(
                f"{interval.interval_id}: {target.act_id} s{target.section_id} has no text at "
                f"{interval.start}, but discovery found it — the corpus changed under us"
            )
        sections.append(section)
    description = RULE_DESCRIPTIONS.get(spec.rule_id)
    if description is None:
        raise ExtractionError(f"no plain description for {spec.rule_id}; add one to extract_a")
    return Request(
        rule_id=spec.rule_id,
        interval_id=interval.interval_id,
        description=description,
        params=tuple((p.name, p.unit) for p in spec.params_for(interval.targets)),
        sections=tuple(sections),
        start=interval.start.isoformat(),
        end=interval.end.isoformat() if interval.end else None,
    )


# ---- cassettes -----------------------------------------------------------------------


def prompt_sha(path: Path = PROMPT_PATH) -> str:
    """sha256 of the prompt file, LF-normalised. Part of every cassette key."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


class Cassettes:
    """Recorded model responses, one tiny JSON file each, committed to the repo."""

    def __init__(self, directory: Path) -> None:
        self._dir = directory

    def path(self, key: str) -> Path:
        return self._dir / f"{key[:16]}.json"

    def read(self, key: str) -> RuleExtraction | None:
        path = self.path(key)
        if not path.is_file():
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("key") != key:
            log.warning("%s holds a different key; ignoring it", path.name)
            return None
        try:
            return RuleExtraction.model_validate(payload["response"])
        except ValidationError as e:
            raise ExtractionError(
                f"{path.name}: recorded response is not a RuleExtraction: {e}"
            ) from e

    def write(
        self,
        key: str,
        *,
        request: Request,
        model: str,
        sample_ix: int,
        response: RuleExtraction,
    ) -> Path:
        self._dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "key": key,
            "model": model,
            "prompt_version": PROMPT_VERSION,
            "prompt_sha256": prompt_sha(),
            "sample_ix": sample_ix,
            "recorded_at": datetime.now(tz=UTC).date().isoformat(),
            "request": {
                "rule_id": request.rule_id,
                "interval_id": request.interval_id,
                "params": [list(p) for p in request.params],
                "sections": request.section_index(),
            },
            "response": response.model_dump(mode="json"),
        }
        path = self.path(key)
        with path.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=1, sort_keys=True)
            handle.write("\n")
        return path


# ---- clients -------------------------------------------------------------------------


class Client(Protocol):
    """Something that can answer a `Request`. Implementations must not mutate the request."""

    model: str

    def sample(self, request: Request, sample_ix: int) -> RuleExtraction: ...


class SessionClient:
    """Replay-only client for the Claude Code session route (§3 stage 5, "urgent shortcut").

    It serves nothing it was not given. A missing cassette raises `MissingCassette` with the
    exact path and the full prompt, which is what the session needs in order to write it.

    `fallbacks` are further models to replay from, in order (`LATCH_RULEGEN_REPLAY_MODEL` may
    list several, comma-separated): a request is answered by the first model holding its
    sample-0 cassette, and **every** sample of that request comes from that one model, so a vote
    never mixes readers. `model_for` names the model that answered, which is what the evidence
    records (a GPT reading never passes for an open model's, or the reverse).
    """

    def __init__(self, cassettes: Cassettes, *, model: str, fallbacks: Sequence[str] = ()) -> None:
        self._cassettes = cassettes
        self.model = model
        self.models: tuple[str, ...] = tuple(dict.fromkeys((model, *fallbacks)))

    def model_for(self, request: Request) -> str:
        """The first model with a recorded sample 0 for `request`; else the primary model."""
        for model in self.models:
            key = request.key(model=model, prompt_sha=prompt_sha(), sample_ix=0)
            if self._cassettes.read(key) is not None:
                return model
        return self.model

    def sample(self, request: Request, sample_ix: int) -> RuleExtraction:
        model = self.model_for(request)
        key = request.key(model=model, prompt_sha=prompt_sha(), sample_ix=sample_ix)
        found = self._cassettes.read(key)
        if found is None:
            tried = f" (also tried {', '.join(self.models[1:])})" if len(self.models) > 1 else ""
            raise MissingCassette(
                f"no cassette for {request.rule_id} {request.interval_id} sample {sample_ix}\n"
                f"  write: {self._cassettes.path(key)}\n"
                f"  key:   {key}\n"
                f"  model: {model}{tried}"
            )
        return found

    def record(self, request: Request, sample_ix: int, response: RuleExtraction) -> Path:
        """Write one cassette from a reading made in-session."""
        key = request.key(model=self.model, prompt_sha=prompt_sha(), sample_ix=sample_ix)
        return self._cassettes.write(
            key, request=request, model=self.model, sample_ix=sample_ix, response=response
        )


class AnthropicClient:
    """The real API, through the official SDK, with structured outputs.

    Written for the API as it is in October 2026: `temperature` is rejected on current models,
    forced tool use is rejected, and the schema is enforced through `output_config.format`.
    """

    def __init__(self, *, model: str = MODEL_ROUTE_A, system: str | None = None) -> None:
        try:
            # Imported here rather than at module scope: `anthropic` is an optional
            # dependency of an offline build tool, and `rulegen compile` / `verify` must
            # work without it installed.
            import anthropic  # noqa: PLC0415 - optional dependency, see above
        except ImportError as e:  # pragma: no cover — depends on the optional dependency
            raise ExtractionError(
                "route A needs the `anthropic` package: uv sync --group extraction"
            ) from e
        self.model = model
        self._system = system if system is not None else PROMPT_PATH.read_text(encoding="utf-8")
        # A bare constructor also picks up ANTHROPIC_AUTH_TOKEN and an `ant auth login`
        # profile, so absence of ANTHROPIC_API_KEY is not absence of a credential.
        self._client = anthropic.Anthropic()

    def sample(self, request: Request, sample_ix: int) -> RuleExtraction:
        # The SDK types `output_config.format` as a JSON-schema dict; passing a Pydantic model
        # is the documented way to use `messages.parse`, which then returns a validated
        # RuleExtraction. Built as Any so the model class survives the call.
        output_config: Any = {"effort": EFFORT, "format": RuleExtraction}
        response = self._client.messages.parse(
            model=self.model,
            max_tokens=MAX_TOKENS,
            system=self._system,
            # The SDK types `format` as a JSON-schema param; a Pydantic model is the
            # documented way to pass it and `parse` returns a validated RuleExtraction.
            output_config=output_config,
            messages=[{"role": "user", "content": request.prompt()}],
        )
        if response.stop_reason == "refusal":  # pragma: no cover — safety classifier
            raise ExtractionError(
                f"{request.interval_id} sample {sample_ix}: the model declined "
                f"({response.stop_details.category if response.stop_details else 'no category'})"
            )
        parsed = response.parsed_output
        if parsed is None:  # pragma: no cover — only on a truncated response
            raise ExtractionError(
                f"{request.interval_id} sample {sample_ix}: no parsed output "
                f"(stop_reason={response.stop_reason})"
            )
        return parsed


class OpenAIClient:
    """Route A through OpenAI: Chat Completions with strict Structured Outputs (D18).

    The prompt and schema are the ones `AnthropicClient` sends, so the cassettes have the same
    shape; only the recorded `model` differs. Like current Claude models, OpenAI's reasoning
    models take no `temperature`; depth is `reasoning_effort` at the same `EFFORT`.
    """

    def __init__(self, *, model: str = MODEL_ROUTE_A_OPENAI, system: str | None = None) -> None:
        try:
            # Optional dependency of an offline build tool, as for `anthropic` above.
            import openai  # noqa: PLC0415 - optional dependency, see AnthropicClient
        except ImportError as e:  # pragma: no cover — depends on the optional dependency
            raise ExtractionError(
                "route A on OpenAI needs the `openai` package: uv sync --group rulegen"
            ) from e
        self.model = model
        self._system = system if system is not None else PROMPT_PATH.read_text(encoding="utf-8")
        base_url = os.environ.get(ROUTE_A_BASE_URL_ENV)
        if base_url:
            # An OpenAI-compatible open-model server (Colab). It needs some key string even
            # when it checks none; reasoning_effort is an OpenAI-only parameter.
            self._client = openai.OpenAI(
                base_url=base_url, api_key=os.environ.get(ROUTE_A_API_KEY_ENV) or "unused"
            )
            self._extra: dict[str, Any] = {}
        else:
            self._client = openai.OpenAI()  # reads OPENAI_API_KEY
            self._extra = {"reasoning_effort": EFFORT}
        self._open_model = bool(base_url)

    def sample(self, request: Request, sample_ix: int) -> RuleExtraction:
        if self._open_model:
            return self._sample_open(request, sample_ix)
        completion = self._client.chat.completions.parse(
            model=self.model,
            max_completion_tokens=MAX_TOKENS,
            **self._extra,
            response_format=RuleExtraction,
            messages=[
                {"role": "system", "content": self._system},
                {"role": "user", "content": request.prompt()},
            ],
        )
        if completion.usage is not None:
            log.info(
                "route A %s sample %d: %d in / %d out tokens",
                request.rule_id,
                sample_ix,
                completion.usage.prompt_tokens,
                completion.usage.completion_tokens,
            )
        message = completion.choices[0].message
        if message.refusal:  # pragma: no cover — safety system
            raise ExtractionError(f"{request.interval_id} sample {sample_ix}: the model declined")
        if message.parsed is None:  # pragma: no cover — only on a truncated response
            raise ExtractionError(
                f"{request.interval_id} sample {sample_ix}: no parsed output "
                f"(finish_reason={completion.choices[0].finish_reason})"
            )
        return message.parsed

    def _sample_open(self, request: Request, sample_ix: int) -> RuleExtraction:
        """An open model behind an OpenAI-compatible server (Ollama, vLLM).

        Same schema, sent as a JSON-schema response format, but parsed here rather than by
        the SDK, because small open models write a value as printed ("$350.00") where the
        schema wants the plain number: `normalise_values` removes only the currency sign,
        spaces and thousands commas, and says so in `notes`. Anything else invalid is an
        `ExtractionError`, never a guess.
        """
        completion = self._client.chat.completions.create(
            model=self.model,
            max_completion_tokens=MAX_TOKENS,
            # §3 stage 5's "three samples (temperature ~ 0.3)": open models accept it, where
            # current GPT and Claude models reject a temperature (see the module docstring).
            temperature=OPEN_MODEL_TEMPERATURE,
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": "RuleExtraction",
                    "schema": RuleExtraction.model_json_schema(),
                },
            },
            messages=[
                {"role": "system", "content": self._system},
                {"role": "user", "content": request.prompt()},
            ],
        )
        if completion.usage is not None:
            log.info(
                "route A %s sample %d: %d in / %d out tokens",
                request.rule_id,
                sample_ix,
                completion.usage.prompt_tokens,
                completion.usage.completion_tokens,
            )
        content = completion.choices[0].message.content or ""
        try:
            raw = json.loads(content)
        except json.JSONDecodeError as e:
            raise ExtractionError(
                f"{request.interval_id} sample {sample_ix}: not JSON ({e.msg})"
            ) from e
        try:
            return RuleExtraction.model_validate(normalise_values(raw))
        except ValidationError as e:
            raise ExtractionError(
                f"{request.interval_id} sample {sample_ix}: invalid reading: {e.errors()[:3]}"
            ) from e


_PRINTED_NUMBER: Final = re.compile(r"^\$?\s*[0-9][0-9,]*(\.[0-9]+)?$")


def normalise_values(raw: Any) -> Any:  # noqa: ANN401 — the model's JSON, whatever its shape
    """Turn a value written as printed ("$350.00", "$1,000") into the plain number the schema
    wants ("350.00", "1000"), noting each change in `notes`. Formatting only: no unit, word
    or calculation is ever removed or done, so "350 per week" or "one month" stay invalid."""
    if not isinstance(raw, dict) or not isinstance(raw.get("params"), list):
        return raw
    changed: list[str] = []
    params = []
    for param in raw["params"]:
        value = param.get("value") if isinstance(param, dict) else None
        if isinstance(value, str) and _PRINTED_NUMBER.match(value.strip()):
            plain = value.strip().lstrip("$").strip().replace(",", "")
            if plain != value:
                changed.append(f"{param.get('name')}: {value!r} -> {plain!r}")
                params.append({**param, "value": plain})
                continue
        params.append(param)
    if not changed:
        return raw
    note = "value written as printed, normalised: " + "; ".join(changed)
    notes = str(raw.get("notes") or "")
    return {**raw, "params": params, "notes": f"{notes}; {note}" if notes else note}


class ClaudeCliClient:
    """Route A through the Claude Code CLI in print mode (`claude -p`), one process per sample.

    Each sample is a fresh, non-persisted session with **no tools**, no MCP servers, the route A
    prompt as its whole system prompt and `RuleExtraction`'s JSON schema as its structured
    output, run from an empty temporary folder so no project file or memory is read. That makes
    it the same evidence as an API call with a pinned model and fixed prompt (three samples, not
    the session route's one reading), and it is recorded as such: `claude-cli:<model>`.
    Added 2026-10-17 (P5.1) for a machine with a Claude login but no API key.
    """

    def __init__(
        self,
        *,
        model: str = MODEL_ROUTE_A,
        executable: str | None = None,
        system: str | None = None,
    ) -> None:
        found = executable or shutil.which("claude")
        if not found:
            raise ExtractionError("route A via the CLI needs `claude` on PATH")
        self._exe = found
        self._model = model
        self.model = f"{CLI_PREFIX}{model}"
        self._system = system if system is not None else PROMPT_PATH.read_text(encoding="utf-8")

    def sample(self, request: Request, sample_ix: int) -> RuleExtraction:
        import subprocess  # noqa: PLC0415
        import tempfile  # noqa: PLC0415

        argv = [
            self._exe, "-p", "--output-format", "json", "--model", self._model,
            "--tools", "", "--no-session-persistence", "--strict-mcp-config",
            "--json-schema", json.dumps(RuleExtraction.model_json_schema()),
        ]  # fmt: skip
        with tempfile.TemporaryDirectory(prefix="rulegen-cli-") as empty:
            # The prompt goes in a file, not `--system-prompt <text>`: on Windows `claude` is an
            # npm `claude.cmd` shim and cmd.exe cuts its arguments at the first newline, so a
            # multi-line prompt silently lost `--json-schema` (as in latch/extraction, 2026-10-20).
            prompt_file = Path(empty) / "system-prompt.md"
            prompt_file.write_text(self._system, encoding="utf-8")
            argv += ["--system-prompt-file", str(prompt_file)]
            done = subprocess.run(  # noqa: S603 — fixed argv, our own prompt
                argv, input=request.prompt(), capture_output=True, text=True,
                encoding="utf-8", cwd=empty, timeout=900, check=False,
            )  # fmt: skip
        try:
            payload = json.loads(done.stdout)
        except json.JSONDecodeError as e:
            raise ExtractionError(
                f"{request.interval_id} sample {sample_ix}: the CLI returned no JSON "
                f"(exit {done.returncode}): {done.stderr[-300:]}"
            ) from e
        if payload.get("is_error") or payload.get("structured_output") is None:
            raise ExtractionError(
                f"{request.interval_id} sample {sample_ix}: no structured output "
                f"({payload.get('subtype')}, {payload.get('api_error_status')})"
            )
        log.info(
            "route A %s sample %d via CLI: %s",
            request.rule_id, sample_ix, payload.get("usage", {}).get("output_tokens"),
        )  # fmt: skip
        try:
            return RuleExtraction.model_validate(normalise_values(payload["structured_output"]))
        except ValidationError as e:
            raise ExtractionError(
                f"{request.interval_id} sample {sample_ix}: invalid reading: {e.errors()[:3]}"
            ) from e


class RecordingClient:
    """A live client behind the cassette store: replay a recorded answer, else call and record.

    Each answer is written the moment it arrives, so a run that dies part-way (a lost
    connection, an exhausted credit balance) resumes from where it stopped instead of paying
    for every answer again, and a finished run is offline and free to repeat (V13).
    """

    def __init__(self, inner: Client, cassettes: Cassettes) -> None:
        self._inner = inner
        self._cassettes = cassettes
        self.model = inner.model

    def sample(self, request: Request, sample_ix: int) -> RuleExtraction:
        key = request.key(model=self.model, prompt_sha=prompt_sha(), sample_ix=sample_ix)
        found = self._cassettes.read(key)
        if found is not None:
            return found
        response = self._inner.sample(request, sample_ix)
        self._cassettes.write(
            key, request=request, model=self.model, sample_ix=sample_ix, response=response
        )
        return response


def provider() -> str:
    """Route A's provider from `LATCH_RULEGEN_ROUTE_A_PROVIDER`; "anthropic" when unset."""
    chosen = os.environ.get(PROVIDER_ENV, "anthropic").strip().lower()
    if chosen not in PROVIDERS:
        raise ExtractionError(f"{PROVIDER_ENV} must be one of {PROVIDERS}, not {chosen!r}")
    return chosen


# Open-weight model families and the organisation that trained them, so that two readers from
# one family (say qwen2.5:7b and qwen2.5:14b) count as ONE company for V5, as two GPTs would.
_OPEN_VENDORS: Final = (
    (("qwen", "alibaba"), "alibaba"),
    (("gemma",), "google"),
    (("phi",), "microsoft"),
    (("llama", "meta-llama"), "meta"),
    (("mistral", "mixtral", "ministral"), "mistral"),
    (("deepseek",), "deepseek"),
    (("granite",), "ibm"),
)


def company(model: str) -> str:
    """Which company a recorded model string belongs to. Routes A and B must differ (V5)."""
    name = model.removeprefix("claude-code-session:").lower()
    if name.startswith("claude"):
        return "anthropic"
    if name.startswith(("gpt", "o1", "o3", "o4", "openai/")):
        return "openai"
    if name.startswith(("gemini", "google/")):
        return "google"
    family = name.rsplit("/", 1)[-1]  # "Qwen/Qwen2.5-7B-Instruct" -> "qwen2.5-7b-instruct"
    for prefixes, vendor in _OPEN_VENDORS:
        if family.startswith(prefixes) or name.startswith(prefixes):
            return vendor
    return name


def build_client(cassettes: Cassettes, *, mode: str, model: str | None = None) -> Client:  # noqa: PLR0911 — one return per provider and mode
    """The client for `mode`: "session" (replay cassettes) or "api" (call the model).

    "auto" uses the API when a credential looks present and falls back to replay, which is what
    `python -m rulegen extract` does by default — so the same command works before and after a
    key arrives, and says in the log which route it took.
    """
    replay_models = replay_list()
    replay = replay_models[0] if replay_models else None
    fallbacks = replay_models[1:]
    if mode == "session":
        return SessionClient(
            cassettes, model=model or replay or session_model(), fallbacks=fallbacks
        )
    if mode not in ("api", "auto"):
        raise ExtractionError(f"unknown extraction mode: {mode!r}")
    if provider() == "claude-cli":
        chosen = model or os.environ.get(ROUTE_A_MODEL_ENV) or MODEL_ROUTE_A
        if mode == "api" or shutil.which("claude"):
            log.info("route A: calling %s through the claude CLI", chosen)
            return RecordingClient(ClaudeCliClient(model=chosen), cassettes)
        return SessionClient(
            cassettes, model=model or replay or session_model(), fallbacks=fallbacks
        )
    if provider() == "openai":
        chosen = model or os.environ.get(ROUTE_A_MODEL_ENV) or MODEL_ROUTE_A_OPENAI
        live = (
            mode == "api"
            or os.environ.get("OPENAI_API_KEY")
            or os.environ.get(ROUTE_A_BASE_URL_ENV)
        )
        if live:
            log.info("route A: calling %s", chosen)
            return RecordingClient(OpenAIClient(model=chosen), cassettes)
        log.info("route A: no OPENAI_API_KEY in the environment; replaying cassettes")
        return SessionClient(
            cassettes, model=model or replay or session_model(), fallbacks=fallbacks
        )
    if mode == "api":
        return RecordingClient(AnthropicClient(model=model or MODEL_ROUTE_A), cassettes)
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        log.info("route A: calling %s", model or MODEL_ROUTE_A)
        return RecordingClient(AnthropicClient(model=model or MODEL_ROUTE_A), cassettes)
    log.info("route A: no API credential in the environment; replaying cassettes")
    return SessionClient(cassettes, model=model or replay or session_model(), fallbacks=fallbacks)


def replay_list() -> tuple[str, ...]:
    """`LATCH_RULEGEN_REPLAY_MODEL` as a list: "gpt-5.5-2026-04-23,qwen2.5:7b" -> both, in order."""
    raw = os.environ.get(REPLAY_MODEL_ENV) or ""
    return tuple(m.strip() for m in raw.split(",") if m.strip())


def models_of(client: Client) -> tuple[str, ...]:
    """Every model a client may answer with (a multi-model replay names several)."""
    return tuple(getattr(client, "models", (client.model,)))


def session_model() -> str:
    """How a session-route cassette identifies itself.

    `LATCH_RULEGEN_SESSION_MODEL` lets the session record which model actually read the text.
    The `claude-code-session:` prefix is never dropped: a reading made by an agent in a coding
    session is not the same evidence as an API call with a pinned model and a fixed prompt, and
    the report says which it was.
    """
    inner = os.environ.get("LATCH_RULEGEN_SESSION_MODEL", "unknown")
    return f"claude-code-session:{inner}"


# ---- three samples, one vote ----------------------------------------------------------


def extract_interval(
    spec: RuleTargetSpec,
    interval: Interval,
    corpus: Corpus,
    client: Client,
    *,
    samples: int = SAMPLES,
) -> RouteResult:
    """Ask for `samples` readings of one interval and vote on each value."""
    request = build_request(spec, interval, corpus)
    readings = [client.sample(request, i) for i in range(samples)]
    consensus, agreement = vote(spec, request, readings)
    model_for = getattr(client, "model_for", None)
    return RouteResult(
        route="a",
        rule_id=spec.rule_id,
        interval_id=interval.interval_id,
        model=model_for(request) if model_for is not None else client.model,
        prompt_version=PROMPT_VERSION,
        samples=readings,
        consensus=consensus,
        agreement=agreement,
    )


def vote(
    spec: RuleTargetSpec, request: Request, readings: Sequence[RuleExtraction]
) -> tuple[RuleExtraction | None, dict[str, int]]:
    """Majority vote, **per value** rather than per whole reading.

    Voting on whole readings would throw away a sample that got three values right and the
    fourth wrong. Voting per value keeps the ones that agree and leaves the disputed one with a
    low count, which is what V4 reads. A value with no majority (every sample different) comes
    back as None and the rule stays pending.

    `rule_applies` and `structural_change` are decided the **cautious** way, not by majority:
    one sample seeing a structural change is enough to flag it, because the cost of missing one
    is a wrong rule and the cost of a false one is a human look.
    """
    if not readings:
        return None, {}

    agreement: dict[str, int] = {}
    params: list[ParamValue] = []
    for name, unit in request.params:
        read = [r.param(name) for r in readings]
        votes = Counter(p.value if p is not None else None for p in read)
        value, count = votes.most_common(1)[0]
        agreement[name] = count
        if count * 2 <= len(readings) and len(votes) > 1:
            log.warning(
                "%s %s: no majority for %s (%s)",
                spec.rule_id,
                request.interval_id,
                name,
                dict(votes),
            )
            return None, agreement
        # Take the whole ParamValue — quote included — from a sample that voted for the winner,
        # so the quote belongs to the value rather than being stitched in from another reading.
        # Among those samples, the quote most of them gave wins (ties: the earliest sample):
        # the value is decided by majority, so its evidence is too. Taking simply the first
        # sample let one outlier's mislabelled quote stand for a value the other two had
        # grounded correctly (bond lodgement 2011-09-01 and 2019-04-03).
        winners = [p for p in read if p is not None and p.value == value]
        quotes = Counter(_quote_key(p) for p in winners)
        top = max(quotes.values())
        winner = next(p for p in winners if quotes[_quote_key(p)] == top)
        params.append(winner.model_copy(update={"unit": unit}))

    return (
        RuleExtraction(
            rule_id=spec.rule_id,
            interval_id=request.interval_id,
            params=params,
            rule_applies=all(r.rule_applies for r in readings),
            structural_change=any(r.structural_change for r in readings),
            structural_quotes=[q for r in readings for q in r.structural_quotes],
            notes="; ".join(dict.fromkeys(r.notes for r in readings if r.notes)),
        ),
        agreement,
    )


def _quote_key(param: ParamValue) -> tuple[str, str, str, str] | None:
    """What makes two samples' quotes "the same": same provision, same version, same words."""
    q = param.quote
    if q is None:
        return None
    return (q.act_id, q.section_id, q.version_label, " ".join(q.text.split()))


# ---- on disk --------------------------------------------------------------------------


def write_result(result: RouteResult, out_dir: Path) -> Path:
    """`out/extract/a/<rule_id>/<interval_id>.json`."""
    directory = out_dir / result.rule_id
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{_safe(result.interval_id)}.json"
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(result.to_json(), handle, ensure_ascii=False, indent=1, sort_keys=True)
        handle.write("\n")
    return path


def read_result(path: Path) -> RouteResult:
    return RouteResult.model_validate_json(path.read_text(encoding="utf-8"))


def read_results(out_dir: Path, rule_id: str) -> dict[str, RouteResult]:
    """{interval_id: result} for one rule."""
    directory = out_dir / rule_id
    if not directory.is_dir():
        return {}
    results = [read_result(p) for p in sorted(directory.glob("*.json"))]
    return {r.interval_id: r for r in results}


def _safe(interval_id: str) -> str:
    """`vic.bond.maximum@2021-03-29` -> a filename. '@' and ':' are fine, but not everywhere."""
    return interval_id.replace("@", "_at_").replace(":", "-")


def build_id(extra: Mapping[str, str] | None = None) -> str:
    """The `generated_by` string stamped into every rule file.

    Records the generator's own commit, the prompt version, and the model that read the text —
    so a pack can always be traced back to what produced it.
    """
    parts = [f"rulegen@{_git_sha()}", f"prompt={PROMPT_VERSION}"]
    parts += [f"{k}={v}" for k, v in sorted((extra or {}).items())]
    return "; ".join(parts)


def _git_sha() -> str:
    """The repo's HEAD, read from `.git` directly — no subprocess, no network.

    Falls back to "unknown" outside a checkout, which keeps the generator usable from a
    tarball; V13 does not depend on this value being resolvable, only on it being stable.
    """
    git = ROOT / ".git"
    try:
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
        if head.startswith("ref: "):
            ref = git / head.removeprefix("ref: ")
            if ref.is_file():
                return ref.read_text(encoding="utf-8").strip()[:12]
            packed = (git / "packed-refs").read_text(encoding="utf-8")
            target = head.removeprefix("ref: ")
            for line in packed.splitlines():
                if line.endswith(f" {target}"):
                    return line.split(" ", 1)[0][:12]
            return "unknown"
        return head[:12]
    except OSError:
        return "unknown"


__all__ = [
    "EFFORT",
    "MODEL_ROUTE_A",
    "PROMPT_VERSION",
    "SAMPLES",
    "AnthropicClient",
    "Cassettes",
    "ClaudeCliClient",
    "Client",
    "ExtractionError",
    "MissingCassette",
    "Request",
    "SessionClient",
    "build_client",
    "build_id",
    "build_request",
    "extract_interval",
    "models_of",
    "prompt_sha",
    "read_result",
    "read_results",
    "replay_list",
    "session_model",
    "vote",
    "write_result",
]
