"""The paper-trading functions behind the Trading page and the hand-order
endpoints, and the auto-trader's read of the account's positions.

The Alpaca SDK's own parsing runs for real here (a TradingClient with dummy
keys whose one network method is replaced), so these fail if the SDK and the
code disagree, which is how three of these bugs stayed hidden.
"""

import pytest
from alpaca.trading.client import TradingClient

from src.trading import auto_trader as at
from src.trading import order_tools, paper


def _position(symbol, qty, exchange="NASDAQ", **over):
    """One row of Alpaca's /v2/positions answer."""
    row = {
        "asset_id": "904837e3-3b76-47ec-b432-046db621571b", "symbol": symbol, "exchange": exchange,
        "asset_class": "us_equity", "asset_marginable": True, "qty": str(qty), "avg_entry_price": "100.0",
        "side": "long" if float(qty) > 0 else "short", "market_value": str(float(qty) * 101.0),
        "cost_basis": str(float(qty) * 100.0), "unrealized_pl": str(float(qty) * 1.0), "unrealized_plpc": "0.01",
        "unrealized_intraday_pl": "1.0", "unrealized_intraday_plpc": "0.01", "current_price": "101.0",
        "lastday_price": "99.0", "change_today": "0.0202", "qty_available": str(qty),
    }
    row.update(over)
    return row


def _order(**over):
    """One row of Alpaca's /v2/orders answer."""
    row = {
        "id": "61e69015-8549-4bfd-b9c3-01e75843f47d", "client_order_id": "eb9e2aaa-f71a-4f51-b5b4-52a6c565dad4",
        "created_at": "2026-12-23T15:38:01.942282Z", "updated_at": "2026-12-23T15:38:01.942282Z",
        "submitted_at": "2026-12-23T15:38:01.937734Z", "filled_at": None, "expired_at": None, "canceled_at": None,
        "failed_at": None, "replaced_at": None, "replaced_by": None, "replaces": None,
        "asset_id": "b0b6dd9d-8b9b-48a9-ba46-b9d54906e415", "symbol": "AAPL", "asset_class": "us_equity",
        "notional": None, "qty": "10", "filled_qty": "0", "filled_avg_price": None, "order_class": "",
        "order_type": "limit", "type": "limit", "side": "buy", "time_in_force": "day", "limit_price": "187.5",
        "stop_price": None, "status": "new", "extended_hours": False, "legs": None, "trail_percent": None,
        "trail_price": None, "hwm": None,
    }
    row.update(over)
    return row


def _sdk(answers, calls=None):
    """A real SDK client whose GET returns `answers[path]` instead of calling Alpaca."""
    client = TradingClient("k", "s", paper=True)

    def get(path, data=None, **kwargs):
        if calls is not None:
            calls.append((path, data))
        answer = answers[path]
        if isinstance(answer, Exception):
            raise answer
        return answer

    client.get = get
    return client


TXSE_ACCOUNT = [_position("NVDA", 49), _position("ET", 100, exchange="TXSE"), _position("TSLA", -5)]


class TestRawPositions:
    def test_a_holding_on_an_exchange_the_sdk_does_not_know_is_read(self):
        rows = paper.raw_positions(_sdk({"/positions": TXSE_ACCOUNT}))
        assert [r["symbol"] for r in rows] == ["NVDA", "ET", "TSLA"]

    def test_the_sdk_model_rejects_that_whole_account(self):
        """The control: this is why the model is not used."""
        with pytest.raises(Exception) as e:
            _sdk({"/positions": TXSE_ACCOUNT}).get_all_positions()
        assert "exchange" in str(e.value)

    def test_any_new_exchange_code_is_read(self):
        rows = paper.raw_positions(_sdk({"/positions": [_position("ABC", 1, exchange="ZZZZ")]}))
        assert rows[0]["symbol"] == "ABC"

    def test_no_positions(self):
        assert paper.raw_positions(_sdk({"/positions": []})) == []

    @pytest.mark.parametrize("answer", [None, {}, {"message": "forbidden"}, "", 0])
    def test_an_answer_that_is_not_a_list_is_refused(self, answer):
        with pytest.raises(ValueError):
            paper.raw_positions(_sdk({"/positions": answer}))

    @pytest.mark.parametrize("bad", [
        "not a row", None, {"qty": "5"}, {"symbol": "", "qty": "5"}, {"symbol": "NVDA"},
        {"symbol": "NVDA", "qty": None}, {"symbol": "NVDA", "qty": "many"}, {"symbol": "NVDA", "qty": "nan"},
        {"symbol": "NVDA", "qty": "inf"},
    ])
    def test_one_unreadable_row_refuses_the_whole_list(self, bad):
        """Never part of an account: a missing holding would look sold."""
        with pytest.raises(ValueError):
            paper.raw_positions(_sdk({"/positions": [_position("AAPL", 3), bad]}))

    def test_a_broker_error_is_passed_on(self):
        with pytest.raises(RuntimeError):
            paper.raw_positions(_sdk({"/positions": RuntimeError("down")}))


class TestAutoTraderPositions:
    def _broker(self, monkeypatch, answers):
        b = at.AlpacaPaperBroker()
        client = _sdk(answers)
        monkeypatch.setattr(b, "_client", lambda: client)
        return b

    def test_the_bot_sees_every_holding(self, monkeypatch):
        b = self._broker(monkeypatch, {"/positions": TXSE_ACCOUNT})
        assert b.positions() == {"NVDA": 49.0, "ET": 100.0, "TSLA": -5.0}

    def test_fractional_and_empty(self, monkeypatch):
        assert self._broker(monkeypatch, {"/positions": [_position("SPY", "0.25")]}).positions() == {"SPY": 0.25}
        assert self._broker(monkeypatch, {"/positions": []}).positions() == {}

    def test_an_unreadable_account_raises_so_nothing_is_decided_on_it(self, monkeypatch):
        b = self._broker(monkeypatch, {"/positions": [_position("NVDA", 49), {"symbol": "ET"}]})
        with pytest.raises(ValueError):
            b.positions()

    def test_the_close_goes_ahead_with_a_holding_on_an_unknown_exchange(self):
        """End to end, with the account read through the real adapter and the
        SDK: the bot's NVDA is closed near the bell although the account also
        holds a share on an exchange the SDK does not know."""
        from tests.test_auto_trader import FakeBroker, Q, _due, _run

        class Txse(FakeBroker):
            def positions(self):
                self._hit("positions")
                client = _sdk({"/positions": [_position(s, q, exchange="TXSE" if s == "ET" else "NASDAQ")
                                              for s, q in self._positions.items()]})
                adapter = at.AlpacaPaperBroker()
                adapter._client = lambda: client
                return adapter.positions()

        b = Txse(quotes=Q, positions={"ET": 100.0})
        _run(b)                                               # the bot buys 49 NVDA with a bracket
        assert b.positions() == {"ET": 100.0, "NVDA": 49.0}
        assert _due(b) == ["NVDA"]
        assert [(o["symbol"], o["side"], o["qty"]) for o in b.market_orders] == [("NVDA", "sell", 49.0)]
        assert b.positions() == {"ET": 100.0}                 # the hand-held share is left alone

    def test_with_the_sdk_model_that_close_would_not_happen(self):
        """The control for the test above: the same account read through the
        SDK's model raises, and maybe_flatten then closes nothing."""
        from tests.test_auto_trader import FakeBroker, Q, _due, _run

        class Model(FakeBroker):
            broken = False

            def positions(self):
                self._hit("positions")
                if not self.broken:
                    return dict(self._positions)
                client = _sdk({"/positions": [_position(s, q, exchange="TXSE" if s == "ET" else "NASDAQ")
                                              for s, q in self._positions.items()]})
                return {p.symbol: float(p.qty) for p in client.get_all_positions()}

        b = Model(quotes=Q, positions={"ET": 100.0})
        _run(b)
        b.broken = True
        assert _due(b) == [] and b.market_orders == []


class TestGetPositions:
    def test_rows_for_the_trading_page(self, monkeypatch):
        monkeypatch.setattr(paper, "_get_trading_client", lambda: _sdk({"/positions": TXSE_ACCOUNT}))
        rows = paper.get_positions()
        assert [r["symbol"] for r in rows] == ["NVDA", "ET", "TSLA"]
        nvda, tsla = rows[0], rows[2]
        assert nvda == {
            "symbol": "NVDA", "qty": 49.0, "side": "long", "entry_price": 100.0, "current_price": 101.0,
            "market_value": 4949.0, "unrealized_pnl": 49.0, "unrealized_pnl_pct": pytest.approx(1.0),
            "change_today": pytest.approx(2.02),
        }
        assert tsla["side"] == "short" and tsla["qty"] == -5.0

    def test_empty_fields_show_as_zero(self, monkeypatch):
        row = _position("NVDA", 49, current_price=None, market_value=None, unrealized_pl=None,
                        unrealized_plpc=None, change_today=None)
        monkeypatch.setattr(paper, "_get_trading_client", lambda: _sdk({"/positions": [row]}))
        got = paper.get_positions()[0]
        assert got["qty"] == 49.0 and got["entry_price"] == 100.0
        assert got["current_price"] == got["market_value"] == got["unrealized_pnl"] == got["change_today"] == 0.0

    def test_a_failed_read_is_an_empty_list(self, monkeypatch):
        monkeypatch.setattr(paper, "_get_trading_client", lambda: _sdk({"/positions": RuntimeError("down")}))
        assert paper.get_positions() == []


class TestAlwaysThePaperAccount:
    @pytest.fixture(autouse=True)
    def _keys(self, monkeypatch):
        from config.settings import settings
        monkeypatch.setattr(settings, "alpaca_api_key", "k")       # the SDK refuses to build a client with none
        monkeypatch.setattr(settings, "alpaca_secret_key", "s")

    @pytest.mark.parametrize("url", ["", "https://api.alpaca.markets", "https://paper-api.alpaca.markets", "nonsense"])
    def test_the_host_never_follows_the_setting(self, monkeypatch, url):
        from config.settings import settings
        monkeypatch.setattr(settings, "alpaca_base_url", url)
        assert paper._get_trading_client()._base_url.value == "https://paper-api.alpaca.markets"

    @pytest.mark.parametrize("url", ["", "https://api.alpaca.markets"])
    def test_the_shared_factory_does_follow_it(self, monkeypatch, url):
        """The control: with that setting the shared factory builds a LIVE
        client, which is why the order functions do not use it."""
        from config.settings import settings
        from src.data import client as data_client
        monkeypatch.setattr(settings, "alpaca_base_url", url)
        assert data_client._get_trading_client()._base_url.value == "https://api.alpaca.markets"
        assert at.AlpacaPaperBroker().is_paper() is False

    def test_every_order_function_uses_it(self, monkeypatch):
        used = []

        class Client:
            def submit_order(self, req):
                used.append("submit")
                raise RuntimeError("stop here")

            def close_position(self, symbol):
                used.append("close")

            def cancel_order_by_id(self, order_id):
                used.append("cancel")

            def get_orders(self, req):
                used.append("orders")
                return []

            def get_account(self):
                used.append("account")
                raise RuntimeError("stop here")

            def get(self, path, data=None):
                used.append("positions")
                return []

        monkeypatch.setattr(paper, "_get_trading_client", lambda: Client())
        paper.place_order("NVDA", 1, "buy")
        paper.close_position("NVDA")
        paper.cancel_order("o1")
        paper.get_orders()
        paper.get_account_info()
        paper.get_positions()
        order_tools.build_bracket_order("NVDA", 1, 100.0, 99.0, 102.0)
        assert used == ["submit", "close", "cancel", "orders", "account", "positions", "submit"]

    def test_the_module_does_not_import_the_shared_factory(self):
        import inspect
        for module in (paper, order_tools):
            assert "src.data.client import _get_trading_client" not in inspect.getsource(module)


class _Orders:
    """Records what is submitted and answers like Alpaca."""

    def __init__(self):
        self.requests = []

    def submit_order(self, req):
        from alpaca.trading.models import Order
        self.requests.append(req)
        return Order.model_validate(_order(symbol=req.symbol, side=req.side.value, status="accepted"))


class TestPlaceOrder:
    def _client(self, monkeypatch):
        client = _Orders()
        monkeypatch.setattr(paper, "_get_trading_client", lambda: client)
        return client

    @pytest.mark.parametrize("side, expected", [("buy", "buy"), ("sell", "sell"), ("BUY", "buy"), (" Sell ", "sell")])
    def test_sides(self, monkeypatch, side, expected):
        client = self._client(monkeypatch)
        out = paper.place_order("nvda", 3, side)
        assert "error" not in out and out["symbol"] == "NVDA" and out["status"] == "accepted"
        req = client.requests[0]
        assert req.side.value == expected and req.symbol == "NVDA" and float(req.qty) == 3.0
        assert type(req).__name__ == "MarketOrderRequest" and req.time_in_force.value == "day"

    @pytest.mark.parametrize("side", ["long", "short", "", None, "buyy", "b", "sell-short", 1])
    def test_an_unknown_side_is_refused_not_sold(self, monkeypatch, side):
        """Anything but an exact "buy" used to be sent as a SELL."""
        client = self._client(monkeypatch)
        out = paper.place_order("NVDA", 3, side)
        assert out == {"error": "side must be buy or sell", "invalid": True}
        assert client.requests == []

    @pytest.mark.parametrize("tif, expected", [("day", "day"), ("gtc", "gtc"), ("GTC", "gtc"), (" Day", "day")])
    def test_time_in_force(self, monkeypatch, tif, expected):
        client = self._client(monkeypatch)
        paper.place_order("NVDA", 3, "buy", time_in_force=tif)
        assert client.requests[0].time_in_force.value == expected

    @pytest.mark.parametrize("tif", ["ioc", "", None, "forever", "opg"])
    def test_an_unknown_time_in_force_is_refused_not_made_good_till_cancelled(self, monkeypatch, tif):
        client = self._client(monkeypatch)
        out = paper.place_order("NVDA", 3, "buy", time_in_force=tif)
        assert out["invalid"] is True and "time_in_force" in out["error"] and client.requests == []

    @pytest.mark.parametrize("qty", [0, -1, float("nan"), float("inf"), None, "ten"])
    def test_a_quantity_that_is_not_a_positive_number_is_refused(self, monkeypatch, qty):
        client = self._client(monkeypatch)
        out = paper.place_order("NVDA", qty, "buy")
        assert out["invalid"] is True and "qty" in out["error"] and client.requests == []

    @pytest.mark.parametrize("symbol", ["", "   ", None])
    def test_no_symbol_is_refused(self, monkeypatch, symbol):
        client = self._client(monkeypatch)
        out = paper.place_order(symbol, 1, "buy")
        assert out["invalid"] is True and client.requests == []

    def test_fractional_shares_pass(self, monkeypatch):
        client = self._client(monkeypatch)
        assert "error" not in paper.place_order("NVDA", 0.5, "buy")
        assert float(client.requests[0].qty) == 0.5

    def test_limit_and_stop_limit(self, monkeypatch):
        client = self._client(monkeypatch)
        paper.place_order("NVDA", 3, "sell", order_type="limit", limit_price=101.5)
        paper.place_order("NVDA", 3, "buy", order_type="stop_limit", limit_price=101.5, stop_price=101.0)
        limit, stop = client.requests
        assert type(limit).__name__ == "LimitOrderRequest" and float(limit.limit_price) == 101.5
        assert limit.side.value == "sell"
        assert type(stop).__name__ == "StopLimitOrderRequest" and float(stop.stop_price) == 101.0

    @pytest.mark.parametrize("kwargs", [
        {"order_type": "limit"}, {"order_type": "stop_limit", "limit_price": 5.0}, {"order_type": "trailing"},
    ])
    def test_a_type_without_its_prices_is_refused(self, monkeypatch, kwargs):
        client = self._client(monkeypatch)
        out = paper.place_order("NVDA", 3, "buy", **kwargs)
        assert out["invalid"] is True and client.requests == []

    def test_a_refusal_by_the_broker_is_an_error_but_not_an_invalid_request(self, monkeypatch):
        class Refusing:
            def submit_order(self, req):
                raise RuntimeError("insufficient buying power")

        monkeypatch.setattr(paper, "_get_trading_client", lambda: Refusing())
        assert paper.place_order("NVDA", 3, "buy") == {"error": "insufficient buying power"}


class TestGetOrders:
    def _client(self, monkeypatch, rows, calls):
        client = _sdk({"/orders": rows}, calls)
        monkeypatch.setattr(paper, "_get_trading_client", lambda: client)

    def test_the_open_orders_are_listed(self, monkeypatch):
        """This list was always empty: the SDK was handed a dict."""
        calls = []
        self._client(monkeypatch, [_order(), _order(id="71e69015-8549-4bfd-b9c3-01e75843f47d", symbol="NVDA",
                                                    side="sell", type="stop", order_type="stop", limit_price=None,
                                                    stop_price="99.0", status="held")], calls)
        rows = paper.get_orders()
        assert rows[0] == {
            "order_id": "61e69015-8549-4bfd-b9c3-01e75843f47d", "symbol": "AAPL", "side": "buy", "qty": "10",
            "filled_qty": "0", "type": "limit", "status": "new", "limit_price": "187.5", "stop_price": None,
            "filled_avg_price": None, "submitted_at": "2026-12-23T15:38:01.937734+00:00", "filled_at": None,
        }
        assert (rows[1]["symbol"], rows[1]["side"], rows[1]["type"], rows[1]["stop_price"]) == ("NVDA", "sell", "stop", "99.0")
        path, params = calls[0]
        assert path == "/orders" and params["status"].value == "open" and params["limit"] == 20

    @pytest.mark.parametrize("status, sent", [("open", "open"), ("closed", "closed"), ("all", "all"), ("OPEN", "open"), (" All ", "all")])
    def test_each_status_reaches_alpaca(self, monkeypatch, status, sent):
        calls = []
        self._client(monkeypatch, [], calls)
        assert paper.get_orders(status=status, limit=7) == []
        assert calls[0][1]["status"].value == sent and calls[0][1]["limit"] == 7

    @pytest.mark.parametrize("status", ["", None, "filled", "open,closed", "*"])
    def test_an_unknown_status_is_refused(self, monkeypatch, status):
        calls = []
        self._client(monkeypatch, [], calls)
        with pytest.raises(ValueError):
            paper.get_orders(status=status)
        assert calls == []

    def test_a_filled_order_and_one_sized_in_dollars(self, monkeypatch):
        calls = []
        self._client(monkeypatch, [
            _order(status="filled", filled_qty="10", filled_avg_price="187.4", filled_at="2026-12-23T15:39:00Z"),
            _order(id="81e69015-8549-4bfd-b9c3-01e75843f47d", qty=None, notional="500", type="market",
                   order_type="market", limit_price=None),
        ], calls)
        filled, dollars = paper.get_orders(status="all")
        assert filled["filled_qty"] == "10" and filled["filled_avg_price"] == "187.4"
        assert filled["filled_at"] == "2026-12-23T15:39:00+00:00"
        assert dollars["qty"] == "" and dollars["limit_price"] is None

    def test_a_failed_read_is_an_empty_list(self, monkeypatch):
        calls = []
        self._client(monkeypatch, RuntimeError("down"), calls)
        assert paper.get_orders() == []


ACCOUNT = {
    "id": "e6fe16f3-64a4-4921-8928-cadf02f92f98", "account_number": "PA1234", "status": "ACTIVE",
    "crypto_status": "ACTIVE", "currency": "USD", "buying_power": "200000", "regt_buying_power": "200000",
    "daytrading_buying_power": "0", "non_marginable_buying_power": "100000", "cash": "90000", "accrued_fees": "0",
    "pending_transfer_in": "0", "portfolio_value": "100000", "pattern_day_trader": False, "trading_blocked": False,
    "transfers_blocked": False, "account_blocked": False, "created_at": "2024-01-01T00:00:00Z",
    "trade_suspended_by_user": False, "multiplier": "2", "shorting_enabled": True, "equity": "100000",
    "last_equity": "100000", "long_market_value": "0", "short_market_value": "0", "initial_margin": "0",
    "maintenance_margin": "0", "last_maintenance_margin": "0", "sma": "0", "daytrade_count": 0,
}


class TestRoutes:
    """The endpoints, through FastAPI, with only Alpaca's answers faked."""

    def _app(self, monkeypatch, answers=None, client=None):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from src.api.routes import router
        fake = client or _sdk(answers or {})
        monkeypatch.setattr(paper, "_get_trading_client", lambda: fake)
        app = FastAPI()
        app.include_router(router)
        return TestClient(app)

    def test_positions_with_a_txse_holding(self, monkeypatch):
        c = self._app(monkeypatch, {"/positions": TXSE_ACCOUNT})
        r = c.get("/trading/positions")
        assert r.status_code == 200 and [p["symbol"] for p in r.json()] == ["NVDA", "ET", "TSLA"]

    def test_portfolio_with_a_txse_holding(self, monkeypatch):
        c = self._app(monkeypatch, {"/positions": TXSE_ACCOUNT, "/account": ACCOUNT})
        body = c.get("/portfolio").json()
        assert "error" not in body and body["equity"] == 100000.0 and body["cash"] == 90000.0
        assert [(p["symbol"], p["qty"], p["side"]) for p in body["positions"]] == [
            ("NVDA", 49.0, "long"), ("ET", 100.0, "long"), ("TSLA", -5.0, "short")]
        assert body["positions"][0] == {
            "symbol": "NVDA", "qty": 49.0, "avg_entry": 100.0, "current_price": 101.0, "market_value": 4949.0,
            "unrealized_pl": 49.0, "unrealized_plpc": pytest.approx(1.0), "side": "long"}

    def test_risk_report_with_a_txse_holding(self, monkeypatch):
        c = self._app(monkeypatch, {"/positions": TXSE_ACCOUNT, "/account": ACCOUNT})
        body = c.get("/risk-report").json()
        assert "error" not in body and body["position_count"] == 3
        # NVDA 49 x 101, ET 100 x 101 long; TSLA 5 x 101 short
        assert body["long_exposure"] == pytest.approx(4949.0 + 10100.0)
        assert body["short_exposure"] == pytest.approx(505.0)
        assert body["total_exposure"] == pytest.approx(4949.0 + 10100.0 + 505.0)
        assert body["exposure_pct"] == pytest.approx(15.6, abs=0.05) and body["cash_pct"] == 90.0
        assert [p["symbol"] for p in body["positions"]] == ["ET", "NVDA", "TSLA"]      # largest share first
        assert body["positions"][2]["market_value"] == -505.0

    def test_a_failed_account_read_is_reported_not_raised(self, monkeypatch):
        c = self._app(monkeypatch, {"/positions": RuntimeError("down"), "/account": ACCOUNT})
        assert c.get("/portfolio").json()["positions"] == [] and "error" in c.get("/portfolio").json()
        assert c.get("/risk-report").json()["position_count"] == 0

    def test_an_unreadable_broker_is_a_502_on_the_trading_page_endpoints(self, monkeypatch):
        """They answered 200 with [] and {}: the page said "No open positions."
        and drew "$NaN" tiles."""
        c = self._app(monkeypatch, {"/positions": RuntimeError("down"), "/account": RuntimeError("down"),
                                    "/orders": RuntimeError("down")})
        for path in ("/trading/positions", "/trading/account", "/trading/orders"):
            r = c.get(path)
            assert r.status_code == 502 and "could not be read" in r.json()["detail"], path
            assert "down" not in r.text                               # the broker's own error text stays in the log

    def test_a_readable_broker_with_nothing_open_is_still_an_empty_list(self, monkeypatch):
        c = self._app(monkeypatch, {"/positions": [], "/account": ACCOUNT, "/orders": []})
        assert c.get("/trading/positions").json() == [] and c.get("/trading/orders").json() == []
        account = c.get("/trading/account")
        assert account.status_code == 200 and account.json()["equity"] == 100000.0

    def test_the_other_callers_still_get_the_forgiving_answer(self, monkeypatch):
        """Portfolio analytics, tax lots and the reports read through these and handle "nothing"."""
        self._app(monkeypatch, {"/positions": RuntimeError("down"), "/account": RuntimeError("down"),
                                "/orders": RuntimeError("down")})
        assert paper.get_positions() == [] and paper.get_account_info() == {} and paper.get_orders() == []
        for read in (paper.get_positions, paper.get_account_info, paper.get_orders):
            with pytest.raises(Exception):
                read(strict=True)

    def test_open_orders(self, monkeypatch):
        c = self._app(monkeypatch, {"/orders": [_order()]})
        r = c.get("/trading/orders")
        assert r.status_code == 200 and [o["symbol"] for o in r.json()] == ["AAPL"]
        assert c.get("/trading/orders", params={"status": "all"}).status_code == 200

    @pytest.mark.parametrize("status", ["filled", "OPEN", "open,closed", ""])
    def test_an_unknown_order_status_is_a_422(self, monkeypatch, status):
        c = self._app(monkeypatch, {"/orders": [_order()]})
        assert c.get("/trading/orders", params={"status": status}).status_code == 422

    def test_a_placed_order_answers_200(self, monkeypatch):
        client = _Orders()
        c = self._app(monkeypatch, client=client)
        r = c.post("/trading/order", json={"symbol": "nvda", "qty": 2, "side": "buy"})
        assert r.status_code == 200 and r.json()["symbol"] == "NVDA" and len(client.requests) == 1

    @pytest.mark.parametrize("body, word", [
        ({"symbol": "NVDA", "qty": 2, "side": "long"}, "side"),
        ({"symbol": "NVDA", "qty": 2, "side": "buy", "time_in_force": "ioc"}, "time_in_force"),
        ({"symbol": "NVDA", "qty": 0, "side": "buy"}, "qty"),
        ({"symbol": "NVDA", "qty": 2, "side": "buy", "order_type": "limit"}, "Invalid order type"),
    ])
    def test_a_wrong_request_is_a_400_and_nothing_is_sent(self, monkeypatch, body, word):
        client = _Orders()
        c = self._app(monkeypatch, client=client)
        r = c.post("/trading/order", json=body)
        assert r.status_code == 400 and word in r.json()["detail"] and client.requests == []

    def test_a_refused_order_close_or_cancel_is_a_502_with_the_reason(self, monkeypatch):
        """These answered 200, so the page showed nothing."""
        class Refusing:
            def submit_order(self, req):
                raise RuntimeError("insufficient buying power")

            def close_position(self, symbol):
                raise RuntimeError("insufficient qty available for order (requested: 49, available: 0)")

            def cancel_order_by_id(self, order_id):
                raise RuntimeError("order is not cancelable")

        c = self._app(monkeypatch, client=Refusing())
        r = c.post("/trading/order", json={"symbol": "NVDA", "qty": 2, "side": "buy"})
        assert r.status_code == 502 and r.json()["detail"] == "insufficient buying power"
        r = c.post("/trading/close/NVDA")
        assert r.status_code == 502 and "insufficient qty" in r.json()["detail"]
        r = c.post("/trading/cancel/o1")
        assert r.status_code == 502 and r.json()["detail"] == "order is not cancelable"
        r = c.post("/trading/bracket-order", params={"symbol": "NVDA", "qty": 1, "entry": 100, "stop_loss": 99, "take_profit": 102})
        assert r.status_code == 502

    def test_a_close_and_a_cancel_that_work_answer_200(self, monkeypatch):
        class Fine:
            def close_position(self, symbol):
                return None

            def cancel_order_by_id(self, order_id):
                return None

        c = self._app(monkeypatch, client=Fine())
        assert c.post("/trading/close/nvda").json() == {"status": "closed", "symbol": "NVDA"}
        assert c.post("/trading/cancel/o1").json() == {"status": "cancelled", "order_id": "o1"}


class TestTradeRoute:
    """POST /trade (whole shares, market): the same rules as /trading/order."""

    def _app(self, monkeypatch, client):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from src.api.routes import router
        monkeypatch.setattr(paper, "_get_trading_client", lambda: client)
        app = FastAPI()
        app.include_router(router)
        return TestClient(app)

    @pytest.mark.parametrize("side, sent", [("BUY", "buy"), ("SELL", "sell"), ("buy", "buy"), ("sell", "sell")])
    def test_a_placed_order(self, monkeypatch, side, sent):
        client = _Orders()
        c = self._app(monkeypatch, client)
        r = c.post("/trade", params={"symbol": "nvda", "qty": 3, "side": side})
        assert r.status_code == 200
        assert r.json() == {"status": "submitted", "order_id": "61e69015-8549-4bfd-b9c3-01e75843f47d", "symbol": "NVDA"}
        req = client.requests[0]
        assert req.side.value == sent and float(req.qty) == 3.0 and type(req).__name__ == "MarketOrderRequest"

    @pytest.mark.parametrize("side", ["long", "short", "SELL SHORT", "x", "B"])
    def test_an_unknown_side_is_refused_not_sold(self, monkeypatch, side):
        """Anything but BUY used to be sent as a SELL."""
        client = _Orders()
        c = self._app(monkeypatch, client)
        r = c.post("/trade", params={"symbol": "NVDA", "qty": 3, "side": side})
        assert r.status_code == 400 and "side" in r.json()["detail"] and client.requests == []

    @pytest.mark.parametrize("qty", ["0", "-2", "1.5", "nan", "many"])
    def test_whole_positive_share_counts_only(self, monkeypatch, qty):
        client = _Orders()
        c = self._app(monkeypatch, client)
        assert c.post("/trade", params={"symbol": "NVDA", "qty": qty, "side": "BUY"}).status_code == 422
        assert client.requests == []

    def test_a_refused_order_is_a_502_with_the_reason(self, monkeypatch):
        class Refusing:
            def submit_order(self, req):
                raise RuntimeError("insufficient buying power")

        c = self._app(monkeypatch, Refusing())
        r = c.post("/trade", params={"symbol": "NVDA", "qty": 3, "side": "BUY"})
        assert r.status_code == 502 and r.json()["detail"] == "insufficient buying power"

    def test_it_is_always_the_paper_account(self, monkeypatch):
        from config.settings import settings
        monkeypatch.setattr(settings, "alpaca_base_url", "https://api.alpaca.markets")
        used = []
        c = self._app(monkeypatch, _Orders())
        monkeypatch.setattr(paper, "_get_trading_client", lambda: used.append("paper") or _Orders())
        assert c.post("/trade", params={"symbol": "NVDA", "qty": 1, "side": "BUY"}).status_code == 200
        assert used == ["paper"]
