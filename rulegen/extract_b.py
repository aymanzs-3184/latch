"""Stage 5, route B — a different model family reads the same interval, independently.

Spec: `docs/plans/rule_authoring.md` §3 stage 5, route B. Route B exists for one check, V5
(route A == route B for every value), and that check is only evidence if B is independent of A
in every way that matters:

- **different vendor** — LangExtract on Gemini or OpenAI, never Claude;
- **different prompt** — `prompts/route_b_v1.md`, worded from scratch, with its own few-shot
  examples (`prompts/route_b_examples.yaml`) written against a *fictional* Act so they cannot
  carry a real answer;
- **different mechanism** — span extraction with character offsets, not slot-filling;
- **never fed by A** — nothing in this module reads route A's output.

## Grounding

LangExtract aligns every extraction to a character interval of the source. Route B's quote is
accepted only if `document[start:end]` *is* the quote (`grounding == "exact"`); a fuzzy or
missing alignment discards that value (it becomes None, with a note). So a route B value is
grounded by construction, the way V2 grounds route A's.

## Running without a key

The model is called only by `LangExtractClient`, which needs `OPENROUTER_API_KEY` (Gemini 2.5
Pro through OpenRouter), `GEMINI_API_KEY` (or `LANGEXTRACT_API_KEY`) or `OPENAI_API_KEY`.
Without one, `build_client_b("auto")` replays cassettes (`rulegen/cassettes/b/`), and an
interval with no cassette simply has **no route B reading**: the pipeline records why, and V5
is `inconclusive` for its values. Route B's absence never fails a build, and never passes a
check.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import os
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Final, Literal, Protocol

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError

from latch.legal.normalise import normalise
from rulegen.corpus import Corpus, Section
from rulegen.discover import RuleTargetSpec
from rulegen.intervals import Interval
from rulegen.schema import ParamValue, Quote, RouteResult, RuleExtraction

log = logging.getLogger(__name__)

ROOT: Final = Path(__file__).resolve().parent.parent

PROMPT_VERSION_B: Final = "route_b_v1"
PROMPT_PATH_B: Final = ROOT / "rulegen" / "prompts" / f"{PROMPT_VERSION_B}.md"
EXAMPLES_PATH_B: Final = ROOT / "rulegen" / "prompts" / "route_b_examples.yaml"
CASSETTE_DIR_B: Final = ROOT / "rulegen" / "cassettes" / "b"

# Pinned models, one per provider. Changing a pin changes every cassette key.
MODEL_GEMINI: Final = "gemini-2.5-pro"
MODEL_OPENAI: Final = "gpt-5"
# The same Gemini 2.5 Pro, reached through OpenRouter's OpenAI-compatible API. OpenRouter ids are
# "vendor/model", and the "/" is what routes a call there. A different id from MODEL_GEMINI on
# purpose: a cassette records the route it was read through.
MODEL_OPENROUTER: Final = "google/gemini-2.5-pro"
OPENROUTER_BASE_URL: Final = "https://openrouter.ai/api/v1"
# Any other OpenAI-compatible server (an Ollama or vLLM server on Google Colab, see
# docs/notes/colab-model-server.md). Needs LATCH_RULEGEN_ROUTE_B_MODEL as well; the model id
# must contain a "/" (e.g. "google/gemma3:12b") so it takes the OpenAI-provider path below.
ROUTE_B_BASE_URL_ENV: Final = "LATCH_RULEGEN_ROUTE_B_BASE_URL"
ROUTE_B_API_KEY_ENV: Final = "LATCH_RULEGEN_ROUTE_B_API_KEY"
OPENROUTER_KEY_PREFIX: Final = "sk-or-"
# The model the committed cassettes were recorded with: what replay (no key, e.g. CI) looks for.
MODEL_RECORDED: Final = MODEL_OPENROUTER

STRUCTURAL: Final = "structural_change"
# How the model's output is constrained, part of every cassette key: a reading recorded under a
# different mechanism is a different reading. "params-schema-v1" (2026-10-05): a strict JSON
# schema allowing exactly the rule's own params + structural_change. The first live run let
# LangExtract derive the schema from the few-shot examples, which name only cap_weeks,
# rent_threshold, min_notice_days and structural_change, so cap_months, min_months_between and
# lodge_within_business_days could never be emitted: route B "read None" for three rules.
MECHANISM_B: Final = "params-schema-v1"
# Transient provider failures (rate limit, overload) are retried after these pauses (seconds).
RETRY_PAUSES_S: Final = (10.0, 30.0, 90.0)
TRANSIENT_STATUS: Final = frozenset({408, 429, 500, 502, 503, 504})

# Route B's own plain descriptions, worded independently of extract_a.RULE_DESCRIPTIONS.
DESCRIPTIONS_B: Final[Mapping[str, str]] = {
    "vic.bond.maximum": (
        "Limit on the size of a bond, expressed as a number of months of rent, and the weekly "
        "rent above which that limit stops applying."
    ),
    "vic.rent_increase.notice_period": (
        "Shortest notice, in days, that must be given before an increase in rent can take effect."
    ),
    "vic.rent_increase.frequency": (
        "Shortest gap, in months, that must pass between one rent increase and the next."
    ),
    "vic.bond.lodgement": (
        "Deadline, in business days, for passing a received bond on to the Residential "
        "Tenancies Bond Authority."
    ),
    "vic.rent.advance": (
        "Most rent that may be asked for ahead of time: a number of months in general, a number "
        "of weeks when rent is paid weekly, and the weekly rent above which the monthly limit "
        "stops applying."
    ),
    "vic.rent_increase.term_frequency": (
        "Shortest gap, in months, that must pass between one rent increase and the next."
    ),
    "vic.rent_increase.term_notice": (
        "Shortest notice, in days, that must be given before an increase in rent can take effect."
    ),
}

# What one limit is, for a limit the rule's description above does not cover. Added to the
# prompt (and the cassette key) only in a request that asks for that limit, so every other
# request is byte-identical. Worded independently of route A. `long_lease_threshold` (P5.1,
# 2026-10-19): with only its name to go on, gemma3, phi4 and qwen2.5 each read reg 9's figure as
# `rent_threshold`, or read s 34's "more than 5 years" as the limit, or left it empty.
PARAM_NOTES_B: Final[Mapping[str, str]] = {
    "long_lease_threshold": (
        "the weekly-rent figure that takes the place of the general figure for one kind of "
        "agreement only: a fixed term longer than five years made in the long-term standard "
        "form. Record the dollar figure set for that kind of agreement, quoting the words that "
        "set it; the general figure that applies to every other agreement is rent_threshold."
    ),
    "advance_months": (
        "the most rent that may be asked for ahead of time in general, as a number of months."
    ),
    "weekly_advance_weeks": (
        "the most rent that may be asked for ahead of time when rent is paid every week or "
        "more often, as a number of weeks."
    ),
}


class RouteBError(Exception):
    """Route B could not produce a reading for this interval."""


class MissingCassetteB(RouteBError):
    """No recorded route B response, and no model to ask."""


# ---- what a model returns, before we trust it ---------------------------------------------


@dataclass(frozen=True, slots=True)
class Span:
    """One LangExtract extraction, reduced to the fields route B uses."""

    extraction_class: str
    extraction_text: str
    value: str
    start: int | None  # char interval in the document; None when the model could not align
    end: int | None


class Grounding(BaseModel):
    """Where in which section a route B value was found."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    param: str
    label: str  # "rta1997vic s44 v111"
    start: int  # offsets within that section's text block, not the whole document
    end: int
    # "exact": document[start:end] is the span text. "normalised": the span text differs from the
    # document only in layout (spacing, line breaks, a line-opening paragraph number) or in what
    # `latch.legal.normalise` ignores (dashes, quotes), and occurs exactly once in all blocks;
    # the quote kept is the document's own characters (`_match_key`).
    status: Literal["exact", "normalised", "misaligned"]


class RouteBReading(BaseModel):
    """What route B stores per interval: the reading and the grounding behind every value."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    extraction: RuleExtraction
    grounding: list[Grounding]
    model: str
    prompt_version: str


# ---- the request ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RequestB:
    rule_id: str
    interval_id: str
    description: str
    params: tuple[tuple[str, str], ...]  # (name, unit)
    sections: tuple[Section, ...]
    prompt_path: Path = PROMPT_PATH_B  # route C passes prompts/secondary_v1.md
    notes: tuple[tuple[str, str], ...] = ()  # (param, PARAM_NOTES_B text) for asked params

    def blocks(self) -> list[tuple[str, Section, str]]:
        """(label, section, the text block for it) in document order."""
        return [
            (s.label, s, f"[{s.act_id} s{s.section_id} v{s.version_label}]\n{s.heading}\n{s.body}")
            for s in self.sections
        ]

    def document(self) -> str:
        """Every section block, separated by a blank line — what LangExtract reads."""
        return "\n\n".join(block for _label, _s, block in self.blocks())

    def prompt(self) -> str:
        names = ", ".join(f"{name} ({unit})" for name, unit in self.params)
        text = (
            _prompt_text(self.prompt_path)
            + f"\nRule: {self.rule_id}. {self.description}\nLimits to extract: {names}.\n"
        )
        for name, note in self.notes:
            text += f"{name} is {note}\n"
        return text

    def classes(self) -> tuple[str, ...]:
        """The extraction classes the model may emit: this rule's params, then STRUCTURAL."""
        return (*(name for name, _unit in self.params), STRUCTURAL)

    def output_schema(self) -> dict[str, Any]:
        """A strict JSON schema for LangExtract's raw output, allowing exactly `classes()`.

        The same shape LangExtract derives from examples (`{"extractions": [{<class>: text,
        <class>_attributes: {"value": str | null} | null}]}`), but built from the request, so
        a param the examples never mention can still be read.
        """
        variants = [
            {
                "type": "object",
                "properties": {
                    name: {"type": "string"},
                    f"{name}_attributes": {
                        "anyOf": [
                            {
                                "type": "object",
                                "properties": {
                                    "value": {"anyOf": [{"type": "string"}, {"type": "null"}]}
                                },
                                "required": ["value"],
                                "additionalProperties": False,
                            },
                            {"type": "null"},
                        ]
                    },
                },
                "required": [name, f"{name}_attributes"],
                "additionalProperties": False,
            }
            for name in self.classes()
        ]
        return {
            "type": "object",
            "properties": {"extractions": {"type": "array", "items": {"anyOf": variants}}},
            "required": ["extractions"],
            "additionalProperties": False,
        }

    def key(self, *, model: str) -> str:
        payload = {
            "model": model,
            "mechanism": MECHANISM_B,
            "prompt_sha": prompt_sha_b(self.prompt_path),
            "rule_id": self.rule_id,
            "params": [list(p) for p in self.params],
            "sections": [[s.label, s.text_sha] for s in self.sections],
        }
        if self.notes:  # absent otherwise, so requests without notes keep their keys
            payload["param_notes"] = [list(n) for n in self.notes]
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def build_request_b(spec: RuleTargetSpec, interval: Interval, corpus: Corpus) -> RequestB:
    """Route B's request: the same target texts route A reads, nothing from route A."""
    sections: list[Section] = []
    for target in interval.targets:
        section = corpus.section_on(target.act_id, target.section_id, interval.start)
        if section is None:
            raise RouteBError(
                f"{interval.interval_id}: {target.act_id} s{target.section_id} has no text at "
                f"{interval.start}"
            )
        sections.append(section)
    description = DESCRIPTIONS_B.get(spec.rule_id)
    if description is None:
        raise RouteBError(f"no route B description for {spec.rule_id}")
    params = tuple((p.name, p.unit) for p in spec.params_for(interval.targets))
    return RequestB(
        rule_id=spec.rule_id,
        interval_id=interval.interval_id,
        description=description,
        params=params,
        sections=tuple(sections),
        notes=tuple((name, PARAM_NOTES_B[name]) for name, _ in params if name in PARAM_NOTES_B),
    )


def _prompt_text(path: Path = PROMPT_PATH_B) -> str:
    """The prompt body without its HTML comment header."""
    text = path.read_text(encoding="utf-8")
    return text.split("-->", 1)[1].lstrip() if "-->" in text else text


def prompt_sha_b(path: Path = PROMPT_PATH_B) -> str:
    """sha256 over the prompt **and** the few-shot examples, LF-normalised."""
    blob = path.read_bytes() + b"\0" + EXAMPLES_PATH_B.read_bytes()
    return hashlib.sha256(blob.replace(b"\r\n", b"\n")).hexdigest()


def examples_b() -> list[dict[str, Any]]:
    raw = yaml.safe_load(EXAMPLES_PATH_B.read_text(encoding="utf-8"))
    examples: list[dict[str, Any]] = raw["examples"]
    return examples


# ---- spans -> a RuleExtraction ------------------------------------------------------------


def reading_from_spans(
    request: RequestB,
    spans: Sequence[Span],
    *,
    model: str,
    prompt_version: str = PROMPT_VERSION_B,
) -> RouteBReading:
    """Turn a model's spans into a checked reading.

    A value survives only when (a) its span aligns *exactly* to the document, (b) the span lies
    inside one section block, and (c) its value is a plain decimal. Two spans for one limit that
    disagree leave that limit None: route B does not vote, it abstains.
    """
    document = request.document()
    blocks = request.blocks()
    starts: list[int] = []
    pos = 0
    for _label, _section, block in blocks:
        starts.append(pos)
        pos += len(block) + 2  # the "\n\n" separator
    names = {name for name, _unit in request.params}
    units = dict(request.params)

    found: dict[str, list[tuple[str, Quote, Grounding]]] = {}
    structural: list[Quote] = []
    notes: list[str] = []
    grounding: list[Grounding] = []
    for span in spans:
        located = _locate(span, document, blocks, starts)
        if span.extraction_class == STRUCTURAL:
            if located is not None:
                structural.append(located[0])
            continue
        if span.extraction_class not in names:
            notes.append(f"ignored extraction of unknown class {span.extraction_class!r}")
            continue
        if located is None:
            notes.append(f"{span.extraction_class}: span did not align exactly; value discarded")
            grounding.append(
                Grounding(
                    param=span.extraction_class, label="?", start=-1, end=-1, status="misaligned"
                )
            )
            continue
        quote, local = located
        try:
            ParamValue(
                name=span.extraction_class, value=span.value, unit=units[span.extraction_class]
            )
        except ValidationError:
            notes.append(
                f"{span.extraction_class}: {span.value!r} is not a plain number; discarded"
            )
            continue
        value = _canonical(span.value, units[span.extraction_class])
        found.setdefault(span.extraction_class, []).append((value, quote, local))

    params: list[ParamValue] = []
    for name, unit in request.params:
        readings = found.get(name, [])
        values = {v for v, _q, _g in readings}
        if len(values) == 1:
            value, quote, local = readings[0]
            params.append(ParamValue(name=name, value=value, unit=unit, quote=quote))
            grounding.append(local.model_copy(update={"param": name}))
        else:
            if len(values) > 1:
                notes.append(f"{name}: spans disagree {sorted(values)}; abstaining")
            params.append(ParamValue(name=name, value=None, unit=unit))

    extraction = RuleExtraction(
        rule_id=request.rule_id,
        interval_id=request.interval_id,
        params=params,
        rule_applies=any(p.value is not None for p in params),
        structural_change=bool(structural),
        structural_quotes=structural,
        notes="; ".join(notes),
    )
    return RouteBReading(
        extraction=extraction, grounding=grounding, model=model, prompt_version=prompt_version
    )


def _canonical(value: str, unit: str) -> str:
    """One spelling per number: money to the cent ("350" -> "350.00"), a whole count without
    decimals ("1.00" -> "1"), as route A writes them. The prompt asks for this, but gemma3 wrote
    "one month" as "1.00" (2019-04-03, P5.1), which split the independent key in two."""
    number = Decimal(value)
    if unit.startswith("AUD"):
        return str(number.quantize(Decimal("0.01")))
    if number == number.to_integral_value():
        return str(int(number))
    return str(number.normalize())


def _locate(
    span: Span, document: str, blocks: Sequence[tuple[str, Section, str]], starts: Sequence[int]
) -> tuple[Quote, Grounding] | None:
    """The quote and section-local offsets for an aligned span, else None.

    Exact first: the offsets LangExtract gave select exactly the span text. Otherwise the span
    text is looked for in every block after normalising both sides the way the legal corpus
    hashes text (`latch.legal.normalise`: NFKC, one kind of dash and quote, collapsed spacing).
    It must occur exactly once in all blocks together; the quote is then the document's own
    characters at that place, never the model's. Anything else is misaligned and discarded.
    """
    if not span.extraction_text:
        return None
    exact = (
        span.start is not None
        and span.end is not None
        and document[span.start : span.end] == span.extraction_text
    )
    if exact and span.start is not None and span.end is not None:
        for where, base in zip(blocks, starts, strict=True):
            if base <= span.start and span.end <= base + len(where[2]):
                return _found(span, where, span.start - base, span.end - base)
    return _locate_normalised(span, blocks)


def _found(
    span: Span,
    where: tuple[str, Section, str],
    start: int,
    end: int,
    *,
    exact: bool = True,
) -> tuple[Quote, Grounding]:
    label, section, block = where
    quote = Quote(
        act_id=section.act_id,
        section_id=section.section_id,
        version_label=section.version_label,
        text=block[start:end][:400],
    )
    status: Literal["exact", "normalised"] = "exact" if exact else "normalised"
    return quote, Grounding(
        param=span.extraction_class, label=label, start=start, end=end, status=status
    )


def _locate_normalised(
    span: Span, blocks: Sequence[tuple[str, Section, str]]
) -> tuple[Quote, Grounding] | None:
    """The unique place a span's text occurs in the blocks, compared on `_match_key`."""
    needle, _ = _match_key(span.extraction_text)
    if not needle:
        return None
    hits: list[tuple[str, Section, str, int, int]] = []
    for label, section, block in blocks:
        flat, index = _match_key(block)
        at = flat.find(needle)
        while at >= 0:
            hits.append((label, section, block, index[at], index[at + len(needle) - 1] + 1))
            at = flat.find(needle, at + 1)
    if len(hits) != 1:
        return None
    label, section, block, start, end = hits[0]
    return _found(span, (label, section, block), start, end, exact=False)


# A paragraph number at the start of a line: (1), (3A), (a), (ii).
_PARAGRAPH_MARK: Final = re.compile(r"\((?:[0-9]+[A-Z]{0,2}|[a-z]{1,2}|[ivx]{1,5})\)")


def _match_key(text: str) -> tuple[str, list[int]]:
    """What a route B span is compared on, with the original offset of every key character.

    Each character as `latch.legal.normalise` would print it (NFKC, one kind of dash and quote),
    with whitespace and the paragraph numbers that open a line left out. Those are layout, not
    words: a model quoting "exceeds-$350" has quoted the Act's "exceeds-", line break,
    "(a) $350" (the 2011 route B reading, P5.1). Every word, digit and punctuation mark must
    still match, in order, at exactly one place, so a value can be no less grounded than an
    exact span.
    """
    out: list[str] = []
    index: list[int] = []
    line_start = True
    i = 0
    while i < len(text):
        ch = text[i]
        if ch.isspace():
            line_start = line_start or ch in "\r\n"
            i += 1
            continue
        if line_start:
            mark = _PARAGRAPH_MARK.match(text, i)
            if mark is not None:
                i = mark.end()
                continue
        line_start = False
        for c in normalise(ch):
            out.append(c)
            index.append(i)
        i += 1
    return "".join(out), index


# ---- cassettes ---------------------------------------------------------------------------


class CassettesB:
    """Recorded route B readings, one JSON file per (model, prompt, interval texts).

    Since 2026-10-17 a cassette also keeps the model's **raw spans** (`spans`). Replaying one
    re-derives the reading from them with today's `reading_from_spans`, so a fix to alignment or
    validation applies to recorded readings without asking the model again. Older cassettes
    have only the processed reading and replay it as recorded.
    """

    def __init__(self, directory: Path = CASSETTE_DIR_B) -> None:
        self._dir = directory

    def path(self, key: str) -> Path:
        return self._dir / f"{key[:16]}.json"

    def read(self, key: str, request: RequestB | None = None) -> RouteBReading | None:
        path = self.path(key)
        if not path.is_file():
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("key") != key:
            return None
        recorded = RouteBReading.model_validate(payload["reading"])
        raw = payload.get("spans")
        if request is None or raw is None:
            return recorded
        spans = [Span(**s) for s in raw]
        return reading_from_spans(
            request, spans, model=recorded.model, prompt_version=recorded.prompt_version
        )

    def write(
        self,
        key: str,
        request: RequestB,
        reading: RouteBReading,
        spans: Sequence[Span] | None = None,
    ) -> Path:
        self._dir.mkdir(parents=True, exist_ok=True)
        payload: dict[str, Any] = {
            "key": key,
            "model": reading.model,
            "prompt_version": reading.prompt_version,
            "prompt_sha256": prompt_sha_b(request.prompt_path),
            "recorded_at": datetime.now(tz=UTC).date().isoformat(),
            "request": {
                "rule_id": request.rule_id,
                "interval_id": request.interval_id,
                "sections": [[s.label, s.text_sha] for s in request.sections],
            },
            "reading": reading.model_dump(mode="json"),
        }
        if spans is not None:
            payload["spans"] = [dataclasses.asdict(s) for s in spans]
        path = self.path(key)
        with path.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=1, sort_keys=True)
            handle.write("\n")
        return path


# ---- clients -----------------------------------------------------------------------------


class ClientB(Protocol):
    model: str

    def read(self, request: RequestB) -> RouteBReading: ...


class ReplayClientB:
    """Serves cassettes only; raises MissingCassetteB, which the pipeline turns into "no
    route B reading for this interval".

    `fallbacks`: further models to replay from, in order (`LATCH_RULEGEN_ROUTE_B_MODEL` may list
    several, comma-separated). The reading carries the model that made it, so the evidence names
    the reader of each interval.
    """

    def __init__(self, cassettes: CassettesB, *, model: str, fallbacks: Sequence[str] = ()) -> None:
        self._cassettes = cassettes
        self.model = model
        self.models: tuple[str, ...] = tuple(dict.fromkeys((model, *fallbacks)))

    def read(self, request: RequestB) -> RouteBReading:
        for model in self.models:
            found = self._cassettes.read(request.key(model=model), request)
            if found is not None:
                return found
        raise MissingCassetteB(
            f"no route B cassette for {request.rule_id} {request.interval_id} "
            f"({', '.join(self.models)})"
        )


class LangExtractClient:
    """The real route B: LangExtract on a pinned non-Anthropic model. Records a cassette for
    every reading so the next run is offline (V13)."""

    def __init__(self, cassettes: CassettesB, *, model: str, api_key: str) -> None:
        self._cassettes = cassettes
        self.model = model
        self._api_key = api_key
        # Why the model stopped answering, once it has. A rejected key or an exhausted quota
        # does not fix itself mid-run, so later intervals fail fast (cassettes still replay).
        self._broken: str | None = None
        self._sleep: Callable[[float], None] = time.sleep  # replaced in tests

    def read(self, request: RequestB) -> RouteBReading:
        """The recorded reading if there is one, else one model call (then recorded).

        Any failure of the call itself becomes a `RouteBError`, which the pipeline records as
        "no route B reading" (V5 `inconclusive`): a model outage must never fail a build.
        """
        key = request.key(model=self.model)
        cached = self._cassettes.read(key, request)
        if cached is not None:
            return cached
        if self._broken is not None:
            raise RouteBError(self._broken)
        pauses = iter(RETRY_PAUSES_S)
        while True:
            try:
                spans = _call_langextract(request, model=self.model, api_key=self._api_key)
                break
            except Exception as e:  # any SDK or network failure means "no reading"
                pause = next(pauses, None) if _transient(e) else None
                if pause is not None:
                    log.info("route B: %s; retrying in %.0f s", _describe(e), pause)
                    self._sleep(pause)
                    continue
                self._broken = f"route B call to {self.model} failed: {_describe(e)}"
                log.warning("%s; no further route B calls this run", self._broken)
                raise RouteBError(self._broken) from e
        reading = reading_from_spans(
            request, spans, model=self.model, prompt_version=request.prompt_path.stem
        )
        self._cassettes.write(key, request, reading, spans)
        return reading


def _status(error: BaseException) -> int | None:
    """The provider's HTTP status, from the error or the one it wraps."""
    for candidate in (error, error.__cause__):
        for attr in ("status_code", "code"):
            value = getattr(candidate, attr, None)
            if isinstance(value, int):
                return value
    return None


def _transient(error: BaseException) -> bool:
    """Worth waiting for: a rate limit, an overloaded provider, or a dropped connection.

    A status in TRANSIENT_STATUS is transient; any other status (400 bad key, 401, 403) is
    not. With no status at all the call never got an HTTP answer (connection reset, timeout,
    empty body) — seen on the second live run, 2026-10-05 — which is also worth a retry,
    unless the error is the library rejecting its own configuration.
    """
    status = _status(error)
    if status is not None:
        return status in TRANSIENT_STATUS
    names = {type(e).__name__ for e in (error, error.__cause__, error.__context__) if e}
    return not any("Config" in n or n in {"TypeError", "ValueError"} for n in names)


def _describe(error: BaseException) -> str:
    """A short, key-free reason: the exception class plus the provider's status, if any.

    The SDK's message is not reused: it is long JSON, and a provider is free to echo request
    details into it.
    """
    root = error.__cause__ or error
    parts = [type(error).__name__]
    for attr in ("code", "status", "status_code"):
        value = getattr(root, attr, None)
        if value is not None:
            parts.append(f"{attr}={value}")
    return " ".join(dict.fromkeys(parts))


def _call_langextract(
    request: RequestB, *, model: str, api_key: str
) -> list[Span]:  # pragma: no cover — needs a key and the network
    """The only function that talks to a model. Kept tiny so everything else is testable."""
    # Optional dependency (I-010 rulegen group), imported only when a key makes it needed.
    # The ignore covers venvs without it (CI); unused-ignore covers venvs that have it.
    import langextract as lx  # type: ignore[import-not-found, unused-ignore]  # noqa: PLC0415

    examples = [
        lx.data.ExampleData(
            text=ex["text"],
            extractions=[
                lx.data.Extraction(
                    extraction_class=e["class"],
                    extraction_text=e["text"],
                    attributes={"value": e["value"]},
                )
                for e in ex["extractions"]
            ],
        )
        for ex in examples_b()
    ]
    kwargs: dict[str, Any] = {}
    if "/" in model:
        # OpenRouter: LangExtract's OpenAI provider pointed at OpenRouter. Its model patterns
        # match "gemini-…", not "google/gemini-…", so the provider is named explicitly. Output is
        # constrained by a strict JSON schema of this rule's own classes (MECHANISM_B). Plain
        # JSON mode was tried first (2026-10-05): Gemini's shape drifted between chunks
        # ("extraction_class" keys, a bare []), so LangExtract dropped the chunk holding s 44(1).
        base_url = os.environ.get(ROUTE_B_BASE_URL_ENV) or OPENROUTER_BASE_URL
        # A Colab server is addressed by the bare model name ("gemma3:12b"); the vendor prefix
        # only routes the call and names the company in the cassette.
        served = model.split("/", 1)[1] if base_url != OPENROUTER_BASE_URL else model
        kwargs = {
            "config": lx.factory.ModelConfig(
                model_id=served,
                provider="OpenAILanguageModel",
                provider_kwargs={"api_key": api_key, "base_url": base_url},
            ),
            "fence_output": False,
            "output_schema": request.output_schema(),  # MECHANISM_B
        }
    else:
        kwargs = {"model_id": model, "api_key": api_key}
        if model.startswith("gpt"):
            kwargs |= {"fence_output": True, "use_schema_constraints": False}
    result = lx.extract(
        text_or_documents=request.document(),
        prompt_description=request.prompt(),
        examples=examples,
        **kwargs,
    )
    spans: list[Span] = []
    for e in result.extractions or []:
        interval = getattr(e, "char_interval", None)
        value = (e.attributes or {}).get("value")  # the schema allows null: no value, not "None"
        spans.append(
            Span(
                extraction_class=str(e.extraction_class),
                extraction_text=str(e.extraction_text),
                value="" if value is None else str(value),
                start=getattr(interval, "start_pos", None),
                end=getattr(interval, "end_pos", None),
            )
        )
    return spans


def credential() -> tuple[str, str] | None:
    """(model, key) for whichever non-Anthropic provider has a key in the environment.

    `OPENROUTER_API_KEY` routes Gemini 2.5 Pro through OpenRouter. An OpenRouter key placed in
    `GEMINI_API_KEY` / `LANGEXTRACT_API_KEY` is recognised by its `sk-or-` prefix and routed
    the same way: sending it to Google only earns a 400 `API_KEY_INVALID`.
    """
    listed = os.environ.get("LATCH_RULEGEN_ROUTE_B_MODEL") or ""
    # A comma-separated list is for replay (fallbacks); a live call reads with the first.
    model = listed.split(",", 1)[0].strip() or None
    if os.environ.get(ROUTE_B_BASE_URL_ENV):
        if not model or "/" not in model:
            raise RouteBError(
                f"{ROUTE_B_BASE_URL_ENV} needs LATCH_RULEGEN_ROUTE_B_MODEL set to a "
                "'vendor/model' id, e.g. google/gemma3:12b"
            )
        return model, os.environ.get(ROUTE_B_API_KEY_ENV) or "unused"
    gemini = os.environ.get("GEMINI_API_KEY") or os.environ.get("LANGEXTRACT_API_KEY")
    openrouter = os.environ.get("OPENROUTER_API_KEY")
    if gemini and gemini.startswith(OPENROUTER_KEY_PREFIX):
        openrouter, gemini = openrouter or gemini, None
    if openrouter:
        return model or MODEL_OPENROUTER, openrouter
    if gemini:
        return model or MODEL_GEMINI, gemini
    openai = os.environ.get("OPENAI_API_KEY")
    if openai:
        return model or MODEL_OPENAI, openai
    return None


def build_client_b(cassettes: CassettesB, *, mode: str = "auto") -> ClientB:
    """ "live" calls the model (and records), "replay" serves cassettes; "auto" picks live
    when a key is present."""
    cred = credential()
    if mode == "live" or (mode == "auto" and cred is not None):
        if cred is None:
            raise RouteBError(
                "route B live mode needs OPENROUTER_API_KEY, GEMINI_API_KEY or OPENAI_API_KEY"
            )
        model, key = cred
        log.info("route B: calling %s through LangExtract", model)
        return LangExtractClient(cassettes, model=model, api_key=key)
    if mode not in ("auto", "replay"):
        raise RouteBError(f"unknown route B mode: {mode!r}")
    raw = os.environ.get("LATCH_RULEGEN_ROUTE_B_MODEL", MODEL_RECORDED)
    models = [m.strip() for m in raw.split(",") if m.strip()] or [MODEL_RECORDED]
    log.info("route B: no key; replaying cassettes for %s", ", ".join(models))
    return ReplayClientB(cassettes, model=models[0], fallbacks=models[1:])


# ---- one interval ------------------------------------------------------------------------


def extract_interval_b(
    spec: RuleTargetSpec, interval: Interval, corpus: Corpus, client: ClientB
) -> tuple[RouteResult, RouteBReading]:
    """Route B's single reading of one interval, as a `RouteResult` (route="b")."""
    request = build_request_b(spec, interval, corpus)
    reading = client.read(request)
    extraction = reading.extraction
    return (
        RouteResult(
            route="b",
            rule_id=spec.rule_id,
            interval_id=interval.interval_id,
            model=reading.model,
            prompt_version=reading.prompt_version,
            samples=[extraction],
            consensus=extraction,
            agreement={p.name: 1 for p in extraction.params if p.value is not None},
        ),
        reading,
    )


def write_reading(rule_id: str, interval_id: str, reading: RouteBReading, out_dir: Path) -> Path:
    path = out_dir / rule_id / f"{interval_id.replace('@', '_at_').replace(':', '-')}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(reading.model_dump(mode="json"), ensure_ascii=False, indent=1, sort_keys=True)
        + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return path


__all__ = [
    "DESCRIPTIONS_B",
    "MODEL_GEMINI",
    "MODEL_OPENAI",
    "MODEL_OPENROUTER",
    "MODEL_RECORDED",
    "PARAM_NOTES_B",
    "PROMPT_VERSION_B",
    "CassettesB",
    "ClientB",
    "Grounding",
    "LangExtractClient",
    "MissingCassetteB",
    "ReplayClientB",
    "RequestB",
    "RouteBError",
    "RouteBReading",
    "Span",
    "build_client_b",
    "build_request_b",
    "credential",
    "examples_b",
    "extract_interval_b",
    "prompt_sha_b",
    "reading_from_spans",
    "write_reading",
]
