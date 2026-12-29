"""Safe rule expressions, e.g. "bond_amount > cap + tolerance". No eval/exec.

How it works:
  1. Python's `ast` parses the string into a syntax tree.
  2. We walk the tree ONCE (at load time) and turn each allowed node into a small
     function. Anything not on the whitelist is rejected right there, with its column.
  3. The result is one function: env (name -> value) -> value.

Types: numbers are Decimal (never float), dates are datetime.date, plus bool and str.
Strings only appear in == / != comparisons, e.g. rent_period == "week".
"""

import ast
import calendar
import operator
from collections.abc import Callable, Mapping
from datetime import date, timedelta
from decimal import (
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    Decimal,
    DecimalException,
    localcontext,
)
from typing import Final, NoReturn

import holidays

Value = Decimal | date | bool | str
Env = Mapping[str, Value]
Compiled = Callable[[Env], Value]


class ExprError(Exception):
    """Bad expression (at load time) or bad types/values (at evaluation time)."""


# --- The whitelist ---------------------------------------------------------------------

BINOPS: Final = {ast.Add: operator.add, ast.Sub: operator.sub,
                 ast.Mult: operator.mul, ast.Div: operator.truediv}  # fmt: skip
COMPARES: Final = {ast.Lt: operator.lt, ast.LtE: operator.le,
                   ast.Gt: operator.gt, ast.GtE: operator.ge,
                   ast.Eq: operator.eq, ast.NotEq: operator.ne}  # fmt: skip
ROUNDING: Final = {"half_up": ROUND_HALF_UP, "half_even": ROUND_HALF_EVEN}


# --- Functions a rule may call ---------------------------------------------------------

_VIC_HOLIDAYS = holidays.country_holidays("AU", subdiv="VIC")  # version pinned in pyproject.toml


def _num(v: Value, fn: str) -> Decimal:
    if not isinstance(v, Decimal):
        raise ExprError(f"{fn}: expected a number, got {type(v).__name__}")
    return v


def _day(v: Value, fn: str) -> date:
    if not isinstance(v, date):
        raise ExprError(f"{fn}: expected a date, got {type(v).__name__}")
    return v


def _whole(v: Value, fn: str) -> int:
    n = _num(v, fn)
    if n != n.to_integral_value():
        raise ExprError(f"{fn}: expected a whole number, got {n}")
    return int(n)


def _days_between(a: Value, b: Value) -> Decimal:
    """b - a in days (positive if b is later)."""
    return Decimal((_day(b, "days_between") - _day(a, "days_between")).days)


def _add_days(d: Value, n: Value) -> date:
    return _day(d, "add_days") + timedelta(days=_whole(n, "add_days"))


def _add_months(d: Value, n: Value) -> date:
    """Same day n months later; clamps to month end (31 Jan + 1 month = 28/29 Feb)."""
    start = _day(d, "add_months")
    months = start.month - 1 + _whole(n, "add_months")
    year, month = start.year + months // 12, months % 12 + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(start.day, last_day))


def _business_days_after(d: Value, n: Value) -> date:
    """The n-th Victorian business day after d (skips weekends and VIC public holidays)."""
    day = _day(d, "business_days_after")
    remaining = _whole(n, "business_days_after")
    while remaining > 0:
        day += timedelta(days=1)
        if day.weekday() < 5 and day not in _VIC_HOLIDAYS:  # noqa: PLR2004 — Sat=5
            remaining -= 1
    return day


def _min(a: Value, b: Value) -> Decimal:
    return min(_num(a, "min"), _num(b, "min"))


def _max(a: Value, b: Value) -> Decimal:
    return max(_num(a, "max"), _num(b, "max"))


def _abs(a: Value) -> Decimal:
    return abs(_num(a, "abs"))


def _make_round(mode: str) -> Callable[[Value, Value], Decimal]:
    """round(x, places) using the rule's rounding mode. Never Python's built-in round,
    which rounds half-to-even on Decimals."""

    def _round(x: Value, places: Value) -> Decimal:
        exponent = Decimal(1).scaleb(-_whole(places, "round"))  # 2 -> Decimal("0.01")
        return _num(x, "round").quantize(exponent, rounding=mode)

    return _round


def _functions(rounding: str) -> dict[str, tuple[int, Callable[..., Value]]]:
    """name -> (number of arguments, implementation)."""
    return {
        "round": (2, _make_round(ROUNDING[rounding])),
        "min": (2, _min),
        "max": (2, _max),
        "abs": (1, _abs),
        "days_between": (2, _days_between),
        "add_days": (2, _add_days),
        "add_months": (2, _add_months),
        "business_days_after": (2, _business_days_after),
    }


# --- Compiler --------------------------------------------------------------------------


def compile_expr(src: str, *, names: frozenset[str], rounding: str = "half_up") -> Compiled:
    """Compile `src` once. `names` are the variables the expression may use.
    Raises ExprError for anything outside the whitelist."""
    try:
        tree = ast.parse(src.strip(), mode="eval")
    except SyntaxError as e:
        raise ExprError(f"syntax error at column {e.offset}: {src!r}") from e
    inner = _Compiler(names, _functions(rounding)).compile(tree.body)

    def run(env: Env) -> Value:
        # Exact decimal maths; divide-by-zero and invalid ops raise instead of returning NaN.
        with localcontext() as ctx:
            ctx.prec = 28
            try:
                return inner(env)
            except DecimalException as e:
                raise ExprError(f"arithmetic error in {src!r}: {type(e).__name__}") from e

    return run


class _Compiler:
    def __init__(
        self, names: frozenset[str], funcs: dict[str, tuple[int, Callable[..., Value]]]
    ) -> None:
        self.names = names
        self.funcs = funcs

    def compile(self, node: ast.expr, *, allow_str: bool = False) -> Compiled:  # noqa: PLR0911 — one return per node type
        match node:
            case ast.Constant(value=bool() as b):
                return lambda env: b
            case ast.Constant(value=int() | float() as n):
                number = Decimal(str(n))  # via str, so 0.1 stays exactly 0.1
                return lambda env: number
            case ast.Constant(value=str() as s):
                if not allow_str:
                    _fail(node, "text is only allowed in == / != comparisons")
                return lambda env: s
            case ast.Name(id=name):
                return self._name(node, name)
            case ast.BinOp(op=op, left=left, right=right) if type(op) in BINOPS:
                return self._binop(node, BINOPS[type(op)], left, right)
            case ast.UnaryOp(op=ast.USub(), operand=operand):
                inner = self.compile(operand)
                return lambda env: -_num(inner(env), "negation")
            case ast.UnaryOp(op=ast.Not(), operand=operand):
                inner = self.compile(operand)
                return lambda env: not _bool(inner(env))
            case ast.BoolOp(op=op, values=values):
                return self._boolop(op, values)
            case ast.Compare(left=left, ops=ops, comparators=rights):
                return self._compare(node, left, ops, rights)
            case ast.IfExp(test=test, body=body, orelse=orelse):
                return self._ifexp(test, body, orelse)
            case ast.Call():
                return self._call(node)
        _fail(node, f"{type(node).__name__} is not allowed")

    def _name(self, node: ast.expr, name: str) -> Compiled:
        if name not in self.names:
            _fail(node, f"unknown name {name!r}")

        def get(env: Env) -> Value:
            if name not in env:
                raise ExprError(f"no value for {name!r}")
            return env[name]

        return get

    def _binop(
        self,
        node: ast.expr,
        fn: Callable[[Decimal, Decimal], Decimal],
        left: ast.expr,
        right: ast.expr,
    ) -> Compiled:
        a, b = self.compile(left), self.compile(right)
        symbol = ast.unparse(node)

        def run(env: Env) -> Value:
            return fn(_num(a(env), symbol), _num(b(env), symbol))

        return run

    def _boolop(self, op: ast.boolop, values: list[ast.expr]) -> Compiled:
        parts = [self.compile(v) for v in values]
        if isinstance(op, ast.And):
            return lambda env: all(_bool(p(env)) for p in parts)  # short-circuits
        return lambda env: any(_bool(p(env)) for p in parts)

    def _compare(
        self, node: ast.expr, left: ast.expr, ops: list[ast.cmpop], rights: list[ast.expr]
    ) -> Compiled:
        for op in ops:
            if type(op) not in COMPARES:
                _fail(node, f"{type(op).__name__} comparison is not allowed")
        only_equality = all(isinstance(op, ast.Eq | ast.NotEq) for op in ops)
        operands = [self.compile(n, allow_str=only_equality) for n in [left, *rights]]
        fns = [COMPARES[type(op)] for op in ops]

        # a < b <= c  means  a < b and b <= c
        def run(env: Env) -> Value:
            values = [o(env) for o in operands]
            for i, fn in enumerate(fns):
                a, b = values[i], values[i + 1]
                if type(a) is not type(b):
                    raise ExprError(f"cannot compare {type(a).__name__} with {type(b).__name__}")
                if not fn(a, b):
                    return False
            return True

        return run

    def _ifexp(self, test: ast.expr, body: ast.expr, orelse: ast.expr) -> Compiled:
        cond, yes, no = self.compile(test), self.compile(body), self.compile(orelse)
        return lambda env: yes(env) if _bool(cond(env)) else no(env)

    def _call(self, node: ast.Call) -> Compiled:
        if not isinstance(node.func, ast.Name) or node.func.id not in self.funcs:
            _fail(node, f"unknown function {ast.unparse(node.func)!r}")
        if node.keywords or any(isinstance(a, ast.Starred) for a in node.args):
            _fail(node, "functions take plain positional arguments only")
        arity, fn = self.funcs[node.func.id]
        if len(node.args) != arity:
            _fail(node, f"{node.func.id}() takes {arity} arguments, got {len(node.args)}")
        args = [self.compile(a) for a in node.args]
        return lambda env: fn(*(a(env) for a in args))


def _bool(v: Value) -> bool:
    if not isinstance(v, bool):
        raise ExprError(f"expected true/false, got {type(v).__name__}")
    return v


def _fail(node: ast.AST, msg: str) -> NoReturn:
    raise ExprError(f"column {getattr(node, 'col_offset', 0) + 1}: {msg}")
