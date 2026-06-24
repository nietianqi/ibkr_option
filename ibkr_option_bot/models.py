from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from enum import Enum
from math import isfinite
from typing import Any


class SystemState(str, Enum):
    INIT = "INIT"
    CONNECTED = "CONNECTED"
    READY = "READY"
    SCANNING = "SCANNING"
    SIGNAL_FOUND = "SIGNAL_FOUND"
    RISK_CHECK = "RISK_CHECK"
    ORDER_PENDING = "ORDER_PENDING"
    POSITION_OPEN = "POSITION_OPEN"
    MONITORING = "MONITORING"
    EXIT_PENDING = "EXIT_PENDING"
    CLOSED = "CLOSED"
    HALTED = "HALTED"
    ERROR = "ERROR"


class ExitReason(str, Enum):
    TAKE_PROFIT = "TAKE_PROFIT"
    STOP_LOSS = "STOP_LOSS"
    DELTA_STOP = "DELTA_STOP"
    STRIKE_TOUCH = "STRIKE_TOUCH"
    DTE_EXIT = "DTE_EXIT"
    EVENT_EXIT = "EVENT_EXIT"
    DAILY_LOSS_LIMIT = "DAILY_LOSS_LIMIT"
    WEEKLY_LOSS_LIMIT = "WEEKLY_LOSS_LIMIT"
    MONTHLY_LOSS_LIMIT = "MONTHLY_LOSS_LIMIT"
    MANUAL_EXIT = "MANUAL_EXIT"
    API_ERROR_EXIT = "API_ERROR_EXIT"


class RiskBlockReason(str, Enum):
    NONE = "NONE"
    LIVE_TRADING_DISABLED = "LIVE_TRADING_DISABLED"
    ZERO_DTE = "ZERO_DTE"
    NAKED_OPTION = "NAKED_OPTION"
    MARTINGALE_DISABLED = "MARTINGALE_DISABLED"
    ZERO_QUANTITY = "ZERO_QUANTITY"
    SINGLE_TRADE_RISK = "SINGLE_TRADE_RISK"
    DAILY_LOSS_LIMIT = "DAILY_LOSS_LIMIT"
    WEEKLY_LOSS_LIMIT = "WEEKLY_LOSS_LIMIT"
    MONTHLY_LOSS_LIMIT = "MONTHLY_LOSS_LIMIT"
    SAME_DIRECTION_RISK = "SAME_DIRECTION_RISK"
    CONSECUTIVE_LOSSES = "CONSECUTIVE_LOSSES"
    TREND_FILTER = "TREND_FILTER"
    VOLATILITY_FILTER = "VOLATILITY_FILTER"
    VIX_JUMP_HALT = "VIX_JUMP_HALT"
    EVENT_BLACKOUT = "EVENT_BLACKOUT"
    CREDIT_TOO_SMALL = "CREDIT_TOO_SMALL"
    ACCOUNT_TOO_SMALL = "ACCOUNT_TOO_SMALL"
    OPEN_ORDERS_EXIST = "OPEN_ORDERS_EXIST"
    CONNECTION_UNCONFIRMED = "CONNECTION_UNCONFIRMED"
    PNL_UNCONFIRMED = "PNL_UNCONFIRMED"
    MAX_OPEN_UNITS = "MAX_OPEN_UNITS"


SUPPORTED_STRUCTURES = ("PUT_CREDIT_SPREAD", "CALL_CREDIT_SPREAD", "IRON_CONDOR")


@dataclass(frozen=True)
class StrategyConfig:
    name: str = "put_credit_spread_mvp"
    underlyings: tuple[str, ...] = ("XSP", "SPY")
    structures: tuple[str, ...] = ("PUT_CREDIT_SPREAD",)
    min_dte: int = 21
    max_dte: int = 30
    short_delta_min: float = 0.10
    short_delta_max: float = 0.20
    take_profit_ratio: float = 0.50
    stop_loss_credit_multiple: float = 2.0
    min_spread_width: float = 2.0
    max_spread_width: float = 5.0
    max_open_units: int = 20
    entry_quantity: int = 1
    max_new_entries_per_iteration: int = 1
    contract_multiplier: int = 100
    no_0dte: bool = True
    allow_naked_options: bool = False
    allow_martingale: bool = False


@dataclass(frozen=True)
class FilterConfig:
    iv_rank_min: float = 30
    min_credit_to_max_loss_ratio: float = 0.333
    require_above_ma20: bool = True
    require_above_ma50: bool = True
    no_trade_before_event_hours: int = 24
    vix_daily_jump_halt_pct: float = 20
    require_iv_rank_filter: bool = True
    vix_jump_halt_enabled: bool = True
    trend_ma_lookback_days: int = 70
    iv_rank_lookback_days: int = 252


@dataclass(frozen=True)
class RiskConfig:
    max_single_trade_risk_pct: float = 0.005
    max_daily_loss_pct: float = 0.015
    max_weekly_loss_pct: float = 0.04
    max_monthly_loss_pct: float = 0.08
    same_direction_risk_pct: float = 0.15
    max_consecutive_losses: int = 2
    min_net_liquidation: float = 0
    block_when_open_orders_exist: bool = True
    enforce_consecutive_losses: bool = True
    enforce_same_direction_risk: bool = True
    risk_timezone: str = "America/New_York"


@dataclass(frozen=True)
class ExecutionConfig:
    host: str = "127.0.0.1"
    port: int = 7497
    client_id: int = 711
    account: str = ""
    trading_mode: str = "paper"
    allow_order_submission: bool = True
    allow_live_trading: bool = False
    order_type: str = "LIMIT"
    use_combo_order: bool = True
    initial_price: str = "MID"
    max_price_concession_pct: float = 0.15
    order_timeout_seconds: int = 60
    scan_window: str = "US_MARKET_CLOSE_MINUS_1H"
    journal_db_path: str = "data/journal.sqlite3"
    event_log_path: str = "data/events.jsonl"
    order_exchange: str = "SMART"
    auto_place_take_profit: bool = True


@dataclass(frozen=True)
class EventConfig:
    blackout_dates: tuple[date, ...] = ()
    event_datetimes: tuple[datetime, ...] = ()


@dataclass(frozen=True)
class BotConfig:
    strategy: StrategyConfig = field(default_factory=StrategyConfig)
    filters: FilterConfig = field(default_factory=FilterConfig)
    risk: RiskConfig = field(default_factory=RiskConfig)
    execution: ExecutionConfig = field(default_factory=ExecutionConfig)
    events: EventConfig = field(default_factory=EventConfig)


@dataclass(frozen=True)
class AccountSnapshot:
    account_id: str
    net_liquidation: float
    available_funds: float
    buying_power: float
    realized_pnl: float = 0.0
    unrealized_pnl: float = 0.0
    daily_pnl: float = 0.0
    daily_pnl_confirmed: bool = True
    pnl_source: str = "UNKNOWN"
    pnl_error: str | None = None
    weekly_pnl: float = 0.0
    monthly_pnl: float = 0.0
    positions_count: int = 0
    open_orders_count: int = 0
    open_units_count: int = 0
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    connection_confirmed: bool = True


@dataclass(frozen=True)
class PnlSnapshot:
    daily_pnl: float
    confirmed: bool
    source: str
    error: str | None = None


@dataclass(frozen=True)
class OptionQuote:
    underlying: str
    symbol: str
    expiration: date
    dte: int
    right: str
    strike: float
    con_id: int
    exchange: str = "SMART"
    currency: str = "USD"
    multiplier: int = 100
    bid: float | None = None
    ask: float | None = None
    last: float | None = None
    close: float | None = None
    volume: int | None = None
    open_interest: int | None = None
    delta: float | None = None
    gamma: float | None = None
    theta: float | None = None
    vega: float | None = None
    iv: float | None = None
    underlying_price: float | None = None

    @property
    def mid(self) -> float | None:
        if self.bid is None or self.ask is None:
            return None
        if not (isfinite(self.bid) and isfinite(self.ask)):
            return None
        if self.bid < 0 or self.ask <= 0 or self.ask < self.bid:
            return None
        return round((self.bid + self.ask) / 2.0, 4)

    @property
    def abs_delta(self) -> float | None:
        if self.delta is None or not isfinite(self.delta):
            return None
        return abs(self.delta)

    @property
    def has_required_market_data(self) -> bool:
        return self.mid is not None and self.abs_delta is not None


@dataclass(frozen=True)
class SpreadCandidate:
    underlying: str
    expiration: date
    dte: int
    short_leg: OptionQuote
    long_leg: OptionQuote
    width: float
    net_credit: float
    max_profit: float
    max_loss: float
    breakeven: float
    credit_to_max_loss_ratio: float
    quantity: int
    score: float = 0.0
    structure: str = "PUT_CREDIT_SPREAD"

    @property
    def total_max_loss(self) -> float:
        return self.max_loss * self.quantity

    @property
    def total_max_profit(self) -> float:
        return self.max_profit * self.quantity

    @property
    def right(self) -> str:
        return self.short_leg.right.upper()

    @property
    def is_call_credit_spread(self) -> bool:
        return self.right == "C"

    @property
    def is_defined_risk_put_credit_spread(self) -> bool:
        return (
            self.short_leg.right.upper() == "P"
            and self.long_leg.right.upper() == "P"
            and self.short_leg.strike > self.long_leg.strike
            and self.short_leg.con_id != self.long_leg.con_id
            and self.width > 0
            and self.max_loss > 0
        )

    @property
    def is_defined_risk_credit_spread(self) -> bool:
        short_right = self.short_leg.right.upper()
        long_right = self.long_leg.right.upper()
        if short_right != long_right:
            return False
        if self.short_leg.con_id == self.long_leg.con_id or self.width <= 0 or self.max_loss <= 0:
            return False
        if short_right == "P":
            # Put credit spread: sell the higher strike, buy lower protection.
            return self.short_leg.strike > self.long_leg.strike
        if short_right == "C":
            # Call credit spread: sell the lower strike, buy higher protection.
            return self.short_leg.strike < self.long_leg.strike
        return False


@dataclass(frozen=True)
class IronCondorCandidate:
    """A four-leg iron condor: a put credit spread plus a call credit spread.

    Exposes the same risk-facing surface as :class:`SpreadCandidate`
    (``structure``, ``dte``, ``quantity``, ``credit_to_max_loss_ratio``,
    ``total_max_loss``, ``is_defined_risk_credit_spread``) so the risk engine
    can evaluate it without special-casing. Max loss is one-sided: only one
    wing can finish in the money, so it is the wider wing minus total credit.
    """

    underlying: str
    expiration: date
    dte: int
    put_spread: SpreadCandidate
    call_spread: SpreadCandidate
    net_credit: float
    max_profit: float
    max_loss: float
    breakeven_low: float
    breakeven_high: float
    width: float
    credit_to_max_loss_ratio: float
    quantity: int
    score: float = 0.0
    structure: str = "IRON_CONDOR"

    @property
    def total_max_loss(self) -> float:
        return self.max_loss * self.quantity

    @property
    def total_max_profit(self) -> float:
        return self.max_profit * self.quantity

    @property
    def is_call_credit_spread(self) -> bool:
        return False

    @property
    def legs(self) -> tuple[OptionQuote, OptionQuote, OptionQuote, OptionQuote]:
        return (
            self.put_spread.short_leg,
            self.put_spread.long_leg,
            self.call_spread.short_leg,
            self.call_spread.long_leg,
        )

    @property
    def is_defined_risk_credit_spread(self) -> bool:
        return (
            self.put_spread.is_defined_risk_put_credit_spread
            and self.call_spread.is_defined_risk_credit_spread
            and self.call_spread.is_call_credit_spread
            and self.put_spread.short_leg.strike < self.call_spread.short_leg.strike
            and self.max_loss > 0
        )


@dataclass(frozen=True)
class RiskDecision:
    allowed: bool
    reason: RiskBlockReason = RiskBlockReason.NONE
    message: str = "allowed"


@dataclass(frozen=True)
class OrderStatusSnapshot:
    status: str
    filled: float | None = None
    remaining: float | None = None
    avg_fill_price: float | None = None


@dataclass(frozen=True)
class OrderTicket:
    order_id: int | None
    action: str
    quantity: int
    limit_price: float
    status: str
    candidate: SpreadCandidate
    message: str = ""
    avg_fill_price: float | None = None
    filled: float | None = None
    remaining: float | None = None


@dataclass(frozen=True)
class UnitOrderResult:
    trade_id: str
    entry_ticket: OrderTicket
    take_profit_ticket: OrderTicket | None = None
    message: str = ""


@dataclass(frozen=True)
class PositionSnapshot:
    trade_id: str
    candidate: SpreadCandidate
    entry_credit: float
    current_debit: float | None
    short_delta: float | None
    underlying_price: float | None
    dte: int
    unrealized_pnl: float | None = None
    take_profit_order_id: int | None = None
    take_profit_order_status: str | None = None
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(frozen=True)
class MonitorDecision:
    should_exit: bool
    reason: ExitReason | None = None
    message: str = "hold"


@dataclass(frozen=True)
class OptionChain:
    underlying: str
    expirations: tuple[date, ...]
    strikes: tuple[float, ...]
    trading_class: str
    exchange: str
    multiplier: int = 100
    underlying_con_id: int | None = None


@dataclass(frozen=True)
class TrendSnapshot:
    underlying: str
    close: float | None = None
    ma20: float | None = None
    ma50: float | None = None

    @property
    def above_ma20(self) -> bool:
        return self.close is not None and self.ma20 is not None and self.close > self.ma20

    @property
    def above_ma50(self) -> bool:
        return self.close is not None and self.ma50 is not None and self.close > self.ma50

    @property
    def below_ma20(self) -> bool:
        return self.close is not None and self.ma20 is not None and self.close < self.ma20

    @property
    def below_ma50(self) -> bool:
        return self.close is not None and self.ma50 is not None and self.close < self.ma50

    @property
    def computed(self) -> bool:
        return self.close is not None and self.ma20 is not None and self.ma50 is not None


@dataclass(frozen=True)
class VolatilitySnapshot:
    underlying: str
    iv_rank: float | None = None
    vix: float | None = None
    vix_prev_close: float | None = None

    @property
    def vix_jump_pct(self) -> float | None:
        if self.vix is None or self.vix_prev_close in (None, 0):
            return None
        return (self.vix - self.vix_prev_close) / abs(self.vix_prev_close) * 100.0


@dataclass(frozen=True)
class MarketContext:
    underlying: str
    trend: TrendSnapshot
    volatility: VolatilitySnapshot
    available: bool = True


def dataclass_to_jsonable(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if hasattr(value, "__dataclass_fields__"):
        return {
            key: dataclass_to_jsonable(getattr(value, key))
            for key in value.__dataclass_fields__
        }
    if isinstance(value, (tuple, list)):
        return [dataclass_to_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {key: dataclass_to_jsonable(item) for key, item in value.items()}
    return value
