"""The ten prices at the top of every page (src/scanner/price_strip.py).

They were picked out of a ranking of the whole universe, which the open pages
had made anew every two minutes, and a symbol that was not in it was missing:
QQQ, MSFT, NVDA and both coins on 2026-12-29. No network.
"""

from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import routes
from src.data import client
from src.scanner import price_strip as ps

TEN = ["SPY", "QQQ", "AAPL", "MSFT", "NVDA", "TSLA", "AMZN", "META", "BTC/USD", "ETH/USD"]


def bars(*closes):
    index = pd.bdate_range(end="2026-12-29", periods=len(closes), tz="UTC") + pd.Timedelta(hours=5)
    return pd.DataFrame({"open": closes, "high": closes, "low": closes, "close": closes, "volume": 1_000_000}, index=index)


@pytest.fixture
def feed(monkeypatch):
    feed = {"asked": [], "minute": 0, "bars": {s: bars(100.0, 100.0 + n) for n, s in enumerate(TEN)}, "failing": set()}

    def get_multi_bars(symbols, **kw):
        feed["asked"].append((list(symbols), kw))
        if feed["failing"] & set(symbols):
            raise TimeoutError("no answer")
        return {s: feed["bars"][s] for s in reversed(symbols) if s in feed["bars"]}
    monkeypatch.setattr(client, "get_multi_bars", get_multi_bars)
    monkeypatch.setattr(ps, "_last", {})
    monkeypatch.setattr(ps.time, "time", lambda: 1_000_000.0 + 60 * feed["minute"])
    monkeypatch.setattr(routes, "scan_universe", lambda *a, **k: pytest.fail("the whole universe was ranked for the strip"))
    app = FastAPI()
    app.include_router(routes.router)
    feed["get"] = lambda: TestClient(app).get("/market/strip")
    return feed


def test_all_ten_in_their_order_from_two_requests(feed):
    got = feed["get"]()
    assert got.status_code == 200
    assert got.json() == [{"symbol": s, "price": 100.0 + n, "change_pct": float(n)} for n, s in enumerate(TEN)]
    assert [symbols for symbols, _ in feed["asked"]] == [TEN[:8], TEN[8:]]
    for _, kw in feed["asked"]:
        assert kw["days"] <= 15 and 30 <= kw["max_age"] < 60        # a few bars, and new ones for a page that asks once a minute


def test_there_are_two_closes_also_after_a_long_weekend(feed):
    """On a Tuesday before the open, the Monday a holiday (January 18, 2027), the last two are Friday's and Thursday's."""
    feed["get"]()
    for _, kw in feed["asked"]:
        assert date(2027, 1, 19) - timedelta(days=kw["days"]) < date(2027, 1, 14)


def test_a_price_that_cannot_be_read_stays_for_a_quarter_of_an_hour(feed):
    """When only the stocks failed, an open page went from ten prices to the two coins and back."""
    ten = feed["get"]().json()
    del feed["bars"]["MSFT"]                                            # an answer without one of them
    assert feed["get"]().json() == ten
    feed["bars"]["MSFT"] = bars(100.0, 103.0)
    feed["failing"], feed["bars"]["ETH/USD"] = {"SPY"}, bars(100.0, 150.0)
    feed["minute"] = 14
    eth = {"symbol": "ETH/USD", "price": 150.0, "change_pct": 50.0}
    assert feed["get"]().json() == ten[:9] + [eth]                      # what can be read is new
    feed["minute"] = 15
    assert feed["get"]().json() == [ten[8], eth]
    feed["failing"] = {"SPY", "BTC/USD"}
    feed["minute"] = 29
    assert feed["get"]().json() == [ten[8], eth]
    feed["minute"] = 30
    assert feed["get"]().status_code == 503                             # the pages keep what they have
    feed["failing"] = set()
    assert feed["get"]().json() == ten[:9] + [eth]


def test_one_without_prices_is_left_out(feed):
    del feed["bars"]["MSFT"]
    feed["bars"].update(QQQ=bars(5.0), NVDA=bars(), TSLA=None, AMZN=bars(100.0, float("nan")), META=bars(0.0, 5.0))
    assert [r["symbol"] for r in feed["get"]().json()] == ["SPY", "AAPL", "BTC/USD", "ETH/USD"]
    feed["bars"].update({s: bars(100.0, 101.0) for s in TEN})
    assert [r["symbol"] for r in feed["get"]().json()] == TEN           # back in their places


@pytest.mark.parametrize("failing, shown", [("AAPL", TEN[8:]), ("ETH/USD", TEN[:8])])
def test_when_the_stocks_or_the_coins_fail_the_others_are_shown(feed, failing, shown, mse_logs):
    feed["failing"] = {failing}
    assert [r["symbol"] for r in feed["get"]().json()] == shown
    assert "Price strip" in mse_logs.text and "no answer" in mse_logs.text


def test_with_no_price_at_all_it_is_an_error(feed):
    """So that an open page keeps the prices it has."""
    feed["failing"] = {"SPY", "BTC/USD"}
    assert feed["get"]().status_code == 503
    feed["failing"], feed["bars"] = set(), {}
    assert feed["get"]().status_code == 503


@pytest.mark.parametrize("closes, price, change", [
    ((90.0, 100.0, 103.0), 103.0, 3.0), ((100.0, 97.0), 97.0, -3.0), ((3.0, 2.0), 2.0, -33.33), ((50.0, 50.0), 50.0, 0.0), ((0.0, 4.0, 5.0), 5.0, 25.0),
])
def test_a_row(closes, price, change):
    given = bars(*closes)
    wanted = {"symbol": "SPY", "price": price, "change_pct": change}
    assert ps.row("SPY", given) == ps.row("SPY", given.iloc[::-1]) == ps.row("SPY", given.sample(frac=1, random_state=4)) == wanted


def test_the_figures_are_the_scans(monkeypatch):
    """The same two numbers as on the Scanner page and as the strip had until now."""
    from src.scanner import screener
    index = pd.bdate_range(end="2026-12-29", periods=130, tz="UTC") + pd.Timedelta(hours=5)
    close = np.append(50 * 1.004 ** np.arange(129), 84.377)
    given = pd.DataFrame({"open": close, "high": close * 1.01, "low": close * 0.99, "close": close, "volume": 5_000_000}, index=index)
    monkeypatch.setattr(client, "get_bars", lambda *a, **k: given * [0.5, 0.5, 0.5, 0.5, 1])
    monkeypatch.setattr(client, "get_multi_bars", lambda symbols, **k: {"NVDA": given})
    scanned, = screener.scan_universe(["NVDA"], top_n=5, min_price=5, max_price=1000, min_volume=100)
    assert ps.row("NVDA", given) == {"symbol": "NVDA", "price": scanned.price, "change_pct": scanned.change_pct}
