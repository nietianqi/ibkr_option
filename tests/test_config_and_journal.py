import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from ibkr_option_bot.config import load_config
from ibkr_option_bot.exceptions import ConfigError
from ibkr_option_bot.journal import Journal, NOT_IMPLEMENTED_P1
from ibkr_option_bot.models import OptionQuote, RiskDecision, SpreadCandidate


def test_load_default_config():
    config = load_config("config/paper.toml")

    assert config.execution.trading_mode == "paper"
    assert config.execution.allow_live_trading is False
    assert config.execution.auto_place_take_profit is True
    assert config.strategy.underlyings == ("XSP", "SPY")
    assert config.strategy.max_open_units == 20
    assert config.strategy.entry_quantity == 1
    assert config.strategy.max_new_entries_per_iteration == 1


def test_loads_multi_structure_strategy(tmp_path: Path):
    config_path = tmp_path / "multi.toml"
    config_path.write_text(
        """
[strategy]
structures = ["put_credit_spread", "call_credit_spread", "iron_condor"]
""",
        encoding="utf-8",
    )

    config = load_config(config_path)

    assert config.strategy.structures == ("PUT_CREDIT_SPREAD", "CALL_CREDIT_SPREAD", "IRON_CONDOR")


def test_rejects_unknown_structure(tmp_path: Path):
    config_path = tmp_path / "bad_structure.toml"
    config_path.write_text(
        """
[strategy]
structures = ["butterfly"]
""",
        encoding="utf-8",
    )

    with pytest.raises(ConfigError):
        load_config(config_path)


def test_rejects_live_trading(tmp_path: Path):
    config_path = tmp_path / "bad.toml"
    config_path.write_text(
        """
[execution]
trading_mode = "live"
allow_live_trading = true
""",
        encoding="utf-8",
    )

    with pytest.raises(ConfigError):
        load_config(config_path)


def test_journal_creates_schema(tmp_path: Path):
    db = tmp_path / "journal.sqlite3"
    log = tmp_path / "events.jsonl"

    journal = Journal(str(db), str(log))
    journal.record_event("test", {"ok": True})

    with sqlite3.connect(db) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        count = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]

    assert {"trades", "events"}.issubset(tables)
    assert count == 1


def test_journal_migrates_existing_trade_schema(tmp_path: Path):
    db = tmp_path / "journal.sqlite3"
    log = tmp_path / "events.jsonl"
    with sqlite3.connect(db) as conn:
        conn.execute(
            """
            CREATE TABLE trades (
                trade_id TEXT PRIMARY KEY,
                account_id TEXT,
                exit_time TEXT,
                realized_pnl REAL
            )
            """
        )

    Journal(str(db), str(log))

    with sqlite3.connect(db) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(trades)")}
        indexes = {row[1] for row in conn.execute("PRAGMA index_list(trades)")}

    assert {
        "event_filter_result",
        "vix_at_entry",
        "iv_rank",
        "trend_filter_result",
        "short_con_id",
        "long_con_id",
    }.issubset(columns)
    assert "idx_trades_account_exit_time" in indexes
    assert "idx_trades_account_state" in indexes


def test_journal_loads_open_positions(tmp_path: Path):
    db = tmp_path / "journal.sqlite3"
    log = tmp_path / "events.jsonl"
    journal = Journal(str(db), str(log))
    short = OptionQuote("SPY", "short", date(2026, 6, 19), 25, "P", 590, 111, bid=2, ask=2.2, delta=-0.15)
    long = OptionQuote("SPY", "long", date(2026, 6, 19), 25, "P", 585, 222, bid=0.5, ask=0.7, delta=-0.08)
    candidate = SpreadCandidate("SPY", date(2026, 6, 19), 25, short, long, 5, 1.5, 150, 350, 588.5, 0.428, 1)

    journal.record_trade_open("trade-1", "DU123", candidate, 1.5, RiskDecision(True))
    [position] = journal.load_open_positions()

    assert position.trade_id == "trade-1"
    assert position.entry_credit == 1.5
    assert position.candidate.short_leg.strike == 590
    assert position.candidate.short_leg.con_id == 111
    assert position.candidate.long_leg.con_id == 222
    assert journal.load_open_positions("DU999") == []


def test_journal_records_entry_context_fields(tmp_path: Path):
    db = tmp_path / "journal.sqlite3"
    log = tmp_path / "events.jsonl"
    journal = Journal(str(db), str(log))
    short = OptionQuote("SPY", "short", date(2026, 6, 19), 25, "P", 590, 111, bid=2, ask=2.2, delta=-0.15)
    long = OptionQuote("SPY", "long", date(2026, 6, 19), 25, "P", 585, 222, bid=0.5, ask=0.7, delta=-0.08)
    candidate = SpreadCandidate("SPY", date(2026, 6, 19), 25, short, long, 5, 1.5, 150, 350, 588.5, 0.428, 1)

    journal.record_trade_open("trade-1", "DU123", candidate, 1.5, RiskDecision(True))

    with sqlite3.connect(db) as conn:
        row = conn.execute(
            "SELECT vix_at_entry, iv_rank, trend_filter_result, event_filter_result FROM trades WHERE trade_id = ?",
            ("trade-1",),
        ).fetchone()

    assert row == (NOT_IMPLEMENTED_P1, NOT_IMPLEMENTED_P1, NOT_IMPLEMENTED_P1, NOT_IMPLEMENTED_P1)


def test_journal_weekly_and_monthly_pnl_filter_by_account_and_new_york_boundary(tmp_path: Path):
    db = tmp_path / "journal.sqlite3"
    log = tmp_path / "events.jsonl"
    journal = Journal(str(db), str(log))
    with sqlite3.connect(db) as conn:
        rows = [
            ("before-week", "DU123", "2026-05-04T03:59:59+00:00", -100.0),
            ("inside-week", "DU123", "2026-05-04T04:00:00+00:00", -200.0),
            ("other-account", "DU999", "2026-05-04T05:00:00+00:00", -300.0),
            ("before-month", "DU123", "2026-05-01T03:59:59+00:00", -400.0),
            ("inside-month", "DU123", "2026-05-01T04:00:00+00:00", -500.0),
        ]
        conn.executemany(
            """
            INSERT INTO trades(trade_id, account_id, exit_time, realized_pnl)
            VALUES (?, ?, ?, ?)
            """,
            rows,
        )
    now = datetime(2026, 5, 5, 12, tzinfo=timezone.utc)

    assert journal.get_weekly_realized_pnl("DU123", now=now) == -200.0
    assert journal.get_monthly_realized_pnl("DU123", now=now) == -800.0


def test_journal_counts_open_units_and_lists_missing_take_profit(tmp_path: Path):
    db = tmp_path / "journal.sqlite3"
    log = tmp_path / "events.jsonl"
    journal = Journal(str(db), str(log))
    with sqlite3.connect(db) as conn:
        rows = [
            ("open-missing", "DU123", 1, None, "Filled", None, "ENTRY_FILLED"),
            ("open-working", "DU123", 1, None, "Filled", "Submitted", "OPEN_TP_WORKING"),
            ("closed", "DU123", 1, "2026-05-05T12:00:00+00:00", "Filled", "Filled", "TP_FILLED"),
            ("other-account", "DU999", 1, None, "Filled", None, "ENTRY_FILLED"),
        ]
        conn.executemany(
            """
            INSERT INTO trades(
                trade_id, account_id, position_size, exit_time,
                entry_order_status, take_profit_order_status, trade_state,
                underlying, expiration, dte, short_strike, long_strike,
                net_credit, max_profit, max_loss, risk_reward_ratio
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 'SPY', '2026-06-19', 25, 590, 585, 1.5, 150, 350, 0.428)
            """,
            rows,
        )

    assert journal.count_open_units("DU123") == 2
    missing = journal.list_open_trades_missing_take_profit("DU123")
    assert [position.trade_id for position in missing] == ["open-missing"]


def test_journal_consecutive_losses_today_counts_trailing_losses(tmp_path: Path):
    db = tmp_path / "journal.sqlite3"
    log = tmp_path / "events.jsonl"
    journal = Journal(str(db), str(log))
    # NY date 2026-05-05: 04:00Z is 00:00 ET. Order by exit_time; trailing two are losses.
    with sqlite3.connect(db) as conn:
        rows = [
            ("win-earlier", "DU123", "2026-05-05T14:00:00+00:00", 120.0),
            ("loss-1", "DU123", "2026-05-05T15:00:00+00:00", -80.0),
            ("loss-2", "DU123", "2026-05-05T16:00:00+00:00", -90.0),
            ("yesterday-loss", "DU123", "2026-05-04T16:00:00+00:00", -200.0),
            ("other-account", "DU999", "2026-05-05T16:30:00+00:00", -50.0),
        ]
        conn.executemany(
            "INSERT INTO trades(trade_id, account_id, exit_time, realized_pnl) VALUES (?, ?, ?, ?)",
            rows,
        )
    now = datetime(2026, 5, 5, 20, tzinfo=timezone.utc)

    assert journal.get_consecutive_losses_today("DU123", now=now) == 2


def test_journal_consecutive_losses_resets_after_a_win(tmp_path: Path):
    db = tmp_path / "journal.sqlite3"
    log = tmp_path / "events.jsonl"
    journal = Journal(str(db), str(log))
    with sqlite3.connect(db) as conn:
        rows = [
            ("loss-1", "DU123", "2026-05-05T15:00:00+00:00", -80.0),
            ("loss-2", "DU123", "2026-05-05T16:00:00+00:00", -90.0),
            ("recovered", "DU123", "2026-05-05T17:00:00+00:00", 50.0),
        ]
        conn.executemany(
            "INSERT INTO trades(trade_id, account_id, exit_time, realized_pnl) VALUES (?, ?, ?, ?)",
            rows,
        )
    now = datetime(2026, 5, 5, 20, tzinfo=timezone.utc)

    assert journal.get_consecutive_losses_today("DU123", now=now) == 0


def test_journal_open_same_direction_risk_sums_open_max_loss(tmp_path: Path):
    db = tmp_path / "journal.sqlite3"
    log = tmp_path / "events.jsonl"
    journal = Journal(str(db), str(log))
    with sqlite3.connect(db) as conn:
        rows = [
            ("open-a", "DU123", 1, None, "OPEN_TP_WORKING", 350.0),
            ("open-b", "DU123", 2, None, "ENTRY_FILLED", 200.0),
            ("closed", "DU123", 1, "2026-05-05T16:00:00+00:00", "TP_FILLED", 400.0),
            ("other", "DU999", 1, None, "OPEN_TP_WORKING", 999.0),
        ]
        conn.executemany(
            """
            INSERT INTO trades(trade_id, account_id, position_size, exit_time, trade_state, max_loss)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            rows,
        )

    # open-a: 350*1 + open-b: 200*2 = 750
    assert journal.get_open_same_direction_risk("DU123") == 750.0
    assert journal.get_open_same_direction_risk("DU999") == 999.0
