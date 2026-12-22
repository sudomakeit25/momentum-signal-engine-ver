"""Daily V bottoms (src/scanner/v_bottoms.py). No network, no Redis, no Telegram."""

from datetime import date, datetime, time as dtime, timedelta

import pandas as pd
import pytest

from src.scanner import v_bottoms as vb
from src.scanner.intraday_movers import ET


def at(y, m, d, hh, mm):
    return datetime(y, m, d, hh, mm, tzinfo=ET)


def sessions(end: date, n: int) -> list[date]:
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return out[::-1]


def daily(closes, end=date(2026, 12, 21), lows=None, highs=None):
    days = sessions(end, len(closes))
    lows = lows or [c * 0.99 for c in closes]
    highs = highs or [c * 1.01 for c in closes]
    return pd.DataFrame({"open": closes, "high": highs, "low": lows, "close": closes}, index=days)


# 10 quiet sessions at 100, down to 80 over 4, back up to 91 over 4 (the low 4 sessions before the latest)
V = [100.0] * 10 + [95.0, 90.0, 85.0, 80.0, 83.0, 86.0, 88.0, 91.0]


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(vb, "_state", {"failed_at": 0.0, "stored": None, "loaded_at": 0.0, "calendar": None})
    monkeypatch.setattr(vb, "_mem", {})
    from src.data import redis_store
    monkeypatch.setattr(redis_store, "_get_redis", lambda: None)


# ---- the rule

def test_a_v_bottom():
    r = vb.find("ABC", daily(V))
    assert r["symbol"] == "ABC" and r["low"] == pytest.approx(79.2) and r["high"] == pytest.approx(101.0)
    assert r["drop_pct"] == round((79.2 / 101 - 1) * 100, 1) and r["days_since_low"] == 4
    assert r["won_back_pct"] == round((91 - 79.2) / (101 - 79.2) * 100) and r["close"] == 91.0
    assert r["days_down"] == 4 and r["low_date"] == "2026-12-15"


def test_not_enough_fall_or_recovery():
    assert vb.find("A", daily([100.0] * 10 + [90.0, 84.0, 82.0, 88.0, 92.0, 95.0])) is None      # under 20%
    assert vb.find("A", daily([100.0] * 10 + [90.0, 80.0, 75.0, 80.0, 84.0, 86.0])) is None      # won back under half


def test_still_falling_is_not_a_bottom():
    closes = V[:-1] + [78.0]                                      # a new low on the latest session
    assert vb.find("A", daily(closes)) is None


def test_the_low_must_be_before_the_latest_session_and_within_the_lookback():
    old_low = [100.0] * 5 + [70.0] + [90.0] * 8                    # the low 8 sessions ago: outside the 5
    assert vb.find("A", daily(old_low)) is None


def test_a_one_day_crash_counts_from_the_last_peak():
    """A flat run of equal highs before the crash: the fall is the one day."""
    closes = [100.0] * 12 + [70.0, 78.0, 86.0]
    r = vb.find("A", daily(closes))
    assert r is not None and r["days_down"] == 1 and r["drop_pct"] < -25


def test_too_little_history():
    assert vb.find("A", daily(V[-6:])) is None and vb.find("A", None) is None


def test_exactly_half_counts():
    highs = [100.0] * 16
    lows = [100.0] * 10 + [80.0] + [90.0] * 5
    closes = [100.0] * 10 + [85.0, 88.0, 89.0, 89.5, 89.9, 90.0]
    r = vb.find("A", pd.DataFrame({"high": highs, "low": lows, "close": closes}, index=sessions(date(2026, 12, 21), 16)))
    assert r is not None and r["won_back_pct"] == 50 and r["drop_pct"] == -20.0
    closes[-1] = 89.99
    r = vb.find("A", pd.DataFrame({"high": highs, "low": lows, "close": closes}, index=sessions(date(2026, 12, 21), 16)))
    assert r is None


# ---- when

@pytest.fixture
def calendar(monkeypatch):
    from src.scanner import overnight_picks
    days = [(d, dtime(13, 0) if d == date(2026, 12, 24) else dtime(16, 0))
            for d in sessions(date(2026, 12, 24), 15) if d != date(2026, 12, 25)]
    monkeypatch.setattr(overnight_picks, "_calendar", lambda start, end: [x for x in days if start <= x[0] <= end])


def test_the_last_finished_session(calendar):
    assert vb.last_session(at(2026, 12, 21, 16, 29)) == date(2026, 12, 18)      # not settled yet
    assert vb.last_session(at(2026, 12, 21, 16, 30)) == date(2026, 12, 21)
    assert vb.last_session(at(2026, 12, 24, 13, 30)) == date(2026, 12, 24)      # an early close
    assert vb.last_session(at(2026, 12, 26, 12, 0)) == date(2026, 12, 24)       # the weekend after Christmas


def test_due_once_per_session_at_quiet_times(calendar):
    assert vb.due(at(2026, 12, 21, 16, 30), None)
    assert not vb.due(at(2026, 12, 21, 16, 29), {"date": "2026-12-18"})       # the session's own hours
    assert not vb.due(at(2026, 12, 21, 16, 45), {"date": "2026-12-21"})
    assert vb.due(at(2026, 12, 22, 7, 0), {"date": "2026-12-18"})              # missed last evening
    assert not vb.due(at(2026, 12, 22, 10, 0), {"date": "2026-12-18"})         # not during the session
    vb._state["failed_at"] = __import__("time").time()
    assert not vb.due(at(2026, 12, 21, 18, 0), None)                           # backing off after a failure


def test_the_calendar_is_read_once_a_day(monkeypatch):
    from src.scanner import overnight_picks
    calls = []
    monkeypatch.setattr(overnight_picks, "_calendar", lambda s, e: calls.append(s) or [(date(2026, 12, 18), dtime(16, 0))])
    vb.last_session(at(2026, 12, 21, 17, 0))
    vb.last_session(at(2026, 12, 21, 18, 0))
    assert len(calls) == 1


def test_weekdays_when_the_calendar_is_unreadable(monkeypatch):
    from src.scanner import overnight_picks
    monkeypatch.setattr(overnight_picks, "_calendar", lambda s, e: 1 / 0)
    assert vb.last_session(at(2026, 12, 21, 17, 0)) == date(2026, 12, 21)
    assert vb.last_session(at(2026, 12, 20, 12, 0)) == date(2026, 12, 18)      # Sunday: Friday


# ---- the build

def frame(closes, end=date(2026, 12, 21)):
    d = daily(closes, end=end)
    d.index = [pd.Timestamp(x, tz="UTC") + pd.Timedelta(hours=5) for x in d.index]     # as Alpaca stamps daily bars
    return d


def test_build_over_the_liquid_list(calendar, monkeypatch):
    from src.scanner import whole_market
    monkeypatch.setattr(whole_market, "load", lambda force=False: {"liquid_symbols": ["VVV", "FLAT", "OLD", "NOBARS"]})
    frames = {"VVV": frame(V), "FLAT": frame([100.0] * 18), "OLD": frame(V, end=date(2026, 12, 18))}
    calls = []
    monkeypatch.setattr(whole_market, "_bars", lambda syms, start, end: calls.append((list(syms), end)) or
                        {s: frames[s] for s in syms if s in frames})
    out = vb.build(at(2026, 12, 21, 17, 0))
    assert out["date"] == "2026-12-21" and [r["symbol"] for r in out["rows"]] == ["VVV"]       # OLD has no 12-21 bar
    assert out["scanned"] == 4 and out["batches_failed"] == 0
    assert calls[0][1] == at(2026, 12, 21, 16, 44)


def test_build_ignores_a_partial_later_bar(calendar, monkeypatch):
    """Built the next morning for the 12-21 session: a 12-22 pre-market bar must not count."""
    from src.scanner import whole_market
    monkeypatch.setattr(whole_market, "load", lambda force=False: {"liquid_symbols": ["VVV"]})
    f = frame(V + [50.0], end=date(2026, 12, 22))                   # 12-22's bar: a new low, if it counted
    monkeypatch.setattr(whole_market, "_bars", lambda syms, start, end: {"VVV": f})
    out = vb.build(at(2026, 12, 22, 7, 0))
    assert out["date"] == "2026-12-21" and [r["symbol"] for r in out["rows"]] == ["VVV"]


def test_build_fails_with_too_many_failed_batches(calendar, monkeypatch):
    from src.scanner import whole_market
    monkeypatch.setattr(whole_market, "load", lambda force=False: {"liquid_symbols": [f"S{i}" for i in range(450)]})
    monkeypatch.setattr(vb, "PAUSE_SECONDS", 0)
    monkeypatch.setattr(whole_market, "_bars", lambda syms, start, end: 1 / 0)
    with pytest.raises(RuntimeError):
        vb.build(at(2026, 12, 21, 17, 0))
    monkeypatch.setattr(whole_market, "load", lambda force=False: {})
    with pytest.raises(RuntimeError):
        vb.build(at(2026, 12, 21, 17, 0))                          # no stocks


def test_deepest_falls_first_and_the_message(calendar, monkeypatch):
    from src.scanner import whole_market
    monkeypatch.setattr(whole_market, "load", lambda force=False: {"liquid_symbols": ["A", "B"]})
    deeper = [100.0] * 10 + [90.0, 75.0, 60.0, 65.0, 70.0, 75.0, 79.0, 82.0]
    monkeypatch.setattr(whole_market, "_bars", lambda syms, start, end: {"A": frame(V), "B": frame(deeper)})
    out = vb.build(at(2026, 12, 21, 17, 0))
    assert [r["symbol"] for r in out["rows"]] == ["B", "A"]
    body = vb.message(out)
    lines = body.splitlines()
    assert lines[0] == "MSE daily V bottoms, Mon Dec 21: 2 stocks fell 20%+ within 10 sessions and won back half or more"
    assert lines[1] == "History 2025-26: no edge over the average stock. Each is graded on the Scorecard."
    assert lines[2] == "• B $82.00: -41% in 3 sessions to 12-14, won back 54%"
    assert vb.message({**out, "rows": []}) is None


def test_the_message_stops_at_ten():
    rows = [{"symbol": f"S{i}", "close": 10.0, "drop_pct": -20.0, "days_down": 1, "low_date": "2026-12-18",
             "won_back_pct": 40} for i in range(13)]
    body = vb.message({"date": "2026-12-21", "rows": rows})
    assert len(body.splitlines()) == 13 and body.endswith("\nand 3 more") and " in 1 session to 12-18" in body


# ---- storage and the API

def test_saved_and_read_back(monkeypatch):
    vb._save({"date": "2026-12-21", "rows": [{"symbol": "A"}]})
    vb._state["stored"] = None
    assert vb.load()["rows"] == [{"symbol": "A"}]
    assert vb.view()["ok"] is True and vb.view()["date"] == "2026-12-21"


def test_nothing_built_yet():
    v = vb.view()
    assert v["ok"] is False and v["rows"] == []


def test_a_new_low_on_the_latest_session_is_not_a_bottom_even_with_a_strong_close():
    """A hammer: the latest session made a new low, then closed near its high."""
    closes = V[:-1] + [95.0]
    lows = [c * 0.99 for c in closes]
    lows[-1] = 70.0                                                     # below the earlier low of 79.2
    assert vb.find("A", daily(closes, lows=lows)) is None


def test_only_highs_within_ten_sessions_of_the_low_count():
    """An old peak 14 sessions before the low is not where this fall began."""
    closes = [150.0] + [100.0] * 13 + [90.0, 84.0, 100.0, 118.0]
    r = vb.find("A", daily(closes))
    assert r is None                                                    # from 101 to 83.2: under 20%


# ---- publishing, the loop, the API

RESULT = {"date": "2026-12-21", "scanned": 2, "rows": [
    {"symbol": "VVV", "close": 91.0, "drop_pct": -21.6, "days_down": 4, "low_date": "2026-12-15", "won_back_pct": 54}]}


def test_publish_scores_each_from_the_close_and_sends_the_summary(calendar, monkeypatch):
    from src.notifications import dispatcher
    from src.scanner import scorecard as sc
    monkeypatch.setattr(sc, "_get_redis", lambda: None)
    monkeypatch.setattr(sc, "_mem", None)
    monkeypatch.setattr(sc, "_KEEP_DAYS", 100_000)
    sent = []
    monkeypatch.setattr(dispatcher, "dispatch_v_bottoms", lambda body: sent.append(body) or True)
    vb._publish(RESULT)
    (r,) = sc._load()
    assert (r["symbol"], r["kind"], r["direction"], r["price"], r["at_close"]) == ("VVV", "v_bottom", "up", 91.0, True)
    assert r["ts"] == "2026-12-21T16:00:00-05:00"
    assert len(sent) == 1 and sent[0].startswith("MSE daily V bottoms, Mon Dec 21: 1 stock fell")
    sent.clear()
    vb._publish({**RESULT, "rows": []})
    assert sent == []


def test_an_early_close_scores_from_13_00(calendar):
    assert vb._session_close(date(2026, 12, 24)) == at(2026, 12, 24, 13, 0)


def test_no_close_result_for_an_alert_at_or_after_the_close():
    """The move to the close of an alert logged at 16:00 is 0 by construction."""
    from src.scanner import scorecard as sc
    days = sessions(date(2026, 12, 28), 7)[::-1][::-1]
    bars = pd.DataFrame({"open": [10.0, 11.0, 12, 12, 12, 12, 12], "close": [10.0, 11.5, 12, 12, 12, 12, 12]},
                        index=pd.DatetimeIndex([pd.Timestamp(d, tz="UTC") + pd.Timedelta(hours=5) for d in days]))
    after = {"ts": f"{days[0]}T16:00:00-05:00", "price": 10.0, "direction": "up", "outcome": {}}
    out = sc.evaluate(after, None, bars, today=days[-1] + timedelta(days=1))
    assert "eod" not in out and out["d1"] == 15.0 and out["night"] == 10.0
    before = {**after, "ts": f"{days[0]}T15:30:00-05:00", "price": 9.0}
    assert "eod" in sc.evaluate(before, None, bars, today=days[-1] + timedelta(days=1))
    # logged at an early close (13:00): marked, so no close result either
    early = {**after, "ts": f"{days[0]}T13:00:00-05:00", "at_close": True}
    assert "eod" not in sc.evaluate(early, None, bars, today=days[-1] + timedelta(days=1))


def test_the_loop_builds_once_due_and_backs_off_after_a_failure(calendar, monkeypatch):
    from src import heavy
    started = []
    monkeypatch.setattr(vb, "build_in_background", lambda now=None: started.append(now) or True)
    assert vb.maybe_build(at(2026, 12, 21, 16, 40)) is True and len(started) == 1
    vb._state["stored"], vb._state["loaded_at"] = {"date": "2026-12-21"}, __import__("time").time()
    assert vb.maybe_build(at(2026, 12, 21, 17, 0)) is False and len(started) == 1


def test_a_background_build_stores_publishes_and_backs_off_on_failure(monkeypatch):
    from src import heavy
    import threading
    monkeypatch.setattr(vb, "_lock", threading.Lock())
    monkeypatch.setattr(heavy, "should_skip", lambda name: False)
    monkeypatch.setattr(heavy, "run", lambda name, fn, *a: fn(*a))
    published = []
    monkeypatch.setattr(vb, "_publish", lambda result: published.append(result["date"]))
    monkeypatch.setattr(vb, "build", lambda now=None: RESULT)

    class Now:                                                        # run the thread's work in line
        def __init__(self, target, name, daemon):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(vb.threading, "Thread", Now)
    order = []
    monkeypatch.setattr(vb, "_publish", lambda result: published.append(result["date"]) or order.append("publish"))
    real_save = vb._save
    monkeypatch.setattr(vb, "_save", lambda result: order.append("save") or real_save(result))
    assert vb.build_in_background() is True
    assert published == ["2026-12-21"] and vb.load()["date"] == "2026-12-21" and vb._state["failed_at"] == 0.0
    assert order == ["publish", "save"]                               # a restart in between sends twice, not never
    monkeypatch.setattr(vb, "build", lambda now=None: 1 / 0)
    vb.build_in_background()
    assert vb._state["failed_at"] > 0 and published == ["2026-12-21"]
    assert vb._lock.acquire(blocking=False)                          # let go after a failure
    vb._lock.release()


def test_the_route(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.api.routes import router
    monkeypatch.setattr(vb, "view", lambda: {"ok": True, "rows": []})
    app = FastAPI()
    app.include_router(router)
    assert TestClient(app).get("/v-bottoms").json() == {"ok": True, "rows": []}


def test_the_summary_follows_the_auto_alert_switch(monkeypatch):
    from src.notifications import dispatcher
    sent = []
    monkeypatch.setattr(dispatcher, "_send_telegram", lambda kind, body: sent.append(kind) or True)
    monkeypatch.setattr(dispatcher, "load_config", lambda: type("C", (), {"auto_alerts_enabled": False})())
    assert dispatcher.dispatch_v_bottoms("x") is False and sent == []
    monkeypatch.setattr(dispatcher, "load_config", lambda: type("C", (), {"auto_alerts_enabled": True})())
    assert dispatcher.dispatch_v_bottoms("x") is True and sent == ["v_bottoms"]
