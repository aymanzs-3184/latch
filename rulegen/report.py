"""RG9 — `rulegen/out/report.md` and the generated block of `docs/LEGAL_REVIEW.md`.

§5: "report.py -> out/report.md (per rule x interval: values, quotes, check grid)". Every rule
version gets a fixed V1-V15 grid; every discovery interval is listed against the version it
falls in. §4: a rule that is not enabled "is listed in docs/LEGAL_REVIEW.md (generated), with
the failing check" — `write_legal_review` does that, between its own markers, after the legal
worklist's block (which `python -m latch.legal worklist` owns).

The report's job is to let a person decide whether to trust the pack without reading the
evidence JSON. So it leads with what is **off and why**, not with what passed: a rule that is
disabled and does not say why is a rule nobody will ever turn on.

§4's caveat is reproduced at the top verbatim, because it is the single most important sentence
in the whole generator: the checks show that each value is what the text says, not that the
rule is right.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Final

from rulegen.compile import decide_enabled, rule_status, status_for

if TYPE_CHECKING:
    from rulegen.compile import RuleVersion
    from rulegen.pipeline import Pipeline

HEADER = """# rulegen report

**GENERATED — do not edit.** `python -m rulegen report`.

> Automatically checked against the legislation; **not reviewed by a lawyer.**
>
> The checks below show that each value is what the cited text says, that the dates are real
> commencement dates, and that the compiled rule behaves the way the value implies. They cannot
> settle interpretive choices that no instrument states outright — how a monthly rent is derived
> from a weekly one, which end of a notice period is counted, how a calendar month is reckoned.
> Those are pinned in the templates, recorded in each rule's `compute_note`, and listed under
> "Pinned assumptions" below.
"""

# The interpretive assumptions table. Kept as markdown beside the templates because its rows
# are wider than any source line may be, and because a legal reviewer should be able to read and
# correct it without opening a Python file.
ASSUMPTIONS_PATH = Path(__file__).resolve().parent / "templates" / "report_assumptions.md"
LEGAL_REVIEW_PATH: Final = Path(__file__).resolve().parent.parent / "docs" / "LEGAL_REVIEW.md"
BEGIN: Final = "<!-- BEGIN GENERATED: python -m rulegen report -->"
END: Final = "<!-- END GENERATED: rulegen -->"

# The grid's columns, in §4's order. V1, V11 and V13 are whole-pack checks; V15 is the
# evaluation gate, which runs in `make eval`, not here.
GRID: Final = tuple(f"V{n}" for n in range(1, 16))
PACK_WIDE: Final = ("V1", "V11", "V13")


def assumptions() -> str:
    """The pinned-assumptions section, read from `templates/report_assumptions.md`."""
    return ASSUMPTIONS_PATH.read_text(encoding="utf-8")


def write_report(pipeline: Pipeline, path: Path) -> Path:
    """Write the report for whatever `pipeline` currently holds."""
    lines = [HEADER, ""]
    lines.extend(_summary(pipeline))
    lines.extend(_rules(pipeline))
    lines.extend(_pack_checks(pipeline))
    lines.extend(_coverage(pipeline))
    lines.append(assumptions())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8", newline="\n")
    return path


def _summary(pipeline: Pipeline) -> list[str]:
    total = sum(len(v) for v in pipeline.versions.values())
    enabled = sum(
        1 for versions in pipeline.versions.values() for v in versions if decide_enabled(v)[0]
    )
    models = sorted({v.route_a.model for versions in pipeline.versions.values() for v in versions})
    out = [
        "## Summary",
        "",
        f"- **{len(pipeline.versions)} rules, {total} versions**, {enabled} enabled.",
        f"- Route A model: {', '.join(models) or 'none'}.",
    ]
    if any(m.startswith("claude-code-session:") for m in models):
        out += [
            "- Route A ran as a **Claude Code session**, not through the API "
            "(`rule_authoring.md` §3 stage 5 'urgent shortcut'). That is one reading, not three, "
            "so **V4 is inconclusive** for every value. `ANTHROPIC_API_KEY` + "
            "`python -m rulegen all --mode api` gives three real samples.",
        ]
    b_total = sum(len(r) for r in pipeline.route_b.values())
    b_read = sum(1 for r in pipeline.route_b.values() for x in r.values() if not isinstance(x, str))
    c_read = sum(1 for rs in pipeline.route_c.values() for r in rs if r.reading is not None)
    c_total = sum(len(rs) for rs in pipeline.route_c.values())
    out += [
        f"- Route B ({pipeline.route_b_model}): **{b_read}/{b_total}** intervals read. "
        + (
            "No route B key (OPENROUTER_API_KEY / GEMINI_API_KEY / OPENAI_API_KEY) and no "
            "cassettes, so **V5 is inconclusive**."
            if b_read == 0
            else ""
        ),
        f"- Route C (official guidance): **{c_read}/{c_total}** source readings. V6 needs a "
        "snapshot (`python -m rulegen snapshot`, inside each site's robots.txt Visit-time) and "
        "route B's model.",
        "- V7 needs AustLII copies saved by hand under `rulegen/sources/austlii/` (AustLII "
        "blocks automated fetching); V10 needs the NLI cross-encoder or its cassettes.",
    ]
    return [*out, ""]


def _rules(pipeline: Pipeline) -> list[str]:
    out = ["## Rules", ""]
    for rule_id in sorted(pipeline.versions):
        versions = pipeline.versions[rule_id]
        out += [f"### `{rule_id}`", ""]
        out += [
            "| v | in force | boundary | values | status | " + " | ".join(GRID) + " |",
            "|---|---|---|---|---|" + "---|" * len(GRID),
        ]
        for version in versions:
            enabled, _reasons = decide_enabled(version)
            boundary = (
                f"{version.boundary.act_id} v{version.boundary.version_label}"
                if version.boundary
                else "—"
            )
            vals = (
                ", ".join(
                    f"`{p.name}={p.value}` {p.unit}" if p.value is not None else f"`{p.name}`=—"
                    for p in version.extraction.params
                )
                or "(parameter-less)"
            )
            statuses = (
                {rule_status(version)}
                if version.parameterless
                else {status_for(version.checks, p.name) for p in version.extraction.params}
            )
            status = "machine_verified" if statuses == {"machine_verified"} else "PENDING"
            grid = " | ".join(_glyph(c) for c in _grid(pipeline, version))
            out.append(
                f"| {version.version} | {version.effective_from} .. "
                f"{version.effective_to or 'open'} | {boundary} | {vals} | "
                f"{status}{' / **enabled**' if enabled else ''} | {grid} |"
            )
        out += [
            "",
            "Legend: ✓ passed · ✗ failed · ? inconclusive · - not applicable · "
            "· not run here (V15 is the evaluation gate, `make eval`).",
            "",
        ]
        out += _intervals(pipeline, rule_id, versions)
        for version in versions:
            enabled, reasons = decide_enabled(version)
            if enabled:
                continue
            out += [f"**v{version.version} is off because:**", ""]
            out += [f"- {reason}" for reason in reasons]
            out.append("")
        out += _quotes(versions)
    return out


def _grid(pipeline: Pipeline, version: RuleVersion) -> list[str]:
    """One outcome per column of GRID for this version."""
    own = version.checks.grid()
    pack: dict[str, str] = {}
    order = {"failed": 0, "inconclusive": 1, "not_applicable": 2, "passed": 3}
    for r in pipeline.pack_checks.results:
        relevant = r.check in PACK_WIDE and (version.rule_id in r.detail or r.check != "V11")
        if relevant and (r.check not in pack or order[r.outcome] < order[pack[r.check]]):
            pack[r.check] = r.outcome
    return [own.get(c) or pack.get(c) or "not_run" for c in GRID]


def _intervals(pipeline: Pipeline, rule_id: str, versions: Sequence[RuleVersion]) -> list[str]:
    """Every discovery interval, and the rule version (with its grid) that covers it."""
    out = [
        "<details><summary>Every discovery interval</summary>",
        "",
        "| interval | in force | opened by | version | grid |",
        "|---|---|---|---|---|",
    ]
    by_interval = {i.interval_id: v for v in versions for i in v.intervals}
    for interval in pipeline.intervals.get(rule_id, []):
        version = by_interval.get(interval.interval_id)
        opened = (
            f"{interval.boundary.act_id} v{interval.boundary.version_label}"
            if interval.boundary
            else "—"
        )
        if version is None:
            where, grid = ("none (no source)" if interval.no_source else "none"), ""
        else:
            where = f"v{version.version}"
            grid = " ".join(
                f"{c}{_glyph(o)}" for c, o in zip(GRID, _grid(pipeline, version), strict=True)
            )
        out.append(
            f"| `{interval.interval_id}` | {interval.start} .. {interval.end or 'open'} | "
            f"{opened} | {where} | {grid} |"
        )
    return [*out, "", "</details>", ""]


def _quotes(versions: Sequence[RuleVersion]) -> list[str]:
    out = ["<details><summary>Quotes each value was read from</summary>", ""]
    for version in versions:
        out.append(f"**v{version.version}** ({version.effective_from}):")
        out.append("")
        for param in version.extraction.params:
            if param.quote is None:
                out.append(f"- `{param.name}`: no quote (value not stated here)")
                continue
            out.append(f"- `{param.name}` = `{param.value}` — {param.quote.label}:")
            out.append(f"  > {param.quote.text}")
        if version.extraction.structural_quotes:
            out.append("- **structural change**:")
            for quote in version.extraction.structural_quotes:
                out.append(f"  > {quote.text}  — {quote.label}")
        out.append("")
    out += ["</details>", ""]
    return out


def _pack_checks(pipeline: Pipeline) -> list[str]:
    if not pipeline.pack_checks.results:
        return []
    out = ["## Pack-level checks", "", "| check | outcome | detail |", "|---|---|---|"]
    for result in pipeline.pack_checks.results:
        detail = result.detail.replace("|", "\\|")
        out.append(f"| {result.check} | {_glyph(result.outcome)} {result.outcome} | {detail} |")
    return [*out, ""]


def _coverage(pipeline: Pipeline) -> list[str]:
    """Where the pack says nothing, and why — the periods a lease gets NOT_ASSESSED."""
    out = [
        "## Coverage gaps",
        "",
        "Periods with no rule version. A lease anchored here gets "
        "`NOT_ASSESSED / no_version_in_force`, which is the honest answer when the law for that "
        "date cannot be read.",
        "",
        "| rule | period | why |",
        "|---|---|---|",
    ]
    for rule_id in sorted(pipeline.intervals):
        for interval in pipeline.intervals[rule_id]:
            if not interval.no_source:
                continue
            out.append(
                f"| `{rule_id}` | {interval.start} .. {interval.end or 'open'} | "
                "no version of the instrument has a text layer (PDF-only; the parser has no "
                "PDF fallback yet) |"
            )
    return [*out, ""]


def _glyph(outcome: str) -> str:
    return {
        "passed": "✓",
        "failed": "✗",
        "inconclusive": "?",
        "not_applicable": "-",
        "not_run": "·",
    }.get(outcome, outcome)


def legal_review_block(pipeline: Pipeline) -> str:
    """The rulegen block of docs/LEGAL_REVIEW.md: every rule version that is not enabled,
    with the checks that kept it off (§4 status assignment)."""
    lines = [
        BEGIN,
        "",
        "## Rule versions awaiting review (generated by rulegen)",
        "",
        "Automatically checked against the legislation; not reviewed by a lawyer. Each version "
        "below is `enabled: false`; the list says which checks have not passed. Full detail: "
        "`rulegen/out/report.md` and the evidence file named in each rule.",
        "",
        "| rule | v | in force | values | blocked by |",
        "|---|---|---|---|---|",
    ]
    for rule_id in sorted(pipeline.versions):
        for version in pipeline.versions[rule_id]:
            enabled, reasons = decide_enabled(version)
            if enabled:
                continue
            vals = ", ".join(f"{p.name}={p.value}" for p in version.extraction.params)
            why = "<br>".join(r.replace("|", "\\|") for r in reasons)
            lines.append(
                f"| `{rule_id}` | {version.version} | {version.effective_from} .. "
                f"{version.effective_to or 'open'} | {vals} | {why} |"
            )
    lines += ["", END]
    return "\n".join(lines)


def write_legal_review(pipeline: Pipeline, path: Path = LEGAL_REVIEW_PATH) -> Path:
    """Replace (or append) rulegen's block; everything else in the file is left alone."""
    existing = path.read_text(encoding="utf-8") if path.is_file() else "# Legal review\n"
    block = legal_review_block(pipeline)
    start, end = existing.find(BEGIN), existing.find(END)
    if start >= 0 and end > start:
        updated = existing[:start] + block + existing[end + len(END) :]
    else:
        updated = existing.rstrip("\n") + "\n\n" + block + "\n"
    path.write_text(updated, encoding="utf-8", newline="\n")
    return path


__all__ = ["legal_review_block", "write_legal_review", "write_report"]
