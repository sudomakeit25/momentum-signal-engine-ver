"""Tonight's overnight picks (src/scanner/overnight_picks.py)."""

from __future__ import annotations

import inspect
from datetime import date, datetime, time as dtime, timedelta
from types import SimpleNamespace

import pytest

from src.scanner import overnight_picks as op
from src.scanner.intraday_movers import ET

MON_1540 = datetime(2026, 12, 14, 15, 40, tzinfo=ET)
HOLIDAYS = {date(2026, 12, 25), date(2027, 1, 1)}
EARLY = {date(2026, 12, 24): dtime(13, 0)}


def fake_calendar(start, end):
    """Weekdays closing 16:00, without the holidays, 13:00 on 12-24."""
    out, d = [], start
    while d <= end:
        if d.weekday() < 5 and d not in HOLIDAYS:
            out.append((d, EARLY.get(d, dtime(16, 0))))
        d += timedelta(days=1)
    return out


@pytest.fixture(autouse=True)
def calendar(monkeypatch):
    monkeypatch.setattr(op, "_calendar", fake_calendar)
    monkeypatch.setattr(op, "_sessions", {})


def row(sym, up_pct, sessions=100, avg=0.2, close=50.0, up=None):
    return {"symbol": sym, "sessions": sessions, "opened_higher": up if up is not None else round(up_pct * sessions / 100),
            "opened_higher_pct": up_pct, "overnight_avg": avg, "avg_up_night": 0.7, "avg_down_night": -0.6,
            "last_close": close}


SPY = row("SPY", 56.0)


# --- who is picked -------------------------------------------------------------------

def test_the_rules():
    rows100 = [SPY, row("GE", 63), row("NOC", 62), row("META", 60), row("FDX", 59.9), row("LATE", 64),
               row("LOSER", 64, avg=-0.01), row("CHEAP", 64, close=4.99), row("NEW", 64)]
    rows20 = [row("GE", 70, 20), row("NOC", 50, 20), row("META", 60, 20), row("FDX", 80, 20),
              row("LATE", 45, 20), row("LOSER", 60, 20), row("CHEAP", 60, 20)]        # NEW: no 20-night row
    picks, spy = op.select(rows100, rows20, SPY)
    assert spy == 56.0
    assert [p["symbol"] for p in picks] == ["GE", "NOC", "META"]
    assert picks[0]["edge"] == 7.0 and picks[0]["recent_up"] == 14 and picks[0]["beyond_chance"] is False


def test_edge_and_recent_boundaries():
    picks, _ = op.select([SPY, row("A", 60.0)], [row("A", 50.0, 20)], SPY)          # exactly +4, exactly 50%
    assert [p["symbol"] for p in picks] == ["A"]


def test_beyond_chance_is_ten_points_over_100_nights():
    picks, _ = op.select([SPY, row("A", 66.0), row("B", 65.9)], [row("A", 60, 20), row("B", 60, 20)], SPY)
    assert {p["symbol"]: p["beyond_chance"] for p in picks} == {"A": True, "B": False}
    assert op.chance_band(100) == 10 and op.chance_band(20) == pytest.approx(22.36, abs=0.01)


def test_ranked_by_edge_then_average_night():
    picks, _ = op.select([SPY, row("A", 62, avg=0.1), row("B", 62, avg=0.3), row("C", 65)],
                         [row(s, 60, 20) for s in "ABC"], SPY)
    assert [p["symbol"] for p in picks] == ["C", "B", "A"]


def test_without_spy_nothing_is_picked():
    assert op.select([row("A", 70)], [row("A", 70, 20)], None) == ([], None)


# --- the exchange calendar --------------------------------------------------------------

def test_sessions_follow_the_calendar():
    assert op.session_info(date(2026, 12, 14)) == {"trading": True, "close": dtime(16, 0),
                                                   "next_session": date(2026, 12, 15), "source": "calendar"}
    assert op.session_info(date(2026, 12, 18))["next_session"] == date(2026, 12, 21)            # Friday
    assert op.session_info(date(2026, 12, 24)) == {"trading": True, "close": dtime(13, 0),
                                                   "next_session": date(2026, 12, 28), "source": "calendar"}
    assert op.session_info(date(2026, 12, 25))["trading"] is False


def test_without_the_calendar_weekdays_at_four(monkeypatch):
    def boom(start, end):
        raise ConnectionError("alpaca down")
    monkeypatch.setattr(op, "_calendar", boom)
    assert op.session_info(date(2026, 12, 18)) == {"trading": True, "close": dtime(16, 0),
                                                   "next_session": date(2026, 12, 21), "source": "weekdays"}
    assert op.session_info(date(2026, 12, 19))["trading"] is False


# --- tonight's list -------------------------------------------------------------------

@pytest.fixture
def screen(monkeypatch):
    from src.scanner import gap_stats
    st = {"rows100": [SPY] + [row(f"S{i:02d}", 70 - i * 0.1) for i in range(14)],
          "rows20": [row(f"S{i:02d}", 60, 20) for i in range(14)],
          "ok": True, "earnings": set(), "known": None, "exdiv": {}, "fail": set(), "patient": []}

    def overnight_screen(sessions=20, sort="opened_higher", limit=50, now=None, patient=False):
        st["patient"].append(patient)
        if not st["ok"]:
            return {"ok": False, "retry": True, "rows": [], "note": "The server is busy with a scan; try again in a minute"}
        rows = st["rows100"] if sessions == 100 else st["rows20"]
        return {"ok": True, "rows": rows, "baseline": SPY if sessions == 100 else row("SPY", 55, 20)}

    def reporting_through(syms, today, last):
        st["earnings_through"] = (today, last)
        if "earnings" in st["fail"]:
            raise ConnectionError("nasdaq down")
        return {s for s in syms if s in st["earnings"]}, (set(syms) if st["known"] is None else st["known"])

    def ex_dividend(syms, on):
        if "dividends" in st["fail"]:
            raise ConnectionError("alpaca down")
        st["exdiv_on"] = on
        return {s: v for s, v in st["exdiv"].items() if s in syms}

    monkeypatch.setattr(gap_stats, "overnight_screen", overnight_screen)
    monkeypatch.setattr(op, "_reporting_through", reporting_through)
    monkeypatch.setattr(op, "_ex_dividend", ex_dividend)
    monkeypatch.setattr(op, "record", lambda: {"nights": 4, "up": 3, "avg": 0.21})
    monkeypatch.setattr(op, "_cache", {"at": 0.0, "day": None, "out": None})
    return st


def test_tonight_keeps_ten_and_leaves_out_earnings_and_dividends(screen):
    screen["earnings"] = {"S00"}
    screen["exdiv"] = {"S01": 0.53}
    t = op.tonight(now=MON_1540)
    assert t["ok"] and t["date"] == "2026-12-14" and t["next_session"] == "2026-12-15"
    assert [p["symbol"] for p in t["picks"]] == [f"S{i:02d}" for i in range(2, 12)]
    assert t["left_out"] == [{"symbol": "S00", "why": "reports earnings before the next open"},
                             {"symbol": "S01", "why": "goes ex-dividend $0.53 at the next open"}]
    assert screen["exdiv_on"] == date(2026, 12, 15)
    assert screen["earnings_through"] == (date(2026, 12, 14), date(2026, 12, 15))


def test_friday_checks_monday_for_earnings_and_dividends(screen):
    op.tonight(now=datetime(2026, 12, 18, 15, 30, tzinfo=ET))
    assert screen["earnings_through"] == (date(2026, 12, 18), date(2026, 12, 21))
    assert screen["exdiv_on"] == date(2026, 12, 21)


def test_before_a_holiday_it_looks_past_it(screen):
    op.tonight(now=datetime(2026, 12, 24, 12, 30, tzinfo=ET))
    assert screen["earnings_through"] == (date(2026, 12, 24), date(2026, 12, 28))
    assert screen["exdiv_on"] == date(2026, 12, 28)


def test_unknown_earnings_are_flagged_not_dropped(screen):
    screen["known"] = {"S01"}
    t = op.tonight(now=MON_1540)
    assert {p["symbol"]: p["earnings_known"] for p in t["picks"][:2]} == {"S00": False, "S01": True}


def test_checks_that_fail_are_said_not_hidden(screen):
    screen["fail"] = {"earnings", "dividends"}
    t = op.tonight(now=MON_1540)
    assert t["ok"] and len(t["picks"]) == 10
    assert t["notes"] == ["Earnings dates could not be checked", "Ex-dividend dates could not be checked"]
    assert all(p["earnings_known"] is False for p in t["picks"])         # flagged on every pick


def test_a_busy_screen_passes_through_without_a_second_wait(screen):
    screen["ok"] = False
    t = op.tonight(now=MON_1540)
    assert t["ok"] is False and t["retry"] is True and "busy" in t["note"]
    assert len(screen["patient"]) == 1                                  # the 20-night screen is not asked


# --- the message ----------------------------------------------------------------------

def test_message(screen):
    screen["earnings"] = {"S00"}
    screen["known"] = {f"S{i:02d}" for i in range(14)} - {"S03"}
    t = op.tonight(now=MON_1540)
    m = op.message(t, MON_1540)
    lines = m.splitlines()
    assert lines[0] == "MSE Tonight's overnight picks (Mon Dec 14)"
    assert lines[1] == "Up most nights from close to open, last 100 nights (SPY up 56%):"
    assert lines[2] == "1. S01 $50.00: up 70/100 (+14 on SPY), last 20: 12, avg night +0.20%"
    assert "(earnings date unknown)" in lines[4] and lines[4].startswith("3. S03")
    assert "Left out: S00 (reports earnings before the next open)" in m
    assert "Picks so far: up 3 of 4 nights, avg +0.21%." in m
    assert lines[-1] == "Buy near the close, sell at the open. Past frequencies, not a forecast."


def test_message_with_nothing_picked():
    t = {"picks": [], "left_out": [], "notes": [], "record": {"nights": 0}, "spy_up_pct": 56.0, "spy_sessions": 100,
         "note": "x"}
    assert "No stock clears the bar tonight." in op.message(t, MON_1540)


def test_message_marks_picks_within_chance():
    p = {"symbol": "A", "last_close": 10.0, "up": 61, "sessions": 100, "edge": 5.0, "beyond_chance": False,
         "recent_sessions": 20, "recent_up": 12, "avg_night": 0.1, "earnings_known": True}
    t = {"picks": [p], "left_out": [], "notes": [], "record": {}, "spy_up_pct": 56.0, "spy_sessions": 100, "note": "x"}
    assert "(+5 on SPY) (within chance)" in op.message(t, MON_1540)


# --- when it is sent ---------------------------------------------------------------------

@pytest.fixture
def sending(monkeypatch, screen):
    st = {"sent": [], "logged": [], "ok": True, "today_bars": {}}
    from src.notifications import dispatcher
    monkeypatch.setattr(dispatcher, "dispatch_overnight_picks", lambda body: st["sent"].append(body) or st["ok"])
    from src.scanner import scorecard
    monkeypatch.setattr(scorecard, "log_alerts", lambda alerts, now=None: st["logged"].extend(alerts))
    from src.data import live_price
    monkeypatch.setattr(live_price, "last_trades", lambda syms, now=None: {"S02": 51.0})
    monkeypatch.setattr(op, "_today_closes", lambda syms, today: {s: v for s, v in st["today_bars"].items() if s in syms})
    monkeypatch.setattr(op, "_mem", {})
    from src.data import redis_store
    monkeypatch.setattr(redis_store, "_get_redis", lambda: None)
    return st


@pytest.mark.parametrize("when, due", [
    (datetime(2026, 12, 14, 15, 24, tzinfo=ET), False),
    (datetime(2026, 12, 14, 15, 25, tzinfo=ET), True),          # 35 minutes before the close
    (datetime(2026, 12, 14, 15, 54, tzinfo=ET), True),
    (datetime(2026, 12, 14, 15, 55, tzinfo=ET), False),
    (datetime(2026, 12, 19, 15, 40, tzinfo=ET), False),          # Saturday
    (datetime(2026, 12, 25, 15, 30, tzinfo=ET), False),          # Christmas: no session
    (datetime(2026, 12, 24, 12, 25, tzinfo=ET), True),           # 13:00 close
    (datetime(2026, 12, 24, 15, 30, tzinfo=ET), False),          # long after that close
])
def test_due_window(sending, when, due):
    assert op.due(when) is due


def test_sent_once_a_day_and_logged(sending):
    sending["today_bars"] = {"S03": 50.6}
    assert op.maybe_send(MON_1540) is True
    assert len(sending["sent"]) == 1 and sending["sent"][0].startswith("MSE Tonight's overnight picks")
    assert op.maybe_send(datetime(2026, 12, 14, 15, 45, tzinfo=ET)) is False         # already sent today
    assert len(sending["sent"]) == 1
    prices = {a["symbol"]: a["price"] for a in sending["logged"]}
    assert list(prices) == [f"S{i:02d}" for i in range(10)]
    assert prices["S02"] == 51.0            # live
    assert prices["S03"] == 50.6            # today's bar so far
    assert prices["S04"] == 50.0            # the last completed close
    assert all(a["kind"] == "overnight_pick" and a["direction"] == "up" for a in sending["logged"])
    assert op.due(datetime(2026, 12, 15, 15, 40, tzinfo=ET)) is True                 # tomorrow again


def test_the_send_waits_its_turn_for_the_screen(sending, screen):
    op.maybe_send(MON_1540)
    assert screen["patient"] and all(screen["patient"])


def test_a_busy_screen_is_tried_next_cycle(sending, screen):
    screen["ok"] = False
    assert op.maybe_send(MON_1540) is False and sending["sent"] == []
    assert op.due(MON_1540) is True
    screen["ok"] = True
    assert op.maybe_send(MON_1540) is True


def test_alerts_off_still_marks_the_day(sending):
    """With auto alerts off nothing is sent, and it is not retried every cycle."""
    sending["ok"] = False
    assert op.maybe_send(MON_1540) is False
    assert op.due(MON_1540) is False


# --- warming the screen ------------------------------------------------------------------

@pytest.fixture
def warming(monkeypatch):
    from src.scanner import gap_stats
    started = []
    monkeypatch.setattr(gap_stats, "_refresh_in_background", lambda today: started.append(today))
    monkeypatch.setattr(gap_stats, "_screen_cache", {})
    return started


def test_warm_in_the_hour_before_the_send(warming):
    assert op.warm(datetime(2026, 12, 14, 14, 59, tzinfo=ET)) is False
    assert op.warm(datetime(2026, 12, 14, 15, 0, tzinfo=ET)) is True
    assert op.warm(datetime(2026, 12, 14, 15, 25, tzinfo=ET)) is False         # sending time: the send builds it
    assert op.warm(datetime(2026, 12, 24, 12, 0, tzinfo=ET)) is True           # an hour before a 13:00 close
    assert op.warm(datetime(2026, 12, 25, 15, 10, tzinfo=ET)) is False         # no session
    assert warming == [date(2026, 12, 14), date(2026, 12, 24)]


def test_no_warm_when_today_is_built(warming, monkeypatch):
    from src.scanner import gap_stats
    monkeypatch.setattr(gap_stats, "_screen_cache", {"all": (0.0, {}, date(2026, 12, 14))})
    assert op.warm(datetime(2026, 12, 14, 15, 10, tzinfo=ET)) is False and warming == []


def test_patient_builds_wait_on_the_heavy_guard(monkeypatch):
    from src import heavy
    from src.scanner import gap_stats
    used = []
    monkeypatch.setattr(gap_stats, "_screen_cache", {})
    monkeypatch.setattr(gap_stats, "_build_all", lambda today: {20: {}})
    monkeypatch.setattr(heavy, "run", lambda name, fn, *a, **k: used.append("run") or fn(*a, **k))
    monkeypatch.setattr(heavy, "try_run", lambda name, wait, fn, *a, **k: used.append("try_run") or fn(*a, **k))
    gap_stats._cached_or_build(date(2026, 12, 14), patient=True)
    monkeypatch.setattr(gap_stats, "_screen_cache", {})
    gap_stats._cached_or_build(date(2026, 12, 14))
    assert used == ["run", "try_run"]


# --- the outside data --------------------------------------------------------------------

def test_earnings_through_a_weekend_from_the_nasdaq_calendar(monkeypatch):
    from src.data import earnings_calendar as ec
    asked = []
    by_day = {date(2026, 12, 21): [{"symbol": "GE"}]}
    monkeypatch.setattr(ec, "nasdaq_day", lambda d: asked.append(d) or by_day.get(d, []))
    rep, known = op._reporting_through(["GE", "NOC"], date(2026, 12, 18), date(2026, 12, 21))
    assert rep == {"GE"} and known == {"GE", "NOC"}
    assert asked == [date(2026, 12, 18), date(2026, 12, 19), date(2026, 12, 20), date(2026, 12, 21)]


def test_earnings_fall_back_to_fmp_when_nasdaq_fails(monkeypatch):
    from src.data import earnings_calendar as ec
    monkeypatch.setattr(ec, "nasdaq_day", lambda d: None if d == date(2026, 12, 21) else [])
    seen = []
    monkeypatch.setattr(ec, "_fmp_lookup", lambda syms, days: seen.append(sorted(days)) or ({"GE"}, {"GE"}))
    assert op._reporting_through(["GE", "NOC"], date(2026, 12, 18), date(2026, 12, 21)) == ({"GE"}, {"GE"})
    assert seen == [["2026-12-18", "2026-12-19", "2026-12-20", "2026-12-21"]]


def test_ex_dividend_asks_well_past_the_date_and_matches_the_ex_date(monkeypatch):
    from alpaca.data.historical import corporate_actions
    asked = {}

    class Client:
        def __init__(self, *a, **k):
            pass

        def get_corporate_actions(self, req):
            asked.update(start=req.start, end=req.end, symbols=req.symbols)
            mk = lambda s, ex, rate: SimpleNamespace(symbol=s, ex_date=ex, rate=rate)
            return SimpleNamespace(data={"cash_dividends": [
                mk("KO", date(2026, 12, 15), 0.53), mk("PFE", date(2027, 1, 22), 0.43),
                mk("XOM", date(2026, 12, 15), 1.0)]})

    monkeypatch.setattr(corporate_actions, "CorporateActionsClient", Client)
    out = op._ex_dividend(["KO", "PFE"], date(2026, 12, 15))
    assert out == {"KO": 0.53}                                          # XOM was not asked about
    assert asked["start"] == date(2026, 12, 8) and asked["end"] == date(2026, 12, 15) + timedelta(days=120)


def test_dispatch_follows_the_auto_alert_switch(monkeypatch):
    from src.notifications import dispatcher
    sent = []
    monkeypatch.setattr(dispatcher, "_send_telegram", lambda kind, body: sent.append(kind) or True)
    monkeypatch.setattr(dispatcher, "load_config", lambda: SimpleNamespace(auto_alerts_enabled=False))
    assert dispatcher.dispatch_overnight_picks("x") is False and sent == []
    monkeypatch.setattr(dispatcher, "load_config", lambda: SimpleNamespace(auto_alerts_enabled=True))
    assert dispatcher.dispatch_overnight_picks("x") is True and sent == ["overnight_picks"]


def test_record_counts_only_overnight_picks(monkeypatch):
    from src.scanner import scorecard
    monkeypatch.setattr(scorecard, "_load", lambda: [
        {"kind": "overnight_pick", "outcome": {"night": 0.4}}, {"kind": "overnight_pick", "outcome": {"night": -0.2}},
        {"kind": "overnight_pick", "outcome": {}}, {"kind": "v_reversal", "outcome": {"night": 5.0}}])
    assert op.record() == {"nights": 2, "up": 1, "avg": 0.1}


# --- wiring ---------------------------------------------------------------------------

def test_the_intraday_loop_warms_and_sends():
    from src import main
    loop = inspect.getsource(main._intraday_scan_loop)
    assert loop.index("overnight_picks.warm()") < loop.index("if overnight_picks.due():")
    assert "overnight_picks.maybe_send()" in loop


def test_route(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.api.routes import router
    monkeypatch.setattr(op, "tonight", lambda: {"ok": True, "picks": []})
    app = FastAPI()
    app.include_router(router)
    assert TestClient(app).get("/overnight-picks").json() == {"ok": True, "picks": []}


def test_todays_bar_so_far_is_the_fallback_price(monkeypatch):
    import pandas as pd
    from src.data import client
    idx = lambda *days: pd.DatetimeIndex([pd.Timestamp(d, tz="UTC") + pd.Timedelta(hours=5) for d in days])
    bars = {"NOW": pd.DataFrame({"close": [50.0, 50.6]}, index=idx("2026-12-11", "2026-12-14")),
            "OLD": pd.DataFrame({"close": [40.0]}, index=idx("2026-12-11"))}
    monkeypatch.setattr(client, "get_multi_bars", lambda syms, days=0, **k: {s: bars[s] for s in syms})
    assert op._today_closes(["NOW", "OLD"], date(2026, 12, 14)) == {"NOW": 50.6}


def test_a_failed_price_fetch_still_logs_every_pick(sending, monkeypatch):
    def boom(syms, today):
        raise ConnectionError("alpaca down")
    monkeypatch.setattr(op, "_today_closes", boom)
    from src.data import live_price
    monkeypatch.setattr(live_price, "last_trades", lambda syms, now=None: {})
    assert op.maybe_send(MON_1540) is True
    assert len(sending["logged"]) == 10 and all(a["price"] == 50.0 for a in sending["logged"])


def test_not_sent_once_the_window_has_closed_while_waiting(sending, monkeypatch):
    """Ready only after 15:55 (a long wait for the screen): not sent, not retried."""
    ticks = iter([1000.0, 1000.0 + 16 * 60])             # 15:40 plus 16 minutes
    monkeypatch.setattr(op.time, "monotonic", lambda: next(ticks, 1000.0 + 16 * 60))
    assert op.maybe_send(MON_1540) is False and sending["sent"] == []
    assert op.due(datetime(2026, 12, 14, 15, 50, tzinfo=ET)) is False


def test_a_calendar_failure_is_remembered_for_a_few_minutes(monkeypatch):
    calls, clock = [], [100.0]

    def boom(start, end):
        calls.append(start)
        raise ConnectionError("alpaca down")
    monkeypatch.setattr(op, "_calendar", boom)
    monkeypatch.setattr(op.time, "monotonic", lambda: clock[0])
    for _ in range(4):
        assert op.session_info(date(2026, 12, 14))["source"] == "weekdays"
    assert len(calls) == 1
    clock[0] += op.CALENDAR_RETRY_SECONDS + 1
    monkeypatch.setattr(op, "_calendar", fake_calendar)
    assert op.session_info(date(2026, 12, 14))["source"] == "calendar"
