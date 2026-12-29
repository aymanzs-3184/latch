"""Render canonical strings for display; never calculate legal thresholds."""

import re
from collections.abc import Mapping
from datetime import date
from decimal import Decimal

from babel.numbers import format_currency, format_decimal

PLACEHOLDER = re.compile(r"\{(\w+)(?::(money|date|int|text))?\}")


def render(template: str, params: Mapping[str, str], *, babel_locale: str) -> str:
    """Format AUD, ISO dates and integers; reject missing or invalid parameters."""

    def sub(match: re.Match[str]) -> str:
        name, kind = match.groups()
        raw = params[name]
        if kind == "money":
            value = Decimal(raw)
            if not value.is_finite():
                raise ValueError("money must be finite")
            return format_currency(value, "AUD", locale=babel_locale)
        if kind == "date":
            return date.fromisoformat(raw).strftime("%d/%m/%Y")
        if kind == "int":
            value = Decimal(raw)
            if not value.is_finite() or value != value.to_integral_value():
                raise ValueError("integer placeholder requires a whole number")
            return format_decimal(int(value), locale=babel_locale)
        return raw

    return PLACEHOLDER.sub(sub, template)


def clip(text: str, limit: int, *, sentences: bool = False) -> str:
    """Limit display text in characters, including the final ellipsis."""
    text = text.strip()
    if len(text) <= limit:
        return text
    if limit <= 1:
        return "…"[: max(limit, 0)]
    prefix = text[: limit - 1]
    if sentences:
        ends = list(re.finditer(r"(?:[.!?](?=\s|$)|[\u3002\uff01\uff1f])", prefix))
        if ends:
            prefix = prefix[: ends[-1].start() + 1]
    elif " " in prefix:
        prefix = prefix.rsplit(" ", 1)[0]
    return prefix.rstrip() + "…"
