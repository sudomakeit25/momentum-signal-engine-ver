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


def row(sym, up_pct, sessions=100, avg=0.2, close=50.0, up=None, sd=1.0, typical=None, t=None):
    return {"symbol": sym, "sessions": sessions, "opened_higher": up if up is not None else round(up_pct * sessions / 100),
            "opened_higher_pct": up_pct, "overnight_avg": avg, "avg_up_night": 0.7, "avg_down_night": -0.6,
            "last_close": close, "overnight_sd": sd, "overnight_trimmed": avg if typical is None else typical,
            "paired_t": t}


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


def test_beyond_chance_is_fifteen_points_over_100_nights():
    """Three standard errors, not two: about 190 stocks are compared."""
    picks, _ = op.select([SPY, row("A", 71.0), row("B", 70.9)], [row("A", 60, 20), row("B", 60, 20)], SPY)
    assert {p["symbol"]: p["beyond_chance"] for p in picks} == {"A": True, "B": False}
    assert op.chance_band(100) == 15 and op.chance_band(20) == pytest.approx(33.54, abs=0.01)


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
        spy = next((r for r in st["rows100"] if r["symbol"] == "SPY"), SPY)       # the test's own yardstick
        return {"ok": True, "rows": rows, "baseline": spy if sessions == 100 else row("SPY", 55, 20)}

    def reporting_through(syms, today, last):
        st["earnings_through"] = (today, last)
        st.setdefault("calls", []).append(list(syms))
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
    monkeypatch.setattr(op, "record", lambda kind=op.KIND: {"nights": 4, "up": 3, "avg": 0.21} if kind == op.KIND
                        else {"nights": 2, "up": 1, "avg": 0.4})
    monkeypatch.setattr(op, "_cache", {"at": 0.0, "day": None, "out": None})
    return st


def test_tonight_keeps_ten_and_leaves_out_earnings_and_dividends(screen):
    screen["earnings"] = {"S00"}
    screen["exdiv"] = {"S01": 0.53}
    t = op.tonight(now=MON_1540)
    assert t["ok"] and t["date"] == "2026-12-14" and t["next_session"] == "2026-12-15"
    assert [p["symbol"] for p in t["picks"]] == [f"S{i:02d}" for i in range(2, 12)]
    assert t["left_out"] == [{"symbol": "S00", "why": "reports earnings before the next open", "list": "picks"},
                             {"symbol": "S01", "why": "goes ex-dividend $0.53 at the next open", "list": "picks"}]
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
    assert lines[2] == ("1. S01 $50.00: up 70/100 (+14 on SPY) (within chance), last 20: 12, "
                        "avg night +0.20% (+0.16% after costs)")

    assert "(earnings date unknown)" in lines[4] and lines[4].startswith("3. S03")
    assert "Left out: S00 (reports earnings before the next open)" in m
    # the record sits under its own list, before what was left out
    assert m.index("Picks so far: up 3 of 4 nights, avg +0.21%.") < m.index("Left out:")
    note = lines.index("Buy near the close, sell at the open. Past frequencies, not a forecast.")
    assert lines[note - 1] == "After costs: 2bp on each buy and sell, 0.04% a night."
    assert lines[note + 1:] and all(line.startswith("Left out") for line in lines[note + 1:])   # left out comes last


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


class _Store:
    def __init__(self):
        self.d, self.fail = {}, False

    def get(self, k):
        if self.fail:
            raise TimeoutError("read timed out")
        return self.d.get(k)

    def set(self, k, v):
        self.d[k] = v


def test_a_failed_read_of_the_sent_mark_after_a_restart_does_not_send_again(sending, monkeypatch):
    """It read as "not sent today": tonight's picks went out a second time."""
    from src.data import redis_store
    store = _Store()
    monkeypatch.setattr(redis_store, "_get_redis", lambda: store)
    assert op.maybe_send(MON_1540) is True and len(sending["sent"]) == 1
    monkeypatch.setattr(op, "_mem", {})                                      # what a restart loses
    store.fail = True
    assert op._sent_on() == op.UNKNOWN and op.due(MON_1540) is False
    assert op.maybe_send(datetime(2026, 12, 14, 15, 45, tzinfo=ET)) is False and len(sending["sent"]) == 1
    store.fail = False
    assert op.due(datetime(2026, 12, 14, 15, 50, tzinfo=ET)) is False        # read again: sent today


def test_a_failed_read_does_not_stop_a_send_this_process_knows_nothing_was_stopped(sending, monkeypatch):
    """Not sent yet today and the store answers on the next cycle: the picks still go out."""
    from src.data import redis_store
    store = _Store()
    monkeypatch.setattr(redis_store, "_get_redis", lambda: store)
    store.fail = True
    assert op.maybe_send(MON_1540) is False and sending["sent"] == []
    store.fail = False
    assert op.maybe_send(datetime(2026, 12, 14, 15, 45, tzinfo=ET)) is True and len(sending["sent"]) == 1


def test_this_processes_own_mark_is_enough_when_the_store_fails(sending, monkeypatch):
    from src.data import redis_store
    store = _Store()
    monkeypatch.setattr(redis_store, "_get_redis", lambda: store)
    op.maybe_send(MON_1540)
    store.fail = True
    assert op._sent_on() == "2026-12-14" and op.due(datetime(2026, 12, 14, 15, 45, tzinfo=ET)) is False
    assert op.due(datetime(2026, 12, 15, 15, 40, tzinfo=ET)) is True          # and the next day it is due again


def test_a_failed_write_of_the_sent_mark_does_not_send_again(sending, monkeypatch):
    """Reads work and the write failed: the store still says an earlier day,
    and answering that sent the picks again every cycle."""
    from src.data import redis_store

    class WriteFails(_Store):
        def set(self, k, v):
            raise TimeoutError("write timed out")

    store = WriteFails()
    store.d[op.SENT_KEY] = '{"day": "2026-12-11"}'                          # Friday's mark
    monkeypatch.setattr(redis_store, "_get_redis", lambda: store)
    assert op.maybe_send(MON_1540) is True and len(sending["sent"]) == 1
    assert op._sent_on() == "2026-12-14"                                    # this process's own, the later one
    for minute in (45, 50):
        assert op.maybe_send(datetime(2026, 12, 14, 15, minute, tzinfo=ET)) is False
    assert len(sending["sent"]) == 1


def test_the_stored_mark_wins_when_it_is_the_later_one(sending, monkeypatch):
    from src.data import redis_store
    store = _Store()
    store.d[op.SENT_KEY] = '{"day": "2026-12-14"}'
    monkeypatch.setattr(redis_store, "_get_redis", lambda: store)
    monkeypatch.setattr(op, "_mem", {"day": "2026-12-11"})
    assert op._sent_on() == "2026-12-14"


@pytest.mark.parametrize("stored", ['{"day": 20261214}', '{"day": ["2026-12-14"]}', '{"day": true}', '{"day": null}'])
def test_a_stored_day_that_is_not_text_is_ignored(sending, monkeypatch, stored):
    """Compared with this process's own day it raised, every cycle until a restart."""
    from src.data import redis_store
    store = _Store()
    store.d[op.SENT_KEY] = stored
    monkeypatch.setattr(redis_store, "_get_redis", lambda: store)
    monkeypatch.setattr(op, "_mem", {"day": "2026-12-11"})
    assert op._sent_on() == "2026-12-11" and op.due(MON_1540) is True


def test_a_sent_mark_that_cannot_be_decoded_counts_as_none(sending, monkeypatch):
    from src.data import redis_store
    store = _Store()
    store.d[op.SENT_KEY] = "{not json"
    monkeypatch.setattr(redis_store, "_get_redis", lambda: store)
    assert op._sent_on() is None and op.due(MON_1540) is True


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
    assert op.record() == {"nights": 2, "up": 1, "avg": 0.1, "avg_after_costs": 0.06}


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



# --- biggest average nights ----------------------------------------------------------------

SPY_AVG = row("SPY", 56.0, avg=0.07, typical=0.05)


def test_biggest_average_nights_catch_net():
    """NET to 2026-12-14: up on only 53 of 100 nights, but an average night of
    +0.43% against SPY's +0.07%, still +1.05% over the last 20; its typical
    night, without the biggest and smallest 5%, is only +0.13%."""
    rows100 = [SPY_AVG, row("NET", 53, avg=0.43, typical=0.13, t=1.4, close=309.43), row("GE", 63, avg=0.16),
               row("FLAT", 60, avg=0.07), row("FADING", 55, avg=0.5), row("CHEAP", 50, avg=0.9, close=4.0),
               row("LOUD", 52, avg=0.9, typical=0.6, t=3.2)]
    rows20 = [row("NET", 55, 20, avg=1.05), row("GE", 65, 20, avg=0.1), row("FLAT", 60, 20, avg=0.2),
              row("FADING", 50, 20, avg=-0.1), row("CHEAP", 50, 20, avg=0.3), row("LOUD", 50, 20, avg=0.4)]
    big = op.select_big(rows100, rows20, SPY_AVG, skip={"GE"})
    assert [b["symbol"] for b in big] == ["LOUD", "NET"]
    # FLAT: not above SPY; FADING: negative over the last 20; CHEAP: under $5; GE: already on the first list
    net, loud = big[1], big[0]
    assert net["edge"] == 0.36 and net["typical_night"] == 0.13 and net["few_nights"] is True
    assert net["t"] == 1.4 and net["beyond_chance"] is False
    assert loud["few_nights"] is False and loud["beyond_chance"] is True
    assert op.select_big(rows100, rows20, None, set()) == []


def test_big_beyond_chance_boundary_and_few_nights_boundary():
    """Three standard errors against SPY, night by night; a typical night of
    exactly half the average is not flagged."""
    rows100 = [SPY_AVG, row("A", 50, avg=0.4, t=3.0, typical=0.2), row("B", 50, avg=0.39, t=2.99, typical=0.194),
               row("C", 50, avg=0.38, t=None)]
    rows20 = [row(s, 50, 20, avg=0.1) for s in "ABC"]
    got = {b["symbol"]: (b["beyond_chance"], b["few_nights"]) for b in op.select_big(rows100, rows20, SPY_AVG, set())}
    assert got == {"A": (True, False), "B": (False, True), "C": (False, False)}       # C: no paired test possible


def test_big_ties_are_broken_by_the_evidence():
    rows100 = [SPY_AVG, row("A", 50, avg=0.34, t=0.8), row("B", 50, avg=0.34, t=1.6)]
    rows20 = [row(s, 50, 20, avg=0.1) for s in "AB"]
    assert [b["symbol"] for b in op.select_big(rows100, rows20, SPY_AVG, set())] == ["B", "A"]


def test_tonight_has_both_lists_and_checks_both(screen):
    screen["rows100"] = [SPY_AVG, row("GE", 63, avg=0.16), row("NET", 53, avg=0.43, sd=3.0),
                         row("BE", 51, avg=0.9, sd=4.0), row("XOM", 52, avg=0.3)]
    screen["rows20"] = [row("GE", 65, 20, avg=0.1), row("NET", 55, 20, avg=1.05), row("BE", 50, 20, avg=0.3),
                        row("XOM", 50, 20, avg=0.2)]
    screen["earnings"] = {"BE"}
    screen["exdiv"] = {"XOM": 0.99}
    t = op.tonight(now=MON_1540)
    assert [p["symbol"] for p in t["picks"]] == ["GE"]
    assert [p["symbol"] for p in t["big"]] == ["NET"]
    assert {x["symbol"] for x in t["left_out"]} == {"BE", "XOM"}
    assert t["spy_avg_night"] == 0.07 and t["record_big"] == {"nights": 2, "up": 1, "avg": 0.4}


def test_at_most_five_biggest(screen):
    screen["rows100"] = [SPY_AVG] + [row(f"B{i}", 50, avg=0.9 - i * 0.05) for i in range(8)]
    screen["rows20"] = [row(f"B{i}", 50, 20, avg=0.1) for i in range(8)]
    t = op.tonight(now=MON_1540)
    assert [p["symbol"] for p in t["big"]] == [f"B{i}" for i in range(5)] and t["picks"] == []


def test_message_has_the_second_list(screen):
    screen["rows100"] = [SPY_AVG, row("GE", 63, avg=0.16),
                         row("NET", 53, avg=0.43, typical=0.13, t=1.4, close=309.43)]
    screen["rows20"] = [row("GE", 65, 20, avg=0.1), row("NET", 55, 20, avg=1.05)]
    t = op.tonight(now=MON_1540)
    m = op.message(t, MON_1540)
    assert "Biggest average nights, bigger moves both ways (SPY avg +0.07%, typical +0.05%):" in m
    assert ("1. NET $309.43: avg night +0.43% (+0.39% after costs), typical +0.13% (mostly a few big nights) (within chance), "
            "up 53/100, up nights +0.70% / down -0.60%, last 20 avg +1.05%") in m
    assert "These picks so far: up 1 of 2 nights, avg +0.40%." in m
    # each record under its own list
    assert m.index("1. GE") < m.index("Picks so far") < m.index("Biggest average nights") < m.index("These picks so far")


def test_the_second_list_is_scored_apart(sending, screen):
    screen["rows100"] = [SPY_AVG, row("GE", 63, avg=0.16), row("NET", 53, avg=0.43, sd=3.0)]
    screen["rows20"] = [row("GE", 65, 20, avg=0.1), row("NET", 55, 20, avg=1.05)]
    assert op.maybe_send(MON_1540) is True
    assert {(a["symbol"], a["kind"]) for a in sending["logged"]} == {("GE", "overnight_pick"), ("NET", "overnight_pick_big")}


def test_record_by_list(monkeypatch):
    from src.scanner import scorecard
    monkeypatch.setattr(scorecard, "_load", lambda: [
        {"kind": "overnight_pick", "outcome": {"night": 0.4}},
        {"kind": "overnight_pick_big", "outcome": {"night": -1.0}},
        {"kind": "overnight_pick_big", "outcome": {"night": 2.0}}])
    assert op.record() == {"nights": 1, "up": 1, "avg": 0.4, "avg_after_costs": 0.36}
    assert op.record(op.BIG_KIND) == {"nights": 2, "up": 1, "avg": 0.5, "avg_after_costs": 0.46}



def test_a_missing_night_average_does_not_break_the_message():
    big = {"symbol": "UP", "last_close": 20.0, "avg_night": 0.5, "beyond_chance": True, "up": 100, "sessions": 100,
           "avg_up_night": 0.5, "avg_down_night": None, "recent_sessions": 20, "recent_avg_night": 0.4,
           "typical_night": None, "few_nights": False}
    t = {"picks": [], "big": [big], "spy_avg_night": 0.08, "left_out": [], "notes": [], "record": {},
         "record_big": {}, "spy_up_pct": 56.0, "spy_sessions": 100, "note": "x"}
    assert "up nights +0.50% / down --" in op.message(t, MON_1540)



def test_only_exclusions_that_would_have_made_the_list_are_named(screen, monkeypatch):
    monkeypatch.setattr(op, "MAX_PICKS", 3)
    screen["earnings"] = {"S01", "S10"}          # S10 ranks past the cap
    t = op.tonight(now=MON_1540)
    assert [p["symbol"] for p in t["picks"]] == ["S00", "S02", "S03"]
    assert [x["symbol"] for x in t["left_out"]] == ["S01"]


def test_tonight_asks_for_every_row(screen, monkeypatch):
    from src.scanner import gap_stats
    limits = []
    real = gap_stats.overnight_screen
    monkeypatch.setattr(gap_stats, "overnight_screen", lambda **k: limits.append(k.get("limit")) or real(**k))
    op.tonight(now=MON_1540)
    assert limits == [None, None]



def _big_screen(screen, first: int, extra: list[dict], extra20: list[dict]):
    """`first` first-list candidates S00.. (up 70%, avg 0.2) plus `extra` rows."""
    screen["rows100"] = [SPY_AVG] + [row(f"S{i:02d}", 70 - i * 0.1) for i in range(first)] + extra
    screen["rows20"] = [row(f"S{i:02d}", 60, 20, avg=0.1) for i in range(first)] + extra20


def test_a_first_list_stock_past_the_cap_can_make_the_second_list(screen):
    _big_screen(screen, 12, [], [])
    screen["rows100"][12] = row("S11", 68.9, avg=0.9)            # 12th on the first list, biggest average night
    t = op.tonight(now=MON_1540)
    assert [p["symbol"] for p in t["picks"]] == [f"S{i:02d}" for i in range(10)]
    assert [b["symbol"] for b in t["big"]] == ["S11", "S10"]


def test_an_earnings_stock_left_off_the_first_list_is_named_once(screen):
    _big_screen(screen, 12, [], [])
    screen["earnings"] = {"S00"}
    screen["rows100"][1] = row("S00", 70, avg=0.9)                # would top the second list too
    t = op.tonight(now=MON_1540)
    assert [x["symbol"] for x in t["left_out"]] == ["S00"]
    assert "S00" not in [b["symbol"] for b in t["big"]] + [p["symbol"] for p in t["picks"]]


def test_each_list_is_checked_on_its_own_within_the_fallback_limit(screen):
    """The FMP fallback looks up 30 symbols a call: with 30 first-list
    candidates a second-list stock reporting tonight must still be checked."""
    from src.data import earnings_calendar as ec
    _big_screen(screen, 30, [row("REPORTS", 50, avg=0.9), row("B1", 50, avg=0.5)],
                [row("REPORTS", 50, 20, avg=0.3), row("B1", 50, 20, avg=0.3)])
    screen["earnings"] = {"REPORTS"}
    t = op.tonight(now=MON_1540)
    assert [b["symbol"] for b in t["big"]] == ["B1"] + [f"S{i:02d}" for i in range(10, 14)]
    assert {"symbol": "REPORTS", "why": "reports earnings before the next open", "list": "big"} in t["left_out"]
    calls = screen["calls"]
    assert len(calls) == 2 and "REPORTS" in calls[1]
    assert all(len(c) <= ec._MAX_FMP_FALLBACK for c in calls)
    assert op.MAX_PICKS + op.HEAD_SPARE <= ec._MAX_FMP_FALLBACK and op.BIG_MAX + op.HEAD_SPARE <= ec._MAX_FMP_FALLBACK


def test_only_the_head_of_each_list_is_checked(screen):
    _big_screen(screen, 30, [], [])
    op.tonight(now=MON_1540)
    assert [len(c) for c in screen["calls"]] == [op.MAX_PICKS + op.HEAD_SPARE, op.BIG_MAX + op.HEAD_SPARE]


def test_failed_checks_add_one_note_each(screen):
    _big_screen(screen, 12, [], [])
    screen["fail"] = {"earnings", "dividends"}
    t = op.tonight(now=MON_1540)
    assert t["notes"] == ["Earnings dates could not be checked", "Ex-dividend dates could not be checked"]
    assert t["picks"] and t["big"] and not any(p["earnings_known"] for p in t["picks"] + t["big"])



def test_a_list_fills_from_the_next_batch_when_many_report(screen):
    """8 of the first 17 report earnings in a busy week: the 10th pick comes
    from the next batch, not a short list."""
    _big_screen(screen, 25, [], [])
    screen["earnings"] = {f"S{i:02d}" for i in range(8)}
    t = op.tonight(now=MON_1540)
    assert [p["symbol"] for p in t["picks"]] == [f"S{i:02d}" for i in range(8, 18)]
    assert [x["symbol"] for x in t["left_out"] if x["list"] == "picks"] == [f"S{i:02d}" for i in range(8)]
    first_list_calls = screen["calls"][:2]
    assert [len(c) for c in first_list_calls] == [17, 8] and first_list_calls[1][0] == "S17"
    assert all(len(c) <= 30 for c in screen["calls"])


def test_the_second_list_fills_from_the_next_batch_too(screen):
    extra = [row(f"B{i:02d}", 50, avg=0.9 - i * 0.01) for i in range(15)]
    _big_screen(screen, 3, extra, [row(f"B{i:02d}", 50, 20, avg=0.3) for i in range(15)])
    screen["earnings"] = {f"B{i:02d}" for i in range(10)}
    t = op.tonight(now=MON_1540)
    assert [b["symbol"] for b in t["big"]] == ["B10", "B11", "B12", "B13", "B14"]
    assert [x["symbol"] for x in t["left_out"] if x["list"] == "big"] == [f"B{i:02d}" for i in range(10)]


def test_a_short_list_only_when_the_candidates_run_out(screen):
    _big_screen(screen, 12, [], [])
    screen["earnings"] = {f"S{i:02d}" for i in range(5)}
    t = op.tonight(now=MON_1540)
    assert [p["symbol"] for p in t["picks"]] == [f"S{i:02d}" for i in range(5, 12)]


def test_left_out_is_named_under_its_list(screen):
    _big_screen(screen, 3, [row("BIG", 50, avg=0.9)], [row("BIG", 50, 20, avg=0.3)])
    screen["earnings"] = {"S00", "BIG"}
    t = op.tonight(now=MON_1540)
    assert t["big"] == []
    m = op.message(t, MON_1540)
    assert "Left out: S00 (reports earnings before the next open)" in m
    assert "Left out of the biggest average nights: BIG (reports earnings before the next open)" in m
    # an entry from an older build without a list counts as the first list's
    old = {**t, "left_out": [{"symbol": "OLD", "why": "x"}]}
    assert "Left out: OLD (x)" in op.message(old, MON_1540)


def test_a_full_batch_does_not_check_the_next_one(screen):
    """7 of the first 17 report: the 17th fills the list, so nothing past it
    is looked up."""
    _big_screen(screen, 25, [], [])
    screen["earnings"] = {f"S{i:02d}" for i in range(7)}
    t = op.tonight(now=MON_1540)
    assert [p["symbol"] for p in t["picks"]] == [f"S{i:02d}" for i in range(7, 17)]
    # one check for the first list; the second is the second list's own (S17.. are past the first list's cap)
    assert [len(c) for c in screen["calls"]] == [17, 8] and screen["calls"][1][0] == "S17"
    assert [b["symbol"] for b in t["big"]] == [f"S{i:02d}" for i in range(17, 22)]


def test_an_ex_dividend_stock_is_named_under_the_second_list(screen):
    _big_screen(screen, 3, [row("DIV", 50, avg=0.9), row("B1", 50, avg=0.5)],
                [row("DIV", 50, 20, avg=0.3), row("B1", 50, 20, avg=0.3)])
    screen["exdiv"] = {"DIV": 0.25}
    t = op.tonight(now=MON_1540)
    assert [b["symbol"] for b in t["big"]] == ["B1"]
    assert t["left_out"] == [{"symbol": "DIV", "list": "big", "why": "goes ex-dividend $0.25 at the next open"}]



@pytest.mark.parametrize("bp, night", [(2.0, 0.04), (0, 0.0), (5, 0.1), (0.5, 0.01), (100, 2.0),
                                       (-1, 0.04), (100.5, 0.04), (float("nan"), 0.04), ("abc", 0.04), (None, 0.04)])
def test_the_cost_of_a_night(monkeypatch, bp, night):
    """Two trades a night at settings.overnight_cost_bp each; anything missing,
    negative, over 100 or not a number falls back to 2bp."""
    from config.settings import settings
    monkeypatch.setattr(settings, "overnight_cost_bp", bp)
    assert op.night_cost() == night
    assert op.cost_bp() == (bp if night != 0.04 or bp == 2.0 else 2.0)


def test_the_setting_is_declared():
    from config.settings import Settings
    assert Settings.model_fields["overnight_cost_bp"].default == 2.0
    assert Settings(overnight_cost_bp="3.5").overnight_cost_bp == 3.5          # read from the environment as text


def test_after_costs():
    assert op.after_costs(0.2, 0.04) == 0.16
    assert op.after_costs(0.02, 0.04) == -0.02                                # a small edge can lose after costs
    assert op.after_costs(None, 0.04) is None and op.after_costs("x", 0.04) is None
    assert op.after_costs(0.3333, 0.04) == 0.29
    assert op.after_costs(0.2, 0.1) == 0.1                                     # the cost given, not the setting's


def test_every_pick_and_record_carries_the_figure_at_the_set_cost(screen, monkeypatch):
    from config.settings import settings
    monkeypatch.setattr(settings, "overnight_cost_bp", 5)
    _big_screen(screen, 3, [row("BIG", 50, avg=0.9)], [row("BIG", 50, 20, avg=0.3)])
    t = op.tonight(now=MON_1540)
    assert t["cost_bp"] == 5 and t["night_cost"] == 0.1
    assert [(p["symbol"], p["avg_after_costs"]) for p in t["picks"]] == [("S00", 0.1), ("S01", 0.1), ("S02", 0.1)]
    assert [(b["symbol"], b["avg_after_costs"]) for b in t["big"]] == [("BIG", 0.8)]
    m = op.message(t, MON_1540)
    assert "After costs: 5bp on each buy and sell, 0.10% a night." in m
    assert "1. BIG $50.00: avg night +0.90% (+0.80% after costs), typical" in m
    with_records = {**t, "record": {"nights": 4, "up": 3, "avg": 0.21, "avg_after_costs": 0.11},
                    "record_big": {"nights": 2, "up": 1, "avg": 0.4, "avg_after_costs": 0.3}}
    m = op.message(with_records, MON_1540)
    assert "Picks so far: up 3 of 4 nights, avg +0.21% (+0.11% after costs)." in m
    assert "These picks so far: up 1 of 2 nights, avg +0.40% (+0.30% after costs)." in m


def test_the_record_after_costs_uses_the_unrounded_average(monkeypatch):
    from config.settings import settings
    from src.scanner import scorecard
    recs = [{"kind": op.KIND, "outcome": {"night": v}} for v in (0.333, 0.333, 0.334, -0.001)]
    monkeypatch.setattr(scorecard, "_load", lambda: recs)
    assert op.record() == {"nights": 4, "up": 3, "avg": 0.25, "avg_after_costs": 0.21}
    # a quarter of a basis point a trade: 0.2449 - 0.005 is 0.24; rounding first would give 0.23
    monkeypatch.setattr(settings, "overnight_cost_bp", 0.25)
    monkeypatch.setattr(scorecard, "_load", lambda: [{"kind": op.KIND, "outcome": {"night": 0.2449}}] * 2)
    assert op.record() == {"nights": 2, "up": 2, "avg": 0.24, "avg_after_costs": 0.24}
    monkeypatch.setattr(scorecard, "_load", lambda: [])
    assert op.record() == {"nights": 0, "up": 0, "avg": None, "avg_after_costs": None}


def test_a_build_without_the_figure_reads_as_before():
    t = {"picks": [{"symbol": "A", "last_close": 10.0, "up": 60, "sessions": 100, "edge": 4, "beyond_chance": False,
                    "recent_sessions": 20, "recent_up": 12, "avg_night": 0.2}],
         "big": [], "left_out": [], "notes": [], "record": {"nights": 2, "up": 1, "avg": 0.1},
         "spy_up_pct": 56.0, "spy_sessions": 100, "note": "x"}
    m = op.message(t, MON_1540)
    assert "after costs" not in m.lower() and "avg night +0.20%" in m and "avg +0.10%." in m



@pytest.mark.parametrize("raw, bp", [("3.5", 3.5), ("0", 0.0), ("", 2.0), ("abc", 2.0), ("nan", 2.0),
                                     ("inf", 2.0), ("1e400", 2.0), ("-5", 2.0), ("100.5", 2.0), (None, 2.0)])
def test_a_bad_cost_setting_never_stops_the_server(monkeypatch, raw, bp):
    """Settings are read when the server starts: a blank or wrong value means 2."""
    from config.settings import Settings
    if raw is None:
        monkeypatch.delenv("OVERNIGHT_COST_BP", raising=False)
    else:
        monkeypatch.setenv("OVERNIGHT_COST_BP", raw)
    assert Settings(_env_file=None).overnight_cost_bp == bp


def test_a_long_message_loses_only_what_was_left_out(screen):
    """Telegram takes 4,000 characters and the sender cuts from the end: the
    picks, the cost and the note survive a busy earnings week."""
    from src.notifications import telegram
    _big_screen(screen, 70, [row(f"B{i:02d}", 50, avg=0.9 - i * 0.01) for i in range(40)],
                [row(f"B{i:02d}", 50, 20, avg=0.3) for i in range(40)])
    screen["earnings"] = {f"S{i:02d}" for i in range(40)} | {f"B{i:02d}" for i in range(30)}
    t = op.tonight(now=MON_1540)
    m = op.message(t, MON_1540)
    assert len(m) > telegram.MAX_CHARS
    sent = telegram._fit(m)
    assert len(t["picks"]) == 10 and len(t["big"]) == 5
    for p in t["picks"] + t["big"]:
        assert f" {p['symbol']} $" in sent
    assert "After costs: 2bp on each buy and sell, 0.04% a night." in sent
    assert "Buy near the close, sell at the open. Past frequencies, not a forecast." in sent
    assert sent.endswith("(more not shown)")
