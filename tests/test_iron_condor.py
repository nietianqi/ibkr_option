from datetime import date

from ibkr_option_bot.models import AccountSnapshot, FilterConfig, OptionQuote, StrategyConfig
from ibkr_option_bot.spread_builder import IronCondorBuilder


def put(strike, bid, ask, delta):
    return OptionQuote("SPY", f"P{strike}", date(2026, 6, 19), 25, "P", strike, int(strike * 10),
                       bid=bid, ask=ask, delta=delta, underlying_price=600.0)


def call(strike, bid, ask, delta):
    return OptionQuote("SPY", f"C{strike}", date(2026, 6, 19), 25, "C", strike, int(strike * 10) + 7,
                       bid=bid, ask=ask, delta=delta, underlying_price=600.0)


def test_iron_condor_combines_put_and_call_wings():
    account = AccountSnapshot("DU123", 100_000, 90_000, 180_000)
    builder = IronCondorBuilder(StrategyConfig(underlyings=("SPY",)), FilterConfig())

    quotes = [
        put(590, 2.00, 2.20, -0.15),
        put(585, 0.50, 0.70, -0.08),
        call(610, 2.00, 2.20, 0.15),
        call(615, 0.50, 0.70, 0.08),
    ]
    [ic] = builder.build(quotes, account)

    assert ic.structure == "IRON_CONDOR"
    assert ic.put_spread.short_leg.strike == 590
    assert ic.call_spread.short_leg.strike == 610
    assert ic.net_credit == 3.0
    assert ic.max_profit == 300
    assert ic.width == 5
    assert ic.max_loss == 200  # 5*100 - 300, one-sided
    assert ic.credit_to_max_loss_ratio == 1.5
    assert ic.breakeven_low == 587.0
    assert ic.breakeven_high == 613.0
    assert ic.quantity == 1
    assert ic.is_defined_risk_credit_spread
    assert len(ic.legs) == 4


def test_iron_condor_requires_both_wings():
    account = AccountSnapshot("DU123", 100_000, 90_000, 180_000)
    builder = IronCondorBuilder(StrategyConfig(underlyings=("SPY",)), FilterConfig())

    # Only a put wing available -> no iron condor.
    candidates = builder.build([put(590, 2.00, 2.20, -0.15), put(585, 0.50, 0.70, -0.08)], account)

    assert candidates == []


def test_iron_condor_sizing_zero_when_budget_too_small():
    account = AccountSnapshot("DU123", 10_000, 9_000, 18_000)
    builder = IronCondorBuilder(StrategyConfig(underlyings=("SPY",)), FilterConfig())

    quotes = [
        put(590, 2.00, 2.20, -0.15),
        put(585, 0.50, 0.70, -0.08),
        call(610, 2.00, 2.20, 0.15),
        call(615, 0.50, 0.70, 0.08),
    ]
    [ic] = builder.build(quotes, account)

    # budget = 10_000 * 0.005 = 50; max_loss 200 -> capacity 0.
    assert ic.quantity == 0
