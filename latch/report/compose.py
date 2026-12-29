"""Deterministic English reports from the unchanged shared context port."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import ClassVar, cast

import yaml

from latch.config.report import ReportSettings
from latch.contracts import (
    Citation,
    Flag,
    Locale,
    Outcome,
    Referral,
    Report,
    ReportContext,
    ReportItem,
    RuleResult,
    SectionText,
    Severity,
)
from latch.contracts.ports import CitationResolver

from .fmt import clip, render
from .verdict import verdict

LOCALES_DIR = Path(__file__).parent / "locales"
RETROSPECTIVE_FILE = Path(__file__).parent / "retrospective.yaml"
SEVERITY_ORDER = {Severity.HIGH: 0, Severity.MEDIUM: 1, Severity.LOW: 2}
ASSESSED = {Outcome.BREACH, Outcome.COMPLIANT, Outcome.NOT_APPLICABLE}
HEADING_MAX_WORDS = 8  # a flagged clause this short next to its body is just its heading
# Labels from the keyword tagger have a model id starting with this (latch/classifier/
# keywords.py). In llm mode it means the model call failed and the lease fell back to
# keywords, which find far fewer clauses, so the report says so. (A string, not an import:
# report must not import classifier.)
KEYWORD_MODEL_ID_PREFIX = "keywords"


def heading_duplicates(ctx: ReportContext) -> set[str]:
    """Flag ids to leave out: a heading-sized clause ("SC2 Funds before key collection")
    flagged with the same category as the clause right next to it, which is flagged too.

    The segmenter normally keeps a heading with its body; this is a safety net for when it
    can't (e.g. a photo). Only the short one goes: two real clauses that happen to sit side
    by side with the same category are both kept.
    """
    flagged = {
        f.clause_id: f.flag_id
        for f in ctx.determination.flags
        if f.origin == "classifier" and f.clause_id is not None
    }
    category = {label.clause_id: label.category for label in ctx.labels}
    by_ordinal = {c.ordinal: c for c in ctx.clauses if c.clause_id in flagged}
    drop: set[str] = set()
    for ordinal, clause in by_ordinal.items():
        if len(clause.text.split()) > HEADING_MAX_WORDS:
            continue
        for near in (by_ordinal.get(ordinal - 1), by_ordinal.get(ordinal + 1)):
            if (
                near is not None
                and len(near.text.split()) > HEADING_MAX_WORDS
                and category.get(near.clause_id) == category.get(clause.clause_id)
            ):
                drop.add(flagged[clause.clause_id])
                break
    return drop


def load_locale(locale: Locale) -> dict[str, str]:
    """Load English templates, rejecting unsupported locales and non-text values."""
    if locale != "en":
        raise ValueError("Only English report templates are available")
    raw: object = yaml.safe_load((LOCALES_DIR / f"{locale}.yaml").read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("locale must be a mapping")
    templates = {k: v for k, v in raw.items() if k != "_meta"}
    if not all(isinstance(k, str) and isinstance(v, str) for k, v in templates.items()):
        raise ValueError("locale templates must have string keys and values")
    return cast(dict[str, str], templates)


@dataclass(frozen=True, slots=True)
class Retrospective:
    """A provision deemed in force before the first version that printed it.

    Dates are `datetime.date`; `in_force_from` inclusive, `text_from` the day its text first
    appears in the corpus (so the deeming period is [in_force_from, text_from)).
    """

    act_id: str
    section_id: str
    in_force_from: date
    text_from: date

    def covers(self, citation: Citation, on: date) -> bool:
        return (
            citation.act_id == self.act_id
            and str(citation.section_id) == self.section_id
            and self.in_force_from <= on < self.text_from
        )


def load_retrospective(path: Path = RETROSPECTIVE_FILE) -> tuple[Retrospective, ...]:
    """Read `retrospective.yaml` (see the file's header for what an entry means)."""
    raw: object = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    if not isinstance(raw, list):
        raise ValueError("retrospective.yaml must be a list")
    entries = []
    for row in raw:
        frm, to = row["in_force_from"], row["text_from"]
        if not (isinstance(frm, date) and isinstance(to, date) and frm < to):
            raise ValueError(f"bad retrospective dates for {row.get('section_id')!r}")
        entries.append(Retrospective(str(row["act_id"]), str(row["section_id"]), frm, to))
    return tuple(entries)


def disclosure_key(rule_id: str, version: int) -> str:
    """Locale key of a rule version's disclosure line (P7.2): `rule.<id>.v<n>.disclosure`."""
    return f"rule.{rule_id}.v{version}.disclosure"


def _disclosure(result: RuleResult | None, templates: Mapping[str, str]) -> str | None:
    if result is None or result.rule_version is None:
        return None
    return templates.get(disclosure_key(result.rule_id, result.rule_version))


def verification(citation: Citation) -> str:
    """Keep legacy non-pending citations distinct from certified citations.

    Contract 1.0 loses machine/certified status. A future 1.1 object can expose
    verification; this adapter does not edit or infer the shared contract.
    """
    status: object = getattr(citation, "verification", None)
    if status in ("pending", "machine_verified", "certified"):
        return str(status)
    return "pending" if citation.pending_review else "unknown"


class Composer:
    """Render supplied results; no LLM, legal arithmetic or model decisions."""

    IS_STUB: ClassVar[bool] = False

    def __init__(self, citations: CitationResolver, settings: ReportSettings) -> None:
        self._citations = citations
        self._settings = settings
        self._locales = {"en": load_locale("en")}
        self._retrospective = load_retrospective()

    async def compose(self, ctx: ReportContext, locale: Locale) -> Report:
        """Render English; accept legacy locale arguments without translating.

        The shared port is unchanged. Returned reports explicitly declare en,
        including when an older caller supplies a different supported locale.
        """
        templates = self._locales["en"]
        babel_locale = "en_AU"
        d = ctx.determination
        results = {r.rule_id: r for r in d.results}
        duplicates = heading_duplicates(ctx)
        items = tuple(
            [
                await self._item(
                    ctx,
                    flag,
                    results.get(flag.rule_id) if flag.rule_id else None,
                    templates,
                    babel_locale,
                )
                for flag in sorted(
                    (f for f in d.flags if f.flag_id not in duplicates),
                    key=lambda f: (
                        f.outcome is not Outcome.BREACH,
                        SEVERITY_ORDER[f.severity],
                        f.flag_id,
                    ),
                )
            ]
        )
        checked, not_checked = [], []
        for result in sorted(d.results, key=lambda r: r.rule_id):
            scope = templates[f"rule.{result.rule_id}.scope"]
            if result.enabled and result.outcome in ASSESSED:
                checked.append(scope)
            else:
                # `enabled` is also False when no version was picked (no anchor date, or no
                # version in force): that is missing information, not a switched-off rule.
                disabled = result.rule_version is not None and not result.enabled
                reason = "disabled" if disabled else result.outcome.value
                if result.reason_code == "no_version_in_force":  # e.g. s 539 outside 2020-21
                    reason = "no_version_in_force"
                not_checked.append(f"{scope} — {templates[f'scope.reason.{reason}']}")
            disclosure = _disclosure(result, templates) if result.enabled else None
            if disclosure:  # what the rule assumes about facts the lease cannot show (P7.2)
                not_checked.append(f"{scope} — {disclosure}")
        if any(lb.model_id.startswith(KEYWORD_MODEL_ID_PREFIX) for lb in ctx.labels):
            not_checked.append(templates["scope.not_checked.keyword_classifier"])
        not_checked.append(templates["scope.not_checked.general"])
        v = verdict(d)
        return Report(
            document_id=d.document_id,
            locale="en",
            verdict=v,
            headline=templates[f"verdict.{v.value}.headline"],
            summary=render(
                templates[f"verdict.{v.value}.summary"],
                {"count": str(len(items))},
                babel_locale=babel_locale,
            ),
            items=items,
            checked=tuple(checked),
            not_checked=tuple(not_checked),
            referrals=self._referrals(ctx, templates),
            disclaimer=templates["disclaimer"],
            rule_pack_sha=d.rule_pack_sha,
            engine_version=d.engine_version,
        )

    async def _item(
        self,
        ctx: ReportContext,
        flag: Flag,
        result: RuleResult | None,
        templates: Mapping[str, str],
        babel_locale: str,
    ) -> ReportItem:
        params = {**flag.params, **(result.params if result else {})}
        citation = flag.citation or (result.citation if result else None)
        label, excerpt = await self._citation(citation, result, templates, babel_locale)
        clause = next((c for c in ctx.clauses if c.clause_id == flag.clause_id), None)
        parts = {
            part: render(templates[f"{flag.message_key}.{part}"], params, babel_locale=babel_locale)
            for part in ("title", "body", "next_action")
        }
        disclosure = _disclosure(result, templates) if flag.origin == "rule" else None
        if disclosure:
            parts["body"] = f"{parts['body']} {disclosure}"
        return ReportItem(
            flag_id=flag.flag_id,
            outcome=flag.outcome,
            severity=flag.severity,
            title=parts["title"],
            body=parts["body"],
            next_action=parts["next_action"],
            quoted_clause=clip(clause.text, 300) if clause else None,
            citation_label=label,
            citation_excerpt=excerpt,
        )

    async def _citation(
        self,
        citation: Citation | None,
        result: RuleResult | None,
        templates: Mapping[str, str],
        babel_locale: str,
    ) -> tuple[str | None, str | None]:
        if citation is None:
            return None, None
        status = verification(citation)
        if status == "pending":
            return templates["citation.pending"], None
        note = templates.get(f"citation.{status}", "")
        if result is None or result.anchor_date is None:
            return " ".join(filter(None, [templates["citation.unavailable"], note])), None
        anchor = result.anchor_date
        label_key, label_on, text_on = "citation.label", anchor, anchor
        section = await self._citations.resolve(citation, on=anchor)
        if section is None:
            # A provision deemed in force before any version printed it: quote it as inserted.
            retro = next((r for r in self._retrospective if r.covers(citation, anchor)), None)
            if retro is not None:
                label_key, label_on, text_on = (
                    "citation.label_retrospective",
                    retro.in_force_from,
                    retro.text_from,
                )
                section = await self._citations.resolve(citation, on=text_on)
        if section is None or not _same_provision_on(section, citation, text_on):
            return " ".join(filter(None, [templates["citation.unavailable"], note])), None
        instrument = templates.get(f"instrument.{citation.act_id}", citation.act_id)
        label = render(
            templates[label_key],
            {
                "section_id": str(section.section_id),
                "instrument": instrument,
                "on": label_on.isoformat(),
            },
            babel_locale=babel_locale,
        )
        return " ".join(filter(None, [label, note])), clip(
            section.body,
            self._settings.citation_excerpt_chars,
            sentences=True,
        )

    def _referrals(self, ctx: ReportContext, templates: Mapping[str, str]) -> tuple[Referral, ...]:
        keys = ["tenants_vic"]
        if ctx.determination.flags:
            keys.insert(0, "cav")
        if any(f.rule_id and ".bond." in f.rule_id for f in ctx.determination.flags):
            keys.insert(0, "rtba")
        return tuple(
            Referral(
                key=key,
                name=templates[f"referral.{key}.name"],
                url=self._settings.referral_urls[key],
                reason=templates[f"referral.{key}.reason"],
            )
            for key in keys
        )


def _same_provision_on(section: SectionText, citation: Citation, on: date) -> bool:
    """The resolver answered the question asked: same instrument and section, text in force on `on`.

    The version is deliberately not compared: `Citation.act_version` is the version in force at
    the rule's boundary, while `SectionText.version_no` is where this wording first appeared, and
    a section can be reworded inside one rule version (s 44 at v101, s 406 at v114; P7.1).
    """
    return (
        section.act_id == citation.act_id
        and section.section_id == citation.section_id
        and section.valid_from <= on
        and (section.valid_to is None or on < section.valid_to)
    )
