"""V13 — a re-run from the cassettes produces a byte-identical pack. Build-level.

§4: "reproducibility: re-run from cassettes -> byte-identical pack; `git diff --exit-code`;
catches non-determinism; build fails."

Determinism is what makes every other check worth anything. If the generator can produce two
different packs from the same inputs, then "the checks passed" is a statement about one run and
not about the pack in the repository.

This module does not shell out to git, because the pack can be byte-identical and still show in
`git diff` on a fresh checkout (line endings), and because a committed pack is not required for
the check to be meaningful. It compares content instead: the bytes a fresh render produces
against the bytes on disk, LF-normalised, exactly the way `load_pack` hashes them.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from pathlib import Path

from rulegen.verify import CheckResult

NAME = "a re-run produces a byte-identical pack"


def fingerprint(directory: Path, pattern: str = "*.yaml") -> dict[str, str]:
    """{filename: sha256 of its LF-normalised bytes} for everything in a directory."""
    return {
        path.name: hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        for path in sorted(directory.glob(pattern))
    }


def check(
    before: Mapping[str, str], after: Mapping[str, str], *, what: str = "pack"
) -> list[CheckResult]:
    """V13: compare two fingerprints of the same directory, taken either side of a re-render."""
    added = sorted(set(after) - set(before))
    removed = sorted(set(before) - set(after))
    changed = sorted(name for name in set(before) & set(after) if before[name] != after[name])

    if not (added or removed or changed):
        return [
            CheckResult("V13", NAME, "passed", f"{len(after)} {what} files identical on re-run")
        ]
    detail = []
    if changed:
        detail.append(f"changed: {changed}")
    if added:
        detail.append(f"new: {added}")
    if removed:
        detail.append(f"gone: {removed}")
    return [CheckResult("V13", NAME, "failed", f"re-run changed the {what}: " + "; ".join(detail))]


def check_against_disk(directory: Path, rendered: Mapping[str, bytes]) -> list[CheckResult]:
    """V13 in one pass: what a fresh render produced, against what is already on disk.

    Used by `python -m rulegen verify`, which must be able to say "the committed pack is the
    pack this generator produces" without writing anything.
    """
    on_disk = fingerprint(directory)
    fresh = {
        name: hashlib.sha256(body.replace(b"\r\n", b"\n")).hexdigest()
        for name, body in rendered.items()
    }
    return check(on_disk, fresh, what="pack")


__all__ = ["NAME", "check", "check_against_disk", "fingerprint"]
