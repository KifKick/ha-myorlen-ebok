"""Expected gas usage of the month being billed next.

eBOK asks for a meter reading at the end of each month and invoices the usage
since the previous one. Until the next reading is due nothing says how much gas
has been used, and eBOK's bill calculator would return the fixed charges alone.
It is forecast instead: from the same month a year ago, scaled by how the last
month compares with its own year-ago one, or else from the last month alone.
"""

from __future__ import annotations

from calendar import monthrange
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from .models import MonthlyUsage, Reading

# A reading made in the last days of a month (or the first ones of the next)
# closes that month; the one after it closes the month that follows.
MIN_PERIOD_DAYS = 15
# This year against the last one; beyond it the last year is no guide (empty
# house, new boiler).
MAX_TREND = 3.0

REPORTED = "reported"
LAST_MONTH = "last_month"
LAST_YEAR = "last_year"


@dataclass(frozen=True, slots=True)
class Forecast:
    """The meter reading a bill estimate is computed for."""

    reading: float
    usage: float  # m³ added to the last reading
    until: date
    method: str  # REPORTED, LAST_MONTH or LAST_YEAR


def _month_end(day: date) -> date:
    return (day.replace(day=1) + timedelta(days=32)).replace(day=1) - timedelta(days=1)


def _month_closed_by(reading_day: date) -> tuple[int, int]:
    day = reading_day - timedelta(days=MIN_PERIOD_DAYS)
    return day.year, day.month


def _last_year_per_day(
    months: Sequence[MonthlyUsage], last_day: date, per_day: float
) -> float | None:
    """Daily usage of the coming month a year ago, scaled by the trend."""
    daily: dict[tuple[int, int], float] = {}
    for month in months:
        key = _month_closed_by(month.reading_date.date())
        daily[key] = daily.get(key, 0) + month.usage / monthrange(*key)[1]
    year, month_no = _month_closed_by(last_day)
    reference = daily.get((year - 1, month_no))
    coming = daily.get((year, 1) if month_no == 12 else (year - 1, month_no + 1))
    if not reference or coming is None:
        return None
    trend = per_day / reference
    return coming * trend if 1 / MAX_TREND <= trend <= MAX_TREND else None


def forecast_reading(
    readings: Sequence[Reading],
    months: Sequence[MonthlyUsage],
    billed_until: date | None,
    today: date,
) -> Forecast | None:
    """The reading to estimate the next bill for; readings are newest first."""
    if not readings:
        return None
    last = readings[0]
    last_day = last.date.date()
    previous = next((r for r in readings if r.date.date() < last_day), None)
    if previous is None or (billed_until is not None and last_day > billed_until):
        # Reported and not invoiced yet: the invoice will use it as it is.
        return Forecast(last.value, 0, last_day, REPORTED)
    used = last.value - previous.value
    if used < 0:  # the meter was replaced
        used = last.wear or 0
    until = max(_month_end(last_day + timedelta(days=MIN_PERIOD_DAYS)), today)
    # Per day, as months and the days between readings differ in length.
    per_day = used / (last_day - previous.date.date()).days
    last_year = _last_year_per_day(months, last_day, per_day)
    method = LAST_MONTH if last_year is None else LAST_YEAR
    expected = per_day if last_year is None else last_year
    usage = round(expected * (until - last_day).days)  # Orlen bills whole m³
    return Forecast(last.value + usage, usage, until, method)
