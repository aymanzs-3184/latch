"""V10 — an entailment judge: does the quote actually *support* the value claimed from it?

§4: "a third model / NLI cross-encoder is asked whether the quote supports the claim 'min
notice = 90 days'. Catches a quote that exists but doesn't mean that (e.g. a different agreement
type)." V2 proves the quote is real and V3 that the number is in it; neither proves the passage
is *about* this rule. V10 is the check for that.

## The judge

`CrossEncoderJudge` runs `cross-encoder/nli-deberta-v3-base` locally through
`sentence-transformers` (a different model family from both extraction routes, and no network
once the weights are cached). Its label order is (contradiction, entailment, neutral); a claim
passes when entailment is the most likely label **and** its probability is at least
`ENTAILMENT_MIN`.

Every judgment is recorded in `rulegen/cassettes/nli/`, keyed by (model, premise, hypothesis),
so CI re-runs V10 offline and byte-identically. With neither the model nor a cassette, V10 is
`inconclusive` — never `passed`.

## The premise

A quote is the shortest span that holds the value ("the prescribed amount is $900."), which
is too little for the judge to know what the value *means*. So, given the corpus, the premise
is the **provision** the quote sits in: its numbered subsection, or the whole section (heading
included) when it has none. When that provision says it fills in "section N(M) of the Act" —
how a regulation prescribes an amount — the Act's subsection N(M) as in force on the
interval's start is put in front of it. Both are the law's own words; nothing is paraphrased.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Final, Protocol

from rulegen.corpus import Corpus
from rulegen.schema import ParamValue, Quote, RuleExtraction
from rulegen.verify import CheckResult, Outcome

ROOT: Final = Path(__file__).resolve().parents[2]
CASSETTE_DIR: Final = ROOT / "rulegen" / "cassettes" / "nli"
NLI_MODEL: Final = "cross-encoder/nli-deberta-v3-base"
ENTAILMENT_MIN: Final = 0.5
LABELS: Final = ("contradiction", "entailment", "neutral")

NAME = "an entailment model agrees the quote supports the value"

# The claim each value makes, in words an NLI model can test against the quote.
CLAIMS: Final[dict[str, str]] = {
    "min_notice_days": (
        "Notice of a rent increase must be given at least {v} days before it takes effect."
    ),
    "min_months_between": "Rent cannot be increased more than once every {v} months.",
    "lodge_within_business_days": (
        "The bond must be paid to the Authority within {v} business days."
    ),
    "rent_threshold": "The limit on the bond does not apply if the weekly rent is more than {v}.",
    "cap_months": "The bond cannot be more than {v} month's rent.",
    # vic.rent.advance (D32): s 40(1) and s 41.
    "advance_months": "A renter cannot be asked to pay rent more than {v} month in advance.",
    "weekly_advance_weeks": (
        "Where rent is payable weekly, a renter cannot be asked to pay rent more than {v} weeks "
        "in advance."
    ),
    # reg 9 RTR 2019 (P5.1): judged on s 31(3) of the Act + reg 9, so "the amount prescribed" is
    # the s 31(3)(b) figure. Worded as reg 9's own claim: the "limit on the bond does not apply"
    # wording scored neutral (0.002) on that premise; this one: $760 0.99, $350 0.01, $900 0.00.
    "long_lease_threshold": (
        "The amount prescribed for a standard form tenancy agreement for a fixed term of more "
        "than 5 years is {v} a week."
    ),
}

# The claim for a value quoted from a provision that gives it a different meaning from the one
# in CLAIMS, by (param, act_id, section_id). D32: vic.rent.advance reads rent_threshold from
# s 40(2) itself before 2021 ("exceeds- (a) $350"), where it lifts the limit on rent in advance,
# not on the bond; from 2021 s 40(2) borrows the s 31 amount and the quote is reg 17 again.
SECTION_CLAIMS: Final[dict[tuple[str, str, str], str]] = {
    ("rent_threshold", "rta1997vic", "40"): (
        "The limit on rent in advance does not apply if the weekly rent is more than {v}."
    ),
}

# A line that opens a numbered subsection: "(1) ...", "(4A) ...". Paragraphs "(a)" do not.
_SUBSECTION: Final = re.compile(r"^\((\d+[A-Z]*)\)\s")
# A regulation filling in the Act: "For the purposes of section 31(3) of the Act, ...", or of
# one paragraph of it, "section 31(3)(b) of the Act" (reg 9 RTR 2019): the subsection is put first.
_ACT_SUBSECTION_REF: Final = re.compile(
    r"\bsection\s+(\d+[A-Z]*)\((\d+[A-Z]*)\)(?:\([a-z]{1,4}\))*\s+of\s+the\s+Act\b"
)
# A subsection qualifying another subsection of its own section: "Subsection (1) does not apply
# to a tenancy agreement if ...". Read alone, the judge cannot know what "subsection (1)" is.
_OWN_SUBSECTION_REF: Final = re.compile(r"^\(\d+[A-Z]*\)\s+Subsection\s+\((\d+[A-Z]*)\)")


def _subsections(body: str) -> list[tuple[str | None, str]]:
    """Split a section body into (number, text) blocks; text before any number gets None.

    A "Note" line ends the block it is in (notes are not law). "Penalty: ..." lines (the
    sanction, not the duty; they also tip the judge to "neutral") and "*****" lines (elided
    text in the source) are dropped.
    """
    blocks: list[tuple[str | None, list[str]]] = [(None, [])]
    in_note = False
    for line in body.splitlines():
        stripped = line.strip()
        opened = _SUBSECTION.match(stripped)
        if opened:
            blocks.append((opened.group(1), []))
            in_note = False
        if stripped == "Note":
            in_note = True
        if stripped.startswith("Penalty:"):
            continue
        if in_note or not stripped or set(stripped) == {"*"}:
            continue
        blocks[-1][1].append(stripped)
    return [(number, "\n".join(lines)) for number, lines in blocks if lines]


def _provision(heading: str, body: str, quote_text: str) -> str | None:
    """The subsection holding the quote, or heading + body for a section with no subsections."""
    blocks = _subsections(body)
    numbered = [b for b in blocks if b[0] is not None]
    if not numbered:
        whole = "\n".join(text for _, text in blocks)
        return f"{heading}\n{whole}" if quote_text in whole else None
    for _, text in blocks:
        if quote_text in text:
            return text
    return None


def premise(quote: Quote, corpus: Corpus, on: date, act_id: str) -> str:
    """What the judge reads for one quote (see "The premise" above).

    `on` is the interval's start; `act_id` is the principal Act a regulation's "of the Act"
    means. Falls back to the bare quote when the provision cannot be found.
    """
    source = corpus.sections(quote.act_id, quote.version_label).get(quote.section_id)
    if source is None:
        return quote.text
    provision = _provision(source.heading, source.body, quote.text)
    if provision is None:
        return quote.text

    # A subsection that qualifies another one of the same section: put that one first, so the
    # premise says what the qualification is a qualification of. Both are the section's own
    # words, in the section's own order. Otherwise, a regulation pointing back at the Act: put
    # the Act subsection it fills in first.
    return (
        _with_qualified_subsection(provision, source.body)
        or _with_act_subsection(provision, quote, corpus, on, act_id)
        or provision
    )


def _with_act_subsection(
    provision: str, quote: Quote, corpus: Corpus, on: date, act_id: str
) -> str | None:
    """A regulation's provision with the Act subsection it fills in ("For the purposes of
    section 31(3) of the Act, …") in front of it, as the Act stood on `on`; None otherwise."""
    ref = _ACT_SUBSECTION_REF.search(provision)
    if ref is None or quote.act_id == act_id:
        return None
    act_section = corpus.section_on(act_id, ref.group(1), on)
    if act_section is None:
        return None
    for number, text in _subsections(act_section.body):
        if number == ref.group(2):
            return f"{text}\n{provision}"
    return None


def _with_qualified_subsection(provision: str, body: str) -> str | None:
    """ "(3) Subsection (1) does not apply …" with subsection (1) of the same section in front of
    it, or None when the provision qualifies no other subsection."""
    own = _OWN_SUBSECTION_REF.match(provision)
    if own is None:
        return None
    for number, text in _subsections(body):
        if number == own.group(1) and text != provision:
            return f"{text}\n{provision}"
    return None


class NoJudgment(Exception):
    """The judge cannot answer (no model, no cassette)."""


class Judge(Protocol):
    model: str

    def probabilities(self, premise: str, hypothesis: str) -> dict[str, float]: ...


def claim(param: ParamValue) -> str | None:
    """The hypothesis for one value, or None when there is no template for it."""
    template = CLAIMS.get(param.name)
    if param.quote is not None:
        key = (param.name, param.quote.act_id, param.quote.section_id)
        template = SECTION_CLAIMS.get(key, template)
    if template is None or param.value is None:
        return None
    if param.unit == "AUD_per_week":
        amount = Decimal(param.value)
        shown = f"${amount:,.0f}" if amount == amount.to_integral_value() else f"${amount:,.2f}"
        return template.format(v=shown)
    return template.format(v=param.value)


class CassetteJudge:
    """Replays recorded judgments; wraps a live judge (if any) and records what it says."""

    def __init__(self, live: Judge | None = None, directory: Path = CASSETTE_DIR) -> None:
        self._live = live
        self._dir = directory
        self.model = live.model if live else NLI_MODEL

    def _path(self, premise: str, hypothesis: str) -> Path:
        key = hashlib.sha256(
            json.dumps([self.model, premise, hypothesis]).encode("utf-8")
        ).hexdigest()
        return self._dir / f"{key[:16]}.json"

    def probabilities(self, premise: str, hypothesis: str) -> dict[str, float]:
        path = self._path(premise, hypothesis)
        if path.is_file():
            stored: dict[str, float] = json.loads(path.read_text(encoding="utf-8"))["probabilities"]
            return stored
        if self._live is None:
            raise NoJudgment(f"no NLI model installed and no cassette ({path.name})")
        probs = self._live.probabilities(premise, hypothesis)
        self._dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "model": self.model,
            "premise": premise,
            "hypothesis": hypothesis,
            "probabilities": {k: round(v, 6) for k, v in probs.items()},
        }
        path.write_text(
            json.dumps(payload, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
        )
        return payload["probabilities"]  # type: ignore[return-value]  # built just above as dict[str, float]


class CrossEncoderJudge:  # pragma: no cover — needs sentence-transformers and the weights
    """`cross-encoder/nli-deberta-v3-base`, run locally."""

    def __init__(self, model: str = NLI_MODEL) -> None:
        # Optional dependency (the rulegen group, I-010), so imported only when used.
        # The ignore covers venvs without it (CI); unused-ignore covers venvs that have it.
        import sentence_transformers as st  # type: ignore[import-not-found, unused-ignore]  # noqa: PLC0415

        self.model = model
        self._encoder = st.CrossEncoder(model)

    def probabilities(self, premise: str, hypothesis: str) -> dict[str, float]:
        logits = [float(x) for x in self._encoder.predict([(premise, hypothesis)])[0]]
        peak = max(logits)
        exps = [math.exp(x - peak) for x in logits]
        total = sum(exps)
        return {label: e / total for label, e in zip(LABELS, exps, strict=True)}


def default_judge() -> CassetteJudge:
    """The live cross-encoder when `sentence-transformers` is importable, else replay only."""
    try:
        return CassetteJudge(CrossEncoderJudge())
    except Exception:  # ImportError, or no weights available offline
        return CassetteJudge(None)


def check(
    extraction: RuleExtraction,
    judge: Judge,
    *,
    corpus: Corpus | None = None,
    on: date | None = None,
    act_id: str = "",
) -> list[CheckResult]:
    """One V10 result per value.

    With `corpus` and `on`, each quote is judged in its provision (`premise`); without them,
    on the bare quote.
    """
    out: list[CheckResult] = []
    for param in extraction.params:
        hypothesis = claim(param)
        if param.value is None or param.quote is None:
            out.append(CheckResult("V10", NAME, "not_applicable", "no value claimed", param.name))
            continue
        if hypothesis is None:
            out.append(CheckResult("V10", NAME, "inconclusive", "no claim template", param.name))
            continue
        if corpus is not None and on is not None:
            text = premise(param.quote, corpus, on, act_id)
        else:
            text = param.quote.text
        try:
            probs = judge.probabilities(text, hypothesis)
        except NoJudgment as e:
            out.append(CheckResult("V10", NAME, "inconclusive", str(e), param.name))
            continue
        top = max(probs, key=lambda label: probs[label])
        p = probs.get("entailment", 0.0)
        detail = f"P(entailment)={p:.2f} for {hypothesis!r} ({judge.model})"
        outcome: Outcome = "passed" if top == "entailment" and p >= ENTAILMENT_MIN else "failed"
        out.append(CheckResult("V10", NAME, outcome, detail, param.name))
    return out


__all__ = [
    "CLAIMS",
    "ENTAILMENT_MIN",
    "NAME",
    "NLI_MODEL",
    "SECTION_CLAIMS",
    "CassetteJudge",
    "CrossEncoderJudge",
    "Judge",
    "NoJudgment",
    "check",
    "claim",
    "default_judge",
    "premise",
]
