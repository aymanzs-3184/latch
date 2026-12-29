"""Message keys: the engine emits keys, never English. latch/report turns them into words.

A cross-folder test checks every key below exists in every locale file, which is how
rules and report stay in sync without editing each other's code.
"""

from latch.contracts import ClauseCategory, ClauseLabel, ConcernCode, Outcome, RuleId

from .loader import RulePack

# Outcomes a rule can produce (REVIEW only comes from the classifier).
RULE_OUTCOMES = (
    Outcome.BREACH,
    Outcome.COMPLIANT,
    Outcome.NOT_APPLICABLE,
    Outcome.INSUFFICIENT_DATA,
    Outcome.NOT_ASSESSED,
)


def rule_message_key(rule_id: RuleId, outcome: Outcome) -> str:
    """e.g. "rule.vic.bond.maximum.breach"."""
    return f"rule.{rule_id}.{outcome.value}"


def review_message_key(label: ClauseLabel) -> str:
    """A review flag's key: its concern's when the classifier gave one ("clause.concern.
    advance_rent.review"), else its category's ("clause.fees.review")."""
    if label.concern is not None:
        return f"clause.concern.{label.concern.value}.review"
    return f"clause.{label.category.value}.review"


def required_message_keys(pack: RulePack) -> set[str]:
    """Every key the report must be able to render for this pack."""
    keys = set()
    for rule_id in pack.rules:
        for outcome in RULE_OUTCOMES:
            keys.add(rule_message_key(rule_id, outcome))
    for category in ClauseCategory:
        keys.add(f"clause.{category.value}.review")
    for concern in ConcernCode:
        keys.add(f"clause.concern.{concern.value}.review")
    return keys
