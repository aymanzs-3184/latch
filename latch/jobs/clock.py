"""The ONE place that reads the clock for legal purposes."""

from datetime import date, datetime
from zoneinfo import ZoneInfo


def assessment_date(tz: str = "Australia/Melbourne") -> date:
    """Today's date in `tz` (Victoria by default). Computed once, when a check is created."""
    return datetime.now(ZoneInfo(tz)).date()
