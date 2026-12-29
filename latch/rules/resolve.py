"""Pick the version of a rule that was in force on a given date."""

from collections.abc import Sequence
from datetime import date

from .loader import CompiledRule


def resolve(versions: Sequence[CompiledRule], on: date) -> CompiledRule | None:
    """The version whose [effective_from, effective_to) contains `on`, or None.

    `versions` must be sorted by effective_from (the loader guarantees it).
    effective_to is EXCLUSIVE: on that day the next version (if any) applies.
    """
    for version in reversed(versions):  # latest first
        spec = version.spec
        if spec.effective_from <= on:
            still_in_force = spec.effective_to is None or on < spec.effective_to
            return version if still_in_force else None
    return None  # before the first version
