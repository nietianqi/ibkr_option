import sqlite3
from datetime import date, datetime, timezone

from ibkr_option_bot.bot import BotService
from ibkr_option_bot.models import (
    AccountSnapshot,
    BotConfig,
    ExecutionConfig,
    MarketContext,
    OptionQuote,
    OrderStatusSnapshot,
    RiskDecision,
    SpreadCandidate,
    StrategyConfig,
    TrendSnapshot,
    VolatilitySnapshot,
)


class FakeMarketAdapter:
    def __init__(self):
        self.account_snapshot = AccountSnapshot(
            "DU123",
            100_000,
            90_000,
            180_000,
            daily_pnl=-25.0,
            daily_pnl_confirmed=True,
            pnl_source="IBKR_REQ_PNL",
        )

    def get_account_snapshot(self, account: str = "", timeout: float = 10.0):
        return self.account_snapshot

    def get_put_quotes_for_strategy(self, strategy, timeout: float = 20.0):
        expiration = date(2026, 6, 19)
        return [
            OptionQuote("SPY", "short", expiration, 25, "P", 590, 111, bid=2.0, ask=2.2, delta=-0.15, underlying_price=600),
            OptionQuote("SPY", "long", expiration, 25, "P", 585, 222, bid=0.5, ask=0.7, delta=-0.08, underlying_price=600),
        ]


class FakeMarketAdapterWithContext(FakeMarketAdapter):
    def __init__(self, context):
        super().__init__()
        self._context = context

    def get_market_context(self, strategy, filters=None, timeout: float = 20.0):
        return {"SPY": self._context}


def healthy_context():
    return MarketContext(
        "SPY",
        TrendSnapshot("SPY", close=600, ma20=590, ma50=580),
        VolatilitySnapshot("SPY", iv_rank=55.0, vix=18.0, vix_prev_close=18.0),
    )


def bearish_context():
    return MarketContext(
        "SPY",
        TrendSnapshot("SPY", close=575, ma20=590, ma50=580),
        VolatilitySnapshot("SPY", iv_rank=55.0, vix=18.0, vix_prev_close=18.0),
    )


def config(tmp_path):
    return BotConfig(
        execution=ExecutionConfig(
            journal_db_path=str(tmp_path / "journal.sqlite3"),
            event_log_path=str(tmp_path / "events.jsonl"),
            allow_order_submission=False,
        )
    )


def live_order_config(tmp_path):
    return BotConfig(
        execution=ExecutionConfig(
            journal_db_path=str(tmp_path / "journal.sqlite3"),
            event_log_path=str(tmp_path / "events.jsonl"),
            allow_order_submission=True,
            order_timeout_seconds=1,
        )
    )


class FakeOrderAdapter:
    def __init__(self, statuses):
        self.statuses = list(statuses)
        self.placed = []
        self.cancelled = []
        self._order_id = 99

    def next_order_id(self):
        self._order_id += 1
        return self._order_id

    def place_order(self, order_id, contract, order):
        self.placed.append((order_id, contract, order))

    def wait_order_status(self, order_id, timeout):
        if self.statuses:
            return self.statuses.pop(0)
        return "Submitted"

    def cancel_order(self, order_id):
        self.cancelled.append(order_id)


def test_account_injects_confirmed_pnl_and_account_filtered_weekly_monthly_pnl(tmp_path):
    service = BotService(config(tmp_path), FakeMarketAdapter())
    with sqlite3.connect(service.journal.db_path) as conn:
        now = datetime.now(timezone.utc).isoformat()
        conn.executemany(
            "INSERT INTO trades(trade_id, account_id, exit_time, realized_pnl) VALUES (?, ?, ?, ?)",
            [
                ("du123-loss", "DU123", now, -300.0),
                ("other-loss", "DU999", now, -900.0),
            ],
        )

    snapshot = service.account()

    assert snapshot.daily_pnl == -25.0
    assert snapshot.daily_pnl_confirmed
    assert snapshot.pnl_source == "IBKR_REQ_PNL"
    assert snapshot.weekly_pnl == -300.0
    assert snapshot.monthly_pnl == -300.0


def test_trade_writes_explicit_entry_context_statuses(tmp_path):
    service = BotService(config(tmp_path), FakeMarketAdapter())

    result = service.trade()

    assert result is not None
    assert result.entry_ticket.status == "DRY_RUN"
    with sqlite3.connect(service.journal.db_path) as conn:
        row = conn.execute(
            """
            SELECT account_id, vix_at_entry, iv_rank, trend_filter_result, event_filter_result
            FROM trades
            """
        ).fetchone()

    assert row[0] == "DU123"
    assert row[1] == "NOT_IMPLEMENTED_P1"
    assert row[2] == "NOT_IMPLEMENTED_P1"
    assert row[3] == "NOT_IMPLEMENTED_P1"
    assert row[4].startswith("PASS:")


class MultiStructureAdapter(FakeMarketAdapter):
    def get_quotes_for_strategy(self, strategy, rights=("P",), timeout: float = 20.0):
        expiration = date(2026, 6, 19)
        quotes = []
        if "P" in rights:
            quotes += [
                OptionQuote("SPY", "pshort", expiration, 25, "P", 590, 111, bid=2.0, ask=2.2, delta=-0.15, underlying_price=600),
                OptionQuote("SPY", "plong", expiration, 25, "P", 585, 222, bid=0.5, ask=0.7, delta=-0.08, underlying_price=600),
            ]
        if "C" in rights:
            quotes += [
                OptionQuote("SPY", "cshort", expiration, 25, "C", 610, 333, bid=2.0, ask=2.2, delta=0.15, underlying_price=600),
                OptionQuote("SPY", "clong", expiration, 25, "C", 615, 444, bid=0.5, ask=0.7, delta=0.08, underlying_price=600),
            ]
        return quotes


def two_structure_config(tmp_path):
    return BotConfig(
        strategy=StrategyConfig(structures=("PUT_CREDIT_SPREAD", "CALL_CREDIT_SPREAD")),
        execution=ExecutionConfig(
            journal_db_path=str(tmp_path / "journal.sqlite3"),
            event_log_path=str(tmp_path / "events.jsonl"),
            allow_order_submission=False,
        ),
    )


def test_scan_builds_both_put_and_call_credit_spreads(tmp_path):
    # No market context adapter -> trend filters skipped, so both sides allowed.
    service = BotService(two_structure_config(tmp_path), MultiStructureAdapter())

    checked = service.scan()
    structures = {candidate.structure for candidate, _ in checked}

    assert structures == {"PUT_CREDIT_SPREAD", "CALL_CREDIT_SPREAD"}
    assert all(decision.allowed for _, decision in checked)


def iron_condor_config(tmp_path):
    return BotConfig(
        strategy=StrategyConfig(structures=("IRON_CONDOR",)),
        execution=ExecutionConfig(
            journal_db_path=str(tmp_path / "journal.sqlite3"),
            event_log_path=str(tmp_path / "events.jsonl"),
            allow_order_submission=True,
            order_timeout_seconds=1,
        ),
    )


def test_trade_executes_iron_condor_as_four_legs(tmp_path):
    adapter = FakeOrderAdapter(
        [OrderStatusSnapshot("Filled", filled=1, remaining=0, avg_fill_price=3.0), "Submitted"]
    )
    service = BotService(iron_condor_config(tmp_path), MultiStructureAdapter(), adapter)

    result = service.trade()

    assert result is not None
    assert result.entry_ticket.action == "SELL"
    entry_contract = adapter.placed[0][1]
    assert len(entry_contract.comboLegs) == 4
    take_profit_contract = adapter.placed[1][1]
    assert len(take_profit_contract.comboLegs) == 4
    with sqlite3.connect(service.journal.db_path) as conn:
        row = conn.execute(
            "SELECT strategy_type, short_strike, call_short_strike, call_long_strike, position_size FROM trades"
        ).fetchone()
    assert row == ("IRON_CONDOR", 590.0, 610.0, 615.0, 1)


def test_open_iron_condor_reloads_with_four_legs(tmp_path):
    adapter = FakeOrderAdapter(
        [OrderStatusSnapshot("Filled", filled=1, remaining=0, avg_fill_price=3.0), "Submitted"]
    )
    service = BotService(iron_condor_config(tmp_path), MultiStructureAdapter(), adapter)
    service.trade()

    [position] = service.journal.load_open_positions("DU123")

    candidate = position.candidate
    assert candidate.structure == "IRON_CONDOR"
    assert len(candidate.legs) == 4
    assert candidate.put_spread.short_leg.strike == 590
    assert candidate.call_spread.short_leg.strike == 610
    assert candidate.is_defined_risk_credit_spread


def test_scan_blocks_when_market_context_is_bearish(tmp_path):
    service = BotService(config(tmp_path), FakeMarketAdapterWithContext(bearish_context()))

    checked = service.scan()

    assert checked
    assert all(not decision.allowed for _, decision in checked)
    assert all(decision.reason.value == "TREND_FILTER" for _, decision in checked)


def test_scan_fails_closed_when_context_missing_for_underlying(tmp_path):
    # Adapter supports context but returns none for SPY -> trend filter fails closed.
    class EmptyContextAdapter(FakeMarketAdapter):
        def get_market_context(self, strategy, filters=None, timeout: float = 20.0):
            return {}

    service = BotService(config(tmp_path), EmptyContextAdapter())

    checked = service.scan()

    assert checked
    assert all(decision.reason.value == "TREND_FILTER" for _, decision in checked)


def test_trade_records_real_market_context_fields(tmp_path):
    service = BotService(config(tmp_path), FakeMarketAdapterWithContext(healthy_context()))

    result = service.trade()

    assert result is not None
    with sqlite3.connect(service.journal.db_path) as conn:
        row = conn.execute(
            "SELECT vix_at_entry, iv_rank, trend_filter_result FROM trades"
        ).fetchone()

    assert row[0] == 18.0
    assert row[1] == 55.0
    assert row[2].startswith("PASS")
    assert "above20=True" in row[2]


def test_trade_forces_entry_quantity_one_and_places_individual_take_profit(tmp_path):
    adapter = FakeOrderAdapter([OrderStatusSnapshot("Filled", filled=1, remaining=0, avg_fill_price=1.42), "Submitted"])
    service = BotService(live_order_config(tmp_path), FakeMarketAdapter(), adapter)

    result = service.trade()

    assert result is not None
    assert result.entry_ticket.quantity == 1
    assert result.take_profit_ticket is not None
    assert result.take_profit_ticket.quantity == 1
    assert result.take_profit_ticket.action == "BUY"
    assert result.take_profit_ticket.limit_price == 0.71
    assert float(adapter.placed[0][2].totalQuantity) == 1
    assert float(adapter.placed[1][2].totalQuantity) == 1
    with sqlite3.connect(service.journal.db_path) as conn:
        row = conn.execute(
            """
            SELECT entry_order_id, entry_order_status, entry_fill_price,
                   take_profit_order_id, take_profit_order_status, take_profit_limit_price,
                   trade_state
            FROM trades
            """
        ).fetchone()

    assert row == (100, "Filled", 1.42, 101, "Submitted", 0.71, "OPEN_TP_WORKING")


def test_each_filled_unit_gets_distinct_take_profit_order(tmp_path):
    adapter = FakeOrderAdapter(
        [
            OrderStatusSnapshot("Filled", filled=1, remaining=0, avg_fill_price=1.5),
            "Submitted",
            OrderStatusSnapshot("Filled", filled=1, remaining=0, avg_fill_price=1.5),
            "Submitted",
        ]
    )
    service = BotService(live_order_config(tmp_path), FakeMarketAdapter(), adapter)

    first = service.trade()
    second = service.trade()

    assert first.take_profit_ticket.order_id == 101
    assert second.take_profit_ticket.order_id == 103
    with sqlite3.connect(service.journal.db_path) as conn:
        tp_order_ids = [
            row[0]
            for row in conn.execute("SELECT take_profit_order_id FROM trades ORDER BY entry_time")
        ]

    assert tp_order_ids == [101, 103]


def test_open_units_at_limit_blocks_new_entry(tmp_path):
    service = BotService(live_order_config(tmp_path), FakeMarketAdapter(), FakeOrderAdapter(["Filled", "Submitted"]))
    with sqlite3.connect(service.journal.db_path) as conn:
        conn.executemany(
            """
            INSERT INTO trades(trade_id, account_id, position_size, exit_time, trade_state)
            VALUES (?, 'DU123', 1, NULL, 'OPEN_TP_WORKING')
            """,
            [(f"open-{index}",) for index in range(20)],
        )

    result = service.trade()

    assert result is None


def _journal_candidate(short_con_id=111, long_con_id=222):
    expiration = date(2026, 6, 19)
    short = OptionQuote("SPY", "short", expiration, 25, "P", 590, short_con_id, bid=2.0, ask=2.2, delta=-0.15)
    long = OptionQuote("SPY", "long", expiration, 25, "P", 585, long_con_id, bid=0.5, ask=0.7, delta=-0.08)
    return SpreadCandidate("SPY", expiration, 25, short, long, 5, 1.5, 150, 350, 588.5, 0.428, 1)


def test_monitor_repairs_missing_tp_only_for_confirmed_account_with_real_con_ids(tmp_path):
    adapter = FakeOrderAdapter(["Submitted"])
    service = BotService(live_order_config(tmp_path), FakeMarketAdapter(), adapter)
    service.journal.record_trade_open("du123-missing", "DU123", _journal_candidate(111, 222), 1.5, RiskDecision(True))
    service.journal.record_entry_order("du123-missing", 10, "Filled", 1.5)
    service.journal.record_trade_open("du999-missing", "DU999", _journal_candidate(333, 444), 1.5, RiskDecision(True))
    service.journal.record_entry_order("du999-missing", 11, "Filled", 1.5)

    result = service.monitor()

    assert len(result) == 1
    assert len(adapter.placed) == 1
    placed_contract = adapter.placed[0][1]
    assert [leg.conId for leg in placed_contract.comboLegs] == [111, 222]
    with sqlite3.connect(service.journal.db_path) as conn:
        rows = conn.execute(
            "SELECT trade_id, take_profit_order_id FROM trades ORDER BY trade_id"
        ).fetchall()
    assert rows == [("du123-missing", 100), ("du999-missing", None)]


def test_monitor_cancels_working_tp_before_risk_exit(tmp_path):
    adapter = FakeOrderAdapter([
        OrderStatusSnapshot("Cancelled"),
        OrderStatusSnapshot("Filled", filled=1, remaining=0, avg_fill_price=3.0),
    ])
    market = FakeMarketAdapter()

    def refresh_position_snapshot(position, timeout=10.0):
        return position.__class__(
            trade_id=position.trade_id,
            candidate=position.candidate,
            entry_credit=position.entry_credit,
            current_debit=3.0,
            short_delta=position.short_delta,
            underlying_price=600,
            dte=position.dte,
            take_profit_order_id=position.take_profit_order_id,
            take_profit_order_status=position.take_profit_order_status,
        )

    market.refresh_position_snapshot = refresh_position_snapshot
    service = BotService(live_order_config(tmp_path), market, adapter)
    service.journal.record_trade_open("risk-exit", "DU123", _journal_candidate(), 1.5, RiskDecision(True))
    service.journal.record_entry_order("risk-exit", 10, "Filled", 1.5)
    service.journal.record_take_profit_order("risk-exit", 50, "Submitted", 0.75)

    [result] = service.monitor()

    assert adapter.cancelled == [50]
    assert result["exit_ticket"].status == "Filled"
    with sqlite3.connect(service.journal.db_path) as conn:
        row = conn.execute(
            "SELECT exit_reason, realized_pnl, trade_state FROM trades WHERE trade_id = 'risk-exit'"
        ).fetchone()
    assert row == ("STOP_LOSS", -150.0, "EXIT_MANUAL_OR_RISK")


def test_monitor_blocks_risk_exit_when_tp_cancel_unconfirmed(tmp_path):
    adapter = FakeOrderAdapter([OrderStatusSnapshot("Submitted")])
    market = FakeMarketAdapter()

    def refresh_position_snapshot(position, timeout=10.0):
        return position.__class__(
            trade_id=position.trade_id,
            candidate=position.candidate,
            entry_credit=position.entry_credit,
            current_debit=3.0,
            short_delta=position.short_delta,
            underlying_price=600,
            dte=position.dte,
            take_profit_order_id=position.take_profit_order_id,
            take_profit_order_status=position.take_profit_order_status,
        )

    market.refresh_position_snapshot = refresh_position_snapshot
    service = BotService(live_order_config(tmp_path), market, adapter)
    service.journal.record_trade_open("risk-exit", "DU123", _journal_candidate(), 1.5, RiskDecision(True))
    service.journal.record_entry_order("risk-exit", 10, "Filled", 1.5)
    service.journal.record_take_profit_order("risk-exit", 50, "Submitted", 0.75)

    [result] = service.monitor()

    assert adapter.cancelled == [50]
    assert len(adapter.placed) == 0
    assert result["exit_blocked"] == "TP_CANCEL_UNCONFIRMED"
