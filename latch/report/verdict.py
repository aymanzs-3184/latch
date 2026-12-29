"""Select a report heading from existing engine outcomes."""

from latch.contracts import Determination, Outcome, Verdict


def verdict(d: Determination) -> Verdict:
    """Do not claim a successful assessment when there were no assessable rules."""
    if any(f.outcome is Outcome.BREACH for f in d.flags):
        return Verdict.ISSUES_FOUND
    if any(f.outcome is Outcome.REVIEW for f in d.flags):
        return Verdict.WORTH_ASKING
    enabled = [r for r in d.results if r.enabled]
    unassessed = (Outcome.INSUFFICIENT_DATA, Outcome.NOT_ASSESSED)
    if not enabled or all(r.outcome in unassessed for r in enabled):
        return Verdict.COULD_NOT_ASSESS
    return Verdict.NO_ISSUES_IN_SCOPE
