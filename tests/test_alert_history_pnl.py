"""GET /alerts/history?enrich=true: P&L signed by the alert's side. The page
showed every SELL that the price fell after as a loss (AAPL SELL at $345.88,
now $342.01: -1.1% shown, +1.1% right)."""

import pandas as pd
import pytest

from src.api import routes


def test_a_sell_gains_when_the_price_falls():
    assert routes._alert_pnl("SELL", 345.88, 342.01) == (1.12, "profit")
    assert routes._alert_pnl("SELL", 342.01, 345.88) == (-1.13, "loss")


def test_a_buy_gains_when_the_price_rises():
    assert routes._alert_pnl("BUY", 352.33, 342.01) == (-2.93, "loss")
    assert routes._alert_pnl("BUY", 342.01, 352.33) == (3.02, "profit")


def test_the_two_sides_are_mirror_images():
    for entry, current in ((100.0, 95.0), (100.0, 105.0), (0.54, 0.61)):
        buy, _ = routes._alert_pnl("BUY", entry, current)
        sell, _ = routes._alert_pnl("SELL", entry, current)
        assert buy == -sell


def test_spelling_and_other_names_for_the_sides():
    assert routes._alert_pnl("sell", 100, 90) == (10.0, "profit")
    assert routes._alert_pnl(" Short ", 100, 90) == (10.0, "profit")
    assert routes._alert_pnl("long", 100, 90) == (-10.0, "loss")
    assert routes._alert_pnl("BUY", 100, 100) == (0.0, "flat")


@pytest.mark.parametrize("action,entry,current", [
    ("EXIT", 100, 90), ("CLOSE", 100, 90), ("", 100, 90), (None, 100, 90),    # not a side: no verdict
    ("SELL", 0, 90), ("SELL", None, 90), ("SELL", 100, None), ("BUY", "x", 90), ("BUY", 100, -1),
    ("SELL", float("nan"), 90), ("BUY", 100, float("inf")), ("BUY", "nan", 90),       # JSON cannot carry these
])
def test_no_verdict_without_a_side_or_a_price(action, entry, current):
    assert routes._alert_pnl(action, entry, current) == (None, None)


def test_the_endpoint(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    history = [{"symbol": "AAPL", "action": "SELL", "entry": 345.88}, {"symbol": "AAPL", "action": "BUY", "entry": 352.33},
               {"symbol": "XYZ", "action": "BUY", "entry": 10.0}, {"symbol": "AAPL", "action": "EXIT", "entry": 340.0}]
    monkeypatch.setattr(routes, "get_alert_history", lambda limit=100: [dict(a) for a in history])
    monkeypatch.setattr(routes.client, "get_multi_bars", lambda symbols, days=5: {"AAPL": pd.DataFrame({"close": [343.0, 342.01]})})
    monkeypatch.setattr(routes, "_scan_cache", {})
    app = FastAPI()
    app.include_router(routes.router)
    rows = TestClient(app).get("/alerts/history", params={"enrich": "true"}).json()
    got = [(r["action"], r["current_price"], r["pnl_pct"], r["pnl_direction"]) for r in rows]
    assert got == [("SELL", 342.01, 1.12, "profit"), ("BUY", 342.01, -2.93, "loss"),
                   ("BUY", None, None, None), ("EXIT", 342.01, None, None)]
