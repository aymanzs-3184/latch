"""Keyword clause tagger: a plain, rule-based ClauseClassifier.

This is what runs in production until the encoder is trained on real annotated clauses.
It is honest about what it is: hand-written regexes, no learned weights, and a `model_id`
that says "keywords". Like every classifier it is a sensor: `review` means "a renter
should ask about this", never "this is unlawful" (ANNOTATION.md).

It is deliberately conservative. A clause is `review` only when one of a short list of
patterns matches, because the plan's false-flag budget is 2%.
"""

import hashlib
import re
from collections.abc import Sequence
from typing import ClassVar, Final

from latch.contracts import Clause, ClauseCategory, ClauseLabel, Risk

from .dataset import normalise

# Scores used for risk_score: high when a review pattern matched, low otherwise.
REVIEW_SCORE: Final = 0.9
OK_SCORE: Final = 0.05
THRESHOLD: Final = 0.5

# Topic words for each category. The category with the most hits wins.
CATEGORY_PATTERNS: Final[dict[ClauseCategory, tuple[str, ...]]] = {
    ClauseCategory.BOND: (
        r"\bbond\b",
        r"\bsecurity deposit\b",
        r"\bRTBA\b",
        r"\bResidential Tenancies Bond Authority\b",
        # Keeping or deducting from the bond is about the bond (ANNOTATION.md).
        r"\b(?:retain|keep|kept|deduct|forfeit)\w*\b[^.]*\bbond\b",
        r"\bbond\b[^.]*\b(?:retain|keep|kept|deduct|forfeit)\w*\b",
    ),
    ClauseCategory.RENT_INCREASE: (
        r"\brent (?:increase|review)s?\b",
        r"\bincreas\w* (?:the |in )?rent\b",
        r"\brent (?:will|may|shall) (?:be )?(?:increase|rise|go up)\w*\b",
        # Added after the dev half of the real test clauses (2026-10-08).
        r"\b(?:raise|put up)\w* the rent\b",
        r"\brent (?:cannot|may not|must not) be increased\b",
        r"\bincreased rent\b",
    ),
    ClauseCategory.REPAIRS: (
        r"\brepair\w*\b",
        r"\bmaintenance\b",
        r"\bmaintain\w*\b",
        r"\bfix\w*\b",
        r"\bdamage\w*\b",
        r"\bplumb\w*\b",
        r"\bunblock\w*\b",
        r"\bdrains?\b",
        r"\brestor\w*\b",
        r"\breplace\w*\b",
    ),
    ClauseCategory.ENTRY: (
        r"\benter\w*\b",
        r"\bentry\b",
        r"\baccess\b",
        r"\binspect\w*\b",
        r"\bviewing\w*\b",
    ),
    ClauseCategory.FEES: (
        r"\bfees?\b",
        r"\bcharges?\b",
        r"\blevy\b",
        r"\bprofessional(?:ly)? (?:carpet |steam )?clean\w*\b",
        r"\bsteam clean\w*\b",
        r"\bfumigat\w*\b",
    ),
    ClauseCategory.BREAK_LEASE: (
        r"\bbreak\w* (?:the |this )?(?:lease|agreement)\b",
        r"\blease[- ]break\b",
        r"\breletting\b",
        r"\bre-?let\w*\b",
        r"\b(?:end|leav|vacat|terminat)\w* (?:the (?:lease|agreement|tenancy) )?early\b",
        r"\bbreak (?:lease )?fee\b",
        r"\bbefore the end of the (?:fixed )?term\b",
        r"\b(?:terminat|end)\w* (?:the |this |a )?(?:lease|agreement|tenancy)\b"
        r"[^.]*\b(?:prior to|before)\b",
        r"\bend (?:a|the) periodic\b",
        r"\buntil (?:such time as )?a new (?:renter|tenant)\b",
    ),
}

# Patterns that make a clause worth asking about. Each one is a question, not a verdict.
REVIEW_PATTERNS: Final[tuple[str, ...]] = (
    # Professional cleaning or fumigation required at the end. Only when the clause asks for
    # it or charges for it: a condition note saying "no professional clean recorded" is not
    # a term (found on the 20 Oct external leases, L017/L018).
    r"\b(?:must|shall|required|requires|agrees? to|will be charged|charged?|taken from)\b"
    r"[^.]*\b(?:professional(?:ly)? (?:carpet |steam )?|steam )clean\w*\b",
    r"\b(?:professional(?:ly)? (?:carpet |steam )?|steam )clean\w*\b"
    r"[^.]*\b(?:fee|charge|cost|invoice|\$\s?\d)",
    r"\bfumigat\w*\b",
    # Entry with no stated notice.
    r"\b(?:enter|access|inspect)\w*\b[^.]*\b(?:at any time|without (?:any |prior )?notice)\b",
    r"\b(?:at any time|without (?:any |prior )?notice)\b[^.]*\b(?:enter|access|inspect)\w*\b",
    # Keeping the whole bond, or deducting from it as a blanket rule.
    r"\b(?:retain|keep|forfeit)\w*\b[^.]*\b(?:whole|entire|full|all of the) bond\b",
    r"\b(?:whole|entire|full) bond\b[^.]*\b(?:retain|kept|keep|forfeit)\w*\b",
    r"\bbond\b[^.]*\b(?:forfeit\w*|non-?refundable)\b",
    # An extra fee with an amount, or a named administration-style fee.
    r"\b(?:fees?|charges?|levy|levies)\b[^.]*\$\s?\d",
    r"\$\s?\d[^.]*\b(?:fees?|charges?|levy|levies)\b",
    r"\b(?:administration|admin|processing|booking|key|letting) (?:fee|charge)\b",
    # Paying all remaining rent, or a lease-break fee.
    r"\b(?:all|the (?:entire|whole)) (?:of the )?remaining rent\b",
    r"\brent (?:until|to) the end of the (?:lease|agreement|term)\b",
    r"\blease[- ]break (?:fee|charge|cost)\b",
    # Unlimited discretion.
    r"\bwhenever (?:they|it|the (?:rental provider|landlord|agent|owner)) (?:choos|wish|see)\w*\b",
    r"\b(?:sole|absolute) discretion\b",
    r"\bmay (?:change|vary|amend) (?:these|the|any|all)\b[^.]*\bterms?\b",
    # Paying for every repair whatever the cause.
    r"\bregardless of (?:the )?(?:cause|fault|who)\b",
    r"\b(?:all|every|any) repairs?\b[^.]*\b(?:renter|tenant)'?s? (?:cost|expense)\b",
    r"\b(?:renter|tenant)\b[^.]*\b(?:pay|responsible)\w*\b[^.]*\b(?:all|every) repairs?\b",
    # Added after the dev half of the real test clauses (2026-10-08).
    # Rent up on short notice.
    r"\b(?:raise|increase)\w* the rent\b[^.]*\b(?:\d|one|two) weeks?'? notice\b",
    # Renter does upkeep the rental provider normally does.
    r"\b(?:renter|tenant)s?\b[^.]*\b(?:replace|undertake)\b[^.]*"
    r"\b(?:elements|fuses|washers|globes|maintenance|breakages)\b",
    # Charges for the agent's own services.
    r"\b(?:ancillary|service|administration|admin) charges?\b",
    # Paying rent or costs after leaving early, or a letting fee.
    r"\buntil (?:such time as )?a new (?:renter|tenant)\b",
    r"\bliable for the rent\b",
    r"\bletting fee\b",
    r"\bre-?letting costs\b",
    r"\bcontinue to pay rent\b",
    r"\bmore than \d+ days'? (?:written )?notice to end\b",
    # Rules about visitors, parties, absences, or insurance the renter must buy.
    r"\b(?:visitors?|guests?|part(?:y|ies))\b[^.]*\b(?:consent|permission)\b",
    r"\b(?:take out|obtain|hold|buy|purchase|maintain)\b[^.]*\binsurance\b",
    r"\babsent\b",
    # Added after the 20 Oct external synthetic leases (evaluation fix 4). They were tuned on
    # those 80 leases, so judge them on other data (the public test clauses).
    # Giving up a right, or keeping disputes away from VCAT / CAV / RDRV.
    r"\bwaive\w*\b",
    r"\barbitrat\w*\b",
    r"\b(?:not|never) (?:to )?(?:seek|apply|contact|challenge|approach)\b[^.]*"
    r"\b(?:VCAT|tribunal|Consumer Affairs|CAV|RDRV|dispute service)\b",
    r"\b(?:VCAT|tribunal)\b[^.]*\bexcluded\b",
    # Governing law or a forum outside Victoria.
    r"\b(?:governing law|governed by)\b(?![^.]*\bVictoria)",
    r"\b(?:heard|resolved|decided) (?:exclusively|solely|only) (?:in|by)\b",
    r"\bvenue\b",
    # The renter pays the provider's legal or tribunal costs, or covers the provider's losses.
    r"\b(?:legal|arbitration|filing|attorney'?s?) (?:costs?|fees?|charges?)\b",
    r"\bindemnif\w*\b",
    r"\bcover every loss\b",
    # A bond or deposit that is not returned, not lodged, or held back.
    r"\bnon-?(?:refundable|returnable)\b",
    r"\b(?:not|never) (?:be )?(?:lodged?|registered?|submit\w*)\b[^.]*"
    r"\b(?:RTBA|bond|security|Bond Authority)\b",
    r"\b(?:pet|animal|key|amenities|restoration|room) (?:security )?(?:deposit|bond)\b",
    r"\binterest\b[^.]*\bon (?:the )?bond\b|\binvestment returns\b",
    r"\bbond\b[^.]*\b(?:held|kept|retained) for \d+ days\b",
    # Changing the locks or removing the renter.
    r"\b(?:change|replace|changing|replacing)\w* the locks?\b",
    r"\block-?outs?\b",
    r"\bdeactivate\b",
    r"\bremove the occupants?\b",
    r"\bwithout (?:a |any )?(?:notice|cause|court order|tribunal)\b",
    # Cameras and privacy.
    r"\b(?:cameras?|CCTV|surveillance)\b",
    r"\bphotos? of (?:the )?(?:renter|tenant|occupant)\b",
    # Late-payment penalties and fines.
    r"\d\s?%\s*(?:per|a|each|of outstanding rent per) (?:day|week)\b",
    r"\b(?:fine|penalty)\b[^.]*\$\s?\d|\$\s?\d[^.]*\b(?:fine|penalty)\b",
    r"\bpenalty interest\b",
    r"\b(?:termination|exit|departure) penalty\b",
    # How rent must be paid.
    r"\bcheques?\b",
    r"\b(?:only cash|cash only)\b",
    r"\d\s?%[^.]*\b(?:charge|fee|surcharge)\b",
    r"\b(?:app|portal)\b[^.]*\b(?:charges?|fees?)\b",
    # Rent in advance beyond the usual first month.
    r"\b(?:upfront|up front)\b",
    r"\b(?:two|three|four|five|six|seven|eight|\d+) (?:weeks|months)'?(?: of)? rent\b[^.]*"
    r"\bin advance\b",
    r"\bfirst (?:two|three|four|five|six) months of rent\b",
    # Rent increases more often than yearly, on short notice, or automatic.
    r"\b(?:increase|review|escalat)\w*\b[^.]*\bevery (?:[1-9]|1[01]|one|two|three|four|"
    r"five|six|seven|eight|nine|ten|eleven) months?\b",
    r"\b(?:increase|review|escalat)\w*\b[^.]*\bevery (?:\d+|thirty) (?:days?|weeks?)\b",
    r"\b(?:increase|review|escalat)\w*\b[^.]*\bevery (?:day|week|month|quarter)\b",
    r"\b(?:increase|review|escalat)\w*\b[^.]*\b(?:[1-9]|[1-5]\d) days'? (?:written |prior )?"
    r"notice\b",
    r"\bincrease\w* (?:the )?rent at any time\b",
    r"\bautomatic\w*\b[^.]*\d+\s?% increase\b",
    # Repairs and costs moved to the renter.
    r"\b(?:as is|as-is)\b",
    r"\b(?:first|up to) \$\s?\d[^.]*\b(?:repairs?|each)\b",
    r"\b(?:renter|tenant)\b[^.]*\b(?:responsible|perform|pay|install)\w*\b[^.]*"
    r"\b(?:structural|vermin|termite|smoke alarms?)\b",
    r"\binsurance (?:claim )?excess\b|\bexcess under\b",
    r"\bregardless of\b",
    r"\b(?:never|not) call a repairer\b",
    # House rules beyond the usual: curfews, guests, occupants, who may live there.
    r"\bcurfew\b|\bindoors by\b",
    r"\b(?:guests?|visitors?)\b[^.]*\b(?:police checks?|\$\s?\d|payment)\b",
    r"\bonly suitable for\b",
    r"\bno pets\b|\bpets? (?:are )?(?:not permitted|prohibited)\b",
    # Paying for water or utilities that are not separately metered.
    r"\bnot separately metered\b|\bmaster-?meter\w*\b",
    r"\bnot (?:publicly )?discuss\b",
    # Ending or changing the tenancy on the provider's terms.
    r"\bautomatic(?:ally)? (?:renew\w*|convert\w*)\b",
    r"\brelocat\w*\b",
    r"\bdeemed\b[^.]*\b(?:new|undamaged|accepted)\b",
)

# Never `review`: a clause that only says something is NOT charged, or a cost that applies
# only if a stated cause makes it necessary (e.g. cleaning required because of a pet).
NO_CHARGE_PATTERN: Final = (
    r"\b(?:no|not|without)\b[^.]*\b(?:fee|charge|levy)\b"
    r"|\bif (?:\w+ ){0,3}required because\b"
    r"|\bno (?:extra |additional |further )?(?:pet )?(?:bond|deposit)\b"
)

# Tie-break: when two categories have the same number of hits, the earlier one wins.
# This follows ANNOTATION.md: an early-ending payment is break_lease, keeping bond is bond.
TIE_ORDER: Final = (
    ClauseCategory.BREAK_LEASE,
    ClauseCategory.BOND,
    ClauseCategory.RENT_INCREASE,
    ClauseCategory.ENTRY,
    ClauseCategory.FEES,
    ClauseCategory.REPAIRS,
    ClauseCategory.OTHER,
)


_STRAIGHT: Final = str.maketrans({chr(0x2019): "'", chr(0x2018): "'"})


def _straight_quotes(text: str) -> str:
    """Curly apostrophes (U+2019, U+2018) as straight ones, so a Word lease's "24 hours'
    notice" matches `hours'? notice`. NFKC (dataset.normalise) leaves them alone.
    """
    return text.translate(_STRAIGHT)


def _compile(patterns: Sequence[str]) -> list[re.Pattern[str]]:
    return [re.compile(p, re.IGNORECASE) for p in patterns]


def _table_sha() -> str:
    """sha256 of every pattern, so the model id changes whenever the rules change."""
    parts: list[str] = []
    for category, patterns in CATEGORY_PATTERNS.items():
        parts.append(category.value)
        parts.extend(patterns)
    parts.append("review")
    parts.extend(REVIEW_PATTERNS)
    parts.append(NO_CHARGE_PATTERN)
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


class KeywordClassifier:
    """Rule-based ClauseClassifier. Deterministic; no model weights."""

    IS_STUB: ClassVar[bool] = False

    def __init__(self) -> None:
        self._categories = {c: _compile(p) for c, p in CATEGORY_PATTERNS.items()}
        self._review = _compile(REVIEW_PATTERNS)
        self._no_charge = re.compile(NO_CHARGE_PATTERN, re.IGNORECASE)
        self.model_id = f"keywords-v2@{_table_sha()[:12]}"

    def category_scores(self, text: str) -> dict[ClauseCategory, float]:
        """Share of keyword hits per category (sums to 1). No hits at all means `other`."""
        hits = {c: 0 for c in ClauseCategory}
        for category, patterns in self._categories.items():
            for pattern in patterns:
                hits[category] += len(pattern.findall(text))
        total = sum(hits.values())
        if total == 0:
            return {c: (1.0 if c is ClauseCategory.OTHER else 0.0) for c in ClauseCategory}
        return {c: hits[c] / total for c in ClauseCategory}

    def is_review(self, text: str) -> bool:
        """True when any review pattern matches (and it is not a "no fee" statement)."""
        text = _straight_quotes(text)
        if self._no_charge.search(text):
            return False
        return any(pattern.search(text) for pattern in self._review)

    def classify(self, clauses: Sequence[Clause]) -> list[ClauseLabel]:
        """One label per clause, in input order."""
        labels = []
        for clause in clauses:
            text = _straight_quotes(normalise(clause.text))
            scores = self.category_scores(text)
            # Highest score wins; ties go to the earlier category in TIE_ORDER.
            category = max(TIE_ORDER, key=lambda c: (scores[c], -TIE_ORDER.index(c)))
            risk_score = REVIEW_SCORE if self.is_review(text) else OK_SCORE
            labels.append(
                ClauseLabel(
                    clause_id=clause.clause_id,
                    category=category,
                    risk=Risk.REVIEW if risk_score >= THRESHOLD else Risk.OK,
                    category_scores=scores,
                    risk_score=risk_score,
                    model_id=self.model_id,
                )
            )
        return labels
