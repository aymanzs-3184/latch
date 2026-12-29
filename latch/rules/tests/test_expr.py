from datetime import date
from decimal import Decimal as D

import pytest

from latch.rules.expr import ExprError, Value, compile_expr

ENV: dict[str, Value] = {
    "bond_amount": D("3500.00"),
    "weekly_rent": D("620.00"),
    "tolerance": D("10.00"),
    "rent_period": "calendar_month",
    "start_date": date(2024, 1, 31),
    "notice_date": date(2024, 3, 1),
    "flag": True,
}
NAMES = frozenset(ENV) | {"cap"}


def ev(src: str, env: dict[str, Value] = ENV, rounding: str = "half_up") -> Value:
    return compile_expr(src, names=NAMES, rounding=rounding)(env)


# --- Allowed things work ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("src", "want"),
    [
        # arithmetic stays exact Decimal
        ("weekly_rent * 52 / 12", D("620.00") * 52 / 12),
        ("bond_amount - 500", D("3000.00")),
        ("0.1 + 0.2", D("0.3")),  # no float error
        ("-weekly_rent", D("-620.00")),
        # comparisons, including chained
        ("bond_amount > weekly_rent", True),
        ("100 < weekly_rent <= 620", True),
        ("100 < weekly_rent < 620", False),
        ('rent_period == "calendar_month"', True),
        ('rent_period != "week"', True),
        ("start_date < notice_date", True),
        # boolean logic and if-else
        ("flag and bond_amount > 0", True),
        ("not flag or False", False),
        ("1 if flag else 2", D(1)),
        # functions
        ("round(weekly_rent * 52 / 12, 2)", D("2686.67")),
        ("min(bond_amount, weekly_rent)", D("620.00")),
        ("max(bond_amount, weekly_rent)", D("3500.00")),
        ("abs(0 - 5)", D(5)),
        ("days_between(start_date, notice_date)", D(30)),
        ("days_between(notice_date, start_date)", D(-30)),
        ("add_days(notice_date, 60)", date(2024, 4, 30)),
    ],
)
def test_allowed(src, want):
    assert ev(src) == want


def test_bond_rule_end_to_end():
    env = {**ENV, "cap": ev("round(weekly_rent * 52 / 12, 2)")}
    assert ev("bond_amount > cap + tolerance", env) is True
    env["bond_amount"] = D("2696.67")  # exactly cap + tolerance
    assert ev("bond_amount > cap + tolerance", env) is False


# --- Rounding ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("x", "half_up", "half_even"),
    [("2.345", "2.35", "2.34"), ("2.355", "2.36", "2.36"), ("-2.345", "-2.35", "-2.34")],
)
def test_rounding_modes(x, half_up, half_even):
    env = {**ENV, "bond_amount": D(x)}
    assert ev("round(bond_amount, 2)", env, "half_up") == D(half_up)
    assert ev("round(bond_amount, 2)", env, "half_even") == D(half_even)


# --- Dates ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "months", "want"),
    [
        (date(2024, 1, 31), 1, date(2024, 2, 29)),  # leap year clamp
        (date(2023, 1, 31), 1, date(2023, 2, 28)),
        (date(2024, 1, 31), 12, date(2025, 1, 31)),
        (date(2024, 11, 15), 3, date(2025, 2, 15)),  # year rollover
        (date(2024, 3, 31), -1, date(2024, 2, 29)),
    ],
)
def test_add_months(start, months, want):
    assert ev(f"add_months(start_date, {months})", {**ENV, "start_date": start}) == want


@pytest.mark.parametrize(
    ("start", "n", "want"),
    [
        (date(2024, 3, 1), 1, date(2024, 3, 4)),  # Fri → Mon (skips weekend)
        (date(2024, 3, 8), 1, date(2024, 3, 12)),  # Fri → Tue (Mon 11 Mar is Labour Day)
        (date(2024, 3, 28), 1, date(2024, 4, 2)),  # Easter: Good Fri + Easter Mon off
        (date(2024, 9, 26), 1, date(2024, 9, 30)),  # AFL Grand Final Friday (VIC only)
        (date(2024, 3, 1), 0, date(2024, 3, 1)),
    ],
)
def test_business_days_after(start, n, want):
    assert ev(f"business_days_after(notice_date, {n})", {**ENV, "notice_date": start}) == want


# --- Rejected at load time --------------------------------------------------------------


@pytest.mark.parametrize(
    ("src", "why"),
    [
        ("__import__('os')", "unknown function"),
        ("bond_amount.real", "Attribute"),
        ("ENV['x']", "Subscript"),
        ("lambda: 1", "Lambda"),
        ("[x for x in y]", "ListComp"),
        ("bond_amount ** 2", "BinOp"),
        ("bond_amount // 2", "BinOp"),
        ("bond_amount in [1]", "In comparison"),
        ("unknown_name > 1", "unknown name"),
        ("round(bond_amount)", "takes 2 arguments"),
        ("round(bond_amount, places=2)", "positional"),
        ('bond_amount + "x"', "only allowed in =="),
        ('"week" < rent_period', "only allowed in =="),
        ("bond_amount >", "syntax error"),
    ],
)
def test_rejected(src, why):
    with pytest.raises(ExprError, match=why):
        compile_expr(src, names=NAMES)


def test_error_reports_column():
    with pytest.raises(ExprError, match="column 15"):
        compile_expr("bond_amount + nope", names=NAMES)


# --- Rejected at evaluation time --------------------------------------------------------


@pytest.mark.parametrize(
    "src",
    [
        "bond_amount / 0",
        "start_date + 1",  # date arithmetic only via add_days
        "start_date > bond_amount",  # mixed-type comparison
        "not bond_amount",
        "add_days(start_date, 1.5)",
        "round(bond_amount, 1.5)",
        "days_between(bond_amount, start_date)",
    ],
)
def test_runtime_type_errors(src):
    with pytest.raises(ExprError):
        ev(src)


def test_missing_value():
    with pytest.raises(ExprError, match="no value for 'cap'"):
        ev("cap > 1")
