"""GET /correlation: the 30-day window works on every day of the year.

`days` is calendar days. The shortest window the page offers, 30, holds 20
to 22 sessions, and the route wanted "more than 20 bars" per symbol: on the
days a month held exactly 20 the matrix came back empty, and the page said
"Enter symbols and click Compute". No network.
"""

import numpy as np
import pandas as pd
import pytest

from src.api import routes


def frame(n, seed, hour=5, end="2026-12-23"):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(end=end, periods=n, tz="UTC") + pd.Timedelta(hours=hour)
    close = 50 * np.cumprod(1 + rng.normal(0, 0.01, n))
    return pd.DataFrame({"open": close, "high": close, "low": close, "close": close, "volume": 1_000}, index=idx)


@pytest.fixture
def api(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    world = {"bars": {}}
    monkeypatch.setattr(routes.client, "get_multi_bars", lambda symbols, days=200, **kw: dict(world["bars"]))
    app = FastAPI()
    app.include_router(routes.router)
    return TestClient(app), world


@pytest.mark.parametrize("bars, listed", [(20, True), (21, True), (22, True), (15, True), (14, False), (3, False)])
def test_a_month_of_sessions_is_enough(api, bars, listed):
    client, world = api
    world["bars"] = {"AAA": frame(bars, 1), "BBB": frame(bars, 2)}
    got = client.get("/correlation", params={"symbols": "AAA,BBB", "days": 30}).json()
    assert (got["symbols"] == ["AAA", "BBB"]) is listed
    if listed:
        assert got["matrix"][0][0] == 1.0 and got["matrix"][0][1] == got["matrix"][1][0]


def test_a_symbol_with_too_little_history_is_left_out_and_the_rest_computed(api):
    client, world = api
    world["bars"] = {"AAA": frame(60, 1), "BBB": frame(60, 2), "NEW": frame(5, 3)}
    got = client.get("/correlation", params={"symbols": "AAA,BBB,NEW", "days": 90}).json()
    assert got["symbols"] == ["AAA", "BBB"]


def test_fewer_than_two_symbols_is_an_empty_matrix(api):
    client, world = api
    world["bars"] = {"AAA": frame(60, 1)}
    assert client.get("/correlation", params={"symbols": "AAA,ZZZZ", "days": 90}).json() == {"symbols": [], "matrix": []}


class TestAShortHistoryDoesNotShrinkALongWindow:
    """The matrix is worked out on the days every symbol has. With one floor
    of 15 bars for every window, a stock listed three weeks ago turned a
    one-year matrix into a 15-session one for every pair."""

    @pytest.mark.parametrize("days, floor", [(30, 15), (60, 21), (90, 32), (180, 64), (365, 130)])
    def test_the_floor_is_half_the_windows_sessions(self, days, floor):
        assert routes._correlation_floor(days) == floor

    def test_a_new_listing_is_left_out_of_a_one_year_matrix(self, api):
        client, world = api
        world["bars"] = {"AAA": frame(250, 1), "BBB": frame(250, 2), "NEW": frame(15, 3)}
        got = client.get("/correlation", params={"symbols": "AAA,BBB,NEW", "days": 365}).json()
        assert got["symbols"] == ["AAA", "BBB"] and got["sessions"] == 249

    def test_the_same_listing_is_in_a_one_month_matrix(self, api):
        client, world = api
        world["bars"] = {"AAA": frame(21, 1), "BBB": frame(21, 2), "NEW": frame(15, 3)}
        got = client.get("/correlation", params={"symbols": "AAA,BBB,NEW", "days": 30}).json()
        assert got["symbols"] == ["AAA", "BBB", "NEW"] and got["sessions"] == 14


class TestOddHistoriesAreNotA500:
    def test_histories_that_do_not_overlap(self, api):
        client, world = api
        world["bars"] = {"AAA": frame(40, 1), "OLD": frame(40, 2, end="2026-06-30")}
        r = client.get("/correlation", params={"symbols": "AAA,OLD", "days": 60})
        assert r.status_code == 200 and r.json() == {"symbols": [], "matrix": []}

    def test_a_stock_that_did_not_move_has_no_correlation(self, api):
        client, world = api
        still = frame(40, 2)
        still[["open", "high", "low", "close"]] = 10.0
        world["bars"] = {"AAA": frame(40, 1), "STILL": still}
        r = client.get("/correlation", params={"symbols": "AAA,STILL", "days": 60})
        assert r.status_code == 200
        got = r.json()
        assert got["symbols"] == ["AAA", "STILL"] and got["matrix"][0][0] == 1.0
        assert got["matrix"][0][1] is None and got["matrix"][1][0] is None and got["matrix"][1][1] is None

    def test_bars_stamped_at_different_hours_are_matched_by_day(self, api):
        """Two data sources stamp the same day at different hours: no day matched, and the answer was a 500."""
        client, world = api
        world["bars"] = {"AAA": frame(40, 1, hour=5), "BBB": frame(40, 1, hour=0)}
        r = client.get("/correlation", params={"symbols": "AAA,BBB", "days": 60})
        assert r.status_code == 200
        got = r.json()
        assert got["symbols"] == ["AAA", "BBB"] and got["sessions"] == 39 and got["matrix"][0][1] == 1.0


class TestMoreOddHistories:
    def test_a_source_with_no_zone_joins_one_with_a_zone(self, api):
        """Stock bars carry a zone; index, forex and commodity bars do not. "AAPL,^GSPC" answered HTTP 500."""
        client, world = api
        naive = frame(40, 1)
        naive.index = naive.index.tz_localize(None).normalize()
        world["bars"] = {"AAPL": frame(40, 1), "^GSPC": naive}
        r = client.get("/correlation", params={"symbols": "AAPL,^GSPC", "days": 60})
        assert r.status_code == 200
        got = r.json()
        assert got["symbols"] == ["AAPL", "^GSPC"] and got["sessions"] == 39 and got["matrix"][0][1] == 1.0

    def test_long_histories_that_barely_overlap_give_no_matrix(self, api):
        """Each passed the floor on its own bars; the matrix was then worked out on a week."""
        client, world = api
        world["bars"] = {"AAA": frame(130, 1), "OLD": frame(130, 2, end="2026-06-30")}   # they share about six days
        got = client.get("/correlation", params={"symbols": "AAA,OLD", "days": 365}).json()
        assert got == {"symbols": [], "matrix": []}

    def test_shared_sessions_at_the_floor_are_enough(self, api):
        client, world = api
        world["bars"] = {"AAA": frame(40, 1), "BBB": frame(15, 2)}
        got = client.get("/correlation", params={"symbols": "AAA,BBB", "days": 30}).json()
        assert got["symbols"] == ["AAA", "BBB"] and got["sessions"] == 14

    def test_two_bars_on_one_day_count_once_and_the_later_is_kept(self, api):
        client, world = api
        doubled = frame(40, 2)
        extra = doubled.iloc[[-1]].copy()
        extra.index = extra.index + pd.Timedelta(hours=6)          # a second bar for the last day
        extra["close"] = float(doubled["close"].iloc[-1]) * 2
        world["bars"] = {"AAA": frame(40, 1), "BBB": pd.concat([doubled, extra])}
        got = client.get("/correlation", params={"symbols": "AAA,BBB", "days": 60}).json()
        assert got["sessions"] == 39
        once = dict(world["bars"])
        kept_later = doubled.copy()
        kept_later.iloc[-1, kept_later.columns.get_loc("close")] = float(extra["close"].iloc[0])
        world["bars"] = {"AAA": frame(40, 1), "BBB": kept_later}
        assert client.get("/correlation", params={"symbols": "AAA,BBB", "days": 60}).json()["matrix"] == got["matrix"]
        assert once is not None
