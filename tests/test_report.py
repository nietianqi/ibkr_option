import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from ibkr_option_bot.journal import Journal


def _seed(db: Path):
    rows = [
        # trade_id, account, exit_time, realized_pnl, exit_reason
        ("w1", "DU123", "2026-05-05T15:00:00+00:00", 75.0, "TAKE_PROFIT"),
        ("w2", "DU123", "2026-05-05T16:00:00+00:00", 75.0, "TAKE_PROFIT"),
        ("w3", "DU123", "2026-05-06T16:00:00+00:00", 60.0, "TAKE_PROFIT"),
        ("l1", "DU123", "2026-05-07T16:00:00+00:00", -150.0, "STOP_LOSS"),
        ("l2", "DU123", "2026-05-08T16:00:00+00:00", -90.0, "DELTA_STOP"),
        ("be", "DU123", "2026-05-09T16:00:00+00:00", 0.0, "DTE_EXIT"),
        ("other", "DU999", "2026-05-09T16:00:00+00:00", 500.0, "TAKE_PROFIT"),
        ("open", "DU123", None, None, None),  # still open; excluded
    ]
    with sqlite3.connect(db) as conn:
        conn.executemany(
            "INSERT INTO trades(trade_id, account_id, exit_time, realized_pnl, exit_reason) "
            "VALUES (?, ?, ?, ?, ?)",
            rows,
        )


def test_summarize_performance_overall_metrics(tmp_path):
    db = tmp_path / "journal.sqlite3"
    journal = Journal(str(db), str(tmp_path / "events.jsonl"))
    _seed(db)

    summary = journal.summarize_performance("DU123")

    assert summary["closed_trades"] == 6
    assert summary["wins"] == 3
    assert summary["losses"] == 2
    assert summary["breakeven"] == 1
    assert summary["win_rate"] == round(3 / 6, 4)
    assert summary["net_pnl"] == round(75 + 75 + 60 - 150 - 90 + 0, 2)
    assert summary["gross_profit"] == 210.0
    assert summary["gross_loss"] == 240.0
    assert summary["profit_factor"] == round(210.0 / 240.0, 4)
    assert summary["avg_win"] == round(210.0 / 3, 2)
    assert summary["avg_loss"] == round(-240.0 / 2, 2)


def test_summarize_performance_by_exit_reason(tmp_path):
    db = tmp_path / "journal.sqlite3"
    journal = Journal(str(db), str(tmp_path / "events.jsonl"))
    _seed(db)

    summary = journal.summarize_performance("DU123")
    by_reason = summary["by_exit_reason"]

    assert by_reason["TAKE_PROFIT"] == {"count": 3, "pnl": 210.0}
    assert by_reason["STOP_LOSS"] == {"count": 1, "pnl": -150.0}
    assert by_reason["DELTA_STOP"] == {"count": 1, "pnl": -90.0}
    assert by_reason["DTE_EXIT"] == {"count": 1, "pnl": 0.0}


def test_summarize_performance_filters_by_account(tmp_path):
    db = tmp_path / "journal.sqlite3"
    journal = Journal(str(db), str(tmp_path / "events.jsonl"))
    _seed(db)

    overall = journal.summarize_performance()  # all accounts
    assert overall["closed_trades"] == 7
    assert overall["net_pnl"] == round(75 + 75 + 60 - 150 - 90 + 0 + 500, 2)


def test_summarize_performance_empty_journal(tmp_path):
    db = tmp_path / "journal.sqlite3"
    journal = Journal(str(db), str(tmp_path / "events.jsonl"))

    summary = journal.summarize_performance("DU123")

    assert summary["closed_trades"] == 0
    assert summary["win_rate"] is None
    assert summary["profit_factor"] is None
    assert summary["by_exit_reason"] == {}
