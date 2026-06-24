"""Pure, side-effect-free quantitative helpers.

These functions back the trend and volatility entry filters. They take plain
numbers so they can be unit tested without any IBKR connection.
"""
from __future__ import annotations

from math import isfinite
from typing import Iterable, Sequence


def _finite_values(values: Iterable[float | None]) -> list[float]:
    finite: list[float] = []
    for value in values:
        if value is None:
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if isfinite(number):
            finite.append(number)
    return finite


def simple_moving_average(values: Sequence[float | None], period: int) -> float | None:
    """Average of the most recent ``period`` finite values, or None if short."""
    if period <= 0:
        return None
    finite = _finite_values(values)
    if len(finite) < period:
        return None
    window = finite[-period:]
    return sum(window) / period


def iv_rank(history: Sequence[float | None], current: float | None) -> float | None:
    """Percentile rank of ``current`` within ``history`` on a 0-100 scale.

    Returns None when there is no usable history or the range is degenerate
    (max == min), since a rank is undefined in those cases.
    """
    if current is None or not isfinite(float(current)):
        return None
    finite = _finite_values(history)
    if not finite:
        return None
    low = min(finite)
    high = max(finite)
    if high <= low:
        return None
    clamped = min(max(float(current), low), high)
    return round((clamped - low) / (high - low) * 100.0, 4)


def pct_change(current: float | None, previous: float | None) -> float | None:
    """Percent change from ``previous`` to ``current``; None if not computable."""
    if current is None or previous is None:
        return None
    try:
        current_f = float(current)
        previous_f = float(previous)
    except (TypeError, ValueError):
        return None
    if previous_f == 0 or not (isfinite(current_f) and isfinite(previous_f)):
        return None
    return (current_f - previous_f) / abs(previous_f) * 100.0
