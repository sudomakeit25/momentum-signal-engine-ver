""""Buy now?" verdicts on one stock (src/scanner/buy_check.py)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

from src.scanner import buy_check as bc
from src.scanner.intraday_movers import ET
from src.scanner.intraday_patterns import IntradayPattern

NOW = datetime(2026, 12, 14, 11, 0, tzinfo=ET)
FIX = Path(__file__).parent / "fixtures"


def _p(kind, trigger=100.0, extreme=95.0, move=-5.0, entry=None, stop=None, target=None, action=None):
    action = action or ("BUY" if kind in bc.BUY_SIDE else "SELL")
    return IntradayPattern(symbol="AMD", pattern_type=kind, action=action, trigger_price=trigger,
                           extreme_price=extreme, move_pct=move, recovery_pct=40.0, volume_confirmed=True,
                           detected_at=datetime(2026, 12, 14, 16, 0, tzinfo=timezone.utc),
                           entry_price=entry, stop_price=stop, target_price=target)


HOLD = {"verdict": "hold", "trend": "bullish", "grade": "C"}
AVOID = {"verdict": "avoid", "trend": "bearish", "grade": "F"}
PLANNED_V = dict(entry=99.0, stop=95.0, target=107.0)
no_mute = lambda k, d: None   # noqa: E731


# --- the rules ----------------------------------------------------------------------

@pytest.mark.parametrize("patterns, daily, choppy, mute, session, verdict, first", [
    ([_p("v_reversal", **PLANNED_V)], HOLD, False, no_mute, True, "buy", "V reversal setup now"),
    ([_p("breakout", 100.0, 106.0, 6.0, entry=101.0, stop=100.0, target=103.0)], HOLD, None, no_mute, True,
     "buy", "Breakout setup now"),
    ([_p("inverted_v", 100.0, 105.0, 5.0)], HOLD, False, no_mute, True, "avoid", "Falling setup now: inverted V"),
    ([_p("breakdown", 94.0, 100.0, -6.0)], HOLD, False, no_mute, True, "avoid", "Falling setup now: breakdown"),
    ([_p("v_reversal", **PLANNED_V), _p("breakdown", 94.0, 100.0, -6.0)], HOLD, False, no_mute, True,
     "avoid", "Falling setup now"),
    ([], AVOID, False, no_mute, True, "avoid", "No setup on today's chart, and the daily trend is rated avoid"),
    ([], HOLD, False, no_mute, True, "wait", "No setup on today's chart right now"),
    ([], None, None, no_mute, True, "wait", "No setup on today's chart right now"),
    ([_p("v_reversal", entry=94.0)], HOLD, False, no_mute, True, "avoid", "The V reversal already broke"),
    ([_p("gap_recovery", **PLANNED_V)], HOLD, False, lambda k, d: "muted by hand" if k == "gap_recovery" else None,
     True, "wait", "Gap recovery setup now, but its alerts are muted (muted by hand)"),
    ([_p("v_reversal", **PLANNED_V)], HOLD, True, no_mute, True, "wait", "V reversal setup now, but the tape is Choppy"),
    ([_p("v_reversal", **PLANNED_V)], AVOID, False, no_mute, True, "wait",
     "V reversal setup now, but the daily trend is rated avoid"),
    ([_p("v_reversal", 100.0, 80.0, entry=101.0)], HOLD, False, no_mute, True, "wait", "its stop is more than 15% away"),
    ([_p("v_reversal", **PLANNED_V)], HOLD, False, no_mute, False, "wait", "Outside 09:35-15:45"),
    ([], AVOID, False, no_mute, False, "wait", "Outside 09:35-15:45"),
])
def test_rules(patterns, daily, choppy, mute, session, verdict, first):
    v, reasons = bc.decide(patterns, daily, choppy, mute, session)
    assert v == verdict
    assert first in reasons[0]
    assert any(r.startswith(("Daily trend", "Daily analysis unavailable")) for r in reasons)


def test_the_hours_match_the_intraday_loop():
    assert not bc._session_open(datetime(2026, 12, 14, 9, 34, tzinfo=ET))
    assert bc._session_open(datetime(2026, 12, 14, 9, 35, tzinfo=ET))
    assert bc._session_open(datetime(2026, 12, 14, 15, 44, tzinfo=ET))
    assert not bc._session_open(datetime(2026, 12, 14, 15, 45, tzinfo=ET))
    assert not bc._session_open(datetime(2026, 12, 12, 11, 0, tzinfo=ET))          # Saturday


# --- the whole check, with its pieces replaced ----------------------------------------------

@pytest.fixture
def pieces(monkeypatch):
    st = {"daily": HOLD, "patterns": [], "bars_to": "10:45", "chop": {"choppy": False, "score": 40},
          "live": {"AMD": 99.0}, "logged": [], "calls": []}
    monkeypatch.setattr(bc, "_daily", lambda s: st["calls"].append("daily") or st["daily"])
    monkeypatch.setattr(bc, "_intraday", lambda s, n: st["calls"].append("intraday") or (list(st["patterns"]), st["bars_to"]))
    monkeypatch.setattr(bc, "_choppy", lambda s: st["chop"])
    from src.data import live_price
    monkeypatch.setattr(live_price, "last_trades", lambda syms, now=None: st["calls"].append("live") or dict(st["live"]))
    monkeypatch.setattr(bc, "track_records", lambda now=None: {
        ("v_reversal", "up"): {"n": 47, "right_pct": 57.0, "avg_move": 1.0, "n_r": 0, "avg_r": None},
        (bc.KIND, "up"): {"n": 10, "right_pct": 60.0, "avg_move": 0.5, "n_r": 4, "avg_r": 0.25}})
    from src.notifications import alert_mute
    monkeypatch.setattr(alert_mute, "muted", lambda now=None: {})
    from src.scanner import scorecard
    monkeypatch.setattr(scorecard, "log_alerts", lambda alerts, now=None: st["logged"].extend(alerts) or len(alerts))
    monkeypatch.setattr(bc, "_cache", {})
    monkeypatch.setattr(bc, "_logged", {"day": None, "ids": set()})
    return st


def test_a_buy_has_a_plan_and_is_logged(pieces):
    pieces["patterns"] = [_p("v_reversal", 98.0, 95.0)]
    out = bc.check("amd", now=NOW)
    assert out["verdict"] == "buy" and out["symbol"] == "AMD"
    assert out["plan"] == {"entry": 99.0, "stop": 95.0, "target": 107.0}
    assert out["price"] == 99.0 and out["price_source"] == "live" and out["bars_to"] == "10:45" and out["pattern"]["pattern_type"] == "v_reversal"
    assert out["track_record"][0] == "V reversal alerts: right at the close 57% of 47 in 30 days"
    assert out["track_record"][1] == "This check's BUYs: right at the close 60% of 10 in 30 days, average +0.25R over 4"
    assert out["track_record"][2] == "This check's AVOIDs: no scored results yet"
    (rec,) = pieces["logged"]
    assert rec == {"symbol": "AMD", "kind": "buy_check", "direction": "up", "price": 99.0, "signal_price": 98.0,
                   "stop": 95.0, "target": 107.0, "chop": 40, "choppy": False}


def test_an_avoid_is_logged_down_without_a_plan(pieces):
    pieces["patterns"] = [_p("breakdown", 94.0, 100.0, -6.0)]
    out = bc.check("AMD", now=NOW)
    assert out["verdict"] == "avoid" and out["plan"] is None
    (rec,) = pieces["logged"]
    assert rec["direction"] == "down" and rec["price"] == 99.0 and "stop" not in rec


def test_a_wait_is_not_logged(pieces):
    out = bc.check("AMD", now=NOW)
    assert out["verdict"] == "wait" and pieces["logged"] == []


def test_outside_hours_only_the_daily_view_and_nothing_logged(pieces):
    pieces["daily"] = AVOID
    out = bc.check("AMD", now=datetime(2026, 12, 12, 11, 0, tzinfo=ET))
    assert out["verdict"] == "wait" and out["session_open"] is False
    assert pieces["calls"] == ["daily"] and pieces["logged"] == []


def test_not_a_ticker():
    for bad in ("", "   ", "BTC/USD", "TOOLONGX", "12", "ÄPFEL", "日本", "A.BC", "BRK-B"):
        out = bc.check(bad, now=NOW)
        assert out["ok"] is False and out["verdict"] == "wait"


def test_answers_are_cached_for_a_minute(pieces, monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(bc.time, "time", lambda: t[0])
    monkeypatch.setattr(bc, "datetime", type("D", (), {"now": staticmethod(lambda tz=None: NOW)}))
    a = bc.check("AMD")
    t[0] += bc.CACHE_SECONDS - 1
    assert bc.check("AMD") is a and pieces["calls"].count("daily") == 1
    t[0] += 2
    bc.check("AMD")
    assert pieces["calls"].count("daily") == 2


def test_an_unreadable_chart_is_a_wait_not_a_missing_setup(pieces, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("down")
    monkeypatch.setattr(bc, "_intraday", boom)
    pieces["daily"] = AVOID
    out = bc.check("AMD", now=NOW)
    assert out["ok"] and out["verdict"] == "wait"
    assert out["reasons"][0].startswith("Today's chart could not be read")
    assert pieces["logged"] == []


def test_a_failed_scorecard_write_never_raises(pieces, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("redis down")
    from src.scanner import scorecard
    monkeypatch.setattr(scorecard, "log_alerts", boom)
    pieces["patterns"] = [_p("breakdown", 94.0, 100.0, -6.0)]
    assert bc.check("AMD", now=NOW)["verdict"] == "avoid"


def test_never_logged_at_a_stale_daily_price(pieces):
    """No live trade and no setup: an AVOID from the daily rating is shown
    but not scored (the daily close is not a price anyone could act at)."""
    pieces["live"], pieces["daily"] = {}, {**AVOID, "price": 12.34}
    out = bc.check("AMD", now=NOW)
    assert out["verdict"] == "avoid" and out["price"] == 12.34 and out["price_source"] == "daily"
    assert pieces["logged"] == []


def test_without_a_live_price_a_buy_is_scored_at_the_chart_price(pieces):
    pieces["live"] = {}
    pieces["patterns"] = [_p("v_reversal", 98.0, 95.0)]
    out = bc.check("AMD", now=NOW)
    assert out["verdict"] == "buy" and out["plan"]["entry"] == 98.0 and out["price_source"] == "chart"
    assert pieces["logged"][0]["price"] == 98.0 and pieces["logged"][0]["stop"] == 95.0


def test_a_broken_setup_is_logged_down_at_the_live_price(pieces):
    pieces["live"] = {"AMD": 94.0}
    pieces["patterns"] = [_p("v_reversal", 98.0, 95.0)]
    out = bc.check("AMD", now=NOW)
    assert out["verdict"] == "avoid" and out["plan"] is None
    (rec,) = pieces["logged"]
    assert rec["direction"] == "down" and rec["price"] == 94.0 and "stop" not in rec


def test_rising_and_falling_together(pieces):
    pieces["patterns"] = [_p("v_reversal", 98.0, 95.0), _p("breakdown", 94.0, 100.0, -6.0)]
    out = bc.check("AMD", now=NOW)
    assert out["verdict"] == "avoid" and out["pattern"]["pattern_type"] == "breakdown" and out["plan"] is None
    assert out["track_record"][0].startswith("Breakdown alerts:")


def test_logged_once_per_stock_and_verdict_a_day_and_capped(pieces, monkeypatch):
    pieces["patterns"] = [_p("breakdown", 94.0, 100.0, -6.0)]
    bc.check("AMD", now=NOW)
    bc.check("AMD", now=NOW)
    assert len(pieces["logged"]) == 1                     # the scorecard is not read again
    monkeypatch.setattr(bc, "MAX_LOGGED_PER_DAY", 3)
    for s in ("NVDA", "MU", "TSLA", "META"):
        bc.check(s, now=NOW)
    assert [a["symbol"] for a in pieces["logged"]] == ["AMD", "NVDA", "MU"]
    # AVOIDs used up their 3; a BUY still has its own
    pieces["patterns"] = [_p("v_reversal", 98.0, 95.0)]
    bc.check("PLTR", now=NOW)
    assert pieces["logged"][-1]["symbol"] == "PLTR" and pieces["logged"][-1]["direction"] == "up"
    pieces["patterns"] = [_p("breakdown", 94.0, 100.0, -6.0)]
    bc.check("META", now=NOW.replace(day=15))             # a new day starts a new count
    assert pieces["logged"][-1]["symbol"] == "META"


def test_a_failed_write_is_tried_again_later(pieces, monkeypatch):
    from src.scanner import scorecard
    calls = []

    def flaky(alerts, now=None):
        calls.append(alerts[0]["symbol"])
        if len(calls) == 1:
            raise ConnectionError("redis down")
        pieces["logged"].extend(alerts)
        return 1
    monkeypatch.setattr(scorecard, "log_alerts", flaky)
    pieces["patterns"] = [_p("breakdown", 94.0, 100.0, -6.0)]
    bc.check("AMD", now=NOW)
    bc.check("AMD", now=NOW)
    assert calls == ["AMD", "AMD"] and len(pieces["logged"]) == 1
    bc.check("AMD", now=NOW)
    assert calls == ["AMD", "AMD"]                         # logged now: not again


def test_the_cache_drops_expired_answers(pieces, monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(bc.time, "time", lambda: t[0])
    monkeypatch.setattr(bc, "datetime", type("D", (), {"now": staticmethod(lambda tz=None: NOW)}))
    for s in ("AMD", "NVDA", "MU"):
        bc.check(s)
    t[0] += bc.CACHE_SECONDS + 1
    bc.check("TSLA")
    assert list(bc._cache) == ["TSLA"]


def test_track_records_from_the_scorecard(monkeypatch):
    from src.scanner import scorecard
    today = datetime.now(tz=ET).date().isoformat()
    recs = [{"kind": "v_reversal", "direction": "up", "date": today, "outcome": {"eod": v, "r": v / 2}}
            for v in (1.0, -1.0, 2.0, 0.5)]
    recs.append({"kind": "v_reversal", "direction": "up", "date": "2020-01-01", "outcome": {"eod": -5.0}})
    monkeypatch.setattr(scorecard, "_load", lambda: recs)
    monkeypatch.setattr(bc, "_records", {"at": 0.0, "rows": {}})
    rows = bc.track_records(now=50.0)
    assert rows[("v_reversal", "up")] == {"n": 4, "right_pct": 75.0, "avg_move": 0.62, "n_r": 4, "avg_r": 0.31}
    monkeypatch.setattr(scorecard, "_load", lambda: [])
    assert bc.track_records(now=50.0 + bc.RECORD_CACHE_SECONDS - 1) is rows      # cached


# --- the real detectors on a real chart -----------------------------------------------------

def _clsk():
    df = pd.read_csv(FIX / "clsk_2026_12_03_5min.csv", index_col=0, parse_dates=True)
    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    return df


@pytest.mark.parametrize("hhmm, kinds, verdict", [
    ("09:55", ["gap_recovery"], "wait"),               # only the gap recovery, which is muted
    ("10:30", ["breakout", "gap_recovery"], "buy"),     # the run off the open is a breakout
])
def test_clsk_on_2026_12_03(monkeypatch, hhmm, kinds, verdict):
    """The real 5-minute bars of CLSK on 2026-12-03 up to each time, through
    the real detectors and the gap scan, then the rules."""
    from src.data import client
    from src.notifications import alert_mute
    from src.scanner import gap_recovery as gr
    from src.scanner import trade_plan
    bars = _clsk()
    at = datetime(2026, 12, 3, *map(int, hhmm.split(":")), tzinfo=ET)
    upto = bars[bars.index <= at.astimezone(timezone.utc)]
    monkeypatch.setattr(client, "get_intraday_multi_bars", lambda syms, minutes_back=0, timeframe_minutes=5: {"CLSK": upto})
    monkeypatch.setattr(gr, "prev_closes", lambda syms, now=None: {"CLSK": 5.81})
    patterns, bars_to = bc._intraday("CLSK", at)
    assert [p.pattern_type for p in patterns] == kinds and bars_to == hhmm
    trade_plan.attach(patterns, {})
    v, reasons = bc.decide(patterns, HOLD, False, lambda k, d: alert_mute.reason_for(k, d, {}), True)
    assert v == verdict, reasons


def test_route(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.api.routes import router
    seen = []
    monkeypatch.setattr(bc, "check", lambda s: seen.append(s) or {"symbol": s.upper(), "verdict": "wait"})
    app = FastAPI()
    app.include_router(router)
    assert TestClient(app).get("/buy-check/clsk").json() == {"symbol": "CLSK", "verdict": "wait"}
    assert seen == ["clsk"]


def test_check_rows_stay_out_of_the_choppy_table():
    from src.scanner import scorecard
    recs = [{"kind": "buy_check", "direction": "down", "choppy": True, "outcome": {"eod": 1.0}},
            {"kind": "v_reversal", "direction": "up", "choppy": True, "outcome": {"eod": 1.0}}]
    choppy = [r for r in scorecard.summarize_by_chop(recs) if r["choppy"]][0]
    assert choppy["alerts"] == 1
