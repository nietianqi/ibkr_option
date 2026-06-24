from __future__ import annotations

from collections import defaultdict
from math import floor
from typing import Iterable

from .models import (
    AccountSnapshot,
    FilterConfig,
    IronCondorCandidate,
    OptionQuote,
    RiskConfig,
    SpreadCandidate,
    StrategyConfig,
)


class CreditSpreadBuilder:
    """Builds vertical credit spreads for one option right (P or C).

    Put credit spreads sell the higher strike and buy a lower protective
    strike; call credit spreads are the mirror image. The economics
    (net credit, capped max loss, position sizing) are identical once the
    leg ordering is chosen, so both share this engine.
    """

    right = "P"
    structure = "PUT_CREDIT_SPREAD"

    def __init__(self, strategy: StrategyConfig, filters: FilterConfig, risk: RiskConfig | None = None):
        self.strategy = strategy
        self.filters = filters
        self.risk = risk or RiskConfig()

    def build(self, quotes: Iterable[OptionQuote], account: AccountSnapshot) -> list[SpreadCandidate]:
        legs = [quote for quote in quotes if self._quote_is_eligible(quote)]
        by_key: dict[tuple[str, object], list[OptionQuote]] = defaultdict(list)
        for quote in legs:
            by_key[(quote.underlying, quote.expiration)].append(quote)

        candidates: list[SpreadCandidate] = []
        for (underlying, expiration), group in by_key.items():
            for short_leg in group:
                short_delta = short_leg.abs_delta
                if short_delta is None:
                    continue
                if not (self.strategy.short_delta_min <= short_delta <= self.strategy.short_delta_max):
                    continue
                if short_leg.mid is None:
                    continue
                for long_leg in group:
                    width = self._spread_width(short_leg, long_leg)
                    if width is None:
                        continue
                    if not (self.strategy.min_spread_width <= width <= self.strategy.max_spread_width):
                        continue
                    if long_leg.mid is None:
                        continue
                    candidate = self._make_candidate(underlying, short_leg, long_leg, width, account)
                    if candidate is not None:
                        candidates.append(candidate)

        return sorted(candidates, key=lambda item: item.score, reverse=True)

    def _quote_is_eligible(self, quote: OptionQuote) -> bool:
        if quote.underlying.upper() not in self.strategy.underlyings:
            return False
        if quote.right.upper() != self.right:
            return False
        if self.strategy.no_0dte and quote.dte == 0:
            return False
        if not (self.strategy.min_dte <= quote.dte <= self.strategy.max_dte):
            return False
        return quote.has_required_market_data

    def _spread_width(self, short_leg: OptionQuote, long_leg: OptionQuote) -> float | None:
        """Distance to the protective long leg, or None if the leg is invalid.

        The long (protective) leg must be further out of the money than the
        short leg: lower strike for puts, higher strike for calls.
        """
        if self.right == "P":
            if long_leg.strike >= short_leg.strike:
                return None
            return round(short_leg.strike - long_leg.strike, 4)
        if long_leg.strike <= short_leg.strike:
            return None
        return round(long_leg.strike - short_leg.strike, 4)

    def _breakeven(self, short_leg: OptionQuote, net_credit: float) -> float:
        if self.right == "P":
            return round(short_leg.strike - net_credit, 4)
        return round(short_leg.strike + net_credit, 4)

    def _make_candidate(
        self,
        underlying: str,
        short_leg: OptionQuote,
        long_leg: OptionQuote,
        width: float,
        account: AccountSnapshot,
    ) -> SpreadCandidate | None:
        short_mid = short_leg.mid
        long_mid = long_leg.mid
        if short_mid is None or long_mid is None:
            return None
        net_credit = round(short_mid - long_mid, 4)
        if net_credit <= 0:
            return None

        multiplier = self.strategy.contract_multiplier
        max_profit = round(net_credit * multiplier, 2)
        max_loss = round(width * multiplier - max_profit, 2)
        if max_loss <= 0:
            return None

        credit_to_max_loss_ratio = round(max_profit / max_loss, 6)
        if credit_to_max_loss_ratio < self.filters.min_credit_to_max_loss_ratio:
            return None

        single_trade_budget = account.net_liquidation * self.risk.max_single_trade_risk_pct
        risk_capacity = floor(single_trade_budget / max_loss)
        quantity = self.strategy.entry_quantity if risk_capacity >= self.strategy.entry_quantity else 0
        breakeven = self._breakeven(short_leg, net_credit)
        score = self._score(short_leg, long_leg, credit_to_max_loss_ratio, width)
        return SpreadCandidate(
            underlying=underlying,
            expiration=short_leg.expiration,
            dte=short_leg.dte,
            short_leg=short_leg,
            long_leg=long_leg,
            width=width,
            net_credit=net_credit,
            max_profit=max_profit,
            max_loss=max_loss,
            breakeven=breakeven,
            credit_to_max_loss_ratio=credit_to_max_loss_ratio,
            quantity=quantity,
            score=score,
            structure=self.structure,
        )

    def _distance_score(self, short_leg: OptionQuote) -> float:
        price = short_leg.underlying_price
        if not price:
            return 0.0
        if self.right == "P":
            return max(0.0, (price - short_leg.strike) / price)
        return max(0.0, (short_leg.strike - price) / price)

    def _score(
        self,
        short_leg: OptionQuote,
        long_leg: OptionQuote,
        credit_to_max_loss_ratio: float,
        width: float,
    ) -> float:
        short_delta = short_leg.abs_delta or 0.0
        target_delta = (self.strategy.short_delta_min + self.strategy.short_delta_max) / 2
        delta_score = max(0.0, 1.0 - abs(short_delta - target_delta) / target_delta)
        bid_ask_penalty = _bid_ask_width(short_leg) + _bid_ask_width(long_leg)
        distance_score = self._distance_score(short_leg)
        return round(credit_to_max_loss_ratio * 10 + delta_score + distance_score - bid_ask_penalty - width * 0.01, 6)


class PutCreditSpreadBuilder(CreditSpreadBuilder):
    right = "P"
    structure = "PUT_CREDIT_SPREAD"


class CallCreditSpreadBuilder(CreditSpreadBuilder):
    right = "C"
    structure = "CALL_CREDIT_SPREAD"


class IronCondorBuilder:
    """Pairs the best put wing with the best call wing into a 4-leg condor.

    Reuses the put and call credit-spread engines, then for each
    underlying/expiration combines their top-scoring wings into a single
    iron condor with one-sided defined risk.
    """

    structure = "IRON_CONDOR"

    def __init__(self, strategy: StrategyConfig, filters: FilterConfig, risk: RiskConfig | None = None):
        self.strategy = strategy
        self.filters = filters
        self.risk = risk or RiskConfig()
        self.put_builder = PutCreditSpreadBuilder(strategy, filters, risk)
        self.call_builder = CallCreditSpreadBuilder(strategy, filters, risk)

    def build(self, quotes, account: AccountSnapshot) -> list[IronCondorCandidate]:
        puts = _group_by_key(self.put_builder.build(quotes, account))
        calls = _group_by_key(self.call_builder.build(quotes, account))
        candidates: list[IronCondorCandidate] = []
        for key, put_wings in puts.items():
            call_wings = calls.get(key)
            if not call_wings:
                continue
            candidate = self._make_candidate(put_wings[0], call_wings[0], account)
            if candidate is not None:
                candidates.append(candidate)
        return sorted(candidates, key=lambda item: item.score, reverse=True)

    def _make_candidate(
        self,
        put_spread: SpreadCandidate,
        call_spread: SpreadCandidate,
        account: AccountSnapshot,
    ) -> IronCondorCandidate | None:
        if put_spread.short_leg.strike >= call_spread.short_leg.strike:
            return None  # wings must straddle the underlying

        net_credit = round(put_spread.net_credit + call_spread.net_credit, 4)
        if net_credit <= 0:
            return None
        multiplier = self.strategy.contract_multiplier
        max_profit = round(net_credit * multiplier, 2)
        one_sided_width = max(put_spread.width, call_spread.width)
        max_loss = round(one_sided_width * multiplier - max_profit, 2)
        if max_loss <= 0:
            return None

        credit_to_max_loss_ratio = round(max_profit / max_loss, 6)
        if credit_to_max_loss_ratio < self.filters.min_credit_to_max_loss_ratio:
            return None

        single_trade_budget = account.net_liquidation * self.risk.max_single_trade_risk_pct
        risk_capacity = floor(single_trade_budget / max_loss)
        quantity = self.strategy.entry_quantity if risk_capacity >= self.strategy.entry_quantity else 0
        score = round(put_spread.score + call_spread.score, 6)
        return IronCondorCandidate(
            underlying=put_spread.underlying,
            expiration=put_spread.expiration,
            dte=put_spread.dte,
            put_spread=put_spread,
            call_spread=call_spread,
            net_credit=net_credit,
            max_profit=max_profit,
            max_loss=max_loss,
            breakeven_low=round(put_spread.short_leg.strike - net_credit, 4),
            breakeven_high=round(call_spread.short_leg.strike + net_credit, 4),
            width=one_sided_width,
            credit_to_max_loss_ratio=credit_to_max_loss_ratio,
            quantity=quantity,
            score=score,
        )


def _group_by_key(candidates: list[SpreadCandidate]) -> dict[tuple[str, object], list[SpreadCandidate]]:
    grouped: dict[tuple[str, object], list[SpreadCandidate]] = defaultdict(list)
    for candidate in candidates:
        grouped[(candidate.underlying, candidate.expiration)].append(candidate)
    return grouped


def builder_for_structure(
    structure: str,
    strategy: StrategyConfig,
    filters: FilterConfig,
    risk: RiskConfig | None = None,
):
    if structure == "PUT_CREDIT_SPREAD":
        return PutCreditSpreadBuilder(strategy, filters, risk)
    if structure == "CALL_CREDIT_SPREAD":
        return CallCreditSpreadBuilder(strategy, filters, risk)
    if structure == "IRON_CONDOR":
        return IronCondorBuilder(strategy, filters, risk)
    return None


def _bid_ask_width(quote: OptionQuote) -> float:
    if quote.bid is None or quote.ask is None:
        return 10.0
    return max(0.0, quote.ask - quote.bid)
