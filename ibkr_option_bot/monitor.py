from __future__ import annotations

from .models import ExitReason, IronCondorCandidate, MonitorDecision, PositionSnapshot, StrategyConfig


def _short_strike_breached(position: PositionSnapshot) -> bool:
    """Whether the underlying has reached a short strike against us.

    A put credit spread is threatened on the way down (price at or below the
    short strike); a call credit spread on the way up; an iron condor on
    either side.
    """
    price = position.underlying_price
    candidate = position.candidate
    if isinstance(candidate, IronCondorCandidate):
        return (
            price <= candidate.put_spread.short_leg.strike
            or price >= candidate.call_spread.short_leg.strike
        )
    short_strike = candidate.short_leg.strike
    if candidate.is_call_credit_spread:
        return price >= short_strike
    return price <= short_strike


def _max_short_abs_delta(position: PositionSnapshot) -> float | None:
    """Largest absolute short-leg delta to compare against the delta stop.

    An iron condor watches both short legs, since either wing can be the one
    moving against the position.
    """
    candidate = position.candidate
    if isinstance(candidate, IronCondorCandidate):
        deltas = [
            candidate.put_spread.short_leg.delta,
            candidate.call_spread.short_leg.delta,
        ]
        finite = [abs(d) for d in deltas if d is not None]
        return max(finite) if finite else None
    if position.short_delta is None:
        return None
    return abs(position.short_delta)


class PositionMonitor:
    def __init__(self, strategy: StrategyConfig):
        self.strategy = strategy

    def evaluate(self, position: PositionSnapshot) -> MonitorDecision:
        if position.current_debit is None:
            return MonitorDecision(False, None, "missing current spread debit")

        take_profit_debit = position.entry_credit * (1.0 - self.strategy.take_profit_ratio)
        if position.current_debit <= take_profit_debit:
            return MonitorDecision(True, ExitReason.TAKE_PROFIT, "spread reached take-profit debit")

        stop_debit = position.entry_credit * self.strategy.stop_loss_credit_multiple
        if position.current_debit >= stop_debit:
            return MonitorDecision(True, ExitReason.STOP_LOSS, "spread debit reached stop-loss multiple")

        max_short_delta = _max_short_abs_delta(position)
        if max_short_delta is not None and max_short_delta >= 0.30:
            return MonitorDecision(True, ExitReason.DELTA_STOP, "short leg delta reached stop threshold")

        if position.underlying_price is not None and _short_strike_breached(position):
            return MonitorDecision(True, ExitReason.STRIKE_TOUCH, "underlying touched or crossed short strike")

        if position.dte < 3:
            return MonitorDecision(True, ExitReason.DTE_EXIT, "DTE below forced-evaluation threshold")

        return MonitorDecision(False, None, "hold")

