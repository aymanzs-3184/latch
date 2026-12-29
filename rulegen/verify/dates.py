"""V8 — every date in the pack is a real commencement date. Build-level: a failure stops it.

§4: "every effective_from / effective_to equals a versions.json commencement date; where a
Gazette proclamation or amending Act is found, the dates agree."

`tests.md` calls a typo'd commencement date "the most dangerous kind of legal bug, because
every test written against the typo passes". This check is the answer to it: no date in the pack
is ever written by a model or by hand, every one is copied from `versions.json`, and V8 proves
it by looking each one up again.

It also verifies the two claims `sources.yaml` makes about revocation — that the instrument
named in `revoked_by` really does revoke this one — because a wrong `revoked_by` would silently
take a whole set of Regulations out of force and change which threshold applies.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date
from pathlib import Path

from rulegen.acquire import load_sources
from rulegen.corpus import Corpus
from rulegen.intervals import Interval
from rulegen.verify import CheckResult

NAME = "dates are real commencement dates"
REVOCATION_NAME = "a revoked instrument really is revoked by the instrument named"


def commencement_dates(corpus: Corpus) -> set[date]:
    """Every date on which any instrument in the corpus commenced a version."""
    return set(corpus.commencement_dates())


def check_interval(
    interval: Interval, corpus: Corpus, *, grounded: Mapping[date, str] | None = None
) -> list[CheckResult]:
    """V8 for one interval: its start, its end, and the boundary it names.

    `grounded` holds the bounds of displaced periods (rulegen/resolutions.py) that the law
    states in words rather than by commencing a version — RTA s 535: Part 16 "is taken always
    to have had effect on and after 29 March 2020". Such a date is accepted with where it is
    stated; any other non-commencement date still fails.
    """
    known = commencement_dates(corpus)
    stated = grounded or {}
    out: list[CheckResult] = []

    if interval.start in known:
        out.append(CheckResult("V8", NAME, "passed", f"start {interval.start} is a commencement"))
    elif interval.start in stated:
        out.append(
            CheckResult("V8", NAME, "passed", f"start {interval.start} {stated[interval.start]}")
        )
    else:
        out.append(
            CheckResult("V8", NAME, "failed", f"start {interval.start} is not a commencement date")
        )

    if interval.end is None:
        out.append(CheckResult("V8", NAME, "passed", "open interval: no end to check"))
    elif interval.end in known:
        out.append(CheckResult("V8", NAME, "passed", f"end {interval.end} is a commencement"))
    elif interval.end in stated:
        out.append(CheckResult("V8", NAME, "passed", f"end {interval.end} {stated[interval.end]}"))
    else:
        out.append(
            CheckResult("V8", NAME, "failed", f"end {interval.end} is not a commencement date")
        )

    out.append(_boundary_check(interval, corpus, known, stated))
    return out


def _boundary_check(
    interval: Interval, corpus: Corpus, known: set[date], stated: Mapping[date, str]
) -> CheckResult:
    """V8 on the instrument version the interval names as having opened it."""
    boundary = interval.boundary
    if boundary is None and interval.start in stated and interval.start not in known:
        # A start the law states (an in-force window's backdated first day): no instrument
        # commenced that day, so there is no boundary to name, and the start is grounded above.
        return CheckResult(
            "V8",
            NAME,
            "passed",
            f"start {interval.start} is stated in the law, not commenced; no boundary to name",
        )
    if boundary is None:
        return CheckResult(
            "V8",
            NAME,
            "inconclusive",
            "no instrument commenced on this date, so the interval names no boundary",
        )
    meta = next(
        (v for v in corpus.versions(boundary.act_id) if v.version_label == boundary.version_label),
        None,
    )
    if meta is None:
        return CheckResult(
            "V8",
            NAME,
            "failed",
            f"boundary {boundary.act_id} v{boundary.version_label} is not in the index",
        )
    if meta.effective_from != interval.start:
        return CheckResult(
            "V8",
            NAME,
            "failed",
            f"boundary {boundary.act_id} v{boundary.version_label} commenced "
            f"{meta.effective_from}, but the interval starts {interval.start}",
        )
    return CheckResult(
        "V8",
        NAME,
        "passed",
        f"boundary {boundary.act_id} v{boundary.version_label} commenced {interval.start}",
    )


def check_revocations(corpus: Corpus, sources: Path) -> list[CheckResult]:
    """Each `revoked_by` claim, checked against the revoking instrument's own text.

    Victorian regulations revoke their predecessor by name — "The Residential Tenancies
    Regulations 2019 are revoked" — so the claim is checkable. A revoking instrument we cannot
    read (PDF-only) gives `inconclusive`, not a pass.
    """
    out: list[CheckResult] = []
    titles = {s.instrument_id: s.title for s in load_sources(sources)}
    for source in load_sources(sources):
        if source.revoked_by is None:
            continue
        title = titles.get(source.instrument_id, source.instrument_id)
        # The revoking provision is in the revoking instrument's FIRST version.
        versions = corpus.versions(source.revoked_by)
        if not versions:
            out.append(
                CheckResult(
                    "V8",
                    REVOCATION_NAME,
                    "failed",
                    f"{source.instrument_id} names {source.revoked_by} as its revoker, but that "
                    "instrument is not in the index",
                )
            )
            continue
        sections = corpus.sections(source.revoked_by, versions[0].version_label)
        if not sections:
            out.append(
                CheckResult(
                    "V8",
                    REVOCATION_NAME,
                    "inconclusive",
                    f"{source.revoked_by} v{versions[0].version_label} has no text layer "
                    f"(PDF only), so the revocation of {source.instrument_id} cannot be read",
                )
            )
            continue
        pattern = re.compile(re.escape(title) + r"\b", re.IGNORECASE)
        found = next(
            (s for s in sections.values() if "revok" in s.text.lower() and pattern.search(s.text)),
            None,
        )
        if found is None:
            out.append(
                CheckResult(
                    "V8",
                    REVOCATION_NAME,
                    "failed",
                    f"{source.revoked_by} has no provision revoking {title!r}",
                )
            )
        else:
            out.append(
                CheckResult(
                    "V8",
                    REVOCATION_NAME,
                    "passed",
                    f"{source.revoked_by} s{found.section_id} revokes {title!r}; "
                    f"{source.instrument_id} ceases {corpus.cessation(source.instrument_id)}",
                )
            )
    return out


__all__ = ["NAME", "REVOCATION_NAME", "check_interval", "check_revocations", "commencement_dates"]
