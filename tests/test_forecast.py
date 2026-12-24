"""Usage forecast behind the bill estimate."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from custom_components.myorlen_ebok.forecast import (
    LAST_MONTH,
    LAST_YEAR,
    REPORTED,
    forecast_reading,
)
from custom_components.myorlen_ebok.models import MonthlyUsage, Reading

TODAY = date(2026, 12, 24)
BILLED = date(2026, 11, 30)
OCTOBER = date(2026, 10, 31)


def _reading(day: date, value: float, wear: float | None = None) -> Reading:
    when = datetime(day.year, day.month, day.day, tzinfo=UTC)
    return Reading(value=value, date=when, wear=wear, type="Receiver", status="ROZL")


def test_nothing_to_go_on() -> None:
    assert forecast_reading([], [], None, TODAY) is None
    single = forecast_reading([_reading(BILLED, 365)], [], BILLED, TODAY)
    assert (single.reading, single.usage) == (365, 0)


def test_reported_reading_is_used_as_is() -> None:
    """Between the reading and its invoice the usage is known."""
    readings = [_reading(date(2026, 12, 31), 545), _reading(BILLED, 365)]
    result = forecast_reading(readings, [], BILLED, date(2027, 1, 1))
    assert (result.reading, result.usage, result.method) == (545, 0, REPORTED)


def test_last_month_is_carried_over() -> None:
    readings = [_reading(BILLED, 365), _reading(OCTOBER, 200)]
    result = forecast_reading(readings, [], BILLED, TODAY)
    assert result.method == LAST_MONTH
    assert result.usage == 170  # 165 m³ / 30 days * 31 days
    assert result.reading == 535
    assert result.until == date(2026, 12, 31)


@pytest.mark.parametrize(("wear", "usage"), [(30, 31), (None, 0)])
def test_replaced_meter(wear: float | None, usage: float) -> None:
    readings = [_reading(BILLED, 30, wear), _reading(OCTOBER, 9000)]
    assert forecast_reading(readings, [], BILLED, TODAY).usage == usage


@pytest.mark.parametrize(
    ("last", "today", "until"),
    [
        (date(2026, 7, 27), date(2026, 8, 3), date(2026, 8, 31)),  # read before the month ended
        (date(2026, 12, 1), TODAY, date(2026, 12, 31)),
        (BILLED, date(2027, 1, 3), date(2027, 1, 3)),  # next reading is late
        (date(2028, 1, 31), date(2028, 2, 3), date(2028, 2, 29)),
    ],
)
def test_period_end(last: date, today: date, until: date) -> None:
    readings = [_reading(last, 100), _reading(last - timedelta(days=30), 70)]
    result = forecast_reading(readings, [], last, today)
    assert result.until == until
    assert result.usage == (until - last).days  # 1 m³ a day


def _month(day: date, usage: float) -> MonthlyUsage:
    when = datetime(day.year, day.month, day.day, tzinfo=UTC)
    return MonthlyUsage(reading_date=when, reading=9000, usage=usage)  # an older meter


@pytest.mark.parametrize(
    ("november", "method", "usage"),
    [
        (100, LAST_YEAR, 200),  # as last year
        (150, LAST_YEAR, 300),  # half as much again
        (50, LAST_YEAR, 100),
        (400, LAST_MONTH, 413),  # too different to compare
    ],
)
def test_last_year_comes_first(november: float, method: str, usage: float) -> None:
    """November 2025 took 100 m³ and December 200 m³."""
    readings = [_reading(BILLED, 200 + november), _reading(OCTOBER, 200)]
    months = [_month(date(2025, 12, 1), 100), _month(date(2025, 12, 31), 200)]
    result = forecast_reading(readings, months, BILLED, TODAY)
    assert (result.method, result.usage) == (method, usage)


def test_last_year_across_new_year() -> None:
    december = date(2026, 12, 31)
    readings = [_reading(december, 300), _reading(BILLED, 100)]
    months = [_month(date(2025, 12, 31), 200), _month(date(2026, 1, 31), 250)]
    result = forecast_reading(readings, months, december, date(2027, 1, 5))
    assert (result.method, result.usage) == (LAST_YEAR, 250)


@pytest.mark.parametrize(
    "months",
    [
        [_month(date(2025, 11, 30), 100)],  # no December
        [_month(date(2025, 12, 31), 200)],  # nothing to compare November with
        [_month(date(2025, 11, 30), 0), _month(date(2025, 12, 31), 200)],
    ],
)
def test_incomplete_last_year(months: list[MonthlyUsage]) -> None:
    readings = [_reading(BILLED, 365), _reading(OCTOBER, 200)]
    result = forecast_reading(readings, months, BILLED, TODAY)
    assert (result.method, result.usage) == (LAST_MONTH, 170)
