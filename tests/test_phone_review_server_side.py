"""Three server-side causes found by the phone review.

* The Ichimoku card always showed a cloud of no width: 100 calendar days are
  about 70 bars, Senkou B needs 78, and max()/min() of a number and a
  missing value give the number (src/scanner/market_data.py).
* Closing a journal trade that is not there (or with the journal unreadable)
  answered 200 {"status": "error"}: the web and the phone closed the dialog,
  and a trade that was still open read as closed.
* A second "Send test push" within half an hour is held back as a repeat and
  was answered "error" with no reason.
No network.
"""

import json

import numpy as np
import pandas as pd
import pytest

from src.api import routes
from src.data import redis_store
from src.scanner import market_data


def bars(n, seed=7):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(end="2026-12-23", periods=n, tz="UTC") + pd.Timedelta(hours=5)
    close = 50 * np.cumprod(1 + rng.normal(0.0005, 0.02, n))
    return pd.DataFrame({"open": close, "high": close * 1.02, "low": close * 0.98, "close": close,
                         "volume": 1_000_000}, index=idx)


class TestIchimoku:
    @pytest.fixture
    def feed(self, monkeypatch):
        asked = []

        def get_bars(symbol, days=200, **kw):
            asked.append(days)
            n = int(days * 5 / 7) - 3                      # the bars that many calendar days hold
            return bars(n)

        monkeypatch.setattr(market_data.alpaca_client, "get_bars", get_bars)
        return asked

    def test_enough_days_are_asked_for_both_spans(self, feed):
        got = market_data.calculate_ichimoku("AAA")
        assert feed == [market_data.ICHIMOKU_DAYS] and int(feed[0] * 5 / 7) - 3 >= market_data.ICHIMOKU_MIN_BARS
        assert "error" not in got, got
        assert got["senkou_a"] is not None and got["senkou_b"] is not None

    def test_the_cloud_has_both_edges(self, feed):
        got = market_data.calculate_ichimoku("AAA")
        assert got["cloud_top"] == max(got["senkou_a"], got["senkou_b"])
        assert got["cloud_bottom"] == min(got["senkou_a"], got["senkou_b"])
        assert got["cloud_top"] > got["cloud_bottom"]                   # it was a cloud of no width on every stock

    def test_the_signal_is_judged_against_the_whole_cloud(self, monkeypatch):
        """A price between the two spans is "in the cloud": that answer could never be given."""
        n = 120
        frame = bars(n)
        frame["high"], frame["low"] = 110.0, 90.0                       # flat ranges: every span is 100
        # At the last bar the spans are those of bar 93: Senkou A looks at bars 68 to 93,
        # Senkou B at bars 42 to 93. A high in bars 42 to 67 lifts Senkou B only.
        frame.iloc[42:68, frame.columns.get_loc("high")] = 150.0
        frame["close"] = 105.0                                           # above Senkou A (100), under Senkou B
        monkeypatch.setattr(market_data.alpaca_client, "get_bars", lambda s, days=200, **kw: frame)
        got = market_data.calculate_ichimoku("AAA")
        assert got["senkou_b"] > got["current"] > got["senkou_a"], got
        assert got["signal"] == "in_cloud"

    @pytest.mark.parametrize("n", [0, 51, 70, 77])
    def test_too_few_bars_is_an_error_not_half_a_cloud(self, monkeypatch, n):
        monkeypatch.setattr(market_data.alpaca_client, "get_bars", lambda s, days=200, **kw: bars(n) if n else None)
        assert market_data.calculate_ichimoku("AAA") == {"symbol": "AAA", "error": "Insufficient data"}

    def test_a_gap_in_the_data_is_an_error_too(self, monkeypatch):
        frame = bars(120)
        frame.iloc[60, frame.columns.get_loc("high")] = np.nan          # a missing value inside Senkou B's 52 bars (42 to 93)
        monkeypatch.setattr(market_data.alpaca_client, "get_bars", lambda s, days=200, **kw: frame)
        assert market_data.calculate_ichimoku("AAA") == {"symbol": "AAA", "error": "Insufficient data"}


class Store:
    def __init__(self, trades=None):
        self.data = {} if trades is None else {redis_store._TRADES_KEY: json.dumps(trades)}
        self.fail_gets = False

    def get(self, key):
        if self.fail_gets:
            raise ConnectionError("redis down")
        return self.data.get(key)

    def set(self, key, value, **kw):
        self.data[key] = value
        return True


OPEN = {"id": "t1", "symbol": "AAPL", "side": "buy", "shares": 10, "entry_price": 150.0, "status": "open"}


@pytest.fixture
def api(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    store = Store([dict(OPEN)])
    monkeypatch.setattr(redis_store, "_get_redis", lambda: store)
    app = FastAPI()
    app.include_router(routes.router)
    return TestClient(app), store


class TestClosingATrade:
    def test_a_trade_that_is_there_is_closed(self, api):
        client, store = api
        r = client.post("/journal/trades/t1/close", params={"exit_price": "152.5"})
        assert r.status_code == 200 and r.json() == {"status": "closed", "pnl": 25.0}
        assert json.loads(store.data[redis_store._TRADES_KEY])[0]["status"] == "closed"

    def test_a_trade_that_is_not_there_is_a_404(self, api):
        """It answered 200, so the dialog closed and the trade read as closed."""
        client, store = api
        r = client.post("/journal/trades/nope/close", params={"exit_price": "152.5"})
        assert r.status_code == 404 and "not found" in r.json()["detail"].lower()
        assert json.loads(store.data[redis_store._TRADES_KEY]) == [OPEN]

    def test_a_journal_that_cannot_be_read_is_a_503_not_not_found(self, api):
        client, store = api
        store.fail_gets = True
        r = client.post("/journal/trades/t1/close", params={"exit_price": "152.5"})
        assert r.status_code == 503

    def test_an_empty_journal_is_a_404(self, api):
        client, store = api
        store.data.clear()
        assert client.post("/journal/trades/t1/close", params={"exit_price": "1"}).status_code == 404

    def test_an_entry_that_is_not_a_trade_does_not_block_the_close(self, api):
        """A corrupt entry ahead of the trade made every close answer 503."""
        client, store = api
        store.data[redis_store._TRADES_KEY] = json.dumps([5, dict(OPEN), "junk"])
        r = client.post("/journal/trades/t1/close", params={"exit_price": "152.5"})
        assert r.status_code == 200 and r.json()["status"] == "closed"
        kept = json.loads(store.data[redis_store._TRADES_KEY])
        assert kept[0] == 5 and kept[2] == "junk" and kept[1]["status"] == "closed"

    def test_nor_a_delete(self, api):
        client, store = api
        store.data[redis_store._TRADES_KEY] = json.dumps([5, dict(OPEN), "junk"])
        assert client.delete("/journal/trades/t1").status_code == 200
        assert json.loads(store.data[redis_store._TRADES_KEY]) == [5, "junk"]

    def test_no_store_at_all_is_a_503(self, api, monkeypatch):
        client, _ = api
        monkeypatch.setattr(redis_store, "_get_redis", lambda: None)
        assert client.post("/journal/trades/t1/close", params={"exit_price": "1"}).status_code == 503


class TestTheTestPush:
    @pytest.fixture
    def push(self, api, monkeypatch):
        client, _ = api
        from src.notifications import dispatcher
        monkeypatch.setattr(redis_store, "get_push_tokens", lambda: {"ExponentPushToken[aaaaaaaaaaaaaaaaaaaaaa]": {}})
        sent = {"ok": True}
        monkeypatch.setattr(dispatcher, "send_expo_push", lambda tokens, signals: sent["ok"])
        return client, sent

    def test_sent_says_sent_and_gives_no_reason(self, push):
        client, _ = push
        got = client.post("/mobile/test-push").json()
        assert got == {"status": "sent", "token_count": 1}

    def test_not_sent_says_why_it_may_not_have_been(self, push):
        client, sent = push
        sent["ok"] = False
        got = client.post("/mobile/test-push").json()
        assert got["status"] == "error" and got["token_count"] == 1
        assert "30 minutes" in got["message"]
