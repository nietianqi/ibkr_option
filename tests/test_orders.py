from datetime import date

from ibkr_option_bot.models import ExecutionConfig, IronCondorCandidate, OptionQuote, SpreadCandidate
from ibkr_option_bot.orders import (
    OrderManager,
    build_iron_condor_bag,
    build_limit_order,
    build_put_credit_spread_bag,
)


def candidate(quantity=1):
    short = OptionQuote("SPY", "short", date(2026, 6, 19), 25, "P", 590, 111, exchange="SMART", bid=2, ask=2.2, delta=-0.15)
    long = OptionQuote("SPY", "long", date(2026, 6, 19), 25, "P", 585, 222, exchange="SMART", bid=0.5, ask=0.7, delta=-0.08)
    return SpreadCandidate("SPY", date(2026, 6, 19), 25, short, long, 5, 1.5, 150, 350, 588.5, 0.428, quantity)


def iron_condor(quantity=1):
    ps = candidate(quantity)
    cshort = OptionQuote("SPY", "cshort", date(2026, 6, 19), 25, "C", 610, 333, exchange="SMART", bid=2, ask=2.2, delta=0.15)
    clong = OptionQuote("SPY", "clong", date(2026, 6, 19), 25, "C", 615, 444, exchange="SMART", bid=0.5, ask=0.7, delta=0.08)
    cs = SpreadCandidate("SPY", date(2026, 6, 19), 25, cshort, clong, 5, 1.5, 150, 350, 611.5, 0.428, quantity,
                         structure="CALL_CREDIT_SPREAD")
    return IronCondorCandidate(
        "SPY", date(2026, 6, 19), 25, ps, cs, 3.0, 300, 200, 587.0, 613.0, 5, 1.5, quantity,
    )


def test_builds_bag_contract_and_entry_limit_order():
    bag = build_put_credit_spread_bag(candidate())
    order = build_limit_order("SELL", 1, 1.5)

    assert bag.secType == "BAG"
    assert bag.comboLegs[0].conId == 111
    assert bag.comboLegs[0].action == "SELL"
    assert bag.comboLegs[1].conId == 222
    assert bag.comboLegs[1].action == "BUY"
    assert order.action == "SELL"
    assert order.orderType == "LMT"
    assert float(order.lmtPrice) == 1.5


def test_builds_four_leg_iron_condor_bag():
    bag = build_iron_condor_bag(iron_condor())

    assert bag.secType == "BAG"
    assert len(bag.comboLegs) == 4
    assert [(leg.conId, leg.action) for leg in bag.comboLegs] == [
        (111, "SELL"),  # put short
        (222, "BUY"),   # put long
        (333, "SELL"),  # call short
        (444, "BUY"),   # call long
    ]


def test_order_manager_submits_iron_condor_entry_as_four_legs():
    adapter = FilledAdapter()
    config = ExecutionConfig(order_timeout_seconds=1, allow_order_submission=True)
    manager = OrderManager(config, adapter, entry_quantity=1)

    ticket = manager.submit_entry(iron_condor(quantity=1))

    assert ticket.status == "Filled"
    assert ticket.action == "SELL"
    placed_contract = adapter.placed[0][1]
    assert len(placed_contract.comboLegs) == 4


class FakeAdapter:
    def __init__(self):
        self.cancelled = []
        self.placed = []

    def next_order_id(self):
        return 123

    def place_order(self, order_id, contract, order):
        self.placed.append((order_id, contract, order))

    def wait_order_status(self, order_id, timeout):
        return "Submitted"

    def cancel_order(self, order_id):
        self.cancelled.append(order_id)


def test_order_manager_times_out_and_cancels():
    adapter = FakeAdapter()
    config = ExecutionConfig(order_timeout_seconds=0, allow_order_submission=True)
    manager = OrderManager(config, adapter)

    ticket = manager.submit_entry(candidate())

    assert ticket.status == "TIMEOUT_CANCELLED"
    assert adapter.cancelled == [123]
    assert adapter.placed


class FilledAdapter(FakeAdapter):
    def wait_order_status(self, order_id, timeout):
        return "Filled"


def test_order_manager_forces_unit_quantity_for_entry_orders():
    adapter = FilledAdapter()
    config = ExecutionConfig(order_timeout_seconds=1, allow_order_submission=True)
    manager = OrderManager(config, adapter, entry_quantity=1)

    ticket = manager.submit_entry(candidate(quantity=5))

    assert ticket.status == "Filled"
    assert ticket.quantity == 1
    assert float(adapter.placed[0][2].totalQuantity) == 1
