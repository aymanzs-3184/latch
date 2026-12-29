"""The independent oracle: what each rule *should* say about a synthetic lease.

docs/plans/corpus.md "Oracle". A second, deliberately boring implementation of the four
rules. It never imports `latch.rules`, so the evaluation measures the engine against
something other than itself.

- **Values** (90 days, $900, ...) come from `rulegen/out/independent_params.yaml` through
  `corpus.oracle_params` — the route that never saw the pack's extraction. A value the key
  leaves as `null` (route B abstained) means the rule is **not covered** for that date: the
  case simply has no expectation for it, rather than one filled in by hand.
- **Version numbers** come from the pack's YAML files, read as plain data (id, version,
  dates), because `rule_version` is "the version the engine must select".

The steps mirror the engine's decision order (docs/plans/rules.md): no anchor date ->
insufficient_data; no version in force -> not_assessed; missing input -> insufficient_data;
not applicable; then breach or compliant. Expected outcomes are for evaluation mode, where
a disabled rule still runs.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Final

import yaml

from corpus import oracle_params
from corpus.sample import CaseSpec, add_months, business_days_after
from corpus.schema import ExpectedRule
from latch.contracts import Outcome, RuleId

log = logging.getLogger(__name__)

CENT: Final = Decimal("0.01")
RULES: Final = (
    "vic.bond.maximum",
    "vic.bond.lodgement",
    "vic.rent_increase.notice_period",
    "vic.rent_increase.frequency",
    "vic.rent_increase.covid_suspension",
)
COVID: Final = "vic.rent_increase.covid_suspension"


@dataclass(frozen=True)
class PackVersion:
    """One rule version's dates, read from its YAML file. `to` is exclusive."""

    rule_id: str
    version: int
    start: date
    end: date | None


def read_pack_versions(pack_dir: Path = oracle_params.PACK) -> dict[str, list[PackVersion]]:
    """{rule id: its versions, oldest first} from the pack's YAML files (data only)."""
    out: dict[str, list[PackVersion]] = {}
    for path in sorted(pack_dir.glob("*.yaml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        version = PackVersion(
            rule_id=data["id"],
            version=int(data["version"]),
            start=_as_date(data["effective_from"]),
            end=_as_date(data["effective_to"]) if data.get("effective_to") else None,
        )
        out.setdefault(version.rule_id, []).append(version)
    for versions in out.values():
        versions.sort(key=lambda v: v.start)
    return out


def _as_date(value: object) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def _in_force[T](
    rows: list[T], on: date, start: Callable[[T], date], end: Callable[[T], date | None]
) -> T | None:
    """The row whose [start, end) holds `on`."""
    for row in rows:
        row_end = end(row)
        if start(row) <= on and (row_end is None or on < row_end):
            return row
    return None


class Oracle:
    """Expected outcomes for every rule the independent key covers."""

    def __init__(
        self,
        params: oracle_params.OracleParams | None = None,
        pack: Mapping[str, list[PackVersion]] | None = None,
    ) -> None:
        self.params = params or oracle_params.load(list(RULES))
        self.pack = pack if pack is not None else read_pack_versions()

    # ---- lookups ------------------------------------------------------------------------

    def value(self, rule_id: str, name: str, on: date) -> Decimal | None:
        """The independent value of `name` in force on `on`, or None (not covered)."""
        rows = self.params.versions.get(rule_id, [])
        row = _in_force(
            rows,
            on,
            start=lambda r: _as_date(r["from"]),
            end=lambda r: _as_date(r["to"]) if r.get("to") else None,
        )
        if row is None or row.get(name) is None:
            return None
        return Decimal(str(row[name]))

    def _version(self, rule_id: str, on: date) -> int | None:
        found = _in_force(
            self.pack.get(rule_id, []), on, start=lambda v: v.start, end=lambda v: v.end
        )
        return found.version if found else None

    # ---- the four rules ---------------------------------------------------------------

    def expected(self, spec: CaseSpec) -> dict[RuleId, ExpectedRule]:
        """Every rule this case has an expectation for. Uncovered rules are left out."""
        out: dict[RuleId, ExpectedRule] = {}
        for rule_id in RULES:
            result = self._one(rule_id, spec)
            if result is not None:
                out[RuleId(rule_id)] = result
        return out

    def _one(self, rule_id: str, spec: CaseSpec) -> ExpectedRule | None:
        t = spec.timeline
        anchors = {
            "vic.bond.maximum": spec.agreement_date,
            "vic.bond.lodgement": t.bond_paid_date,
            "vic.rent_increase.notice_period": t.notice_date,
            "vic.rent_increase.frequency": t.notice_date,
            COVID: t.notice_date,
        }
        anchor = anchors[rule_id]

        # 1. No anchor date: the engine can't pick a version.
        if anchor is None:
            return ExpectedRule(outcome=Outcome.INSUFFICIENT_DATA, rule_version=None)
        # 2. No version of the rule in force on that date.
        version = self._version(rule_id, anchor)
        if version is None:
            return ExpectedRule(outcome=Outcome.NOT_ASSESSED, rule_version=None)

        if rule_id == "vic.bond.maximum":
            outcome = self._bond_maximum(spec, anchor)
        elif rule_id == "vic.bond.lodgement":
            outcome = self._bond_lodgement(spec, anchor)
        elif rule_id == "vic.rent_increase.notice_period":
            outcome = self._notice_period(spec, anchor)
        elif rule_id == COVID:
            outcome = self._covid_suspension(anchor)
        else:
            outcome = self._frequency(spec, anchor)

        if outcome is None:
            return None  # the independent key has no value here: not covered
        return ExpectedRule(outcome=outcome, rule_version=version)

    def _bond_maximum(self, spec: CaseSpec, on: date) -> Outcome | None:
        threshold = self.value("vic.bond.maximum", "rent_threshold", on)
        cap_months = self.value("vic.bond.maximum", "cap_months", on)
        tolerance = self.value("vic.bond.maximum", "tolerance", on)
        if threshold is None or cap_months is None or tolerance is None:
            return None

        # Weekly rent from what is printed: a month is 52/12 weeks, a fortnight 2 weeks.
        if spec.rent_period == "week":
            weekly = spec.rent_amount
        elif spec.rent_period == "fortnight":
            weekly = spec.rent_amount / 2
        else:
            weekly = spec.rent_amount * 12 / 52

        # reg 9 (2019): a fixed term of more than 5 years has the long threshold only in the
        # long-term standard form, which the lease's fields cannot show. Above both thresholds
        # the cap never applies; between them the answer depends on the form.
        long_threshold = self.value("vic.bond.maximum", "long_lease_threshold", on)
        if long_threshold is not None and _more_than_five_years(spec.start_date, spec.end_date):
            if weekly > long_threshold:
                return Outcome.NOT_APPLICABLE
            if weekly > threshold:
                return Outcome.INSUFFICIENT_DATA
        elif weekly > threshold:
            return Outcome.NOT_APPLICABLE
        cap = (weekly * 52 / 12 * cap_months).quantize(CENT, rounding=ROUND_HALF_UP)
        return Outcome.BREACH if spec.bond_amount > cap + tolerance else Outcome.COMPLIANT

    def _bond_lodgement(self, spec: CaseSpec, paid: date) -> Outcome | None:
        days = self.value("vic.bond.lodgement", "lodge_within_business_days", paid)
        if days is None:
            return None
        lodged = spec.timeline.bond_lodged_date
        if lodged is None:
            return Outcome.INSUFFICIENT_DATA
        deadline = business_days_after(paid, int(days))
        return Outcome.BREACH if lodged > deadline else Outcome.COMPLIANT

    def _notice_period(self, spec: CaseSpec, notice: date) -> Outcome | None:
        minimum = self.value("vic.rent_increase.notice_period", "min_notice_days", notice)
        if minimum is None:
            return None
        increase = spec.timeline.increase_effective_date
        if increase is None:
            return Outcome.INSUFFICIENT_DATA
        days = (increase - notice).days
        return Outcome.BREACH if days < minimum else Outcome.COMPLIANT

    def _covid_suspension(self, notice: date) -> Outcome | None:
        """s 539(2): giving any notice of a rent increase was prohibited while Part 16 operated.
        Parameter-less: the independent key gives only the window, so a notice inside it
        breaches; a date the key does not cover has no expectation."""
        rows = self.params.versions.get(COVID, [])
        row = _in_force(
            rows,
            notice,
            start=lambda r: _as_date(r["from"]),
            end=lambda r: _as_date(r["to"]) if r.get("to") else None,
        )
        return Outcome.BREACH if row is not None else None

    def _frequency(self, spec: CaseSpec, notice: date) -> Outcome | None:
        months = self.value("vic.rent_increase.frequency", "min_months_between", notice)
        if months is None:
            return None
        increase = spec.timeline.increase_effective_date
        if increase is None:
            return Outcome.INSUFFICIENT_DATA
        earliest = add_months(spec.start_date, int(months))
        return Outcome.BREACH if increase < earliest else Outcome.COMPLIANT


def _more_than_five_years(start: date, end: date | None) -> bool:
    """A fixed term from `start` to `end` (both days in it) longer than five calendar years.
    Periodic (no end) is not a fixed term. 29 February's anniversary is 28 February."""
    if end is None:
        return False
    try:
        fifth = start.replace(year=start.year + 5)
    except ValueError:
        fifth = date(start.year + 5, 2, 28)
    return end >= fifth
