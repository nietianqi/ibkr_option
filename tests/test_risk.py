from datetime import date, datetime, timezone

from ibkr_option_bot.events import EventFilter
from ibkr_option_bot.models import (
    AccountSnapshot,
    EventConfig,
    FilterConfig,
    MarketContext,
    OptionQuote,
    RiskBlockReason,
    RiskConfig,
    SpreadCandidate,
    StrategyConfig,
    TrendSnapshot,
    VolatilitySnapshot,
)
from ibkr_option_bot.risk import RiskEngine


def candidate(quantity=1, dte=25, max_loss=350, ratio=0.428):
    short = OptionQuote("SPY", "short", date(2026, 6, 19), dte, "P", 590, 1, bid=2, ask=2.2, delta=-0.15)
    long = OptionQuote("SPY", "long", date(2026, 6, 19), dte, "P", 585, 2, bid=0.5, ask=0.7, delta=-0.08)
    return SpreadCandidate("SPY", date(2026, 6, 19), dte, short, long, 5, 1.5, 150, max_loss, 588.5, ratio, quantity)


def healthy_context(underlying="SPY", iv_rank=55.0, vix=18.0, vix_prev_close=18.0):
    return MarketContext(
        underlying=underlying,
        trend=TrendSnapshot(underlying, close=600, ma20=590, ma50=580),
        volatility=VolatilitySnapshot(underlying, iv_rank=iv_rank, vix=vix, vix_prev_close=vix_prev_close),
    )


def test_allows_valid_candidate():
    engine = RiskEngine(StrategyConfig(), FilterConfig(), RiskConfig())
    account = AccountSnapshot("DU123", 100_000, 90_000, 180_000)

    decision = engine.evaluate_new_trade(candidate(), account)

    assert decision.allowed


def test_blocks_zero_quantity():
    engine = RiskEngine(StrategyConfig(), FilterConfig(), RiskConfig())
    account = AccountSnapshot("DU123", 10_000, 9_000, 18_000)

    decision = engine.evaluate_new_trade(candidate(quantity=0), account)

    assert not decision.allowed
    assert decision.reason is RiskBlockReason.ZERO_QUANTITY


def test_blocks_daily_loss_limit():
    engine = RiskEngine(StrategyConfig(), FilterConfig(), RiskConfig())
    account = AccountSnapshot("DU123", 100_000, 90_000, 180_000, daily_pnl=-1_600)

    decision = engine.evaluate_new_trade(candidate(), account)

    assert not decision.allowed
    assert decision.reason is RiskBlockReason.DAILY_LOSS_LIMIT


def test_blocks_unconfirmed_daily_pnl():
    engine = RiskEngine(StrategyConfig(), FilterConfig(), RiskConfig())
    account = AccountSnapshot(
        "DU123",
        100_000,
        90_000,
        180_000,
        daily_pnl=0.0,
        daily_pnl_confirmed=False,
        pnl_source="IBKR_REQ_PNL",
        pnl_error="timed out",
    )

    decision = engine.evaluate_new_trade(candidate(), account)

    assert not decision.allowed
    assert decision.reason is RiskBlockReason.PNL_UNCONFIRMED


def test_blocks_weekly_and_monthly_loss_limits():
    engine = RiskEngine(StrategyConfig(), FilterConfig(), RiskConfig())
    weekly_account = AccountSnapshot("DU123", 100_000, 90_000, 180_000, weekly_pnl=-4_100)
    monthly_account = AccountSnapshot("DU123", 100_000, 90_000, 180_000, monthly_pnl=-8_100)

    weekly_decision = engine.evaluate_new_trade(candidate(), weekly_account)
    monthly_decision = engine.evaluate_new_trade(candidate(), monthly_account)

    assert not weekly_decision.allowed
    assert weekly_decision.reason is RiskBlockReason.WEEKLY_LOSS_LIMIT
    assert not monthly_decision.allowed
    assert monthly_decision.reason is RiskBlockReason.MONTHLY_LOSS_LIMIT


def test_blocks_open_orders():
    engine = RiskEngine(StrategyConfig(), FilterConfig(), RiskConfig())
    account = AccountSnapshot("DU123", 100_000, 90_000, 180_000, open_orders_count=1)

    decision = engine.evaluate_new_trade(candidate(), account)

    assert not decision.allowed
    assert decision.reason is RiskBlockReason.OPEN_ORDERS_EXIST


def test_blocks_event_blackout():
    now = datetime(2026, 5, 5, 12, tzinfo=timezone.utc)
    event_filter = EventFilter(
        EventConfig(event_datetimes=(datetime(2026, 5, 5, 18, tzinfo=timezone.utc),)),
        FilterConfig(no_trade_before_event_hours=24),
    )
    engine = RiskEngine(StrategyConfig(), FilterConfig(), RiskConfig(), event_filter)
    account = AccountSnapshot("DU123", 100_000, 90_000, 180_000)

    decision = engine.evaluate_new_trade(candidate(), account, now=now)

    assert not decision.allowed
    assert decision.reason is RiskBlockReason.EVENT_BLACKOUT


def test_allows_with_healthy_market_context():
    engine = RiskEngine(StrategyConfig(), FilterConfig(), RiskConfig())
    account = AccountSnapshot("DU123", 100_000, 90_000, 180_000)

    decision = engine.evaluate_new_trade(candidate(), account, market=healthy_context())

    assert decision.allowed


def test_blocks_when_below_ma20():
    engine = RiskEngine(StrategyConfig(), FilterConfig(), RiskConfig())
    account = AccountSnapshot("DU123", 100_000, 90_000, 180_000)
    market = MarketContext(
        "SPY",
        TrendSnapshot("SPY", close=575, ma20=590, ma50=580),
        VolatilitySnapshot("SPY", iv_rank=55.0),
    )

    decision = engine.evaluate_new_trade(candidate(), account, market=market)

    assert not decision.allowed
    assert decision.reason is RiskBlockReason.TREND_FILTER


def test_blocks_when_trend_data_unavailable():
    # Market context requested but MAs could not be computed -> fail closed.
    engine = RiskEngine(StrategyConfig(), FilterConfig(), RiskConfig())
    account = AccountSnapshot("DU123", 100_000, 90_000, 180_000)
    market = MarketContext(
        "SPY",
        TrendSnapshot("SPY", close=None, ma20=None, ma50=None),
        VolatilitySnapshot("SPY", iv_rank=55.0),
    )

    decision = engine.evaluate_new_trade(candidate(), account, market=market)

    assert not decision.allowed
    assert decision.reason is RiskBlockReason.TREND_FILTER


def call_spread_candidate(quantity=1, max_loss=350):
    short = OptionQuote("SPY", "cshort", date(2026, 6, 19), 25, "C", 610, 3, bid=2, ask=2.2, delta=0.15)
    long = OptionQuote("SPY", "clong", date(2026, 6, 19), 25, "C", 615, 4, bid=0.5, ask=0.7, delta=0.08)
    return SpreadCandidate(
        "SPY", date(2026, 6, 19), 25, short, long, 5, 1.5, 150, max_loss, 611.5, 0.428, quantity,
        structure="CALL_CREDIT_SPREAD",
    )


def test_call_spread_requires_price_below_moving_averages():
    engine = RiskEngine(StrategyConfig(), FilterConfig(), RiskConfig())
    account = AccountSnapshot("DU123", 100_000, 90_000, 180_000)
    # Healthy PCS context (price above MAs) should BLOCK a call credit spread.
    bullish = MarketContext(
        "SPY",
        TrendSnapshot("SPY", close=620, ma20=590, ma50=580),
        VolatilitySnapshot("SPY", iv_rank=55.0),
    )

    decision = engine.evaluate_new_trade(call_spread_candidate(), account, market=bullish)

    assert not decision.allowed
    assert decision.reason is RiskBlockReason.TREND_FILTER


def test_call_spread_allowed_when_price_below_moving_averages():
    engine = RiskEngine(StrategyConfig(), FilterConfig(), RiskConfig())
    account = AccountSnapshot("DU123", 100_000, 90_000, 180_000)
    bearish = MarketContext(
        "SPY",
        TrendSnapshot("SPY", close=560, ma20=590, ma50=580),
        VolatilitySnapshot("SPY", iv_rank=55.0),
    )

    decision = engine.evaluate_new_trade(call_spread_candidate(), account, market=bearish)

    assert decision.allowed


def test_blocks_when_iv_rank_below_minimum():
    engine = RiskEngine(StrategyConfig(), FilterConfig(iv_rank_min=30), RiskConfig())
    account = AccountSnapshot("DU123", 100_000, 90_000, 180_000)

    decision = engine.evaluate_new_trade(candidate(), account, market=healthy_context(iv_rank=12.0))

    assert not decision.allowed
    assert decision.reason is RiskBlockReason.VOLATILITY_FILTER


def test_blocks_when_iv_rank_missing_and_filter_required():
    engine = RiskEngine(StrategyConfig(), FilterConfig(require_iv_rank_filter=True), RiskConfig())
    account = AccountSnapshot("DU123", 100_000, 90_000, 180_000)
    market = MarketContext(
        "SPY",
        TrendSnapshot("SPY", close=600, ma20=590, ma50=580),
        VolatilitySnapshot("SPY", iv_rank=None),
    )

    decision = engine.evaluate_new_trade(candidate(), account, market=market)

    assert not decision.allowed
    assert decision.reason is RiskBlockReason.VOLATILITY_FILTER


def test_allows_low_iv_when_filter_disabled():
    engine = RiskEngine(StrategyConfig(), FilterConfig(require_iv_rank_filter=False), RiskConfig())
    account = AccountSnapshot("DU123", 100_000, 90_000, 180_000)

    decision = engine.evaluate_new_trade(candidate(), account, market=healthy_context(iv_rank=5.0))

    assert decision.allowed


def test_blocks_on_vix_jump_halt():
    engine = RiskEngine(StrategyConfig(), FilterConfig(vix_daily_jump_halt_pct=20), RiskConfig())
    account = AccountSnapshot("DU123", 100_000, 90_000, 180_000)
    market = healthy_context(vix=30.0, vix_prev_close=24.0)  # +25% jump

    decision = engine.evaluate_new_trade(candidate(), account, market=market)

    assert not decision.allowed
    assert decision.reason is RiskBlockReason.VIX_JUMP_HALT


def test_blocks_on_consecutive_losses():
    engine = RiskEngine(StrategyConfig(), FilterConfig(), RiskConfig(max_consecutive_losses=2))
    account = AccountSnapshot("DU123", 100_000, 90_000, 180_000)

    decision = engine.evaluate_new_trade(candidate(), account, consecutive_losses=2)

    assert not decision.allowed
    assert decision.reason is RiskBlockReason.CONSECUTIVE_LOSSES


def test_allows_below_consecutive_loss_limit():
    engine = RiskEngine(StrategyConfig(), FilterConfig(), RiskConfig(max_consecutive_losses=2))
    account = AccountSnapshot("DU123", 100_000, 90_000, 180_000)

    decision = engine.evaluate_new_trade(candidate(), account, consecutive_losses=1)

    assert decision.allowed


def test_blocks_on_same_direction_exposure():
    engine = RiskEngine(StrategyConfig(), FilterConfig(), RiskConfig(same_direction_risk_pct=0.15))
    account = AccountSnapshot("DU123", 100_000, 90_000, 180_000)
    # budget = 15_000; existing 14_800 + new 350 = 15_150 > budget.
    decision = engine.evaluate_new_trade(candidate(max_loss=350), account, open_same_direction_risk=14_800)

    assert not decision.allowed
    assert decision.reason is RiskBlockReason.SAME_DIRECTION_RISK


def test_allows_within_same_direction_budget():
    engine = RiskEngine(StrategyConfig(), FilterConfig(), RiskConfig(same_direction_risk_pct=0.15))
    account = AccountSnapshot("DU123", 100_000, 90_000, 180_000)

    decision = engine.evaluate_new_trade(candidate(max_loss=350), account, open_same_direction_risk=10_000)

    assert decision.allowed
