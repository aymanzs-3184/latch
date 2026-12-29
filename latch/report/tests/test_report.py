"""Behaviour tests for report decisions, language and citation provenance."""

import re
from datetime import date
from typing import Literal

import pytest
from pydantic import TypeAdapter

from latch.config import Settings
from latch.contracts import (
    FIXTURES_DIR,
    Citation,
    Clause,
    ClauseLabel,
    ConcernCode,
    Determination,
    LeaseExtraction,
    Locale,
    Outcome,
    ReportContext,
    SectionText,
    Severity,
    Verdict,
)
from latch.report import build_composer, served_locale
from latch.report.banned import BANNED
from latch.report.compose import disclosure_key, load_locale, load_retrospective
from latch.report.fmt import clip, render
from latch.report.verdict import verdict


def context() -> ReportContext:
    def load(name: str) -> str:
        return (FIXTURES_DIR / name).read_text(encoding="utf-8")

    return ReportContext(
        determination=Determination.model_validate_json(load("determination_breach.json")),
        clauses=tuple(TypeAdapter(list[Clause]).validate_json(load("clauses.json"))),
        labels=tuple(TypeAdapter(list[ClauseLabel]).validate_json(load("labels.json"))),
        extraction=LeaseExtraction.model_validate_json(load("extraction_ok.json")),
    )


class Resolver:
    def __init__(self, section: SectionText | None = None) -> None:
        self.section = section
        self.calls: list[tuple[Citation, date]] = []

    async def resolve(self, citation: Citation, on: date) -> SectionText | None:
        self.calls.append((citation, on))
        return self.section


def with_citation(
    ctx: ReportContext,
    citation: Citation,
    anchor: date | None = date(2024, 3, 1),
) -> ReportContext:
    result = ctx.determination.results[0].model_copy(
        update={
            "citation": citation,
            "anchor_date": anchor,
        }
    )
    flag = ctx.determination.flags[0].model_copy(update={"citation": citation})
    return ctx.model_copy(
        update={
            "determination": ctx.determination.model_copy(
                update={
                    "results": (result,),
                    "flags": (flag,),
                }
            )
        }
    )


def section(**overrides: str | int | None) -> SectionText:
    return SectionText.model_validate(
        {
            "act_id": "rta1997vic",
            "section_id": "31",
            "heading": "Test provision",
            "body": "Synthetic resolver text. " * 40,
            "version_no": 98,
            "valid_from": "2021-03-29",
            "valid_to": None,
            "text_sha": "a" * 64,
            **overrides,
        }
    )


@pytest.mark.parametrize("locale", ["en", "zh-Hans"])
async def test_report_is_english_for_current_and_legacy_callers(locale: Locale) -> None:
    ctx = context()
    composer = build_composer(Settings(), Resolver())
    result = await composer.compose(ctx, locale)
    assert result == await composer.compose(ctx, locale)
    assert result == await composer.compose(ctx, "en")
    assert result.locale == "en"
    assert result.verdict is Verdict.ISSUES_FOUND
    assert result.document_id == ctx.determination.document_id
    assert result.rule_pack_sha == ctx.determination.rule_pack_sha
    assert render("{value:money}", {"value": "3500"}, babel_locale="en_AU") in result.items[0].body
    assert len(result.items) == 2
    assert not result.checked  # fixture's rule is disabled
    assert result.not_checked
    assert result.items[0].citation_excerpt is None
    assert "bond" in result.items[0].body.lower()
    assert not re.search(r"[\u4e00-\u9fff]", result.model_dump_json())


@pytest.mark.parametrize("status", ["pending", "machine_verified", "certified"])
@pytest.mark.parametrize("locale", ["en", "zh-Hans"])
async def test_status_is_not_upgraded_to_lawyer_review(
    status: Literal["pending", "machine_verified", "certified"],
    locale: Locale,
) -> None:
    citation = Citation.model_validate(
        {"section_id": "31", "act_version": 98, "verification": status}
    )
    resolver = Resolver(section())
    composer = build_composer(Settings(), resolver)
    result = await composer.compose(with_citation(context(), citation), locale)
    item = result.items[0]
    label = item.citation_label
    assert label
    if status == "pending":
        assert not resolver.calls
        assert item.citation_excerpt is None
    elif status == "machine_verified":
        assert "not reviewed by a lawyer" in label
        assert item.citation_excerpt
    else:  # certified (D19): checked by the team, and it must say so rather than imply a lawyer
        assert "not reviewed" not in label
        assert "Latch team, not by a" in label
    if item.citation_excerpt:
        assert len(item.citation_excerpt) <= 400


async def test_machine_warning_survives_unavailable_citation_and_missing_anchor():
    cite = Citation(section_id="31", act_version=98, verification="machine_verified")
    for anchor in (date(2024, 3, 1), None):
        result = await build_composer(Settings(), Resolver()).compose(
            with_citation(context(), cite, anchor),
            "en",
        )
        assert "not reviewed by a lawyer" in (result.items[0].citation_label or "")
        assert result.items[0].citation_excerpt is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"act_id": "different"},
        {"section_id": "44"},
        {"valid_from": "2025-01-01"},
        {"valid_to": "2024-03-01"},
    ],
)
async def test_wrong_instrument_section_or_date_is_not_quoted(overrides):
    cite = Citation(section_id="31", act_version=98, verification="certified")
    composer = build_composer(Settings(), Resolver(section(**overrides)))
    result = await composer.compose(with_citation(context(), cite), "en")
    assert result.items[0].citation_excerpt is None
    assert "unavailable" in (result.items[0].citation_label or "")


async def test_regulation_reference_keeps_its_instrument():
    cite = Citation(
        act_id="rtr2021vic",
        section_id="17",
        act_version=1,
        verification="machine_verified",
    )
    composer = build_composer(
        Settings(),
        Resolver(
            section(
                act_id="rtr2021vic",
                section_id="17",
                version_no=1,
            )
        ),
    )
    result = await composer.compose(with_citation(context(), cite), "en")
    label = result.items[0].citation_label
    assert label is not None
    assert "Residential Tenancies Regulations 2021" in label
    assert "Residential Tenancies Act 1997" not in label


@pytest.mark.parametrize(
    "outcome,enabled,expected",
    [
        (Outcome.COMPLIANT, True, Verdict.NO_ISSUES_IN_SCOPE),
        (Outcome.NOT_APPLICABLE, True, Verdict.NO_ISSUES_IN_SCOPE),
        (Outcome.INSUFFICIENT_DATA, True, Verdict.COULD_NOT_ASSESS),
        (Outcome.NOT_ASSESSED, True, Verdict.COULD_NOT_ASSESS),
        (Outcome.COMPLIANT, False, Verdict.COULD_NOT_ASSESS),
    ],
)
def test_no_flags_verdict(outcome, enabled, expected):
    d = context().determination
    d = d.model_copy(
        update={
            "flags": (),
            "results": (d.results[0].model_copy(update={"outcome": outcome, "enabled": enabled}),),
        }
    )
    assert verdict(d) is expected
    assert verdict(d.model_copy(update={"results": ()})) is Verdict.COULD_NOT_ASSESS


def test_review_verdict():
    d = context().determination
    assert verdict(d.model_copy(update={"flags": (d.flags[1],)})) is Verdict.WORTH_ASKING


async def test_no_flags_report_has_no_fixture_items():
    ctx = context()
    ctx = ctx.model_copy(
        update={
            "determination": ctx.determination.model_copy(
                update={
                    "flags": (),
                    "results": (),
                }
            )
        }
    )
    report = await build_composer(Settings(), Resolver()).compose(ctx, "en")
    assert report.verdict is Verdict.COULD_NOT_ASSESS
    assert report.items == ()
    assert report.not_checked


def test_english_templates_cover_all_current_message_keys():
    en = load_locale("en")
    rules = (
        "vic.bond.maximum",
        "vic.bond.lodgement",
        "vic.rent_increase.notice_period",
        "vic.rent_increase.frequency",
        "vic.rent_increase.covid_suspension",
    )
    outcomes = ("breach", "compliant", "not_applicable", "insufficient_data", "not_assessed")
    for rule in rules:
        assert f"rule.{rule}.scope" in en
        for outcome in outcomes:
            for part in ("title", "body", "next_action"):
                assert f"rule.{rule}.{outcome}.{part}" in en


def test_copy_has_no_promises_outside_disclaimer():
    for locale in ("en",):
        for key, text in load_locale(locale).items():
            if key == "disclaimer":
                continue
            assert not any(re.search(pattern, text, re.I) for pattern in BANNED[locale]), key


@pytest.mark.parametrize("locale", ["en_AU"])
def test_formatting_is_strict(locale):
    assert "3,500.00" in render("{v:money}", {"v": "3500"}, babel_locale=locale)
    assert render("{v:date}", {"v": "2024-03-01"}, babel_locale=locale) == "01/03/2024"
    assert render("{v:int}", {"v": "90"}, babel_locale=locale) == "90"
    with pytest.raises(KeyError):
        render("{missing:money}", {}, babel_locale=locale)
    with pytest.raises(ValueError):
        render("{v:int}", {"v": "90.5"}, babel_locale=locale)
    with pytest.raises(ValueError):
        render("{v:date}", {"v": "2024-02-30"}, babel_locale=locale)


def test_clip_includes_ellipsis_in_limit_and_supports_unicode():
    assert (
        clip("First sentence. Second sentence has more text.", 25, sentences=True)
        == "First sentence.…"
    )
    assert len(clip("\u4e2d\u6587\u5185\u5bb9" * 100, 300)) <= 300
    assert len(clip("word " * 100, 300)) <= 300
    assert len(clip("word", 1)) <= 1


async def test_changed_engine_parameters_are_not_replaced_by_fixture_values():
    ctx = context()
    d = ctx.determination
    params = {"bond_amount": "4100.00", "cap": "2750.50"}
    ctx = ctx.model_copy(
        update={
            "determination": d.model_copy(
                update={
                    "results": (d.results[0].model_copy(update={"params": params}),),
                    "flags": (d.flags[0].model_copy(update={"params": params}),),
                }
            )
        }
    )
    report = await build_composer(Settings(), Resolver()).compose(ctx, "en")
    assert "$4,100.00" in report.items[0].body
    assert "$2,750.50" in report.items[0].body
    assert "$3,500.00" not in report.items[0].body


async def test_missing_engine_parameters_fail_instead_of_inventing_a_value():
    ctx = context()
    d = ctx.determination
    ctx = ctx.model_copy(
        update={
            "determination": d.model_copy(
                update={
                    "results": (d.results[0].model_copy(update={"params": {}}),),
                    "flags": (d.flags[0].model_copy(update={"params": {}}),),
                }
            )
        }
    )
    with pytest.raises(KeyError, match="bond_amount"):
        await build_composer(Settings(), Resolver()).compose(ctx, "en")


async def test_items_sort_breach_before_review_independently_of_input_order():
    ctx = context()
    d = ctx.determination
    ctx = ctx.model_copy(
        update={
            "determination": d.model_copy(
                update={
                    "flags": tuple(reversed(d.flags)),
                }
            )
        }
    )
    report = await build_composer(Settings(), Resolver()).compose(ctx, "en")
    assert [item.outcome for item in report.items] == [Outcome.BREACH, Outcome.REVIEW]


# --- heading duplicates: a heading flagged next to its own body --------------------------------


def _also_flag(ctx: ReportContext, clause_id: str, text: str) -> ReportContext:
    """Flag one more clause as a fees REVIEW, next to the fixture's flagged c0007 (fees)."""
    clauses = tuple(
        c.model_copy(update={"text": text}) if c.clause_id == clause_id else c for c in ctx.clauses
    )
    labels = tuple(
        lb.model_copy(update={"category": "fees", "risk": "review"})
        if lb.clause_id == clause_id
        else lb
        for lb in ctx.labels
    )
    review = next(f for f in ctx.determination.flags if f.origin == "classifier")
    extra = review.model_copy(update={"flag_id": f"clause:{clause_id}", "clause_id": clause_id})
    d = ctx.determination.model_copy(update={"flags": (*ctx.determination.flags, extra)})
    return ctx.model_copy(update={"clauses": clauses, "labels": labels, "determination": d})


async def test_a_heading_flagged_next_to_its_body_is_reported_once():
    ctx = _also_flag(context(), "c0006", "SC2 Fees and charges")
    report = await build_composer(Settings(), Resolver()).compose(ctx, "en")
    assert [i.flag_id for i in report.items] == ["rule:vic.bond.maximum@1", "clause:c0007"]


async def test_two_real_clauses_side_by_side_are_both_reported():
    text = "The renter must pay a $50 administration fee every time rent is paid by card."
    ctx = _also_flag(context(), "c0008", text)
    report = await build_composer(Settings(), Resolver()).compose(ctx, "en")
    assert {i.flag_id for i in report.items} >= {"clause:c0007", "clause:c0008"}


# --- P7.1: citations resolve by date, not by the rule's boundary version ----------------------


async def test_a_section_reworded_inside_a_rule_version_is_still_quoted():
    """s 31 v098 text, cited by a rule whose boundary version differs from the wording's."""
    cite = Citation(section_id="31", act_version=101, verification="certified")
    composer = build_composer(Settings(), Resolver(section(version_no=98)))
    item = (await composer.compose(with_citation(context(), cite), "en")).items[0]
    assert item.citation_excerpt
    assert "as in force on 01/03/2024" in (item.citation_label or "")


def test_retrospective_entries_are_well_formed():
    entries = load_retrospective()
    assert entries
    assert all(e.in_force_from < e.text_from for e in entries)


# --- P7.2: disclosures ------------------------------------------------------------------------


def _for_version(ctx: ReportContext, version: int, *, flagged: bool) -> ReportContext:
    d = ctx.determination
    result = d.results[0].model_copy(update={"rule_version": version, "enabled": True})
    flags = d.flags if flagged else tuple(f for f in d.flags if f.origin != "rule")
    return ctx.model_copy(
        update={"determination": d.model_copy(update={"results": (result,), "flags": flags})}
    )


async def test_a_disclosure_is_added_to_the_item_and_to_not_checked():
    en = load_locale("en")
    text = en[disclosure_key("vic.bond.maximum", 3)]
    report = await build_composer(Settings(), Resolver()).compose(
        _for_version(context(), 3, flagged=True), "en"
    )
    assert report.items[0].body.endswith(text)
    assert f"Bond amount — {text}" in report.not_checked
    assert "section 33" in text


async def test_a_disclosure_is_listed_even_when_nothing_was_flagged():
    report = await build_composer(Settings(), Resolver()).compose(
        _for_version(context(), 3, flagged=False), "en"
    )
    assert any("section 33" in line for line in report.not_checked)
    assert all("section 33" not in item.body for item in report.items)


async def test_a_version_without_a_disclosure_adds_nothing():
    report = await build_composer(Settings(), Resolver()).compose(
        _for_version(context(), 99, flagged=True), "en"
    )
    assert all("section 33" not in line for line in report.not_checked)
    assert "section 33" not in report.items[0].body


async def test_a_disabled_rule_lists_no_disclosure():
    ctx = _for_version(context(), 3, flagged=False)
    d = ctx.determination
    ctx = ctx.model_copy(
        update={
            "determination": d.model_copy(
                update={"results": (d.results[0].model_copy(update={"enabled": False}),)}
            )
        }
    )
    report = await build_composer(Settings(), Resolver()).compose(ctx, "en")
    assert all("section 33" not in line for line in report.not_checked)


def test_disclosures_obey_the_copy_rules():
    for key, text in load_locale("en").items():
        if key.endswith(".disclosure"):
            assert "{" not in text, key  # appended verbatim, never rendered
            assert len(text) <= 500, key


# --- P7.3: served locale ----------------------------------------------------------------------


def test_zh_hans_is_served_and_cached_as_english():
    assert served_locale("en") == "en"
    assert served_locale("zh-Hans") == "en"


# --- not_checked reasons -----------------------------------------------------------------------


def _unpicked(ctx: ReportContext, outcome: Outcome, reason_code: str) -> ReportContext:
    """The engine's result when no version was picked: rule_version None, enabled False."""
    d = ctx.determination
    result = d.results[0].model_copy(
        update={
            "rule_version": None,
            "enabled": False,
            "anchor_date": None,
            "outcome": outcome,
            "reason_code": reason_code,
            "citation": None,
            "inputs": {},
            "computed": {},
            "params": {},
        }
    )
    flags = tuple(f for f in d.flags if f.origin != "rule")
    return ctx.model_copy(
        update={"determination": d.model_copy(update={"results": (result,), "flags": flags})}
    )


@pytest.mark.parametrize(
    ("outcome", "reason_code", "expected"),
    [
        (Outcome.INSUFFICIENT_DATA, "missing_anchor:bond_paid_date", "insufficient_data"),
        (Outcome.NOT_ASSESSED, "no_version_in_force", "no_version_in_force"),
    ],
)
async def test_a_rule_with_no_version_picked_is_not_called_disabled(outcome, reason_code, expected):
    en = load_locale("en")
    report = await build_composer(Settings(), Resolver()).compose(
        _unpicked(context(), outcome, reason_code), "en"
    )
    assert f"Bond amount — {en[f'scope.reason.{expected}']}" in report.not_checked
    assert all(en["scope.reason.disabled"] not in line for line in report.not_checked)


async def test_a_switched_off_version_is_still_called_disabled():
    en = load_locale("en")
    ctx = _for_version(context(), 1, flagged=False)
    d = ctx.determination
    off = d.results[0].model_copy(update={"enabled": False})
    ctx = ctx.model_copy(update={"determination": d.model_copy(update={"results": (off,)})})
    report = await build_composer(Settings(), Resolver()).compose(ctx, "en")
    assert f"Bond amount — {en['scope.reason.disabled']}" in report.not_checked


# --- concern codes (contract 1.4.0): a review flag says why --------------------------------------


def test_every_concern_has_a_title_body_and_next_action():
    en = load_locale("en")
    for concern in ConcernCode:
        for part in ("title", "body", "next_action"):
            assert en.get(f"clause.concern.{concern.value}.review.{part}"), (concern, part)


async def test_a_concern_flag_is_worded_by_its_concern_and_sorted_by_its_severity():
    ctx = context()
    review = next(f for f in ctx.determination.flags if f.origin == "classifier")
    waiver = review.model_copy(
        update={
            "message_key": "clause.concern.rights_waiver.review",
            "severity": Severity.HIGH,
            "params": {"category": "other", "concern": "rights_waiver"},
        }
    )
    flags = tuple(waiver if f is review else f for f in ctx.determination.flags)
    ctx = ctx.model_copy(
        update={"determination": ctx.determination.model_copy(update={"flags": flags})}
    )
    report = await build_composer(Settings(), Resolver()).compose(ctx, "en")
    item = next(i for i in report.items if i.flag_id == review.flag_id)
    assert item.title == "You are asked to give up a right"
    assert item.outcome is Outcome.REVIEW  # a concern never upgrades a flag


# --- keyword fallback: the report says the clause check ran in reduced mode ---------------------


async def test_keyword_labels_add_a_reduced_mode_line_to_not_checked():
    ctx = context()
    keywords = tuple(lb.model_copy(update={"model_id": "keywords-v2@abc"}) for lb in ctx.labels)
    reduced = load_locale("en")["scope.not_checked.keyword_classifier"]
    composer = build_composer(Settings(), Resolver())

    report = await composer.compose(ctx.model_copy(update={"labels": keywords}), "en")
    assert reduced in report.not_checked
    assert "reduced" in reduced

    report = await composer.compose(ctx, "en")  # model labels: no reduced-mode line
    assert reduced not in report.not_checked
