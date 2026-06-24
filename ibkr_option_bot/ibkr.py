from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal
from math import isfinite
from queue import Queue, Empty
from threading import Event, Lock, Thread
from typing import Any

from ibapi.client import EClient
from ibapi.common import OrderId, TickerId, UNSET_DOUBLE
from ibapi.contract import Contract, ContractDetails
from ibapi.order import Order
from ibapi.order_state import OrderState
from ibapi.ticktype import TickTypeEnum
from ibapi.wrapper import EWrapper

from .exceptions import BrokerError
from .models import (
    AccountSnapshot,
    FilterConfig,
    IronCondorCandidate,
    MarketContext,
    OptionChain,
    OptionQuote,
    OrderStatusSnapshot,
    PnlSnapshot,
    PositionSnapshot,
    StrategyConfig,
    TrendSnapshot,
    VolatilitySnapshot,
)
from .signals import iv_rank, simple_moving_average


class IbkrClient(EWrapper, EClient):
    def __init__(self):
        EClient.__init__(self, self)
        self._connected_event = Event()
        self._reader_thread: Thread | None = None
        self._next_order_id: int | None = None
        self._order_id_lock = Lock()
        self._account_summary: dict[int, dict[str, Any]] = {}
        self._account_summary_end: dict[int, Event] = {}
        self._positions: list[Any] = []
        self._positions_end = Event()
        self._open_orders: list[Any] = []
        self._open_orders_end = Event()
        self._contract_details: dict[int, list[ContractDetails]] = {}
        self._contract_details_end: dict[int, Event] = {}
        self._secdef_params: dict[int, list[dict[str, Any]]] = {}
        self._secdef_params_end: dict[int, Event] = {}
        self._market_data: dict[int, dict[str, Any]] = {}
        self._market_data_end: dict[int, Event] = {}
        self._historical_data: dict[int, list[float]] = {}
        self._historical_data_end: dict[int, Event] = {}
        self._order_status_queues: dict[int, Queue[OrderStatusSnapshot]] = {}
        self._errors: Queue[str] = Queue()
        self._pnl_data: dict[int, dict[str, float]] = {}
        self._pnl_events: dict[int, Event] = {}
        self._req_id = 10_000
        self._req_lock = Lock()

    def connect_and_start(self, host: str, port: int, client_id: int, timeout: float = 10.0) -> None:
        self.connect(host, port, client_id)
        self._reader_thread = Thread(target=self.run, name="ibkr-api-reader", daemon=True)
        self._reader_thread.start()
        if not self._connected_event.wait(timeout):
            self.disconnect()
            raise BrokerError(f"Timed out connecting to IBKR at {host}:{port}")

    def nextValidId(self, orderId: int) -> None:  # noqa: N802
        self._next_order_id = int(orderId)
        self._connected_event.set()

    def error(self, reqId: TickerId, errorCode: int, errorString: str, advancedOrderRejectJson: str = "") -> None:  # noqa: N802
        message = f"IBKR error reqId={reqId} code={errorCode}: {errorString}"
        self._errors.put(message)

    def next_order_id(self) -> int:
        with self._order_id_lock:
            if self._next_order_id is None:
                raise BrokerError("IBKR did not provide nextValidId")
            order_id = self._next_order_id
            self._next_order_id += 1
            return order_id

    def get_account_snapshot(self, account: str = "", timeout: float = 10.0) -> AccountSnapshot:
        req_id = self._new_req_id()
        self._account_summary[req_id] = {}
        self._account_summary_end[req_id] = Event()
        tags = "NetLiquidation,AvailableFunds,BuyingPower,RealizedPnL,UnrealizedPnL"
        self.reqAccountSummary(req_id, "All", tags)
        if not self._account_summary_end[req_id].wait(timeout):
            self.cancelAccountSummary(req_id)
            raise BrokerError("Timed out waiting for account summary")
        self.cancelAccountSummary(req_id)

        values = self._account_summary.get(req_id, {})
        selected_account = account or next(iter(values.keys()), "")
        data = values.get(selected_account) or next(iter(values.values()), {})

        positions_count = self._fetch_positions_count(timeout=timeout)
        open_orders_count = self._fetch_open_orders_count(timeout=timeout)
        realized = _to_float(data.get("RealizedPnL"))
        unrealized = _to_float(data.get("UnrealizedPnL"))
        pnl_snapshot = self.get_daily_pnl(account=selected_account, timeout=min(timeout, 5.0))
        return AccountSnapshot(
            account_id=selected_account,
            net_liquidation=_to_float(data.get("NetLiquidation")),
            available_funds=_to_float(data.get("AvailableFunds")),
            buying_power=_to_float(data.get("BuyingPower")),
            realized_pnl=realized,
            unrealized_pnl=unrealized,
            daily_pnl=pnl_snapshot.daily_pnl,
            daily_pnl_confirmed=pnl_snapshot.confirmed,
            pnl_source=pnl_snapshot.source,
            pnl_error=pnl_snapshot.error,
            positions_count=positions_count,
            open_orders_count=open_orders_count,
            connection_confirmed=True,
        )

    def get_daily_pnl(self, account: str = "", timeout: float = 5.0) -> PnlSnapshot:
        source = "IBKR_REQ_PNL"
        if not account:
            return PnlSnapshot(0.0, False, source, "missing account id")
        req_id = self._new_req_id()
        self._pnl_data[req_id] = {}
        self._pnl_events[req_id] = Event()
        try:
            self.reqPnL(req_id, account, "")
        except Exception as exc:  # IB API can raise when disconnected or not ready.
            return PnlSnapshot(0.0, False, source, f"reqPnL failed: {exc}")
        fired = self._pnl_events[req_id].wait(timeout)
        try:
            self.cancelPnL(req_id)
        except Exception:
            pass
        if not fired:
            return PnlSnapshot(0.0, False, source, f"timed out after {timeout:.2f}s")
        daily_pnl = self._pnl_data[req_id].get("dailyPnL")
        if daily_pnl is None:
            return PnlSnapshot(0.0, False, source, "dailyPnL missing from callback")
        if _is_unset_double(daily_pnl):
            return PnlSnapshot(0.0, False, source, "dailyPnL unset by IBKR")
        return PnlSnapshot(float(daily_pnl), True, source)

    def pnl(self, reqId: int, dailyPnL: float, unrealizedPnL: float, realizedPnL: float) -> None:  # noqa: N802
        self._pnl_data.setdefault(reqId, {})["dailyPnL"] = dailyPnL
        self._pnl_events.setdefault(reqId, Event()).set()

    def accountSummary(self, reqId: int, account: str, tag: str, value: str, currency: str) -> None:  # noqa: N802
        self._account_summary.setdefault(reqId, {}).setdefault(account, {})[tag] = value

    def accountSummaryEnd(self, reqId: int) -> None:  # noqa: N802
        self._account_summary_end.setdefault(reqId, Event()).set()

    def position(self, account: str, contract: Contract, position: Decimal, avgCost: float) -> None:
        self._positions.append((account, contract, position, avgCost))

    def positionEnd(self) -> None:  # noqa: N802
        self._positions_end.set()

    def openOrder(self, orderId: OrderId, contract: Contract, order: Order, orderState: OrderState) -> None:  # noqa: N802
        self._open_orders.append((orderId, contract, order, orderState))

    def openOrderEnd(self) -> None:  # noqa: N802
        self._open_orders_end.set()

    def _fetch_positions_count(self, timeout: float) -> int:
        self._positions = []
        self._positions_end.clear()
        self.reqPositions()
        if not self._positions_end.wait(timeout):
            self.cancelPositions()
            raise BrokerError("Timed out waiting for positions")
        self.cancelPositions()
        return len(self._positions)

    def _fetch_open_orders_count(self, timeout: float) -> int:
        self._open_orders = []
        self._open_orders_end.clear()
        self.reqOpenOrders()
        if not self._open_orders_end.wait(timeout):
            raise BrokerError("Timed out waiting for open orders")
        return len(self._open_orders)

    def get_put_quotes_for_strategy(self, strategy: StrategyConfig, timeout: float = 20.0) -> list[OptionQuote]:
        return self.get_quotes_for_strategy(strategy, ("P",), timeout=timeout)

    def get_quotes_for_strategy(
        self,
        strategy: StrategyConfig,
        rights: tuple[str, ...] = ("P",),
        timeout: float = 20.0,
    ) -> list[OptionQuote]:
        quotes: list[OptionQuote] = []
        for underlying in strategy.underlyings:
            underlying_price = self.get_underlying_price(underlying, timeout=timeout)
            chain = self.get_option_chain(underlying, timeout=timeout)
            today = datetime.now(timezone.utc).date()
            expirations = [
                exp for exp in chain.expirations
                if strategy.min_dte <= (exp - today).days <= strategy.max_dte
            ]
            if not expirations:
                continue
            for right in rights:
                strikes = _strikes_for_right(chain.strikes, underlying_price, right)
                for expiration in expirations:
                    dte = (expiration - today).days
                    for strike in strikes:
                        contract = option_contract(underlying, expiration, strike, right, chain.trading_class)
                        details = self.get_contract_details(contract, timeout=timeout)
                        if not details:
                            continue
                        qualified = details[0].contract
                        quote = self.get_option_quote(
                            qualified,
                            underlying=underlying,
                            expiration=expiration,
                            dte=dte,
                            strike=strike,
                            underlying_price=underlying_price,
                            right=right,
                            timeout=timeout,
                        )
                        if quote.has_required_market_data:
                            quotes.append(quote)
        return quotes

    def get_underlying_price(self, symbol: str, timeout: float = 10.0) -> float:
        contract = underlying_contract(symbol)
        details = self.get_contract_details(contract, timeout=timeout)
        if details:
            contract = details[0].contract
        req_id, event = self._market_request(contract, generic_ticks="", snapshot=True)
        if not event.wait(timeout):
            self.cancelMktData(req_id)
            raise BrokerError(f"Timed out waiting for underlying market data: {symbol}")
        data = self._market_data.get(req_id, {})
        price = data.get("last") or data.get("close") or _mid(data.get("bid"), data.get("ask"))
        if price is None:
            raise BrokerError(f"No usable underlying price for {symbol}")
        return float(price)

    def get_option_chain(self, underlying: str, timeout: float = 15.0) -> OptionChain:
        details = self.get_contract_details(underlying_contract(underlying), timeout=timeout)
        if not details:
            raise BrokerError(f"No contract details for underlying {underlying}")
        underlying_detail = details[0].contract
        req_id = self._new_req_id()
        self._secdef_params[req_id] = []
        self._secdef_params_end[req_id] = Event()
        self.reqSecDefOptParams(req_id, underlying, "", underlying_detail.secType, underlying_detail.conId)
        if not self._secdef_params_end[req_id].wait(timeout):
            raise BrokerError(f"Timed out waiting for option chain: {underlying}")
        params = self._secdef_params.get(req_id, [])
        if not params:
            raise BrokerError(f"No option chain returned for {underlying}")
        selected = _choose_secdef_params(params)
        expirations = tuple(sorted(_parse_ib_date(item) for item in selected["expirations"]))
        strikes = tuple(sorted(float(item) for item in selected["strikes"]))
        return OptionChain(
            underlying=underlying,
            expirations=expirations,
            strikes=strikes,
            trading_class=selected["tradingClass"],
            exchange=selected["exchange"],
            multiplier=int(selected["multiplier"] or 100),
            underlying_con_id=underlying_detail.conId,
        )

    def securityDefinitionOptionParameter(  # noqa: N802
        self,
        reqId: int,
        exchange: str,
        underlyingConId: int,
        tradingClass: str,
        multiplier: str,
        expirations: set[str],
        strikes: set[float],
    ) -> None:
        self._secdef_params.setdefault(reqId, []).append(
            {
                "exchange": exchange,
                "underlyingConId": underlyingConId,
                "tradingClass": tradingClass,
                "multiplier": multiplier,
                "expirations": set(expirations),
                "strikes": set(strikes),
            }
        )

    def securityDefinitionOptionParameterEnd(self, reqId: int) -> None:  # noqa: N802
        self._secdef_params_end.setdefault(reqId, Event()).set()

    def get_contract_details(self, contract: Contract, timeout: float = 10.0) -> list[ContractDetails]:
        req_id = self._new_req_id()
        self._contract_details[req_id] = []
        self._contract_details_end[req_id] = Event()
        self.reqContractDetails(req_id, contract)
        if not self._contract_details_end[req_id].wait(timeout):
            raise BrokerError(f"Timed out waiting for contract details: {contract.symbol}")
        return self._contract_details.get(req_id, [])

    def contractDetails(self, reqId: int, contractDetails: ContractDetails) -> None:  # noqa: N802
        self._contract_details.setdefault(reqId, []).append(contractDetails)

    def contractDetailsEnd(self, reqId: int) -> None:  # noqa: N802
        self._contract_details_end.setdefault(reqId, Event()).set()

    def get_option_quote(
        self,
        contract: Contract,
        underlying: str,
        expiration: date,
        dte: int,
        strike: float,
        underlying_price: float,
        right: str = "P",
        timeout: float = 10.0,
    ) -> OptionQuote:
        req_id, event = self._market_request(contract, generic_ticks="100,101,106", snapshot=True)
        if not event.wait(timeout):
            self.cancelMktData(req_id)
        data = self._market_data.get(req_id, {})
        return OptionQuote(
            underlying=underlying,
            symbol=contract.localSymbol or contract.symbol,
            expiration=expiration,
            dte=dte,
            right=right.upper(),
            strike=strike,
            con_id=int(contract.conId),
            exchange=contract.exchange or "SMART",
            currency=contract.currency or "USD",
            multiplier=int(contract.multiplier or 100),
            bid=data.get("bid"),
            ask=data.get("ask"),
            last=data.get("last"),
            close=data.get("close"),
            volume=_to_int(data.get("volume")),
            open_interest=_to_int(data.get("open_interest")),
            delta=data.get("delta"),
            gamma=data.get("gamma"),
            theta=data.get("theta"),
            vega=data.get("vega"),
            iv=data.get("iv"),
            underlying_price=underlying_price,
        )

    def refresh_position_snapshot(self, position: PositionSnapshot, timeout: float = 10.0) -> PositionSnapshot:
        candidate = position.candidate
        if isinstance(candidate, IronCondorCandidate):
            return self._refresh_iron_condor_snapshot(position, timeout)
        underlying_price = self.get_underlying_price(candidate.underlying, timeout=timeout)
        short_quote = self.get_exact_quote(
            candidate.underlying,
            candidate.expiration,
            candidate.short_leg.strike,
            underlying_price,
            right=candidate.short_leg.right,
            timeout=timeout,
        )
        long_quote = self.get_exact_quote(
            candidate.underlying,
            candidate.expiration,
            candidate.long_leg.strike,
            underlying_price,
            right=candidate.long_leg.right,
            timeout=timeout,
        )
        current_debit = _debit_to_close(short_quote, long_quote)
        refreshed_candidate = replace(
            candidate,
            dte=short_quote.dte,
            short_leg=short_quote,
            long_leg=long_quote,
        )
        return PositionSnapshot(
            trade_id=position.trade_id,
            candidate=refreshed_candidate,
            entry_credit=position.entry_credit,
            current_debit=current_debit,
            short_delta=short_quote.delta,
            underlying_price=underlying_price,
            dte=short_quote.dte,
        )

    def _refresh_iron_condor_snapshot(self, position: PositionSnapshot, timeout: float) -> PositionSnapshot:
        candidate = position.candidate
        underlying_price = self.get_underlying_price(candidate.underlying, timeout=timeout)
        legs = {}
        for label, leg in (
            ("put_short", candidate.put_spread.short_leg),
            ("put_long", candidate.put_spread.long_leg),
            ("call_short", candidate.call_spread.short_leg),
            ("call_long", candidate.call_spread.long_leg),
        ):
            legs[label] = self.get_exact_quote(
                candidate.underlying,
                candidate.expiration,
                leg.strike,
                underlying_price,
                right=leg.right,
                timeout=timeout,
            )
        put_debit = _debit_to_close(legs["put_short"], legs["put_long"])
        call_debit = _debit_to_close(legs["call_short"], legs["call_long"])
        current_debit = None
        if put_debit is not None and call_debit is not None:
            current_debit = round(put_debit + call_debit, 4)
        refreshed = replace(
            candidate,
            dte=legs["put_short"].dte,
            put_spread=replace(candidate.put_spread, short_leg=legs["put_short"], long_leg=legs["put_long"]),
            call_spread=replace(candidate.call_spread, short_leg=legs["call_short"], long_leg=legs["call_long"]),
        )
        return PositionSnapshot(
            trade_id=position.trade_id,
            candidate=refreshed,
            entry_credit=position.entry_credit,
            current_debit=current_debit,
            short_delta=legs["put_short"].delta,
            underlying_price=underlying_price,
            dte=legs["put_short"].dte,
            take_profit_order_id=position.take_profit_order_id,
            take_profit_order_status=position.take_profit_order_status,
        )

    def get_exact_put_quote(
        self,
        underlying: str,
        expiration: date,
        strike: float,
        underlying_price: float,
        timeout: float = 10.0,
    ) -> OptionQuote:
        return self.get_exact_quote(underlying, expiration, strike, underlying_price, right="P", timeout=timeout)

    def get_exact_quote(
        self,
        underlying: str,
        expiration: date,
        strike: float,
        underlying_price: float,
        right: str = "P",
        timeout: float = 10.0,
    ) -> OptionQuote:
        today = datetime.now(timezone.utc).date()
        dte = max(0, (expiration - today).days)
        right = right.upper()
        contract = option_contract(underlying, expiration, strike, right, underlying)
        details = self.get_contract_details(contract, timeout=timeout)
        if not details:
            raise BrokerError(f"No contract details for {underlying} {expiration} {strike}{right}")
        qualified = details[0].contract
        return self.get_option_quote(
            qualified,
            underlying=underlying,
            expiration=expiration,
            dte=dte,
            strike=strike,
            underlying_price=underlying_price,
            right=right,
            timeout=timeout,
        )

    def _market_request(self, contract: Contract, generic_ticks: str, snapshot: bool) -> tuple[int, Event]:
        req_id = self._new_req_id()
        self._market_data[req_id] = {}
        event = Event()
        self._market_data_end[req_id] = event
        self.reqMktData(req_id, contract, generic_ticks, snapshot, False, [])
        return req_id, event

    def tickPrice(self, reqId: TickerId, tickType: int, price: float, attrib: Any) -> None:  # noqa: N802
        name = TickTypeEnum.toStr(tickType)
        field = {
            "BID": "bid",
            "ASK": "ask",
            "LAST": "last",
            "CLOSE": "close",
        }.get(name)
        if field and price >= 0:
            self._market_data.setdefault(reqId, {})[field] = float(price)

    def tickSize(self, reqId: TickerId, tickType: int, size: Decimal) -> None:  # noqa: N802
        name = TickTypeEnum.toStr(tickType)
        field = {
            "VOLUME": "volume",
            "OPTION_CALL_OPEN_INTEREST": "open_interest",
            "OPTION_PUT_OPEN_INTEREST": "open_interest",
        }.get(name)
        if field:
            self._market_data.setdefault(reqId, {})[field] = int(size)

    def tickSnapshotEnd(self, reqId: int) -> None:  # noqa: N802
        self._market_data_end.setdefault(reqId, Event()).set()

    def tickOptionComputation(  # noqa: N802
        self,
        reqId: TickerId,
        tickType: int,
        tickAttrib: int,
        impliedVol: float,
        delta: float,
        optPrice: float,
        pvDividend: float,
        gamma: float,
        vega: float,
        theta: float,
        undPrice: float,
    ) -> None:
        data = self._market_data.setdefault(reqId, {})
        if delta > -2:
            data["delta"] = float(delta)
        if gamma > -2:
            data["gamma"] = float(gamma)
        if theta > -2:
            data["theta"] = float(theta)
        if vega > -2:
            data["vega"] = float(vega)
        if impliedVol > -2:
            data["iv"] = float(impliedVol)

    def historicalData(self, reqId: int, bar: Any) -> None:  # noqa: N802
        try:
            close = float(bar.close)
        except (TypeError, ValueError):
            return
        if isfinite(close) and close > 0:
            self._historical_data.setdefault(reqId, []).append(close)

    def historicalDataEnd(self, reqId: int, start: str, end: str) -> None:  # noqa: N802
        self._historical_data_end.setdefault(reqId, Event()).set()

    def _request_historical_closes(
        self,
        contract: Contract,
        duration: str,
        what_to_show: str,
        timeout: float,
    ) -> list[float]:
        req_id = self._new_req_id()
        self._historical_data[req_id] = []
        self._historical_data_end[req_id] = Event()
        self.reqHistoricalData(req_id, contract, "", duration, "1 day", what_to_show, 1, 1, False, [])
        if not self._historical_data_end[req_id].wait(timeout):
            try:
                self.cancelHistoricalData(req_id)
            except Exception:
                pass
            raise BrokerError(f"Timed out waiting for historical data: {contract.symbol} {what_to_show}")
        return list(self._historical_data.get(req_id, []))

    def get_daily_closes(self, symbol: str, trading_days: int, timeout: float = 15.0) -> list[float]:
        contract = underlying_contract(symbol)
        details = self.get_contract_details(contract, timeout=timeout)
        if details:
            contract = details[0].contract
        duration = _duration_for_trading_days(trading_days)
        closes = self._request_historical_closes(contract, duration, "TRADES", timeout)
        return closes[-trading_days:] if trading_days > 0 else closes

    def get_iv_history(self, symbol: str, trading_days: int, timeout: float = 15.0) -> list[float]:
        contract = underlying_contract(symbol)
        details = self.get_contract_details(contract, timeout=timeout)
        if details:
            contract = details[0].contract
        duration = _duration_for_trading_days(trading_days)
        history = self._request_historical_closes(contract, duration, "OPTION_IMPLIED_VOLATILITY", timeout)
        return history[-trading_days:] if trading_days > 0 else history

    def get_vix_snapshot(self, timeout: float = 10.0) -> tuple[float | None, float | None]:
        contract = underlying_contract("VIX")
        details = self.get_contract_details(contract, timeout=timeout)
        if details:
            contract = details[0].contract
        req_id, event = self._market_request(contract, generic_ticks="", snapshot=True)
        if not event.wait(timeout):
            self.cancelMktData(req_id)
        data = self._market_data.get(req_id, {})
        current = data.get("last")
        if current is None:
            current = _mid(data.get("bid"), data.get("ask"))
        prev_close = data.get("close")
        return (
            float(current) if current is not None else None,
            float(prev_close) if prev_close is not None else None,
        )

    def get_market_context(
        self,
        strategy: StrategyConfig,
        filters: FilterConfig | None = None,
        timeout: float = 20.0,
    ) -> dict[str, MarketContext]:
        filters = filters or FilterConfig()
        vix, vix_prev_close = _safe_call(lambda: self.get_vix_snapshot(timeout=min(timeout, 10.0)), (None, None))
        contexts: dict[str, MarketContext] = {}
        for underlying in strategy.underlyings:
            trend = self._build_trend_snapshot(underlying, filters, timeout)
            iv_history = _safe_call(
                lambda: self.get_iv_history(underlying, filters.iv_rank_lookback_days, timeout=timeout),
                [],
            )
            current_iv = iv_history[-1] if iv_history else None
            ivr = iv_rank(iv_history, current_iv)
            volatility = VolatilitySnapshot(
                underlying=underlying,
                iv_rank=ivr,
                vix=vix,
                vix_prev_close=vix_prev_close,
            )
            contexts[underlying] = MarketContext(
                underlying=underlying,
                trend=trend,
                volatility=volatility,
                available=trend.computed,
            )
        return contexts

    def _build_trend_snapshot(self, underlying: str, filters: FilterConfig, timeout: float) -> TrendSnapshot:
        closes = _safe_call(
            lambda: self.get_daily_closes(underlying, filters.trend_ma_lookback_days, timeout=timeout),
            [],
        )
        if not closes:
            return TrendSnapshot(underlying)
        return TrendSnapshot(
            underlying=underlying,
            close=closes[-1],
            ma20=simple_moving_average(closes, 20),
            ma50=simple_moving_average(closes, 50),
        )

    def place_order(self, order_id: int, contract: Contract, order: Order) -> None:
        self._order_status_queues.setdefault(order_id, Queue())
        self.placeOrder(order_id, contract, order)

    def wait_order_status(self, order_id: int, timeout: float) -> OrderStatusSnapshot:
        queue = self._order_status_queues.setdefault(order_id, Queue())
        try:
            return queue.get(timeout=timeout)
        except Empty:
            return OrderStatusSnapshot("PendingSubmit")

    def cancel_order(self, order_id: int) -> None:
        self.cancelOrder(order_id)

    def orderStatus(  # noqa: N802
        self,
        orderId: OrderId,
        status: str,
        filled: Decimal,
        remaining: Decimal,
        avgFillPrice: float,
        permId: int,
        parentId: int,
        lastFillPrice: float,
        clientId: int,
        whyHeld: str,
        mktCapPrice: float,
    ) -> None:
        avg_fill_price = None
        if avgFillPrice > 0 and not _is_unset_double(float(avgFillPrice)):
            avg_fill_price = float(avgFillPrice)
        self._order_status_queues.setdefault(int(orderId), Queue()).put(
            OrderStatusSnapshot(
                status=status,
                filled=_decimal_to_float(filled),
                remaining=_decimal_to_float(remaining),
                avg_fill_price=avg_fill_price,
            )
        )

    def _new_req_id(self) -> int:
        with self._req_lock:
            self._req_id += 1
            return self._req_id


def underlying_contract(symbol: str) -> Contract:
    contract = Contract()
    contract.symbol = symbol.upper()
    contract.currency = "USD"
    if symbol.upper() in {"XSP", "SPX", "NDX", "XND", "VIX"}:
        contract.secType = "IND"
        contract.exchange = "CBOE"
    else:
        contract.secType = "STK"
        contract.exchange = "SMART"
        contract.primaryExchange = "ARCA" if symbol.upper() in {"SPY", "QQQ"} else ""
    return contract


def option_contract(symbol: str, expiration: date, strike: float, right: str, trading_class: str) -> Contract:
    contract = Contract()
    contract.symbol = symbol.upper()
    contract.secType = "OPT"
    contract.currency = "USD"
    contract.exchange = "SMART"
    contract.lastTradeDateOrContractMonth = expiration.strftime("%Y%m%d")
    contract.strike = float(strike)
    contract.right = right.upper()
    contract.multiplier = "100"
    if trading_class:
        contract.tradingClass = trading_class
    return contract


def _strikes_for_right(strikes: tuple[float, ...], underlying_price: float, right: str) -> list[float]:
    """Out-of-the-money strike window for the given right.

    Puts look below the underlying (with a thin in-the-money buffer); calls
    look above it. The window is intentionally wide enough to cover the short
    and protective legs while keeping the option-quote fan-out bounded.
    """
    if right.upper() == "C":
        low = underlying_price * 0.98
        high = underlying_price * 1.30
    else:
        low = underlying_price * 0.70
        high = underlying_price * 1.02
    return [strike for strike in strikes if low <= strike <= high]


def _choose_secdef_params(params: list[dict[str, Any]]) -> dict[str, Any]:
    for preferred in ("SMART", "CBOE"):
        for item in params:
            if item.get("exchange") == preferred:
                return item
    return max(params, key=lambda item: len(item.get("strikes", [])))


def _parse_ib_date(value: str) -> date:
    if len(value) == 8:
        return datetime.strptime(value, "%Y%m%d").date()
    return date.fromisoformat(value)


def _duration_for_trading_days(trading_days: int) -> str:
    """IBKR duration string covering at least ``trading_days`` sessions.

    IBKR durations are calendar based, so we pad for weekends/holidays and
    roll over to a yearly duration once the day count gets large.
    """
    if trading_days <= 0:
        return "30 D"
    calendar_days = int(trading_days * 7 / 5) + 10
    if calendar_days <= 365:
        return f"{calendar_days} D"
    years = (calendar_days + 364) // 365
    return f"{years} Y"


def _safe_call(func: Any, default: Any) -> Any:
    """Run an IBKR data call, returning a default on any broker/data failure.

    Used by market-context assembly so one missing series degrades that field
    rather than aborting the whole scan; the risk engine then fails closed on
    the missing reading.
    """
    try:
        return func()
    except Exception:
        return default


def _to_float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _to_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _decimal_to_float(value: Decimal) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _mid(bid: Any, ask: Any) -> float | None:
    try:
        bid_float = float(bid)
        ask_float = float(ask)
    except (TypeError, ValueError):
        return None
    if bid_float < 0 or ask_float <= 0 or ask_float < bid_float:
        return None
    return (bid_float + ask_float) / 2


def _is_unset_double(value: float) -> bool:
    return not isfinite(value) or abs(value) >= UNSET_DOUBLE * 0.5


def _debit_to_close(short_quote: OptionQuote, long_quote: OptionQuote) -> float | None:
    if short_quote.ask is not None and long_quote.bid is not None:
        debit = short_quote.ask - long_quote.bid
        if debit > 0:
            return round(debit, 4)
    short_mid = short_quote.mid
    long_mid = long_quote.mid
    if short_mid is None or long_mid is None:
        return None
    debit = short_mid - long_mid
    if debit <= 0:
        return None
    return round(debit, 4)
