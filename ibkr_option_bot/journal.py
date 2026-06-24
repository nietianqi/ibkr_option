from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .models import (
    ExitReason,
    IronCondorCandidate,
    OptionQuote,
    PositionSnapshot,
    RiskDecision,
    SpreadCandidate,
    dataclass_to_jsonable,
)

NOT_IMPLEMENTED_P1 = "NOT_IMPLEMENTED_P1"

TRADE_COLUMN_TYPES = {
    "trade_id": "TEXT PRIMARY KEY",
    "account_id": "TEXT",
    "strategy_type": "TEXT",
    "underlying": "TEXT",
    "option_symbol": "TEXT",
    "expiration": "TEXT",
    "dte": "INTEGER",
    "short_con_id": "INTEGER",
    "long_con_id": "INTEGER",
    "short_exchange": "TEXT",
    "long_exchange": "TEXT",
    "short_strike": "REAL",
    "long_strike": "REAL",
    "short_delta": "REAL",
    "long_delta": "REAL",
    "short_gamma": "REAL",
    "net_credit": "REAL",
    "max_profit": "REAL",
    "max_loss": "REAL",
    "risk_reward_ratio": "REAL",
    "position_size": "INTEGER",
    "entry_time": "TEXT",
    "entry_price": "REAL",
    "exit_time": "TEXT",
    "exit_price": "REAL",
    "exit_reason": "TEXT",
    "realized_pnl": "REAL",
    "commission": "REAL",
    "slippage": "REAL",
    "vix_at_entry": "REAL",
    "iv_rank": "REAL",
    "trend_filter_result": "TEXT",
    "event_filter_result": "TEXT",
    "risk_check_result": "TEXT",
    "notes": "TEXT",
    "entry_order_id": "INTEGER",
    "entry_order_status": "TEXT",
    "entry_fill_price": "REAL",
    "take_profit_order_id": "INTEGER",
    "take_profit_order_status": "TEXT",
    "take_profit_limit_price": "REAL",
    "trade_state": "TEXT",
    # Iron-condor call wing (null for two-leg spreads).
    "call_short_con_id": "INTEGER",
    "call_long_con_id": "INTEGER",
    "call_short_exchange": "TEXT",
    "call_long_exchange": "TEXT",
    "call_short_strike": "REAL",
    "call_long_strike": "REAL",
    "call_short_delta": "REAL",
    "call_long_delta": "REAL",
    "breakeven_high": "REAL",
}


class Journal:
    def __init__(self, db_path: str, event_log_path: str):
        self.db_path = Path(db_path)
        self.event_log_path = Path(event_log_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.event_log_path.parent.mkdir(parents=True, exist_ok=True)
        self.ensure_schema()

    def ensure_schema(self) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS trades (
                    trade_id TEXT PRIMARY KEY,
                    account_id TEXT,
                    strategy_type TEXT,
                    underlying TEXT,
                    option_symbol TEXT,
                    expiration TEXT,
                    dte INTEGER,
                    short_strike REAL,
                    long_strike REAL,
                    short_delta REAL,
                    long_delta REAL,
                    short_gamma REAL,
                    net_credit REAL,
                    max_profit REAL,
                    max_loss REAL,
                    risk_reward_ratio REAL,
                    position_size INTEGER,
                    entry_time TEXT,
                    entry_price REAL,
                    exit_time TEXT,
                    exit_price REAL,
                    exit_reason TEXT,
                    realized_pnl REAL,
                    commission REAL,
                    slippage REAL,
                    vix_at_entry REAL,
                    iv_rank REAL,
                    trend_filter_result TEXT,
                    event_filter_result TEXT,
                    risk_check_result TEXT,
                    notes TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_time TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                )
                """
            )
            _ensure_table_columns(conn, "trades", TRADE_COLUMN_TYPES)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_trades_account_exit_time ON trades(account_id, exit_time)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_trades_exit_time ON trades(exit_time)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_trades_account_state ON trades(account_id, trade_state)")

    def record_event(self, event_type: str, payload: dict[str, Any]) -> None:
        event_time = datetime.now(timezone.utc).isoformat()
        payload_json = json.dumps(dataclass_to_jsonable(payload), ensure_ascii=False, sort_keys=True)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO events(event_time, event_type, payload_json) VALUES (?, ?, ?)",
                (event_time, event_type, payload_json),
            )
        with self.event_log_path.open("a", encoding="utf-8") as file:
            file.write(json.dumps({"event_time": event_time, "event_type": event_type, "payload": payload}, ensure_ascii=False, default=str))
            file.write("\n")

    def record_trade_open(
        self,
        trade_id: str,
        account_id: str,
        candidate: SpreadCandidate,
        entry_price: float,
        risk_decision: RiskDecision,
        vix_at_entry: float | str | None = NOT_IMPLEMENTED_P1,
        iv_rank: float | str | None = NOT_IMPLEMENTED_P1,
        trend_filter_result: str | None = NOT_IMPLEMENTED_P1,
        event_filter_result: str | None = NOT_IMPLEMENTED_P1,
        notes: str = "",
    ) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO trades (
                    trade_id, account_id, strategy_type, underlying, option_symbol, expiration, dte,
                    short_con_id, long_con_id, short_exchange, long_exchange,
                    short_strike, long_strike, short_delta, long_delta, short_gamma, net_credit,
                    max_profit, max_loss, risk_reward_ratio, position_size, entry_time, entry_price,
                    vix_at_entry, iv_rank, trend_filter_result, event_filter_result, risk_check_result, notes,
                    trade_state
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    trade_id,
                    account_id,
                    candidate.structure,
                    candidate.underlying,
                    f"{candidate.underlying} {candidate.expiration.isoformat()} {_structure_tag(candidate.structure)}",
                    candidate.expiration.isoformat(),
                    candidate.dte,
                    candidate.short_leg.con_id,
                    candidate.long_leg.con_id,
                    candidate.short_leg.exchange,
                    candidate.long_leg.exchange,
                    candidate.short_leg.strike,
                    candidate.long_leg.strike,
                    candidate.short_leg.delta,
                    candidate.long_leg.delta,
                    candidate.short_leg.gamma,
                    candidate.net_credit,
                    candidate.max_profit,
                    candidate.max_loss,
                    candidate.credit_to_max_loss_ratio,
                    candidate.quantity,
                    datetime.now(timezone.utc).isoformat(),
                    entry_price,
                    vix_at_entry,
                    iv_rank,
                    trend_filter_result,
                    event_filter_result,
                    risk_decision.reason.value if not risk_decision.allowed else "ALLOWED",
                    notes,
                    "ENTRY_PENDING",
                ),
            )

    def record_iron_condor_open(
        self,
        trade_id: str,
        account_id: str,
        candidate: IronCondorCandidate,
        entry_price: float,
        risk_decision: RiskDecision,
        vix_at_entry: float | str | None = NOT_IMPLEMENTED_P1,
        iv_rank: float | str | None = NOT_IMPLEMENTED_P1,
        trend_filter_result: str | None = NOT_IMPLEMENTED_P1,
        event_filter_result: str | None = NOT_IMPLEMENTED_P1,
        notes: str = "",
    ) -> None:
        put = candidate.put_spread
        call = candidate.call_spread
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO trades (
                    trade_id, account_id, strategy_type, underlying, option_symbol, expiration, dte,
                    short_con_id, long_con_id, short_exchange, long_exchange,
                    short_strike, long_strike, short_delta, long_delta, short_gamma, net_credit,
                    max_profit, max_loss, risk_reward_ratio, position_size, entry_time, entry_price,
                    vix_at_entry, iv_rank, trend_filter_result, event_filter_result, risk_check_result, notes,
                    trade_state, breakeven_high,
                    call_short_con_id, call_long_con_id, call_short_exchange, call_long_exchange,
                    call_short_strike, call_long_strike, call_short_delta, call_long_delta
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                          ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    trade_id,
                    account_id,
                    "IRON_CONDOR",
                    candidate.underlying,
                    f"{candidate.underlying} {candidate.expiration.isoformat()} IC",
                    candidate.expiration.isoformat(),
                    candidate.dte,
                    put.short_leg.con_id,
                    put.long_leg.con_id,
                    put.short_leg.exchange,
                    put.long_leg.exchange,
                    put.short_leg.strike,
                    put.long_leg.strike,
                    put.short_leg.delta,
                    put.long_leg.delta,
                    put.short_leg.gamma,
                    candidate.net_credit,
                    candidate.max_profit,
                    candidate.max_loss,
                    candidate.credit_to_max_loss_ratio,
                    candidate.quantity,
                    datetime.now(timezone.utc).isoformat(),
                    entry_price,
                    vix_at_entry,
                    iv_rank,
                    trend_filter_result,
                    event_filter_result,
                    risk_decision.reason.value if not risk_decision.allowed else "ALLOWED",
                    notes,
                    "ENTRY_PENDING",
                    candidate.breakeven_high,
                    call.short_leg.con_id,
                    call.long_leg.con_id,
                    call.short_leg.exchange,
                    call.long_leg.exchange,
                    call.short_leg.strike,
                    call.long_leg.strike,
                    call.short_leg.delta,
                    call.long_leg.delta,
                ),
            )

    def record_entry_order(
        self,
        trade_id: str,
        order_id: int | None,
        status: str,
        fill_price: float | None,
    ) -> None:
        trade_state = "CANCELLED" if status in {"Cancelled", "ApiCancelled", "TIMEOUT_CANCELLED", "Inactive", "DRY_RUN"} else "ENTRY_PENDING"
        if status == "Filled":
            trade_state = "ENTRY_FILLED"
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                UPDATE trades
                SET entry_order_id = ?, entry_order_status = ?, entry_fill_price = ?, trade_state = ?
                WHERE trade_id = ?
                """,
                (order_id, status, fill_price, trade_state, trade_id),
            )

    def record_take_profit_order(
        self,
        trade_id: str,
        order_id: int | None,
        status: str,
        limit_price: float,
    ) -> None:
        trade_state = "OPEN_TP_WORKING"
        if status == "Filled":
            trade_state = "TP_FILLED"
        elif status in {"Cancelled", "ApiCancelled", "TIMEOUT_CANCELLED", "Inactive", "TP_SUBMIT_FAILED", "DRY_RUN"}:
            trade_state = "ENTRY_FILLED"
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                UPDATE trades
                SET take_profit_order_id = ?, take_profit_order_status = ?,
                    take_profit_limit_price = ?, trade_state = ?
                WHERE trade_id = ?
                """,
                (order_id, status, limit_price, trade_state, trade_id),
            )

    def mark_take_profit_cancelled(self, trade_id: str, status: str) -> None:
        trade_state = "ENTRY_FILLED" if status in {"Cancelled", "ApiCancelled", "DRY_RUN_CANCELLED"} else "OPEN_TP_WORKING"
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                UPDATE trades
                SET take_profit_order_status = ?, trade_state = ?
                WHERE trade_id = ?
                """,
                (status, trade_state, trade_id),
            )

    def record_trade_exit(
        self,
        trade_id: str,
        exit_price: float,
        exit_reason: ExitReason,
        realized_pnl: float | None = None,
        commission: float | None = None,
        slippage: float | None = None,
    ) -> None:
        trade_state = "TP_FILLED" if exit_reason is ExitReason.TAKE_PROFIT else "EXIT_MANUAL_OR_RISK"
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                UPDATE trades
                SET exit_time = ?, exit_price = ?, exit_reason = ?, realized_pnl = ?,
                    commission = ?, slippage = ?, trade_state = ?
                WHERE trade_id = ?
                """,
                (
                    datetime.now(timezone.utc).isoformat(),
                    exit_price,
                    exit_reason.value,
                    realized_pnl,
                    commission,
                    slippage,
                    trade_state,
                    trade_id,
                ),
            )

    def load_open_positions(self, account_id: str | None = None) -> list[PositionSnapshot]:
        today = datetime.now(timezone.utc).date()
        account_filter = "AND account_id = ?" if account_id else ""
        params: tuple[str, ...] = (account_id,) if account_id else ()
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                f"""
                SELECT *
                FROM trades
                WHERE exit_time IS NULL
                  {account_filter}
                  AND COALESCE(trade_state, '') NOT IN ('TP_FILLED', 'EXIT_MANUAL_OR_RISK', 'CANCELLED')
                ORDER BY entry_time ASC
                """,
                params,
            ).fetchall()

        positions: list[PositionSnapshot] = []
        for row in rows:
            expiration = date.fromisoformat(row["expiration"])
            dte = max(0, (expiration - today).days)
            structure = row["strategy_type"] or "PUT_CREDIT_SPREAD"
            entry_credit = _first_float(row["entry_fill_price"], row["entry_price"], row["net_credit"])
            if structure == "IRON_CONDOR":
                candidate = _iron_condor_from_row(row, expiration, dte)
            else:
                candidate = _spread_from_row(row, expiration, dte, structure)
            positions.append(
                PositionSnapshot(
                    trade_id=row["trade_id"],
                    candidate=candidate,
                    entry_credit=entry_credit,
                    current_debit=None,
                    short_delta=row["short_delta"],
                    underlying_price=None,
                    dte=dte,
                    take_profit_order_id=row["take_profit_order_id"],
                    take_profit_order_status=row["take_profit_order_status"],
                )
            )
        return positions

    def count_open_units(self, account_id: str) -> int:
        if not account_id:
            return 0
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                """
                SELECT COALESCE(SUM(position_size), 0)
                FROM trades
                WHERE account_id = ?
                  AND COALESCE(trade_state, '') NOT IN ('TP_FILLED', 'EXIT_MANUAL_OR_RISK', 'CANCELLED')
                  AND exit_time IS NULL
                """,
                (account_id,),
            ).fetchone()
        return int(row[0]) if row else 0

    def list_open_trades_missing_take_profit(self, account_id: str | None = None) -> list[PositionSnapshot]:
        if not account_id:
            return []
        positions_by_id = {position.trade_id: position for position in self.load_open_positions(account_id)}
        account_filter = "AND account_id = ?" if account_id else ""
        params: tuple[str, ...] = (account_id,) if account_id else ()
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                f"""
                SELECT trade_id
                FROM trades
                WHERE 1 = 1
                  {account_filter}
                  AND entry_order_status = 'Filled'
                  AND exit_time IS NULL
                  AND COALESCE(take_profit_order_status, '') NOT IN ('PendingSubmit', 'Submitted', 'PreSubmitted', 'Filled')
                  AND COALESCE(trade_state, '') NOT IN ('TP_FILLED', 'EXIT_MANUAL_OR_RISK', 'CANCELLED')
                ORDER BY entry_time ASC
                """,
                params,
            ).fetchall()
        return [positions_by_id[row[0]] for row in rows if row[0] in positions_by_id]

    def get_weekly_realized_pnl(
        self,
        account_id: str,
        now: datetime | None = None,
        risk_timezone: str = "America/New_York",
    ) -> float:
        start_utc = _period_start_utc(now, risk_timezone, "week")
        return self._get_realized_pnl_since(account_id, start_utc)

    def get_monthly_realized_pnl(
        self,
        account_id: str,
        now: datetime | None = None,
        risk_timezone: str = "America/New_York",
    ) -> float:
        start_utc = _period_start_utc(now, risk_timezone, "month")
        return self._get_realized_pnl_since(account_id, start_utc)

    def get_consecutive_losses_today(
        self,
        account_id: str,
        now: datetime | None = None,
        risk_timezone: str = "America/New_York",
    ) -> int:
        """Trailing run of losing trades closed during the current risk-tz day.

        Walks today's closed trades newest-first and counts losses until the
        first non-losing trade. A win in the middle of the day resets the run.
        """
        if not account_id:
            return 0
        start_utc = _period_start_utc(now, risk_timezone, "day")
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT realized_pnl FROM trades "
                "WHERE account_id = ? AND exit_time >= ? AND realized_pnl IS NOT NULL "
                "ORDER BY exit_time DESC, rowid DESC",
                (account_id, start_utc.isoformat()),
            ).fetchall()
        streak = 0
        for (realized_pnl,) in rows:
            if realized_pnl is not None and float(realized_pnl) < 0:
                streak += 1
            else:
                break
        return streak

    def get_open_same_direction_risk(self, account_id: str) -> float:
        """Aggregate defined max-loss of open units (all PCS share one side)."""
        if not account_id:
            return 0.0
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                """
                SELECT COALESCE(SUM(max_loss * position_size), 0.0)
                FROM trades
                WHERE account_id = ?
                  AND exit_time IS NULL
                  AND COALESCE(trade_state, '') NOT IN ('TP_FILLED', 'EXIT_MANUAL_OR_RISK', 'CANCELLED')
                """,
                (account_id,),
            ).fetchone()
        return float(row[0]) if row else 0.0

    def summarize_performance(
        self,
        account_id: str | None = None,
        since: datetime | None = None,
    ) -> dict[str, Any]:
        """Aggregate closed-trade performance for review/journaling.

        Counts only trades with a realized PnL. ``account_id`` and ``since``
        are optional filters; with neither, all closed trades are summarized.
        """
        clauses = ["exit_time IS NOT NULL", "realized_pnl IS NOT NULL"]
        params: list[Any] = []
        if account_id:
            clauses.append("account_id = ?")
            params.append(account_id)
        if since is not None:
            clauses.append("exit_time >= ?")
            params.append(since.astimezone(timezone.utc).isoformat())
        where = " AND ".join(clauses)
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                f"SELECT realized_pnl, exit_reason FROM trades WHERE {where}",
                tuple(params),
            ).fetchall()

        wins = losses = breakeven = 0
        gross_profit = 0.0
        gross_loss = 0.0
        by_exit_reason: dict[str, dict[str, float]] = {}
        for realized_pnl, exit_reason in rows:
            pnl = float(realized_pnl)
            if pnl > 0:
                wins += 1
                gross_profit += pnl
            elif pnl < 0:
                losses += 1
                gross_loss += -pnl
            else:
                breakeven += 1
            reason = exit_reason or "UNKNOWN"
            bucket = by_exit_reason.setdefault(reason, {"count": 0, "pnl": 0.0})
            bucket["count"] = int(bucket["count"]) + 1
            bucket["pnl"] = round(bucket["pnl"] + pnl, 2)

        closed_trades = len(rows)
        net_pnl = round(gross_profit - gross_loss, 2)
        return {
            "closed_trades": closed_trades,
            "wins": wins,
            "losses": losses,
            "breakeven": breakeven,
            "win_rate": round(wins / closed_trades, 4) if closed_trades else None,
            "net_pnl": net_pnl,
            "gross_profit": round(gross_profit, 2),
            "gross_loss": round(gross_loss, 2),
            "profit_factor": round(gross_profit / gross_loss, 4) if gross_loss > 0 else None,
            "avg_win": round(gross_profit / wins, 2) if wins else None,
            "avg_loss": round(-gross_loss / losses, 2) if losses else None,
            "by_exit_reason": by_exit_reason,
        }

    def _get_realized_pnl_since(self, account_id: str, start_utc: datetime) -> float:
        if not account_id:
            return 0.0
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(realized_pnl), 0.0) FROM trades "
                "WHERE account_id = ? AND exit_time >= ? AND realized_pnl IS NOT NULL",
                (account_id, start_utc.isoformat()),
            ).fetchone()
        return float(row[0]) if row else 0.0


def _leg_from_row(row, prefix: str, right: str, expiration, dte: int, with_gamma: bool = False) -> OptionQuote:
    strike = float(row[f"{prefix}_strike"])
    return OptionQuote(
        underlying=row["underlying"],
        symbol=f"{row['underlying']} {row['expiration']} {strike}{right}",
        expiration=expiration,
        dte=dte,
        right=right,
        strike=strike,
        con_id=int(row[f"{prefix}_con_id"] or 0),
        exchange=row[f"{prefix}_exchange"] or "SMART",
        delta=row[f"{prefix}_delta"],
        gamma=row["short_gamma"] if with_gamma else None,
    )


def _spread_from_row(row, expiration, dte: int, structure: str) -> SpreadCandidate:
    right = "C" if structure == "CALL_CREDIT_SPREAD" else "P"
    short_leg = _leg_from_row(row, "short", right, expiration, dte, with_gamma=True)
    long_leg = _leg_from_row(row, "long", right, expiration, dte)
    net_credit = float(row["net_credit"])
    breakeven = short_leg.strike + net_credit if right == "C" else short_leg.strike - net_credit
    return SpreadCandidate(
        underlying=row["underlying"],
        expiration=expiration,
        dte=dte,
        short_leg=short_leg,
        long_leg=long_leg,
        width=abs(short_leg.strike - long_leg.strike),
        net_credit=net_credit,
        max_profit=float(row["max_profit"]),
        max_loss=float(row["max_loss"]),
        breakeven=breakeven,
        credit_to_max_loss_ratio=float(row["risk_reward_ratio"]),
        quantity=int(row["position_size"]),
        structure=structure,
    )


def _iron_condor_from_row(row, expiration, dte: int) -> IronCondorCandidate:
    put_short = _leg_from_row(row, "short", "P", expiration, dte, with_gamma=True)
    put_long = _leg_from_row(row, "long", "P", expiration, dte)
    call_short = _leg_from_row(row, "call_short", "C", expiration, dte)
    call_long = _leg_from_row(row, "call_long", "C", expiration, dte)
    net_credit = float(row["net_credit"])
    quantity = int(row["position_size"])
    put_width = abs(put_short.strike - put_long.strike)
    call_width = abs(call_long.strike - call_short.strike)
    put_spread = SpreadCandidate(
        row["underlying"], expiration, dte, put_short, put_long, put_width,
        net_credit, float(row["max_profit"]), float(row["max_loss"]),
        put_short.strike - net_credit, float(row["risk_reward_ratio"]), quantity,
        structure="PUT_CREDIT_SPREAD",
    )
    call_spread = SpreadCandidate(
        row["underlying"], expiration, dte, call_short, call_long, call_width,
        net_credit, float(row["max_profit"]), float(row["max_loss"]),
        call_short.strike + net_credit, float(row["risk_reward_ratio"]), quantity,
        structure="CALL_CREDIT_SPREAD",
    )
    breakeven_high = row["breakeven_high"]
    return IronCondorCandidate(
        underlying=row["underlying"],
        expiration=expiration,
        dte=dte,
        put_spread=put_spread,
        call_spread=call_spread,
        net_credit=net_credit,
        max_profit=float(row["max_profit"]),
        max_loss=float(row["max_loss"]),
        breakeven_low=put_short.strike - net_credit,
        breakeven_high=float(breakeven_high) if breakeven_high is not None else call_short.strike + net_credit,
        width=max(put_width, call_width),
        credit_to_max_loss_ratio=float(row["risk_reward_ratio"]),
        quantity=quantity,
    )


def _structure_tag(structure: str) -> str:
    return {
        "PUT_CREDIT_SPREAD": "PCS",
        "CALL_CREDIT_SPREAD": "CCS",
        "IRON_CONDOR": "IC",
    }.get(structure, "PCS")


def _ensure_table_columns(conn: sqlite3.Connection, table: str, columns: dict[str, str]) -> None:
    existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    for name, column_type in columns.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {column_type}")


def _first_float(*values: Any) -> float:
    for value in values:
        if value is None:
            continue
        try:
            return float(value)
        except (TypeError, ValueError):
            continue
    return 0.0


def _period_start_utc(now: datetime | None, risk_timezone: str, period: str) -> datetime:
    tz = ZoneInfo(risk_timezone)
    current = now or datetime.now(tz)
    if current.tzinfo is None:
        current = current.replace(tzinfo=tz)
    current_local = current.astimezone(tz)

    if period == "day":
        start_date = current_local.date()
    elif period == "week":
        start_date = current_local.date() - timedelta(days=current_local.weekday())
    elif period == "month":
        start_date = current_local.date().replace(day=1)
    else:
        raise ValueError(f"Unsupported period: {period}")

    start_local = datetime.combine(start_date, time.min, tzinfo=tz)
    return start_local.astimezone(timezone.utc)
