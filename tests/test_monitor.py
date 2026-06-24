from datetime import date

from ibkr_option_bot.models import (
    ExitReason,
    IronCondorCandidate,
    OptionQuote,
    PositionSnapshot,
    SpreadCandidate,
    StrategyConfig,
)
from ibkr_option_bot.monitor import PositionMonitor


def position(current_debit, short_delta=-0.15, underlying_price=600, dte=25):
    short = OptionQuote("SPY", "short", date(2026, 6, 19), dte, "P", 590, 111, bid=2, ask=2.2, delta=-0.15)
    long = OptionQuote("SPY", "long", date(2026, 6, 19), dte, "P", 585, 222, bid=0.5, ask=0.7, delta=-0.08)
    candidate = SpreadCandidate("SPY", date(2026, 6, 19), dte, short, long, 5, 1.5, 150, 350, 588.5, 0.428, 1)
    return PositionSnapshot("trade-1", candidate, 1.5, current_debit, short_delta, underlying_price, dte)


def test_take_profit_trigger():
    decision = PositionMonitor(StrategyConfig()).evaluate(position(0.70))

    assert decision.should_exit
    assert decision.reason is ExitReason.TAKE_PROFIT


def test_stop_loss_trigger():
    decision = PositionMonitor(StrategyConfig()).evaluate(position(3.00))

    assert decision.should_exit
    assert decision.reason is ExitReason.STOP_LOSS


def test_delta_stop_trigger():
    decision = PositionMonitor(StrategyConfig()).evaluate(position(1.20, short_delta=-0.31))

    assert decision.should_exit
    assert decision.reason is ExitReason.DELTA_STOP


def test_dte_exit_trigger():
    decision = PositionMonitor(StrategyConfig()).evaluate(position(1.20, dte=2))

    assert decision.should_exit
    assert decision.reason is ExitReason.DTE_EXIT


def call_position(current_debit, underlying_price, dte=25):
    short = OptionQuote("SPY", "cshort", date(2026, 6, 19), dte, "C", 610, 333, bid=2, ask=2.2, delta=0.15)
    long = OptionQuote("SPY", "clong", date(2026, 6, 19), dte, "C", 615, 444, bid=0.5, ask=0.7, delta=0.08)
    candidate = SpreadCandidate(
        "SPY", date(2026, 6, 19), dte, short, long, 5, 1.5, 150, 350, 611.5, 0.428, 1,
        structure="CALL_CREDIT_SPREAD",
    )
    return PositionSnapshot("ccs-1", candidate, 1.5, current_debit, 0.15, underlying_price, dte)


def test_call_spread_strike_touch_triggers_on_the_way_up():
    # Price climbing to the short call strike should breach, not a put-style drop.
    decision = PositionMonitor(StrategyConfig()).evaluate(call_position(1.20, underlying_price=611))

    assert decision.should_exit
    assert decision.reason is ExitReason.STRIKE_TOUCH


def test_call_spread_holds_when_price_below_short_strike():
    decision = PositionMonitor(StrategyConfig()).evaluate(call_position(1.20, underlying_price=600))

    assert not decision.should_exit


def iron_condor_position(current_debit, underlying_price, put_short_delta=-0.15, call_short_delta=0.15, dte=25):
    pshort = OptionQuote("SPY", "ps", date(2026, 6, 19), dte, "P", 590, 111, delta=put_short_delta)
    plong = OptionQuote("SPY", "pl", date(2026, 6, 19), dte, "P", 585, 222, delta=-0.08)
    cshort = OptionQuote("SPY", "cs", date(2026, 6, 19), dte, "C", 610, 333, delta=call_short_delta)
    clong = OptionQuote("SPY", "cl", date(2026, 6, 19), dte, "C", 615, 444, delta=0.08)
    put_spread = SpreadCandidate("SPY", date(2026, 6, 19), dte, pshort, plong, 5, 1.5, 150, 350, 588.5, 0.428, 1)
    call_spread = SpreadCandidate("SPY", date(2026, 6, 19), dte, cshort, clong, 5, 1.5, 150, 350, 611.5, 0.428, 1,
                                  structure="CALL_CREDIT_SPREAD")
    ic = IronCondorCandidate("SPY", date(2026, 6, 19), dte, put_spread, call_spread, 3.0, 300, 200, 587, 613, 5, 1.5, 1)
    return PositionSnapshot("ic-1", ic, 3.0, current_debit, put_short_delta, underlying_price, dte)


def test_iron_condor_delta_stop_triggers_on_call_side():
    # Put short delta fine, call short delta blown out -> still a delta stop.
    decision = PositionMonitor(StrategyConfig()).evaluate(
        iron_condor_position(2.0, underlying_price=605, put_short_delta=-0.12, call_short_delta=0.33)
    )

    assert decision.should_exit
    assert decision.reason is ExitReason.DELTA_STOP


def test_iron_condor_strike_touch_on_call_wing():
    decision = PositionMonitor(StrategyConfig()).evaluate(
        iron_condor_position(2.0, underlying_price=611)
    )

    assert decision.should_exit
    assert decision.reason is ExitReason.STRIKE_TOUCH


def test_iron_condor_holds_inside_the_wings():
    decision = PositionMonitor(StrategyConfig()).evaluate(
        iron_condor_position(2.0, underlying_price=600)
    )

    assert not decision.should_exit

