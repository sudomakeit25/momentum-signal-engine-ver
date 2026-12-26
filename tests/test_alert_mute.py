"""Alert types that are scored but not sent (src/notifications/alert_mute.py)."""

from __future__ import annotations

import inspect
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from src.notifications import alert_mute as am

TODAY = date(2026, 12, 12)


def _records(kind, direction, wins, losses, day=TODAY - timedelta(days=2), horizon="eod"):
    out = []
    for i in range(wins + losses):
        value = 1.0 if i < wins else -1.0
        out.append({"kind": kind, "direction": direction, "date": day.isoformat(),
                    "outcome": {horizon: value}})
    return out


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(am, "_cache", {"at": 0.0, "auto": {}})


# --- the automatic rule ----------------------------------------------------------

def test_the_scorecard_of_2026_12_12():
    """Inverted V was right at the close 15 times in 41: muted. Breakdown 46 in
    98, vwap rejection 14 in 34: within a coin flip's luck, still sent.
    Breakout 60 in 106: sent."""
    recs = (_records("inverted_v", "down", 15, 26) + _records("breakdown", "down", 46, 52)
            + _records("vwap_rejection", "down", 14, 20) + _records("breakout", "up", 60, 46))
    auto = am.auto_mutes(recs, today=TODAY)
    assert set(auto) == {("inverted_v", "down")}
    assert "15 times in 41" in auto[("inverted_v", "down")]


def test_at_least_thirty_scored():
    assert am.auto_mutes(_records("higher_low", "up", 0, 29), today=TODAY) == {}
    assert ("higher_low", "up") in am.auto_mutes(_records("higher_low", "up", 0, 30), today=TODAY)


def test_the_bound_not_the_share_decides():
    """Out of 100 at the close: 43 right is muted (90% sure it is under a
    half), 44 is not (could be a coin flip's bad luck)."""
    assert ("higher_low", "up") in am.auto_mutes(_records("higher_low", "up", 43, 57), today=TODAY)
    assert am.auto_mutes(_records("higher_low", "up", 44, 56), today=TODAY) == {}


def test_only_the_close_counts():
    """Losing at one hour but not yet scored at the close: not muted."""
    assert am.auto_mutes(_records("higher_low", "up", 0, 50, horizon="h1"), today=TODAY) == {}


def test_only_the_last_thirty_days_count():
    old = _records("higher_low", "up", 0, 50, day=TODAY - timedelta(days=31))
    assert am.auto_mutes(old, today=TODAY) == {}
    edge = _records("higher_low", "up", 0, 50, day=TODAY - timedelta(days=30))
    assert ("higher_low", "up") in am.auto_mutes(edge, today=TODAY)


def test_directions_are_separate():
    recs = _records("range_breakout", "up", 5, 45) + _records("range_breakout", "down", 40, 10)
    assert set(am.auto_mutes(recs, today=TODAY)) == {("range_breakout", "up")}


def test_only_alerts_that_could_be_sent_count():
    """Inverted V right 12 in 20 on clean tapes and 3 in 21 on Choppy ones:
    with Choppy alerts skipped it is judged on the 20 it could send."""
    clean = _records("inverted_v", "down", 12, 8)
    choppy = [{**r, "choppy": True} for r in _records("inverted_v", "down", 3, 18)]
    for r in clean:
        r["choppy"] = False
    assert am.auto_mutes(clean + choppy, today=TODAY, skip_choppy=True) == {}
    assert ("inverted_v", "down") in am.auto_mutes(
        [{**r, "choppy": True} for r in _records("inverted_v", "down", 5, 35)], today=TODAY, skip_choppy=False)
    assert am.auto_mutes([{**r, "choppy": True} for r in _records("inverted_v", "down", 5, 35)],
                         today=TODAY, skip_choppy=True) == {}
    # no chop reading (None) is not Choppy: counted
    assert ("inverted_v", "down") in am.auto_mutes(
        [{**r, "choppy": None} for r in _records("inverted_v", "down", 5, 35)], today=TODAY, skip_choppy=True)


def test_the_setting_decides_by_default(monkeypatch):
    from config.settings import settings
    recs = [{**r, "choppy": True} for r in _records("inverted_v", "down", 5, 35)]
    monkeypatch.setattr(settings, "alerts_skip_choppy", True)
    assert am.auto_mutes(recs, today=TODAY) == {}
    monkeypatch.setattr(settings, "alerts_skip_choppy", False)
    assert ("inverted_v", "down") in am.auto_mutes(recs, today=TODAY)


def test_kinds_these_paths_do_not_send_are_not_judged():
    """Deep dips are logged at the close with the close as their price, so
    they are 0 at the close by construction; spike-watch kinds are not sent."""
    recs = _records("deep_dip_12", "up", 0, 40) + _records("failed_breakdown", "up", 2, 40)
    assert am.auto_mutes(recs, today=TODAY, skip_choppy=True) == {}


def test_gap_recovery_key_matches_the_detector():
    from src.scanner import gap_recovery
    assert 'pattern_type="gap_recovery"' in inspect.getsource(gap_recovery.detect_gap_recovery)
    assert "gap_recovery" in am.MANUAL and "gap_recovery" in am.SENT_KINDS


def test_a_zero_move_is_not_a_win():
    recs = [{"kind": "higher_low", "direction": "up", "date": TODAY.isoformat(), "outcome": {"eod": 0.0}}] * 40
    assert ("higher_low", "up") in am.auto_mutes(recs, today=TODAY)


def test_malformed_records_are_skipped():
    recs = _records("higher_low", "up", 0, 40) + [{"kind": "higher_low"}, {"outcome": None}, {"outcome": {"eod": "n/a"}},
                                     {"kind": "higher_low", "direction": "up", "date": None, "outcome": {"eod": 1.0}}]
    assert ("higher_low", "up") in am.auto_mutes(recs, today=TODAY)


# --- manual mutes, the cache and the split ------------------------------------------

def test_gap_recovery_is_muted_by_hand_both_ways():
    assert am.reason_for("gap_recovery", "up", {}) and am.reason_for("gap_recovery", "down", {})
    assert am.reason_for("v_reversal", "up", {}) is None


def test_read_hourly_and_kept_on_failure(monkeypatch):
    from src.scanner import scorecard
    loads = []
    # muted() counts its 30 days back from the real date: records dated by TODAY ran out on 2027-01-10
    recent = datetime.now(tz=scorecard.ET).date() - timedelta(days=2)
    monkeypatch.setattr(scorecard, "_load", lambda: loads.append(1) or _records("inverted_v", "down", 0, 40, day=recent))
    assert ("inverted_v", "down") in am.muted(now=1000.0)
    am.muted(now=1000.0 + am.REFRESH_SECONDS - 1)
    assert len(loads) == 1

    def boom():
        raise ConnectionError("redis down")
    monkeypatch.setattr(scorecard, "_load", boom)
    assert ("inverted_v", "down") in am.muted(now=1000.0 + am.REFRESH_SECONDS + 1)   # kept
    # scorecard._load swallows a Redis error and returns [] at a cold start: also kept
    monkeypatch.setattr(scorecard, "_load", lambda: [])
    assert ("inverted_v", "down") in am.muted(now=1000.0 + 3 * am.REFRESH_SECONDS)


def test_a_cold_start_with_an_empty_scorecard_mutes_nothing_automatically(monkeypatch):
    from src.scanner import scorecard
    monkeypatch.setattr(scorecard, "_load", lambda: [])
    assert am.muted(now=50.0) == {}


def test_split_keeps_order_and_holds_muted(monkeypatch):
    monkeypatch.setattr(am, "muted", lambda now=None: {("inverted_v", "down"): "loses"})
    items = [SimpleNamespace(symbol=s, kind=k, d=d) for s, k, d in
             [("A", "v_reversal", "up"), ("B", "inverted_v", "down"), ("C", "gap_recovery", "up"),
              ("D", "breakdown", "down")]]
    send, held = am.split(items, lambda it: (it.kind, it.d))
    assert [i.symbol for i in send] == ["A", "D"] and [i.symbol for i in held] == ["B", "C"]


def test_split_sends_everything_if_the_check_fails(monkeypatch):
    def boom(now=None):
        raise RuntimeError("bad")
    monkeypatch.setattr(am, "muted", boom)
    items = [SimpleNamespace(symbol="A")]
    assert am.split(items, lambda it: ("gap_recovery", "up")) == (items, [])
    assert am.split([], lambda it: ("higher_low", "up")) == ([], [])


def test_describe_lists_manual_and_automatic(monkeypatch):
    monkeypatch.setattr(am, "muted", lambda now=None: {("inverted_v", "down"): "loses", ("gap_recovery", "up"): "dup"})
    rows = am.describe()
    assert {(r["kind"], r["how"]) for r in rows} == {("gap_recovery", "manual"), ("inverted_v", "automatic")}


# --- wiring ---------------------------------------------------------------------

def test_muted_alerts_are_dropped_before_they_claim_the_hour():
    from src import main
    loop = inspect.getsource(main._intraday_scan_loop)
    pat_mute = loop.index("new_patterns, _ = alert_mute.split(")
    assert loop.index("new_patterns, choppy_patterns = _drop_choppy(") < pat_mute < loop.index(
        "new_patterns, held = alert_rules.claim(new_patterns)")
    # movers setups: main._movers_alerts, run for real in tests/test_movers_alerts.py
    mov_mute = loop.index("_movers_alerts(new_setups, row_chop, v_only, delay_suffix)")
    # scored and marked seen whether or not they are sent
    assert loop.index("_score(scorecard, [") < pat_mute
    assert "seen_keys.update(f\"{p.symbol}:{p.pattern_type}\" for p in patterns)" in loop
    # the paper auto-trader acts, and movers setups are scored, before any alert filter
    assert loop.index("auto_trader.handle_new_setups(") < mov_mute
    assert loop.index("**scorecard.from_signal(s)") < mov_mute


def test_scorecard_route_lists_the_mutes(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.api.routes import router
    from src.scanner import scorecard
    monkeypatch.setattr(scorecard, "report", lambda days=30, refresh=True: {"days": days, "summary": []})
    monkeypatch.setattr(am, "muted", lambda now=None: {})
    app = FastAPI()
    app.include_router(router)
    body = TestClient(app).get("/scorecard").json()
    assert body["muted"][0]["kind"] == "gap_recovery"

    def boom():
        raise RuntimeError("x")
    monkeypatch.setattr(am, "describe", boom)
    assert TestClient(app).get("/scorecard").json()["muted"] is None


def test_tradingview_webhook_answers(monkeypatch):
    """It used to log the alert and then fail on an unimported `logging`."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.api.routes import router
    from src.data import redis_store
    logged = []
    monkeypatch.setattr(redis_store, "log_alert", lambda a: logged.append(a))
    app = FastAPI()
    app.include_router(router)
    r = TestClient(app).post("/webhook/tradingview", json={"symbol": "nvda", "action": "buy", "price": 1.5})
    assert r.status_code == 200 and r.json()["status"] == "received"
    assert logged and logged[0]["symbol"] == "NVDA"


def test_scorecard_records_endpoint(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.api.routes import router
    from src.scanner import scorecard as sc
    today = datetime.now(tz=sc.ET).date()
    recs = [{"id": "a", "date": (today - timedelta(days=40)).isoformat(), "ts": "1"},
            {"id": "b", "date": today.isoformat(), "ts": "2"},
            {"id": "c", "date": (today - timedelta(days=3)).isoformat(), "ts": "3"}]
    monkeypatch.setattr(sc, "_load", lambda: recs)
    app = FastAPI()
    app.include_router(router)
    assert [r["id"] for r in TestClient(app).get("/scorecard/records?days=30").json()] == ["c", "b"]
