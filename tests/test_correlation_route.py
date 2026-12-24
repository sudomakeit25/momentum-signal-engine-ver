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


def frame(n, seed):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(end="2026-12-23", periods=n, tz="UTC") + pd.Timedelta(hours=5)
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
