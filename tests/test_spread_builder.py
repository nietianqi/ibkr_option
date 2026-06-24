from datetime import date

from ibkr_option_bot.models import AccountSnapshot, FilterConfig, OptionQuote, StrategyConfig
from ibkr_option_bot.spread_builder import CallCreditSpreadBuilder, PutCreditSpreadBuilder


def quote(strike, bid, ask, delta, dte=25):
    return OptionQuote(
        underlying="SPY",
        symbol=f"SPY PUT {strike}",
        expiration=date(2026, 6, 19),
        dte=dte,
        right="P",
        strike=strike,
        con_id=int(strike * 10),
        bid=bid,
        ask=ask,
        delta=delta,
        underlying_price=600.0,
    )


def test_builds_put_credit_spread_and_position_size():
    account = AccountSnapshot("DU123", 100_000, 90_000, 180_000)
    builder = PutCreditSpreadBuilder(StrategyConfig(underlyings=("SPY",)), FilterConfig())

    candidates = builder.build(
        [
            quote(590, 2.00, 2.20, -0.15),
            quote(585, 0.50, 0.70, -0.08),
        ],
        account,
    )

    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.width == 5
    assert candidate.net_credit == 1.5
    assert candidate.max_profit == 150
    assert candidate.max_loss == 350
    assert candidate.breakeven == 588.5
    assert candidate.quantity == 1
    assert candidate.is_defined_risk_put_credit_spread


def test_quantity_can_be_zero_when_risk_budget_is_too_small():
    account = AccountSnapshot("DU123", 10_000, 9_000, 18_000)
    builder = PutCreditSpreadBuilder(StrategyConfig(underlyings=("SPY",)), FilterConfig())

    [candidate] = builder.build([quote(590, 2.00, 2.20, -0.15), quote(585, 0.50, 0.70, -0.08)], account)

    assert candidate.quantity == 0


def test_filters_zero_dte_candidates():
    account = AccountSnapshot("DU123", 100_000, 90_000, 180_000)
    builder = PutCreditSpreadBuilder(StrategyConfig(underlyings=("SPY",), no_0dte=True), FilterConfig())

    candidates = builder.build([quote(590, 2.00, 2.20, -0.15, dte=0), quote(585, 0.50, 0.70, -0.08, dte=0)], account)

    assert candidates == []


def test_skips_greeks_or_quote_gaps():
    account = AccountSnapshot("DU123", 100_000, 90_000, 180_000)
    builder = PutCreditSpreadBuilder(StrategyConfig(underlyings=("SPY",)), FilterConfig())
    missing_delta = quote(590, 2.00, 2.20, None)

    candidates = builder.build([missing_delta, quote(585, 0.50, 0.70, -0.08)], account)

    assert candidates == []


def test_builder_supports_multiple_underlyings():
    account = AccountSnapshot("DU123", 100_000, 90_000, 180_000)
    builder = PutCreditSpreadBuilder(StrategyConfig(underlyings=("SPY", "QQQ")), FilterConfig())

    def qqq(strike, bid, ask, delta):
        return OptionQuote(
            underlying="QQQ",
            symbol=f"QQQ PUT {strike}",
            expiration=date(2026, 6, 19),
            dte=25,
            right="P",
            strike=strike,
            con_id=int(strike * 10) + 1,
            bid=bid,
            ask=ask,
            delta=delta,
            underlying_price=500.0,
        )

    candidates = builder.build(
        [
            quote(590, 2.00, 2.20, -0.15),
            quote(585, 0.50, 0.70, -0.08),
            qqq(490, 1.80, 2.00, -0.15),
            qqq(485, 0.40, 0.60, -0.08),
        ],
        account,
    )

    underlyings = {candidate.underlying for candidate in candidates}
    assert underlyings == {"SPY", "QQQ"}


def call_quote(strike, bid, ask, delta, dte=25):
    return OptionQuote(
        underlying="SPY",
        symbol=f"SPY CALL {strike}",
        expiration=date(2026, 6, 19),
        dte=dte,
        right="C",
        strike=strike,
        con_id=int(strike * 10) + 7,
        bid=bid,
        ask=ask,
        delta=delta,
        underlying_price=600.0,
    )


def test_builds_call_credit_spread_with_correct_economics():
    account = AccountSnapshot("DU123", 100_000, 90_000, 180_000)
    builder = CallCreditSpreadBuilder(StrategyConfig(underlyings=("SPY",)), FilterConfig())

    candidates = builder.build(
        [
            call_quote(610, 2.00, 2.20, 0.15),
            call_quote(615, 0.50, 0.70, 0.08),
        ],
        account,
    )

    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.structure == "CALL_CREDIT_SPREAD"
    assert candidate.is_call_credit_spread
    assert candidate.is_defined_risk_credit_spread
    assert candidate.short_leg.strike == 610
    assert candidate.long_leg.strike == 615
    assert candidate.width == 5
    assert candidate.net_credit == 1.5
    assert candidate.max_profit == 150
    assert candidate.max_loss == 350
    assert candidate.breakeven == 611.5
    assert candidate.quantity == 1


def test_call_builder_ignores_put_quotes():
    account = AccountSnapshot("DU123", 100_000, 90_000, 180_000)
    builder = CallCreditSpreadBuilder(StrategyConfig(underlyings=("SPY",)), FilterConfig())

    candidates = builder.build([quote(590, 2.00, 2.20, -0.15), quote(585, 0.50, 0.70, -0.08)], account)

    assert candidates == []


def test_put_builder_ignores_call_quotes():
    account = AccountSnapshot("DU123", 100_000, 90_000, 180_000)
    builder = PutCreditSpreadBuilder(StrategyConfig(underlyings=("SPY",)), FilterConfig())

    candidates = builder.build([call_quote(610, 2.00, 2.20, 0.15), call_quote(615, 0.50, 0.70, 0.08)], account)

    assert candidates == []

