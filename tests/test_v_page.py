"""The V page (src/scanner/v_page.py) and the "only V alerts" switch. No network."""

from datetime import datetime, timedelta

import pytest

from src.api import routes
from src.notifications import dispatcher
from src.scanner import intraday_patterns as ip
from src.scanner import scorecard as sc
from src.scanner import v_page

KEY = "correct-horse-battery-staple"
NOW = datetime(2026, 12, 21, 15, 0)


# ---- the setting

def test_v_only_is_kept_with_the_config():
    assert dispatcher.NotificationConfig().v_only is False
    c = dispatcher.NotificationConfig(v_only=True)
    assert c.to_dict()["v_only"] is True
    assert dispatcher.NotificationConfig.from_dict(c.to_dict()).v_only is True
    assert dispatcher.NotificationConfig.from_dict({}).v_only is False                 # saved before the switch existed


@pytest.fixture
def client(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    saved = {"cfg": dispatcher.NotificationConfig(auto_alerts_enabled=True, v_only=True)}
    monkeypatch.setattr(routes, "load_notification_config", lambda strict=False: saved["cfg"])
    monkeypatch.setattr(routes, "save_notification_config", lambda c: saved.__setitem__("cfg", c) or True)
    from config.settings import settings
    monkeypatch.setattr(settings, "settings_key", KEY)
    app = FastAPI()
    app.include_router(routes.router)
    return TestClient(app), saved


def test_saving_without_it_keeps_it(client):
    """A client from before the switch (it sends no v_only) must not turn it off."""
    c, saved = client
    r = c.post("/notifications/config", params={"auto_alerts_enabled": "true"}, headers={"X-Settings-Key": KEY})
    assert r.status_code == 200 and saved["cfg"].v_only is True
    c.post("/notifications/config", params={"auto_alerts_enabled": "true", "v_only": "false"}, headers={"X-Settings-Key": KEY})
    assert saved["cfg"].v_only is False
    c.post("/notifications/config", params={"v_only": "true"}, headers={"X-Settings-Key": KEY})
    assert saved["cfg"].v_only is True
    assert c.get("/notifications/config").json()["v_only"] is True


def test_it_needs_the_settings_key(client):
    c, saved = client
    r = c.post("/notifications/config", params={"v_only": "false"})
    assert r.status_code in (401, 403) and saved["cfg"].v_only is True


# ---- the loop

def pattern(sym, kind):
    return ip.IntradayPattern(sym, kind, "BUY", 1, 1, -5, 1, True, NOW)


def test_only_vs_pass():
    from src.main import _only_vs
    a, b, c, d = (pattern("A", "v_reversal"), pattern("B", "v_reversal_wide"), pattern("C", "breakout"),
                  pattern("D", "inverted_v"))
    assert _only_vs([a, b, c, d]) == ([a, b], [c, d])


def test_the_switch_is_read_and_off_when_unreadable(monkeypatch):
    from src import main
    monkeypatch.setattr(dispatcher, "load_config", lambda: dispatcher.NotificationConfig(v_only=True))
    assert main._v_only() is True
    monkeypatch.setattr(dispatcher, "load_config", lambda: 1 / 0)
    assert main._v_only() is False


def test_the_loop_filters_before_sending_and_holds_movers():
    import inspect
    from src import main
    loop = inspect.getsource(main._intraday_scan_loop)
    only = loop.index("new_patterns, not_v = _only_vs(new_patterns)")
    assert loop.index("new_patterns, unsent = _split_unsent(new_patterns)") < only < loop.index(
        "new_patterns, held = alert_rules.claim(new_patterns)") < loop.index(
        "result = dispatch_intraday_patterns(new_patterns)")
    assert loop.index("_score(scorecard, [") < only                       # scored first
    # movers setups: dropped before claim, so an unsent one cannot hold back a V
    # (main._movers_alerts, run for real in tests/test_movers_alerts.py)
    assert "_movers_alerts(new_setups, row_chop, v_only, delay_suffix)" in loop
    # setup watches: held, still marked seen
    watches = loop.index("if new_watches and v_only:")
    assert watches < loop.index("result = dispatch_intraday_watches(new_watches)") < loop.index(
        'f"W:{w.symbol}:{w.watch_type}" for w in mover_watches')


def test_the_daily_scan_holds_its_signals_too():
    import inspect
    from src import main
    scan = inspect.getsource(main)
    held = scan.index("if to_send and _v_only():")
    assert held < scan.index("to_send, held = alert_rules.claim(to_send)") < scan.index(
        "dispatch_results = dispatch_alerts(to_send, floor)")


# ---- the page

def rec(sym, kind, date, ts=None, **outcome):
    return {"id": f"{date}:{sym}:{kind}:up", "date": date, "ts": ts or f"{date}T10:30:00-05:00", "symbol": sym,
            "kind": kind, "direction": "up", "price": 10.0, "stop": 9.5, "target": 11.0, "choppy": False,
            "outcome": outcome, "final": False}


@pytest.fixture
def page(monkeypatch):
    today = datetime.now(tz=sc.ET).date()
    d1, d0 = today.isoformat(), (today - timedelta(days=1)).isoformat()
    old = (today - timedelta(days=45)).isoformat()
    records = [rec("AAA", "v_reversal", d1, f"{d1}T10:15:00-05:00", m15=0.5, h1=1.2),
               rec("BBB", "v_reversal_wide", d1, f"{d1}T11:00:00-05:00", m15=-0.2),
               rec("CCC", "v_reversal", d0, eod=2.0, d1=3.0, spy={"entry": 1, "eod": 0.5, "beta": 2.0}),
               rec("DDD", "v_bottom", d0, d1=1.0),
               rec("EEE", "breakout", d1, m15=1.0),
               rec("OLD", "v_reversal", old, eod=5.0)]
    monkeypatch.setattr(sc, "_load", lambda store=None: records)
    from src.scanner import v_bottoms
    monkeypatch.setattr(v_bottoms, "view", lambda: {"ok": True, "date": d0, "built_at": "x", "scanned": 1991,
                                                    "rule": {"min_drop": 20}, "rows": [{"symbol": "DDD"}] * 3})
    monkeypatch.setattr(dispatcher, "load_config", lambda: dispatcher.NotificationConfig(v_only=True))
    return d1, d0


def test_the_page(page):
    d1, d0 = page
    v = v_page.view(30)
    assert v["ok"] and v["day"] == d1 and v["v_only"] is True
    assert [(r["symbol"], r["wide"]) for r in v["latest"]] == [("BBB", True), ("AAA", False)]    # latest first
    assert v["latest"][1]["outcome"] == {"m15": 0.5, "h1": 1.2} and v["latest"][1]["stop"] == 9.5
    assert v["latest_count"] == 2
    rec_core = v["record"]["v_reversal"]
    assert rec_core["alerts"] == 2 and rec_core["eod"]["n"] == 1 and rec_core["eod"]["vs_market"]["avg"] == 1.0
    assert v["record"]["v_reversal_wide"]["alerts"] == 1 and v["record"]["v_bottom"]["alerts"] == 1
    assert v["bottoms"]["count"] == 3 and v["bottoms"]["date"] == d0 and v["bottoms"]["scanned"] == 1991


def test_nothing_yet(monkeypatch):
    monkeypatch.setattr(sc, "_load", lambda store=None: [])
    from src.scanner import v_bottoms
    monkeypatch.setattr(v_bottoms, "view", lambda: {"ok": False, "note": "Not built yet", "rows": []})
    v = v_page.view()
    assert v["ok"] and v["day"] is None and v["latest"] == [] and v["record"] == {
        "v_reversal": None, "v_reversal_wide": None, "v_bottom": None}
    assert v["bottoms"]["ok"] is False and v["bottoms"]["count"] == 0


def test_a_broken_part_costs_only_that_part(page, monkeypatch):
    monkeypatch.setattr(sc, "_load", lambda store=None: 1 / 0)
    v = v_page.view()
    assert v["ok"] and v["latest"] == [] and v["bottoms"]["count"] == 3
    from src.scanner import v_bottoms
    monkeypatch.setattr(v_bottoms, "view", lambda: 1 / 0)
    monkeypatch.setattr(dispatcher, "load_config", lambda: 1 / 0)
    v = v_page.view()
    assert v["ok"] and v["bottoms"]["rows"] == [] and v["v_only"] is False


def test_long_lists_are_cut(page, monkeypatch):
    many = [rec(f"S{i:03d}", "v_reversal_wide", page[0], f"{page[0]}T10:{i % 60:02d}:00-05:00") for i in range(350)]
    monkeypatch.setattr(sc, "_load", lambda store=None: many)
    v = v_page.view()
    assert len(v["latest"]) == v_page.MAX_ROWS and v["latest_count"] == 350


def test_the_route(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    seen = []
    monkeypatch.setattr(v_page, "view", lambda days=30: seen.append(days) or {"ok": True})
    app = FastAPI()
    app.include_router(routes.router)
    c = TestClient(app)
    assert c.get("/v-reversals", params={"days": 7}).json() == {"ok": True} and seen == [7]
    assert c.get("/v-reversals", params={"days": 400}).status_code == 422
