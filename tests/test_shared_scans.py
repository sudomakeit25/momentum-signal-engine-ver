"""Endpoints the web polls from every page no longer recompute the whole
universe for each caller (src/api/routes: /scan, /signals, /breadth).

* /scan: the ticker bar (top 100, until 2026-12-29: tests/test_price_strip.py),
  the heatmap and watchlist (76) and the performance page (50) each had their
  own cache entry and their own full scan every two minutes, for the same
  ranking. The daily loop makes that ranking too, every ten minutes: they get
  that one, now that no strip keeps a scan of their own warm for them.
* /signals (polled each minute) and /breadth (every 30 seconds) had no cache.
No network.
"""

import numpy as np
import pandas as pd
import pytest

from src.api import routes
from src.data.models import ScanResult


def result(symbol, score):
    return ScanResult(symbol=symbol, price=10.0, change_pct=1.0, volume=1, avg_volume=1, relative_strength=1.0,
                      score=score, signals=[], setup_types=[])


def daily(n=120, drift=0.002):
    idx = pd.bdate_range(end="2026-12-23", periods=n, tz="UTC") + pd.Timedelta(hours=5)
    close = 50 * (1 + drift) ** np.arange(n)
    return pd.DataFrame({"open": close, "high": close * 1.01, "low": close * 0.99, "close": close,
                         "volume": 1_000_000}, index=idx)


@pytest.fixture
def api(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    world = {"scans": [], "bar_fetches": 0, "bars": {f"S{n:03d}": daily(drift=0.001 * (n % 5 - 2)) for n in range(30)}}

    def scan_universe(symbols, top_n=20, min_price=0, max_price=0, min_volume=0, return_bars=False):
        world["scans"].append((top_n, min_price, max_price, min_volume))
        ranked = [result(f"S{n:03d}", 100 - n) for n in range(100)][:top_n]
        return (ranked, {}) if return_bars else ranked

    def multi(symbols, days=200, **kw):
        world["bar_fetches"] += 1
        return dict(world["bars"])

    monkeypatch.setattr(routes, "scan_universe", scan_universe)
    monkeypatch.setattr(routes, "get_default_universe", lambda: ["LOOP", *(f"{kind}{n:03d}" for kind in "LS" for n in range(120))])
    monkeypatch.setattr(routes.client, "get_multi_bars", multi)
    monkeypatch.setattr(routes, "_scan_cache", {})
    app = FastAPI()
    app.include_router(routes.router)
    return TestClient(app), world


def symbols(rows):
    return [r["symbol"] for r in rows]


class TestScan:
    def test_callers_that_differ_only_in_how_many_share_one_scan(self, api):
        client, world = api
        hundred = client.get("/scan", params={"top": 100}).json()          # the most a caller may ask for
        seventy_six = client.get("/scan", params={"top": 76}).json()       # the heatmap and the watchlist
        fifty = client.get("/scan", params={"top": 50}).json()             # the performance page
        assert len(world["scans"]) == 1 and world["scans"][0][0] == 100
        assert (len(hundred), len(seventy_six), len(fifty)) == (100, 76, 50)
        assert symbols(seventy_six) == symbols(hundred)[:76] and symbols(fifty) == symbols(hundred)[:50]

    def test_a_smaller_request_first_still_scans_for_all_of_them(self, api):
        client, world = api
        assert len(client.get("/scan", params={"top": 5}).json()) == 5
        assert len(client.get("/scan", params={"top": 100}).json()) == 100
        assert world["scans"] == [(100, 5.0, 10000.0, 500000)]

    def test_other_filters_are_another_scan(self, api):
        client, world = api
        client.get("/scan", params={"top": 50})
        client.get("/scan", params={"top": 50, "min_price": 20})
        assert len(world["scans"]) == 2 and world["scans"][1][1] == 20.0

    def test_the_scanner_pages_own_request_is_left_as_it_was(self, api):
        """It shares its slot with the daily loop: read and written under the same key, at its own size."""
        client, world = api
        params = {"top": 20, "min_price": 5, "max_price": 500, "min_volume": 500000}
        rows = client.get("/scan", params=params).json()
        assert world["scans"] == [(20, 5.0, 500.0, 500000)] and len(rows) == 20
        assert routes._LEGACY_SCAN_KEY in routes._scan_cache and len(routes._scan_cache[routes._LEGACY_SCAN_KEY][1]) == 20
        client.get("/scan", params=params)
        assert len(world["scans"]) == 1

    def test_the_loops_slot_is_served_whole(self, api):
        import time
        client, _ = api
        routes._scan_cache[routes._LEGACY_SCAN_KEY] = (time.time(), [result("LOOP", 99)])
        rows = client.get("/scan", params={"top": 20, "min_price": 5, "max_price": 500, "min_volume": 500000}).json()
        assert symbols(rows) == ["LOOP"]

    @pytest.mark.parametrize("minutes, served", [(0, True), (14, True), (15, False), (600, False)])
    def test_the_loops_ranking_is_served_while_it_is_no_older_than_the_bars_of_an_own_scan(self, api, minutes, served):
        import time
        client, world = api
        routes._scan_cache["scan_full"] = (time.time() - 60 * minutes, [result(f"L{n:03d}", 150 - n) for n in range(120)])
        for top in (100, 76, 50, 5):
            rows = client.get("/scan", params={"top": top}).json()
            assert symbols(rows) == [f"{'L' if served else 'S'}{n:03d}" for n in range(top)]
        assert len(world["scans"]) == (0 if served else 1)
        assert len(routes._scan_cache["scan_full"][1]) == 120           # the intraday scan takes its stocks from it

    def test_of_the_loops_ranking_it_serves_the_stocks_of_its_own_list(self, api):
        """The loop scans the watchlist as well: with a stock on it the pages changed from one list to the other and back."""
        import time
        client, world = api
        ranking = [result("CLSK", 150), result("L001", 140), result("HOOD", 130), result("L002", 120)]
        routes._scan_cache["scan_full"] = (time.time(), ranking)
        assert symbols(client.get("/scan", params={"top": 2}).json()) == ["L001", "L002"] and world["scans"] == []
        assert routes._scan_cache["scan_full"][1] is ranking and len(ranking) == 4
        routes._scan_cache["scan_full"] = (time.time(), [result("CLSK", 150)])
        assert symbols(client.get("/scan", params={"top": 2}).json()) == ["S000", "S001"]

    def test_the_loops_ranking_is_not_served_for_other_limits_or_when_it_is_empty(self, api):
        import time
        client, world = api
        routes._scan_cache["scan_full"] = (time.time(), [result("LOOP", 99)])
        for other in ({"min_price": 20}, {"max_price": 500}, {"min_volume": 1_000_000}, {"top": 20, "max_price": 500}):
            assert "LOOP" not in symbols(client.get("/scan", params={"top": 50, **other}).json()), other
        routes._scan_cache["scan_full"] = (time.time(), [])             # a cycle that got no bars
        assert len(client.get("/scan", params={"top": 50}).json()) == 50 and len(world["scans"]) == 5

    def test_a_shared_scan_does_not_touch_the_loops_slot(self, api):
        client, _ = api
        client.get("/scan", params={"top": 100})
        assert routes._LEGACY_SCAN_KEY not in routes._scan_cache


class TestSignals:
    def test_one_pass_over_the_universe_serves_every_caller(self, api):
        client, world = api
        fifty = client.get("/signals", params={"top": 50}).json()
        ten = client.get("/signals", params={"top": 10}).json()
        assert world["bar_fetches"] == 1
        assert ten == fifty[:10]

    def test_an_empty_answer_from_a_failed_fetch_is_not_kept(self, api, monkeypatch):
        client, world = api
        full = world["bars"]
        world["bars"] = {}
        assert client.get("/signals").json() == []
        world["bars"] = full
        client.get("/signals")
        assert world["bar_fetches"] == 2


class TestBreadth:
    def test_it_is_kept_between_polls(self, api):
        client, world = api
        first = client.get("/breadth").json()
        assert first["total"] == 30 and client.get("/breadth").json() == first
        assert world["bar_fetches"] == 1

    def test_an_empty_answer_is_not_kept(self, api):
        client, world = api
        full = world["bars"]
        world["bars"] = {}
        assert client.get("/breadth").json()["total"] == 0
        world["bars"] = full
        assert client.get("/breadth").json()["total"] == 30

    def test_the_counts_are_what_they_were(self, api):
        client, world = api
        got = client.get("/breadth").json()
        assert got["bullish"] + got["bearish"] + got["neutral"] == got["total"] == 30
        assert got["bullish"] == 12 and got["bearish"] == 12              # rising and falling drifts, six of each kind twice
        assert got["bullish_pct"] == 40.0
