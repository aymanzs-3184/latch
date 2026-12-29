"""The legal worklist: every value still waiting for review, as markdown.

    python -m latch.rules.worklist [pack_dir]      (default: settings.rules.pack_dir)

Lists every PENDING_LEGAL_REVIEW item in the pack, plus the assumptions no document
states outright (derived facts, rounding, formulas). The legal folder copies the output
into docs/LEGAL_REVIEW.md. `grep -r PENDING_LEGAL_REVIEW <pack>` should list the same items.
"""

import sys
from datetime import timedelta
from pathlib import Path

from latch.config import Settings

from .derive import ASSUMPTIONS
from .loader import RulePack, load_pack
from .schema import RuleSpec


def render(pack: RulePack) -> str:
    """The worklist for `pack` as a markdown document."""
    specs = [v.spec for versions in pack.rules.values() for v in versions]
    lines = [
        "# Legal review worklist",
        "",
        f"Rule pack sha: `{pack.sha}`",
        "",
        "## Pending legal values",
        "",
    ]

    pending_rows = [_pending_row(spec, item) for spec in specs for item in spec.pending_items()]
    if pending_rows:
        lines += ["| Rule | Version | In force | Item | Value |", "|---|---|---|---|---|"]
        lines += pending_rows
    else:
        lines.append("None.")

    lines += [
        "",
        "## Derived facts",
        "",
        "| Name | Assumption |",
        "|---|---|",
    ]
    lines += [f"| `{name}` | {text} |" for name, text in sorted(ASSUMPTIONS.items())]

    lines += [
        "",
        "## Formula choices per rule",
        "",
        "| Rule | Version | Rounding | Note |",
        "|---|---|---|---|",
    ]
    lines += [
        f"| `{s.id}` | {s.version} | {s.rounding} | {_one_line(s.compute_note)} |" for s in specs
    ]
    return "\n".join(lines) + "\n"


def _pending_row(spec: RuleSpec, item: str) -> str:
    """One table row for a pending item ("constants.<name>" or "citation")."""
    if item == "citation":
        value = f"{spec.citation.act_id} s{spec.citation.section_id}"
    else:
        value = spec.constants[item.removeprefix("constants.")].value
    return f"| `{spec.id}` | {spec.version} | {_in_force(spec)} | `{item}` | {value} |"


def _in_force(spec: RuleSpec) -> str:
    """e.g. "2021-03-29 to 2025-11-24" (inclusive dates) or "2025-11-25 onwards"."""
    if spec.effective_to is None:
        return f"{spec.effective_from} onwards"
    last_day = spec.effective_to - timedelta(days=1)  # effective_to is exclusive
    return f"{spec.effective_from} to {last_day}"


def _one_line(text: str) -> str:
    """Markdown table cells can't contain newlines or pipes."""
    return " ".join(text.split()).replace("|", "\\|")


def main(argv: list[str]) -> None:
    pack_dir = Path(argv[0]) if argv else Settings().rules.pack_dir
    sys.stdout.write(render(load_pack(pack_dir, env="dev")))


if __name__ == "__main__":
    main(sys.argv[1:])
