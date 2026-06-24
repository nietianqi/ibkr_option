from __future__ import annotations

from datetime import datetime

from .events import EventFilter
from .models import (
    AccountSnapshot,
    FilterConfig,
    MarketContext,
    RiskBlockReason,
    RiskConfig,
    RiskDecision,
    SpreadCandidate,
    StrategyConfig,
)


class RiskEngine:
    def __init__(
        self,
        strategy: StrategyConfig,
        filters: FilterConfig,
        risk: RiskConfig,
        event_filter: EventFilter | None = None,
    ):
        self.strategy = strategy
        self.filters = filters
        self.risk = risk
        self.event_filter = event_filter

    def evaluate_new_trade(
        self,
        candidate: SpreadCandidate,
        account: AccountSnapshot,
        now: datetime | None = None,
        market: MarketContext | None = None,
        consecutive_losses: int = 0,
        open_same_direction_risk: float = 0.0,
    ) -> RiskDecision:
        if not account.connection_confirmed:
            return _block(RiskBlockReason.CONNECTION_UNCONFIRMED, "account/position state is not confirmed")
        if not account.daily_pnl_confirmed:
            return _block(
                RiskBlockReason.PNL_UNCONFIRMED,
                f"daily PnL is unconfirmed from {account.pnl_source}: {account.pnl_error or 'no detail'}",
            )
        if account.open_units_count >= self.strategy.max_open_units:
            return _block(
                RiskBlockReason.MAX_OPEN_UNITS,
                f"open units {account.open_units_count} reached limit {self.strategy.max_open_units}",
            )
        if account.net_liquidation <= self.risk.min_net_liquidation:
            return _block(RiskBlockReason.ACCOUNT_TOO_SMALL, "net liquidation is below minimum")
        if self.risk.block_when_open_orders_exist and account.open_orders_count > 0:
            return _block(RiskBlockReason.OPEN_ORDERS_EXIST, "open orders exist; refusing a new entry")
        if self.strategy.no_0dte and candidate.dte == 0:
            return _block(RiskBlockReason.ZERO_DTE, "0DTE candidates are disabled")
        if not candidate.is_defined_risk_credit_spread:
            return _block(RiskBlockReason.NAKED_OPTION, "candidate is not a protected defined-risk spread")
        if candidate.quantity <= 0:
            return _block(RiskBlockReason.ZERO_QUANTITY, "position size computed to zero")
        if candidate.credit_to_max_loss_ratio < self.filters.min_credit_to_max_loss_ratio:
            return _block(RiskBlockReason.CREDIT_TOO_SMALL, "credit/max_loss ratio is below configured minimum")

        max_single_trade_loss = account.net_liquidation * self.risk.max_single_trade_risk_pct
        if candidate.total_max_loss > max_single_trade_loss + 1e-9:
            return _block(
                RiskBlockReason.SINGLE_TRADE_RISK,
                f"total max loss {candidate.total_max_loss:.2f} exceeds single-trade budget {max_single_trade_loss:.2f}",
            )
        if account.daily_pnl <= -account.net_liquidation * self.risk.max_daily_loss_pct:
            return _block(RiskBlockReason.DAILY_LOSS_LIMIT, "daily loss limit reached")
        if account.weekly_pnl <= -account.net_liquidation * self.risk.max_weekly_loss_pct:
            return _block(RiskBlockReason.WEEKLY_LOSS_LIMIT, "weekly loss limit reached")
        if account.monthly_pnl <= -account.net_liquidation * self.risk.max_monthly_loss_pct:
            return _block(RiskBlockReason.MONTHLY_LOSS_LIMIT, "monthly loss limit reached")

        if self.risk.enforce_consecutive_losses and consecutive_losses >= self.risk.max_consecutive_losses:
            return _block(
                RiskBlockReason.CONSECUTIVE_LOSSES,
                f"consecutive losses {consecutive_losses} reached limit {self.risk.max_consecutive_losses}",
            )

        if self.risk.enforce_same_direction_risk:
            same_direction_budget = account.net_liquidation * self.risk.same_direction_risk_pct
            projected = open_same_direction_risk + candidate.total_max_loss
            if projected > same_direction_budget + 1e-9:
                return _block(
                    RiskBlockReason.SAME_DIRECTION_RISK,
                    f"same-direction risk {projected:.2f} exceeds budget {same_direction_budget:.2f}",
                )

        market_decision = self._evaluate_market_filters(market, candidate.structure)
        if market_decision is not None:
            return market_decision

        if self.event_filter is not None:
            blocked, reason = self.event_filter.is_opening_blocked(now=now)
            if blocked:
                return _block(RiskBlockReason.EVENT_BLACKOUT, reason)

        return RiskDecision(allowed=True)

    def _evaluate_market_filters(
        self,
        market: MarketContext | None,
        structure: str = "PUT_CREDIT_SPREAD",
    ) -> RiskDecision | None:
        """Trend + volatility entry filters. Returns a block decision or None.

        When a context is supplied but the data could not be computed, the
        required filters fail closed: a missing reading is treated as a failed
        filter rather than a silent pass.

        Trend direction depends on structure: a put credit spread wants the
        underlying holding above its moving averages, a call credit spread
        wants it capped below them, and an iron condor is direction-neutral.
        """
        if market is None:
            return None

        trend_decision = self._evaluate_trend(market.trend, structure)
        if trend_decision is not None:
            return trend_decision

        volatility = market.volatility
        if self.filters.require_iv_rank_filter:
            if volatility.iv_rank is None:
                return _block(RiskBlockReason.VOLATILITY_FILTER, "IV rank unavailable")
            if volatility.iv_rank < self.filters.iv_rank_min:
                return _block(
                    RiskBlockReason.VOLATILITY_FILTER,
                    f"IV rank {volatility.iv_rank:.1f} below minimum {self.filters.iv_rank_min}",
                )

        if self.filters.vix_jump_halt_enabled:
            jump = volatility.vix_jump_pct
            if jump is not None and jump >= self.filters.vix_daily_jump_halt_pct:
                return _block(
                    RiskBlockReason.VIX_JUMP_HALT,
                    f"VIX jumped {jump:.1f}% >= halt threshold {self.filters.vix_daily_jump_halt_pct}%",
                )

        return None

    def _evaluate_trend(self, trend, structure: str) -> RiskDecision | None:
        if structure == "IRON_CONDOR":
            # Direction-neutral: no moving-average gate, the volatility filter
            # and range conditions carry the entry decision.
            return None
        if structure == "CALL_CREDIT_SPREAD":
            if self.filters.require_above_ma20 and not trend.below_ma20:
                return _block(RiskBlockReason.TREND_FILTER, "underlying not below MA20 for call spread")
            if self.filters.require_above_ma50 and not trend.below_ma50:
                return _block(RiskBlockReason.TREND_FILTER, "underlying not below MA50 for call spread")
            return None
        # Default: put credit spread wants price above the moving averages.
        if self.filters.require_above_ma20 and not trend.above_ma20:
            return _block(RiskBlockReason.TREND_FILTER, "underlying not above MA20")
        if self.filters.require_above_ma50 and not trend.above_ma50:
            return _block(RiskBlockReason.TREND_FILTER, "underlying not above MA50")
        return None


def _block(reason: RiskBlockReason, message: str) -> RiskDecision:
    return RiskDecision(allowed=False, reason=reason, message=message)
