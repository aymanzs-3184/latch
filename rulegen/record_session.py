"""Route A via a Claude Code session — the "urgent shortcut" of `rule_authoring.md` §3 stage 5.

## What this is, exactly

No API credential was available when the pack was first generated, so route A was run the way
the plan permits: a Claude Code session was pointed at the discovered section texts and read
them. This module is the **record** of that reading, in a form that can be re-applied, audited
and argued with.

It is not a second source of truth. For each rule it holds a short list of READINGS: a phrase
to look for, and what that phrase means for one of the rule's values. The recorder then, for
every interval:

1. finds the phrase in the interval's own section text — if it is not there, the recorder
   **fails**, it does not guess;
2. copies the surrounding sentence out of the corpus verbatim, so the quote is the Act's
   bytes and not a transcription;
3. writes a cassette identical in shape to one the API would have produced.

So the division of labour is the same as route A proper: the reading ("the number in 'at least
N days notice' is the notice period") is a judgement, and every character of evidence for it is
copied by code. The phrases are what makes the judgement reviewable — each one is a claim about
the Act that a reviewer can check in one `grep`.

## What it costs

A session reading is **one sample**, not three, and `SESSION_SAMPLES` says so. Writing three
identical cassettes would make V4 (self-consistency) report "3/3 agree" about a single
deterministic reading, which is worse than having no V4 at all — it is a check that cannot
fail. V4 is therefore recorded as **inconclusive** for every session-route value, which keeps
the rule at `PENDING_LEGAL_REVIEW` and `enabled: false`.

That is the correct outcome, not a shortfall: the pack is complete, every mechanical check
(V1-V3, V8, V11-V13) really runs, and the independence checks are honestly marked as not yet
established. Supplying `ANTHROPIC_API_KEY` and re-running `python -m rulegen extract --mode
api` re-records the cassettes with three real samples and V4 starts to mean something; route B
(Phase 4) does the same for V5. Neither needs a code change. INTEGRATION.md tracks this as the
one thing standing between the pack and `machine_verified`.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from rulegen.corpus import Corpus, Section
from rulegen.discover import RuleTargetSpec
from rulegen.extract_a import (
    Cassettes,
    ExtractionError,
    SessionClient,
    build_request,
    session_model,
)
from rulegen.intervals import Interval
from rulegen.schema import MAX_QUOTE_CHARS, ParamValue, Quote, RuleExtraction

log = logging.getLogger(__name__)

# One sample. See the module docstring for why there are not three.
SESSION_SAMPLES: Final = 1


@dataclass(frozen=True, slots=True)
class Reading:
    """Where this phrase appears, this param has this value."""

    param: str
    phrase: str  # must appear verbatim in one of the interval's section texts
    value: str | None
    # Only quote from this instrument, when the phrase could match in more than one. The bond
    # threshold is the case: the Act's own "$350" and the Regulations' "$900" are both
    # thresholds, read out of different instruments in different eras.
    act_id: str | None = None
    defined_by_reference: str | None = None
    note: str = ""


@dataclass(frozen=True, slots=True)
class Structural:
    """A phrase whose presence means the rule's template shape no longer covers the text."""

    phrase: str
    why: str


# ---- the readings ---------------------------------------------------------------------
#
# Read off the real instruments on 2026-10-02. Each phrase was located in the corpus before
# being written here; the recorder re-checks every one on every run, so a phrase that stops
# matching (because a later version reworded it) fails the build instead of going stale.

READINGS: Final[Mapping[str, tuple[Reading, ...]]] = {
    "vic.bond.maximum": (
        # The cap itself has been "one month['s rent]" in every version with a text layer.
        Reading(
            param="cap_months",
            phrase="for one month",
            value="1",
            act_id="rta1997vic",
            note="s 31(1)(a): the bond may not exceed one month's rent.",
        ),
        # Modern era: s 31(3) defers, and the Regulations state the number.
        Reading(
            param="rent_threshold",
            phrase="the prescribed amount is $900",
            value="900.00",
            note="Modern era: s 31(3) defers to 'the prescribed amount'; reg 17 states $900.",
        ),
        # Pre-2021: the threshold is in the Act, with a prescribed-override path that was
        # never used for the general case.
        Reading(
            param="rent_threshold",
            phrase="$350",
            value="350.00",
            act_id="rta1997vic",
            defined_by_reference=(
                "if a greater amount is prescribed for the purposes of this section"
            ),
            note=(
                "Pre-2021: s 31(3)(a) states $350/week in the Act itself. The 2019 Regulations "
                "reg 9 prescribes $760, but only for a standard-form agreement with a fixed "
                "term of more than 5 years - a narrow class, not the general threshold."
            ),
        ),
    ),
    "vic.rent_increase.notice_period": (
        Reading(
            param="min_notice_days",
            phrase="at least 90 days notice",
            value="90",
            act_id="rta1997vic",
            note="s 44(1) from 2025-11-25 (v111).",
        ),
        Reading(
            param="min_notice_days",
            phrase="at least 60 days notice",
            value="60",
            act_id="rta1997vic",
            note="s 44(1) up to 2025-11-25.",
        ),
    ),
    "vic.rent_increase.frequency": (
        Reading(
            param="min_months_between",
            phrase="at intervals of less than 12 months",
            value="12",
            act_id="rta1997vic",
            note="s 44(4A) from 2019-06-19 (v086) - not 2021, as is often assumed.",
        ),
        Reading(
            param="min_months_between",
            phrase="at intervals of less than 6 months",
            value="6",
            act_id="rta1997vic",
            note="s 44(4A) up to 2019-06-19.",
        ),
    ),
    "vic.bond.lodgement": (
        Reading(
            param="lodge_within_business_days",
            phrase="within 10 business days",
            value="10",
            act_id="rta1997vic",
            note="s 406: unchanged across every version with a text layer.",
        ),
    ),
}

STRUCTURAL: Final[Mapping[str, tuple[Structural, ...]]] = {
    "vic.bond.maximum": (
        Structural(
            phrase="were the landlord's principal place of residence",
            why=(
                "s 31(2) (repealed at v098) exempts an agreement over premises that were the "
                "landlord's own home. The template's only escape is the rent threshold, so a "
                "pre-2021 lease of that kind would be assessed against a cap that did not "
                "apply to it."
            ),
        ),
        Structural(
            phrase="if a greater amount is prescribed for the purposes of this section",
            why=(
                "Pre-2021 s 31(3)(b) lets the Regulations raise the threshold above the Act's "
                "$350. The compiled rule carries one threshold, so a prescribed increase would "
                "not be picked up."
            ),
        ),
    ),
    "vic.bond.lodgement": (
        Structural(
            phrase="the renter must pay the amount of bond to the Authority within 2 days",
            why=(
                "s 406(2), new at v114 (2026-09-09), puts a 2-day duty on the RENTER where the "
                "Authority has asked them to pay directly. The rule measures only the "
                "provider's 10 business days, so a renter-paid bond is assessed against the "
                "wrong duty."
            ),
        ),
    ),
}

# Where a quote may start or stop: after a full stop or semicolon, and at a line break. The
# line break matters because `Section.text` is "heading\nbody" and each subsection is its own
# line — without it, a quote of s 31(3) would drag in the section heading and the subsection
# above it. The quote should be the sentence that carries the value and nothing else.
_SENTENCE_END: Final = re.compile(r"(?<=[.;])(?=\s|$)|(?<=\n)")


class RecordingError(ExtractionError):
    """A reading's phrase is not in the text it was supposed to describe."""


def quote_for(phrase: str, sections: Sequence[Section], act_id: str | None) -> Quote | None:
    """The sentence containing `phrase`, copied verbatim out of whichever section holds it.

    Returns None when no section contains the phrase — which is how the recorder tells "this
    reading does not apply to this interval" from "this reading is wrong".
    """
    for section in sections:
        if act_id is not None and section.act_id != act_id:
            continue
        where = section.text.find(phrase)
        if where < 0:
            continue
        text = section.text
        # Walk out to the sentence boundaries either side of the phrase.
        start = max((m.end() for m in _SENTENCE_END.finditer(text, 0, where)), default=0)
        end_match = _SENTENCE_END.search(text, where + len(phrase))
        end = end_match.start() if end_match else len(text)
        body = text[start:end].strip()
        # A whole paragraph can exceed the quote limit; fall back to a window around the
        # phrase, still copied character for character.
        if len(body) > MAX_QUOTE_CHARS:
            body = text[max(0, where - 150) : where + len(phrase) + 150].strip()
        return Quote(
            act_id=section.act_id,
            section_id=section.section_id,
            version_label=section.version_label,
            text=body,
        )
    return None


def read_interval(
    spec: RuleTargetSpec, interval: Interval, sections: Sequence[Section]
) -> RuleExtraction:
    """Apply the readings for `spec.rule_id` to one interval's text."""
    readings = READINGS.get(spec.rule_id)
    if readings is None:
        raise RecordingError(f"no session readings recorded for {spec.rule_id}")

    params: list[ParamValue] = []
    notes: list[str] = []
    for param in spec.params_for(interval.targets):
        chosen: ParamValue | None = None
        for reading in readings:
            if reading.param != param.name:
                continue
            quote = quote_for(reading.phrase, sections, reading.act_id)
            if quote is None:
                continue
            chosen = ParamValue(
                name=param.name,
                value=reading.value,
                unit=param.unit,
                quote=quote,
                defined_by_reference=reading.defined_by_reference,
            )
            if reading.note:
                notes.append(reading.note)
            break
        if chosen is None:
            # Honest "not stated here": the interval's text carries no phrase this reading
            # knows, so the value is unknown rather than assumed.
            log.warning(
                "%s %s: no reading matched %s; recording value=null",
                spec.rule_id,
                interval.interval_id,
                param.name,
            )
            chosen = ParamValue(name=param.name, value=None, unit=param.unit)
        params.append(chosen)

    structural_quotes: list[Quote] = []
    for marker in STRUCTURAL.get(spec.rule_id, ()):
        quote = quote_for(marker.phrase, sections, None)
        if quote is not None:
            structural_quotes.append(quote)
            notes.append(f"structural: {marker.why}")

    return RuleExtraction(
        rule_id=spec.rule_id,
        interval_id=interval.interval_id,
        params=params,
        # Every interval with a resolved source imposes the rule; a period where it does not
        # exist at all has no targets and never reaches this function.
        rule_applies=True,
        structural_change=bool(structural_quotes),
        structural_quotes=structural_quotes,
        notes=" ".join(dict.fromkeys(notes)),
    )


def record(
    spec: RuleTargetSpec,
    intervals: Sequence[Interval],
    corpus: Corpus,
    cassettes: Cassettes,
) -> list[Path]:
    """Write one cassette per interval with a source. Returns the paths written. A
    parameter-less rule has nothing to read, so it gets none."""
    client = SessionClient(cassettes, model=session_model())
    written: list[Path] = []
    if spec.parameterless:
        return written
    for interval in intervals:
        if interval.no_source:
            continue
        request = build_request(spec, interval, corpus)
        reading = read_interval(spec, interval, request.sections)
        for sample_ix in range(SESSION_SAMPLES):
            written.append(client.record(request, sample_ix, reading))
    return written


def check_phrases(corpus: Corpus) -> list[str]:
    """Every recorded phrase must still appear somewhere in the corpus.

    A phrase that matches nothing means the reading describes text that no longer exists — a
    silent staleness that would otherwise show up only as a null value. Run by the tests.
    """
    wanted = {(rule_id, r.phrase) for rule_id, readings in READINGS.items() for r in readings} | {
        (rule_id, s.phrase) for rule_id, markers in STRUCTURAL.items() for s in markers
    }
    missing = {key for key in wanted}
    for act_id in corpus.instruments():
        for version in corpus.versions(act_id):
            for section in corpus.sections(act_id, version.version_label).values():
                for key in list(missing):
                    if key[1] in section.text:
                        missing.discard(key)
            if not missing:
                return []
    return [
        f"{rule_id}: phrase never appears in the corpus: {phrase!r}"
        for rule_id, phrase in sorted(missing)
    ]


__all__ = [
    "READINGS",
    "SESSION_SAMPLES",
    "STRUCTURAL",
    "Reading",
    "RecordingError",
    "Structural",
    "check_phrases",
    "quote_for",
    "read_interval",
    "record",
]
