"""The rule engine: facts + timeline + clause labels -> Determination.

Pure: no I/O, no clock, no model, no randomness. Same inputs -> byte-identical output.
The ONLY code in Latch allowed to produce Outcome.BREACH.
"""

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import Enum
from uuid import UUID

from latch.contracts import (
    Citation,
    ClauseLabel,
    Determination,
    Fact,
    Flag,
    Mode,
    Outcome,
    RuleId,
    RuleResult,
    TemporalAnchor,
    Timeline,
)

from .constants import ENGINE_VERSION
from .derive import DERIVED_FROM, derive
from .expr import Env, ExprError, Value
from .loader import EVENT_DATES, CompiledRule, RulePack
from .messages import rule_message_key
from .resolve import resolve
from .review import flags_from_labels
from .schema import RuleSpec

log = logging.getLogger(__name__)


class Engine:
    """Implements RuleEngine."""

    def __init__(self, pack: RulePack) -> None:
        self._pack = pack
        self.rule_pack_sha = pack.sha

    def determine(
        self,
        document_id: UUID,
        facts: Mapping[str, Fact],
        timeline: Timeline,
        labels: Sequence[ClauseLabel],
        *,
        mode: Mode = "production",
    ) -> Determination:
        """Evaluate every rule. `facts` are gated values (Decimal dollars, dates, periods).

        "production" skips disabled rules; "evaluation" (tests, make eval) runs them all.
        """
        env = _build_env(facts, timeline)

        results = []
        for rule_id, versions in sorted(self._pack.rules.items()):
            results.append(_evaluate(rule_id, versions, env, timeline, mode))

        # A breach becomes a flag only if the rule is enabled (or we're evaluating).
        rule_flags = []
        for r in results:
            if r.outcome is Outcome.BREACH and (r.enabled or mode == "evaluation"):
                rule_flags.append(_flag(r))

        return Determination(
            document_id=document_id,
            timeline=timeline,
            mode=mode,
            results=tuple(results),
            flags=(*rule_flags, *flags_from_labels(labels)),
            rule_pack_sha=self.rule_pack_sha,
            engine_version=ENGINE_VERSION,
        )


def _build_env(facts: Mapping[str, Fact], timeline: Timeline) -> dict[str, Value]:
    """Everything an expression can read: lease facts, derived facts, timeline dates."""
    env: dict[str, Value] = {}
    for name, value in facts.items():
        # Enums (e.g. RentPeriod.WEEK) become plain strings so == "week" works.
        env[name] = value.value if isinstance(value, Enum) else value
    env.update(derive(facts))
    for anchor in TemporalAnchor:
        anchor_date = timeline.date_for(anchor)
        if anchor_date is not None:
            env[anchor.value] = anchor_date
    # Event dates (not anchors). getattr because bond_lodged_date arrives with contract
    # 1.1.0; until then it's simply absent and the lodgement rule says missing_input.
    for event in EVENT_DATES:
        event_date = getattr(timeline, event, None)
        if event_date is not None:
            env[event] = event_date
    return env


@dataclass
class _Decision:
    """What the ladder decided for one rule."""

    outcome: Outcome
    reason: str
    computed: dict[str, Value] = field(default_factory=dict)


def _evaluate(
    rule_id: RuleId, versions: Sequence[CompiledRule], env: Env, timeline: Timeline, mode: Mode
) -> RuleResult:
    """Run one rule through the decision ladder (docs/plans/rules.md, "Engine")."""
    latest = versions[-1].spec  # all versions share an anchor (loader check 4)
    anchor_date = timeline.date_for(latest.temporal_anchor)
    rule = resolve(versions, anchor_date) if anchor_date is not None else None

    if anchor_date is None:
        # 1. No anchor date -> we can't tell which law applies.
        decision = _Decision(
            Outcome.INSUFFICIENT_DATA, f"missing_anchor:{latest.temporal_anchor.value}"
        )
    elif rule is None:
        # 2. No version of the rule was in force on that date.
        decision = _Decision(Outcome.NOT_ASSESSED, "no_version_in_force")
    else:
        decision = _ladder(rule, env, mode)

    return _result(rule_id, rule, latest, anchor_date, decision, env=env)


def _ladder(rule: CompiledRule, env: Env, mode: Mode) -> _Decision:  # noqa: PLR0911 — one return per ladder step
    """Steps 3-7, once we know which version applies."""
    spec = rule.spec

    # 3. Disabled rules are skipped in production (they still run in evaluation).
    if not spec.enabled and mode == "production":
        return _Decision(Outcome.NOT_ASSESSED, "disabled")

    # 4a. The rule checks a lease term, and the lease states no such term.
    if spec.inputs.stated and not any(name in env for name in spec.inputs.stated):
        return _Decision(Outcome.NOT_APPLICABLE, "not_stated")

    # 4. Every input the rule declares must be present.
    for name in [*spec.inputs.required, *spec.inputs.derived]:
        if name not in env:
            return _Decision(Outcome.INSUFFICIENT_DATA, f"missing_input:{name}")

    # The rule's own constants and tolerance on top of the shared env.
    scope: dict[str, Value] = {**env, **rule.constants, "tolerance": rule.tolerance}
    computed: dict[str, Value] = {name: env[name] for name in spec.inputs.derived}

    try:
        # 5. Rule doesn't apply to this lease (e.g. rent above the threshold).
        if rule.not_applicable is not None and rule.not_applicable(scope) is True:
            return _Decision(Outcome.NOT_APPLICABLE, "not_applicable", computed)

        # 5b. The law turns on a fact the lease does not state: say so, never guess.
        if rule.undetermined is not None and rule.undetermined(scope) is True:
            return _Decision(Outcome.INSUFFICIENT_DATA, "undetermined", computed)

        # Compute lines run in file order; each can use the ones above it.
        for name, expr in rule.compute:
            value = expr(scope)
            scope[name] = value
            computed[name] = value

        # 6-7. Breach or compliant.
        if rule.breach(scope) is True:
            return _Decision(Outcome.BREACH, "breach", computed)
        return _Decision(Outcome.COMPLIANT, "compliant", computed)

    except ExprError as e:
        # A bad value knocks out only this rule, never the whole determination.
        log.warning("rule_evaluation_error", extra={"rule_id": spec.id, "error": str(e)})
        return _Decision(Outcome.NOT_ASSESSED, "evaluation_error")


def _result(
    rule_id: RuleId,
    rule: CompiledRule | None,
    latest: RuleSpec,
    anchor_date: date | None,
    decision: _Decision,
    *,
    env: Env,
) -> RuleResult:
    """Package a decision as the contract's RuleResult (all values as strings)."""
    spec = rule.spec if rule is not None else None
    inputs: dict[str, str] = {}
    params: dict[str, str] = {}
    citation = None

    if rule is not None and spec is not None:
        inputs = _inputs_used(spec, env)
        # Params may name a constant too (e.g. min_notice_days, for "needs 90 days' notice").
        available = {**env, **rule.constants, **decision.computed}
        params = {p: _text(available[p]) for p in spec.params if p in available}
        citation = Citation(
            act_id=spec.citation.act_id,
            section_id=spec.citation.section_id,
            act_version=spec.act_version,
            verification=spec.verification(),
        )

    return RuleResult(
        rule_id=rule_id,
        rule_version=spec.version if spec else None,
        enabled=spec.enabled if spec else False,
        anchor=latest.temporal_anchor,
        anchor_date=anchor_date,
        outcome=decision.outcome,
        reason_code=decision.reason,
        severity=(spec or latest).severity,
        inputs=inputs,
        computed={k: _text(v) for k, v in decision.computed.items()},
        citation=citation,
        message_key=rule_message_key(rule_id, decision.outcome),
        params=params,
    )


def _inputs_used(spec: RuleSpec, env: Env) -> dict[str, str]:
    """Lease facts the rule read: its required inputs plus the facts behind derived values."""
    names = set(spec.inputs.required) | set(spec.inputs.stated) | set(spec.inputs.optional)
    for d in spec.inputs.derived:
        names.update(DERIVED_FROM.get(d, ()))
    return {n: _text(env[n]) for n in sorted(names) if n in env}


def _text(v: Value) -> str:
    """Canonical string: 2dp numbers, ISO dates, "true"/"false", text as-is."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, Decimal):
        return f"{v:.2f}"
    if isinstance(v, date):
        return v.isoformat()
    return v


def _flag(r: RuleResult) -> Flag:
    return Flag(
        flag_id=f"rule:{r.rule_id}@{r.rule_version}",
        origin="rule",
        outcome=Outcome.BREACH,
        severity=r.severity,
        rule_id=r.rule_id,
        citation=r.citation,
        message_key=r.message_key,
        params=r.params,
    )
