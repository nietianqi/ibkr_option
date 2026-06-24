from __future__ import annotations

from dataclasses import replace
from typing import Protocol
from uuid import uuid4

from .events import EventFilter
from .journal import Journal, NOT_IMPLEMENTED_P1
from .models import (
    AccountSnapshot,
    BotConfig,
    ExitReason,
    IronCondorCandidate,
    MarketContext,
    OrderTicket,
    RiskDecision,
    SpreadCandidate,
    TrendSnapshot,
    UnitOrderResult,
    VolatilitySnapshot,
)
from .monitor import PositionMonitor
from .orders import BrokerOrderAdapter, OrderManager
from .risk import RiskEngine
from .spread_builder import CreditSpreadBuilder, builder_for_structure


class MarketAdapter(Protocol):
    def get_account_snapshot(self, account: str = "", timeout: float = 10.0) -> AccountSnapshot: ...

    def get_put_quotes_for_strategy(self, strategy, timeout: float = 20.0): ...

    # Optional capability; probed via getattr. When present it returns
    # {underlying: MarketContext} so the risk engine can apply trend/vol filters.
    # def get_market_context(self, strategy, filters, timeout: float = 20.0) -> dict[str, MarketContext]: ...


class BotService:
    def __init__(self, config: BotConfig, market_adapter: MarketAdapter, order_adapter: BrokerOrderAdapter | None = None):
        self.config = config
        self.market_adapter = market_adapter
        self.order_adapter = order_adapter if order_adapter is not None else market_adapter
        self.journal = Journal(config.execution.journal_db_path, config.execution.event_log_path)
        self.event_filter = EventFilter(config.events, config.filters)
        self.builders: list[CreditSpreadBuilder] = [
            builder
            for structure in config.strategy.structures
            if (builder := builder_for_structure(structure, config.strategy, config.filters, config.risk)) is not None
        ]
        self.risk = RiskEngine(config.strategy, config.filters, config.risk, self.event_filter)
        self._last_account: AccountSnapshot | None = None
        self._last_market_contexts: dict[str, MarketContext] = {}
        self._market_context_supported = False
        self._last_consecutive_losses = 0
        self._last_open_same_direction_risk = 0.0

    def account(self) -> AccountSnapshot:
        snapshot = self.market_adapter.get_account_snapshot(self.config.execution.account)
        # IBKR API does not provide weekly/monthly PnL; supplement from journal realized trades
        weekly_pnl = self.journal.get_weekly_realized_pnl(snapshot.account_id)
        monthly_pnl = self.journal.get_monthly_realized_pnl(snapshot.account_id)
        open_units_count = self.journal.count_open_units(snapshot.account_id)
        snapshot = replace(
            snapshot,
            weekly_pnl=weekly_pnl,
            monthly_pnl=monthly_pnl,
            open_units_count=open_units_count,
        )
        self._last_account = snapshot
        self.journal.record_event("account_snapshot", {"account": snapshot})
        return snapshot

    def scan(self) -> list[tuple[SpreadCandidate, RiskDecision]]:
        account = self.account()
        quotes = self._fetch_quotes()
        candidates: list[SpreadCandidate] = []
        for builder in self.builders:
            candidates.extend(builder.build(quotes, account))
        candidates.sort(key=lambda item: item.score, reverse=True)

        self._refresh_market_context()
        self._last_consecutive_losses = self.journal.get_consecutive_losses_today(
            account.account_id, risk_timezone=self.config.risk.risk_timezone
        )
        self._last_open_same_direction_risk = self.journal.get_open_same_direction_risk(account.account_id)

        checked = [
            (
                candidate,
                self.risk.evaluate_new_trade(
                    candidate,
                    account,
                    market=self._resolve_market_context(candidate.underlying),
                    consecutive_losses=self._last_consecutive_losses,
                    open_same_direction_risk=self._last_open_same_direction_risk,
                ),
            )
            for candidate in candidates
        ]
        self.journal.record_event(
            "scan_complete",
            {"candidate_count": len(candidates), "allowed_count": sum(1 for _, decision in checked if decision.allowed)},
        )
        return checked

    def _fetch_quotes(self):
        """Fetch option quotes covering the rights the enabled structures need.

        Prefers a general ``get_quotes_for_strategy(strategy, rights)`` adapter
        method; falls back to the put-only ``get_put_quotes_for_strategy`` so
        existing put-credit-spread adapters keep working unchanged.
        """
        rights = self._required_rights()
        getter = getattr(self.market_adapter, "get_quotes_for_strategy", None)
        if callable(getter):
            return getter(self.config.strategy, rights)
        return self.market_adapter.get_put_quotes_for_strategy(self.config.strategy)

    def _required_rights(self) -> tuple[str, ...]:
        rights: set[str] = set()
        for structure in self.config.strategy.structures:
            if structure in ("PUT_CREDIT_SPREAD", "IRON_CONDOR"):
                rights.add("P")
            if structure in ("CALL_CREDIT_SPREAD", "IRON_CONDOR"):
                rights.add("C")
        return tuple(sorted(rights)) or ("P",)

    def _refresh_market_context(self) -> None:
        getter = getattr(self.market_adapter, "get_market_context", None)
        self._market_context_supported = callable(getter)
        if not self._market_context_supported:
            self._last_market_contexts = {}
            return
        try:
            contexts = getter(self.config.strategy, self.config.filters) or {}
        except Exception as exc:  # Data failure must not silently disable the filters.
            self._last_market_contexts = {}
            self.journal.record_event(
                "market_context_unavailable",
                {"message": str(exc), "fail_closed": True, "priority": "HIGH"},
            )
            return
        self._last_market_contexts = dict(contexts)

    def _resolve_market_context(self, underlying: str) -> MarketContext | None:
        """Return the context the risk engine should use for ``underlying``.

        When the adapter does not support market context at all (legacy/test
        path), returns None so the filters are skipped. When the adapter
        supports it but a reading is missing, returns an explicitly
        unavailable context so the trend filter fails closed.
        """
        if not self._market_context_supported:
            return None
        context = self._last_market_contexts.get(underlying)
        if context is None:
            return MarketContext(
                underlying,
                TrendSnapshot(underlying),
                VolatilitySnapshot(underlying),
                available=False,
            )
        return context

    def trade(self) -> UnitOrderResult | None:
        checked = self.scan()
        allowed = [(candidate, decision) for candidate, decision in checked if decision.allowed]
        if not allowed:
            self.journal.record_event("trade_skipped", {"reason": "no allowed candidates"})
            return None

        candidate, decision = allowed[0]
        candidate = replace(candidate, quantity=self.config.strategy.entry_quantity)
        manager = OrderManager(
            self.config.execution,
            self.order_adapter,
            entry_quantity=self.config.strategy.entry_quantity,
        )
        trade_id = str(uuid4())
        account_id = self._last_account.account_id if self._last_account is not None else ""
        market = self._resolve_market_context(candidate.underlying)
        self._record_trade_shell(trade_id, account_id, candidate, candidate.net_credit, decision, "ENTRY_PENDING", market)
        ticket = manager.submit_entry(candidate)
        entry_fill_price = ticket.avg_fill_price if ticket.status == "Filled" else None
        self.journal.record_entry_order(trade_id, ticket.order_id, ticket.status, entry_fill_price)
        take_profit_ticket: OrderTicket | None = None
        if ticket.status == "Filled" and self.config.execution.auto_place_take_profit:
            if ticket.avg_fill_price is None:
                self.journal.record_event(
                    "take_profit_price_fallback",
                    {
                        "trade_id": trade_id,
                        "entry_order_id": ticket.order_id,
                        "source": "LIMIT_FALLBACK",
                        "priority": "HIGH",
                    },
                )
            credit_basis = ticket.avg_fill_price if ticket.avg_fill_price is not None else ticket.limit_price
            take_profit_limit = round(credit_basis * (1.0 - self.config.strategy.take_profit_ratio), 2)
            take_profit_ticket = manager.submit_take_profit(candidate, take_profit_limit)
            self.journal.record_take_profit_order(
                trade_id,
                take_profit_ticket.order_id,
                take_profit_ticket.status,
                take_profit_ticket.limit_price,
            )
            if take_profit_ticket.status == "Filled":
                take_profit_fill_price = take_profit_ticket.avg_fill_price or take_profit_ticket.limit_price
                realized_pnl = (
                    (credit_basis - take_profit_fill_price)
                    * self.config.strategy.contract_multiplier
                    * candidate.quantity
                )
                self.journal.record_trade_exit(
                    trade_id,
                    exit_price=take_profit_fill_price,
                    exit_reason=ExitReason.TAKE_PROFIT,
                    realized_pnl=round(realized_pnl, 2),
                )
            if take_profit_ticket.status in {"Cancelled", "ApiCancelled", "TIMEOUT_CANCELLED", "Inactive", "TP_SUBMIT_FAILED"}:
                self.journal.record_event(
                    "take_profit_missing",
                    {"trade_id": trade_id, "ticket": take_profit_ticket, "priority": "HIGH"},
                )
        self.journal.record_event(
            "unit_order_result",
            {"trade_id": trade_id, "entry_ticket": ticket, "take_profit_ticket": take_profit_ticket},
        )
        return UnitOrderResult(trade_id, ticket, take_profit_ticket)

    def _record_trade_shell(
        self,
        trade_id: str,
        account_id: str,
        candidate: SpreadCandidate,
        entry_price: float,
        decision: RiskDecision,
        state_note: str,
        market: MarketContext | None = None,
    ) -> None:
        event_blocked, event_reason = self.event_filter.is_opening_blocked()
        event_filter_result = f"BLOCKED: {event_reason}" if event_blocked else f"PASS: {event_reason}"
        vix_at_entry, iv_rank, trend_filter_result = _market_journal_fields(market)
        recorder = (
            self.journal.record_iron_condor_open
            if isinstance(candidate, IronCondorCandidate)
            else self.journal.record_trade_open
        )
        recorder(
            trade_id=trade_id,
            account_id=account_id,
            candidate=candidate,
            entry_price=entry_price,
            risk_decision=decision,
            vix_at_entry=vix_at_entry,
            iv_rank=iv_rank,
            trend_filter_result=trend_filter_result,
            event_filter_result=event_filter_result,
            notes=state_note,
        )

    def monitor(self) -> list[dict[str, object]]:
        if not self.journal.load_open_positions():
            return []

        try:
            account = self.account()
        except Exception as exc:
            self.journal.record_event(
                "monitor_halted_account_unconfirmed",
                {"message": str(exc), "fail_closed": True},
            )
            return [{"error": "account_unconfirmed", "message": str(exc)}]

        if not account.connection_confirmed or not account.account_id:
            self.journal.record_event(
                "monitor_halted_account_unconfirmed",
                {"account_id": account.account_id, "fail_closed": True},
            )
            return [{"error": "account_unconfirmed", "message": "missing or unconfirmed account id"}]

        monitor = PositionMonitor(self.config.strategy)
        manager = OrderManager(
            self.config.execution,
            self.order_adapter,
            entry_quantity=self.config.strategy.entry_quantity,
        )
        results: list[dict[str, object]] = []

        missing_tp_positions = self.journal.list_open_trades_missing_take_profit(account.account_id)
        for missing_position in missing_tp_positions:
            if not _has_real_combo_con_ids(missing_position.candidate):
                self.journal.record_event(
                    "take_profit_repair_blocked_missing_con_id",
                    {"trade_id": missing_position.trade_id, "priority": "HIGH"},
                )
                continue
            take_profit_limit = round(
                missing_position.entry_credit * (1.0 - self.config.strategy.take_profit_ratio),
                2,
            )
            ticket = manager.submit_take_profit(missing_position.candidate, take_profit_limit)
            self.journal.record_take_profit_order(
                missing_position.trade_id,
                ticket.order_id,
                ticket.status,
                ticket.limit_price,
            )
            self.journal.record_event(
                "take_profit_repaired",
                {"trade_id": missing_position.trade_id, "ticket": ticket},
            )
            if ticket.status == "Filled":
                take_profit_fill_price = ticket.avg_fill_price or ticket.limit_price
                realized_pnl = (
                    (missing_position.entry_credit - take_profit_fill_price)
                    * self.config.strategy.contract_multiplier
                    * missing_position.candidate.quantity
                )
                self.journal.record_trade_exit(
                    missing_position.trade_id,
                    exit_price=take_profit_fill_price,
                    exit_reason=ExitReason.TAKE_PROFIT,
                    realized_pnl=round(realized_pnl, 2),
                )

        open_positions = self.journal.load_open_positions(account.account_id)
        for stored_position in open_positions:
            position = stored_position
            refresh = getattr(self.market_adapter, "refresh_position_snapshot", None)
            if callable(refresh):
                position = refresh(stored_position)
            decision = monitor.evaluate(position)
            result: dict[str, object] = {
                "trade_id": position.trade_id,
                "position": position,
                "decision": decision,
                "exit_ticket": None,
            }
            self.journal.record_event("monitor_decision", result)

            if decision.should_exit and decision.reason is not None and position.current_debit is not None:
                if (
                    decision.reason is ExitReason.TAKE_PROFIT
                    and position.take_profit_order_status in {"PendingSubmit", "Submitted", "PreSubmitted"}
                ):
                    self.journal.record_event(
                        "take_profit_exit_already_working",
                        {
                            "trade_id": position.trade_id,
                            "take_profit_order_id": position.take_profit_order_id,
                            "take_profit_order_status": position.take_profit_order_status,
                        },
                    )
                    results.append(result)
                    continue

                if (
                    decision.reason is not ExitReason.TAKE_PROFIT
                    and position.take_profit_order_id is not None
                    and position.take_profit_order_status in {"PendingSubmit", "Submitted", "PreSubmitted"}
                ):
                    cancel_status = manager.cancel_order(position.take_profit_order_id)
                    self.journal.mark_take_profit_cancelled(position.trade_id, cancel_status.status)
                    self.journal.record_event(
                        "take_profit_cancel_before_risk_exit",
                        {
                            "trade_id": position.trade_id,
                            "take_profit_order_id": position.take_profit_order_id,
                            "cancel_status": cancel_status,
                        },
                    )
                    if cancel_status.status not in {"Cancelled", "ApiCancelled", "DRY_RUN_CANCELLED"}:
                        result["exit_blocked"] = "TP_CANCEL_UNCONFIRMED"
                        self.journal.record_event(
                            "risk_exit_blocked_tp_cancel_unconfirmed",
                            {
                                "trade_id": position.trade_id,
                                "take_profit_order_id": position.take_profit_order_id,
                                "cancel_status": cancel_status,
                                "priority": "HIGH",
                            },
                        )
                        results.append(result)
                        continue

                ticket = manager.submit_exit(position.candidate, debit_limit=position.current_debit)
                result["exit_ticket"] = ticket
                self.journal.record_event("exit_order_ticket", {"trade_id": position.trade_id, "ticket": ticket})
                if ticket.status == "Filled":
                    exit_fill_price = ticket.avg_fill_price if ticket.avg_fill_price is not None else ticket.limit_price
                    realized_pnl = (
                        (position.entry_credit - exit_fill_price)
                        * self.config.strategy.contract_multiplier
                        * position.candidate.quantity
                    )
                    self.journal.record_trade_exit(
                        position.trade_id,
                        exit_price=exit_fill_price,
                        exit_reason=decision.reason,
                        realized_pnl=round(realized_pnl, 2),
                    )

            results.append(result)
        return results


def _has_real_combo_con_ids(candidate) -> bool:
    if isinstance(candidate, IronCondorCandidate):
        return all(leg.con_id > 0 for leg in candidate.legs)
    return candidate.short_leg.con_id > 0 and candidate.long_leg.con_id > 0


def _market_journal_fields(market: MarketContext | None) -> tuple[float | str, float | str, str]:
    """Map a market context to the (vix, iv_rank, trend) journal columns.

    Without a context (legacy/test path) the columns keep their explicit
    NOT_IMPLEMENTED_P1 placeholder so existing behaviour is unchanged.
    """
    if market is None:
        return NOT_IMPLEMENTED_P1, NOT_IMPLEMENTED_P1, NOT_IMPLEMENTED_P1
    vix = market.volatility.vix if market.volatility.vix is not None else NOT_IMPLEMENTED_P1
    iv_rank = market.volatility.iv_rank if market.volatility.iv_rank is not None else NOT_IMPLEMENTED_P1
    trend = market.trend
    trend_result = (
        f"PASS close={trend.close} ma20={trend.ma20} ma50={trend.ma50} "
        f"above20={trend.above_ma20} above50={trend.above_ma50}"
    )
    return vix, iv_rank, trend_result
