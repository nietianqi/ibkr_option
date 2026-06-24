from decimal import Decimal

from ibapi.common import UNSET_DOUBLE

from ibkr_option_bot.ibkr import IbkrClient


def test_get_daily_pnl_success():
    client = IbkrClient()

    def req_pnl(req_id, account, model_code):
        client.pnl(req_id, -123.45, 10.0, -133.45)

    client.reqPnL = req_pnl
    client.cancelPnL = lambda req_id: None

    snapshot = client.get_daily_pnl("DU123", timeout=0.1)

    assert snapshot.confirmed
    assert snapshot.daily_pnl == -123.45
    assert snapshot.source == "IBKR_REQ_PNL"
    assert snapshot.error is None


def test_get_daily_pnl_timeout_is_unconfirmed():
    client = IbkrClient()
    client.reqPnL = lambda req_id, account, model_code: None
    client.cancelPnL = lambda req_id: None

    snapshot = client.get_daily_pnl("DU123", timeout=0.0)

    assert not snapshot.confirmed
    assert snapshot.daily_pnl == 0.0
    assert "timed out" in snapshot.error


def test_get_daily_pnl_unset_is_unconfirmed():
    client = IbkrClient()

    def req_pnl(req_id, account, model_code):
        client.pnl(req_id, UNSET_DOUBLE, 0.0, 0.0)

    client.reqPnL = req_pnl
    client.cancelPnL = lambda req_id: None

    snapshot = client.get_daily_pnl("DU123", timeout=0.1)

    assert not snapshot.confirmed
    assert snapshot.daily_pnl == 0.0
    assert "unset" in snapshot.error


def test_get_daily_pnl_missing_account_is_unconfirmed():
    client = IbkrClient()

    snapshot = client.get_daily_pnl("", timeout=0.1)

    assert not snapshot.confirmed
    assert snapshot.daily_pnl == 0.0
    assert "missing account" in snapshot.error


def test_order_status_snapshot_includes_avg_fill_price():
    client = IbkrClient()

    client.orderStatus(
        orderId=123,
        status="Filled",
        filled=Decimal("1"),
        remaining=Decimal("0"),
        avgFillPrice=1.42,
        permId=0,
        parentId=0,
        lastFillPrice=1.42,
        clientId=0,
        whyHeld="",
        mktCapPrice=0.0,
    )

    snapshot = client.wait_order_status(123, timeout=0.1)

    assert snapshot.status == "Filled"
    assert snapshot.filled == 1.0
    assert snapshot.remaining == 0.0
    assert snapshot.avg_fill_price == 1.42
