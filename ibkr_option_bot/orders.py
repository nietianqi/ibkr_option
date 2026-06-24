from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from time import sleep, monotonic
from typing import Protocol

from ibapi.contract import ComboLeg, Contract
from ibapi.order import Order

from .exceptions import LiveTradingDisabledError
from .models import ExecutionConfig, IronCondorCandidate, OrderStatusSnapshot, OrderTicket, SpreadCandidate


class BrokerOrderAdapter(Protocol):
    def next_order_id(self) -> int: ...

    def place_order(self, order_id: int, contract: Contract, order: Order) -> None: ...

    def wait_order_status(self, order_id: int, timeout: float) -> OrderStatusSnapshot | str: ...

    def cancel_order(self, order_id: int) -> None: ...


def build_put_credit_spread_bag(candidate: SpreadCandidate, exchange: str = "SMART") -> Contract:
    if candidate.short_leg.con_id <= 0 or candidate.long_leg.con_id <= 0:
        raise ValueError("Cannot build a BAG order without real IBKR conId values for both legs.")

    contract = Contract()
    contract.symbol = candidate.underlying
    contract.secType = "BAG"
    contract.currency = "USD"
    contract.exchange = exchange

    short_leg = ComboLeg()
    short_leg.conId = candidate.short_leg.con_id
    short_leg.ratio = 1
    short_leg.action = "SELL"
    short_leg.exchange = candidate.short_leg.exchange or exchange

    long_leg = ComboLeg()
    long_leg.conId = candidate.long_leg.con_id
    long_leg.ratio = 1
    long_leg.action = "BUY"
    long_leg.exchange = candidate.long_leg.exchange or exchange

    contract.comboLegs = [short_leg, long_leg]
    return contract


def build_iron_condor_bag(candidate: IronCondorCandidate, exchange: str = "SMART") -> Contract:
    legs = [
        (candidate.put_spread.short_leg, "SELL"),
        (candidate.put_spread.long_leg, "BUY"),
        (candidate.call_spread.short_leg, "SELL"),
        (candidate.call_spread.long_leg, "BUY"),
    ]
    for leg, _ in legs:
        if leg.con_id <= 0:
            raise ValueError("Cannot build an iron condor BAG without real IBKR conId values for all legs.")

    contract = Contract()
    contract.symbol = candidate.underlying
    contract.secType = "BAG"
    contract.currency = "USD"
    contract.exchange = exchange

    combo_legs = []
    for leg, action in legs:
        combo = ComboLeg()
        combo.conId = leg.con_id
        combo.ratio = 1
        combo.action = action
        combo.exchange = leg.exchange or exchange
        combo_legs.append(combo)
    contract.comboLegs = combo_legs
    return contract


def _bag_for(candidate, exchange: str) -> Contract:
    if isinstance(candidate, IronCondorCandidate):
        return build_iron_condor_bag(candidate, exchange)
    return build_put_credit_spread_bag(candidate, exchange)


def build_limit_order(action: str, quantity: int, limit_price: float) -> Order:
    order = Order()
    order.action = action
    order.orderType = "LMT"
    order.totalQuantity = Decimal(quantity)
    order.lmtPrice = round(limit_price, 2)
    order.tif = "DAY"
    order.transmit = True
    return order


class OrderManager:
    def __init__(self, config: ExecutionConfig, adapter: BrokerOrderAdapter, entry_quantity: int = 1):
        self.config = config
        self.adapter = adapter
        self.entry_quantity = entry_quantity

    def submit_entry(self, candidate: SpreadCandidate) -> OrderTicket:
        self._assert_paper_only()
        candidate = self._unit_candidate(candidate)
        if not self.config.allow_order_submission:
            return OrderTicket(
                order_id=None,
                action="SELL",
                quantity=candidate.quantity,
                limit_price=candidate.net_credit,
                status="DRY_RUN",
                candidate=candidate,
                message="order submission disabled",
            )

        order_id = self.adapter.next_order_id()
        contract = _bag_for(candidate, self.config.order_exchange)
        start_price = candidate.net_credit
        worst_price = round(max(0.01, start_price * (1.0 - self.config.max_price_concession_pct)), 2)
        return self._submit_combo(candidate, order_id, contract, "SELL", start_price, worst_price, -0.01, "entry")

    def submit_exit(self, candidate: SpreadCandidate, debit_limit: float) -> OrderTicket:
        self._assert_paper_only()
        candidate = self._unit_candidate(candidate)
        if not self.config.allow_order_submission:
            return OrderTicket(
                order_id=None,
                action="BUY",
                quantity=candidate.quantity,
                limit_price=debit_limit,
                status="DRY_RUN",
                candidate=candidate,
                message="order submission disabled",
            )

        order_id = self.adapter.next_order_id()
        contract = _bag_for(candidate, self.config.order_exchange)
        start_price = round(max(0.01, debit_limit), 2)
        worst_price = round(start_price * (1.0 + self.config.max_price_concession_pct), 2)
        return self._submit_combo(candidate, order_id, contract, "BUY", start_price, worst_price, 0.01, "exit")

    def submit_take_profit(self, candidate: SpreadCandidate, debit_limit: float) -> OrderTicket:
        self._assert_paper_only()
        candidate = self._unit_candidate(candidate)
        limit_price = round(max(0.01, debit_limit), 2)
        if not self.config.allow_order_submission:
            return OrderTicket(
                order_id=None,
                action="BUY",
                quantity=candidate.quantity,
                limit_price=limit_price,
                status="DRY_RUN",
                candidate=candidate,
                message="order submission disabled",
            )

        order_id = self.adapter.next_order_id()
        contract = _bag_for(candidate, self.config.order_exchange)
        order = build_limit_order("BUY", candidate.quantity, limit_price)
        self.adapter.place_order(order_id, contract, order)
        status = _coerce_order_status(self.adapter.wait_order_status(order_id, timeout=5.0))
        return OrderTicket(
            order_id,
            "BUY",
            candidate.quantity,
            limit_price,
            status.status,
            candidate,
            "take-profit order submitted",
            avg_fill_price=status.avg_fill_price,
            filled=status.filled,
            remaining=status.remaining,
        )

    def cancel_order(self, order_id: int | None, timeout: float = 5.0) -> OrderStatusSnapshot:
        if order_id is None:
            return OrderStatusSnapshot("NO_ORDER_ID")
        if not self.config.allow_order_submission:
            return OrderStatusSnapshot("DRY_RUN_CANCELLED")
        self.adapter.cancel_order(order_id)
        return _coerce_order_status(self.adapter.wait_order_status(order_id, timeout=timeout))

    def build_exit_ticket(self, candidate: SpreadCandidate, debit_limit: float) -> tuple[Contract, Order]:
        self._assert_paper_only()
        contract = _bag_for(candidate, self.config.order_exchange)
        order = build_limit_order("BUY", candidate.quantity, debit_limit)
        return contract, order

    def _submit_combo(
        self,
        candidate: SpreadCandidate,
        order_id: int,
        contract: Contract,
        action: str,
        start_price: float,
        worst_price: float,
        step: float,
        label: str,
    ) -> OrderTicket:
        current_price = round(start_price, 2)
        deadline = monotonic() + max(0, self.config.order_timeout_seconds)

        while True:
            order = build_limit_order(action, candidate.quantity, current_price)
            self.adapter.place_order(order_id, contract, order)
            remaining = max(0.0, deadline - monotonic())
            status = _coerce_order_status(self.adapter.wait_order_status(order_id, timeout=min(5.0, remaining)))
            if status.status in {"Filled", "ApiCancelled", "Cancelled", "Inactive"}:
                return OrderTicket(
                    order_id,
                    action,
                    candidate.quantity,
                    current_price,
                    status.status,
                    candidate,
                    avg_fill_price=status.avg_fill_price,
                    filled=status.filled,
                    remaining=status.remaining,
                )
            if monotonic() >= deadline:
                self.adapter.cancel_order(order_id)
                return OrderTicket(
                    order_id,
                    action,
                    candidate.quantity,
                    current_price,
                    "TIMEOUT_CANCELLED",
                    candidate,
                    f"{label} order timed out and was cancelled",
                )

            if step < 0:
                next_price = round(max(worst_price, current_price + step), 2)
            else:
                next_price = round(min(worst_price, current_price + step), 2)
            if next_price == current_price:
                sleep(0.2)
            current_price = next_price

    def _unit_candidate(self, candidate: SpreadCandidate) -> SpreadCandidate:
        quantity = max(1, self.entry_quantity)
        if candidate.quantity == quantity:
            return candidate
        return replace(candidate, quantity=quantity)

    def _assert_paper_only(self) -> None:
        if self.config.trading_mode.lower() != "paper" or self.config.allow_live_trading:
            raise LiveTradingDisabledError("This MVP only permits IBKR Paper Trading.")


def _coerce_order_status(value: OrderStatusSnapshot | str) -> OrderStatusSnapshot:
    if isinstance(value, OrderStatusSnapshot):
        return value
    return OrderStatusSnapshot(str(value))
