"""L7 — generate the legal reviewer's worklist into docs/LEGAL_REVIEW.md.

The file has a hand-written introduction and a generated block between markers. Only the
block is rewritten, so the prose a human wrote is never clobbered:

    <!-- BEGIN GENERATED: python -m latch.legal worklist -->
    ...
    <!-- END GENERATED -->

What goes in the block: the rule values still waiting on a human (read from
`python -m latch.rules.worklist`, by subprocess — `latch.rules` is bundle A's and this
folder must not import it), and the sections that changed at the most recent version, so
the reviewer can see whether anything the rules cite has moved.
"""

from __future__ import annotations

import logging
import subprocess
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Final

BEGIN: Final = "<!-- BEGIN GENERATED: python -m latch.legal worklist -->"
END: Final = "<!-- END GENERATED -->"

INTRO: Final = """# Legal review

Everything below the generated marker is produced by `python -m latch.legal worklist`.
Edit the text above it, never inside it.

**What a reviewer is being asked to do.** Each pending value is a number the generator read
out of the legislation but could not verify to the standard the rule pack requires. Confirm
the value against the cited provision as it stood on the rule's boundary date, then record
your sign-off so the rule can move from `machine_verified` to `certified`.
"""

log = logging.getLogger(__name__)


def rules_worklist() -> str:
    """The pending-values table from bundle A's worklist CLI.

    Called as a subprocess, not imported: `legal.md` says this folder reads
    `latch.rules.worklist` "via subprocess/CLI output only". If it is not available yet,
    say so in the document rather than failing the whole command.
    """
    try:
        result = subprocess.run(
            [sys.executable, "-m", "latch.rules.worklist"],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("could not run latch.rules.worklist: %r", e)
        return "_`python -m latch.rules.worklist` could not be run._"
    if result.returncode != 0:
        log.warning("latch.rules.worklist exited %d", result.returncode)
        return "_No rule pack yet, so there are no pending values to review._"
    return result.stdout.strip() or "_No pending rule values._"


def changed_table(
    act_id: str, version_label: str, on: date, sections: Sequence[tuple[str, str]]
) -> str:
    """Markdown table of the sections whose text changed at a version."""
    lines = [
        f"## Sections changed at {act_id} v{version_label} ({on.isoformat()})",
        "",
        "| Section | Heading |",
        "|---|---|",
    ]
    if not sections:
        lines.append("| _none_ | |")
    else:
        lines.extend(f"| s{section_id} | {heading} |" for section_id, heading in sections)
    return "\n".join(lines)


def render(blocks: Sequence[str]) -> str:
    """The generated block, between its markers."""
    return "\n\n".join([BEGIN, *blocks, END])


def write(path: Path, blocks: Sequence[str]) -> None:
    """Replace the generated block in `path`, keeping everything a human wrote.

    If the file does not exist yet it is created with the standard introduction.
    """
    body = render(blocks)
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(INTRO + "\n" + body + "\n", encoding="utf-8", newline="\n")
        return
    existing = path.read_text(encoding="utf-8")
    start, end = existing.find(BEGIN), existing.find(END)
    if start == -1 or end == -1:
        # No markers: append rather than guess where the block belongs.
        path.write_text(existing.rstrip() + "\n\n" + body + "\n", encoding="utf-8", newline="\n")
        return
    updated = existing[:start] + body + existing[end + len(END) :]
    path.write_text(updated, encoding="utf-8", newline="\n")


__all__ = ["BEGIN", "END", "INTRO", "changed_table", "render", "rules_worklist", "write"]
