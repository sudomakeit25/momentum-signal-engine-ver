"""The opening trap, a setup followed on paper (src/scanner/opening_trap.py):
its rule on mornings made by hand and by lot, and its record on a clock, a
market and a Redis of the test's own."""

import inspect
import json
import math
import random
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from src.scanner import opening_trap as ot, scorecard

ROOT = Path(__file__).resolve().parent.parent
ET = ot.ET
KEPT = ot.KEY + scorecard.PACKED              # where its record is stored
HOLIDAYS = {date(2026, 11, 26), date(2026, 12, 25), date(2027, 1, 1), date(2027, 1, 18), date(2027, 2, 15), date(2027, 3, 26)}
MONDAY, TUESDAY, WEDNESDAY, THURSDAY = (date(2026, 12, d) for d in (28, 29, 30, 31))

# A first quarter hour from 10.00 to 9.80 that spans 9.70 to 10.05, two bars below it, and up to the other side at 10:10
FELL = [(10.00, 10.05, 9.85, 9.90), (9.90, 9.95, 9.70, 9.75), (9.75, 9.85, 9.72, 9.80),
        (9.80, 9.82, 9.60, 9.65), (9.65, 9.80, 9.55, 9.75),
        (9.76, 9.85, 9.70, 9.80), (9.80, 9.95, 9.78, 9.90), (9.90, 10.00, 9.88, 9.98), (9.98, 10.10, 9.95, 10.08)] + [(10.08, 10.12, 10.00, 10.06)] * 9
QUIET = (9.80, 9.84, 9.76, 9.80)


def but(bars, **changes):
    """Those bars with some put in others' place: b4=(...)."""
    out = list(bars)
    for name, bar in changes.items():
        out[int(name[1:])] = bar
    return out


def turned(bars):
    """The same morning upside down."""
    return [(20 - o, 20 - low, 20 - high, 20 - c) for o, high, low, c in bars]


def quiet(*start):
    return [*start] + [QUIET] * (ot.BARS - len(start))


# ---- the rule

def test_after_a_fall_the_turn_back_up_is_bought():
    assert len(FELL) == ot.BARS == 18 and ot.TIMES[0] == "9:30" and ot.TIMES[-1] == "11:00"
    assert ot.trade(FELL, 1.0) == {"up": True, "in": "9:55", "price": 9.76, "stop": 9.55, "goal": 10.05, "out": "10:10", "exit": 10.05, "how": "goal",
                                   "pct": round(100 * (10.05 / 9.76 - 1), 3)}


def test_after_a_rise_the_same_upside_down_is_sold_short():
    got = ot.trade(turned(FELL), 1.0)
    assert {k: got[k] for k in ("up", "in", "price", "stop", "goal", "out", "how")} == {
        "up": False, "in": "9:55", "price": 10.24, "stop": 10.45, "goal": 9.95, "out": "10:10", "how": "goal"}
    assert got["pct"] == round(-100 * (9.95 / 10.24 - 1), 3) > 0


@pytest.mark.parametrize("bars", [
    pytest.param(quiet(*FELL[:3], (9.80, 10.20, 9.78, 10.10), (10.10, 10.12, 9.90, 9.95)), id="above it and back: never sold short after a fall"),
    pytest.param(quiet(*FELL[:3]), id="never beyond it"),
    pytest.param(quiet(*FELL[:3], (9.80, 9.82, 9.70, 9.75)), id="its low only touched"),
    pytest.param(but(quiet(*FELL[:3]), b2=(9.75, 10.01, 9.72, 10.00)), id="the first quarter hour ended where it began"),
    pytest.param([*FELL[:3]] + [(9.65, 9.69, 9.55, 9.60)] * 15, id="never back inside"),
    pytest.param([*FELL[:3]] + [(9.65, 9.70, 9.55, 9.70)] * 15, id="closed at the edge, not inside"),
])
def test_no_trade(bars):
    assert len(bars) == ot.BARS
    assert ot.trade(bars, 1.0) is None and ot.trade(turned(bars), 1.0) is None


@pytest.mark.parametrize("usual,traded", [(0.35 / 0.25 - 1e-6, True), (0.35 / 0.25 + 1e-6, False), (0.0, False), (-1.0, False), (math.nan, False), (math.inf, False)])
def test_the_first_quarter_hour_spans_a_quarter_of_the_usual_day(usual, traded):
    assert (ot.trade(FELL, usual) is not None) is traded


@pytest.mark.parametrize("bars", [[], FELL[:-1], [*FELL, QUIET], FELL[:3]])
def test_a_morning_that_is_not_whole_is_left_alone(bars):
    assert ot.trade(bars, 1.0) is None


def test_one_bar_can_go_beyond_and_come_back():
    got = ot.trade(but(FELL, b3=(9.80, 9.82, 9.60, 9.78)), 1.0)
    assert (got["in"], got["price"], got["stop"]) == ("9:50", 9.65, 9.6)


def test_the_last_way_in_is_at_ten_to_eleven():
    late = lambda at: [*FELL[:3]] + [QUIET] * (at - 3) + [(9.80, 9.82, 9.60, 9.78)] + [QUIET] * (ot.BARS - at - 1)
    got = ot.trade(late(15), 1.0)
    assert (got["in"], got["price"], got["out"], got["exit"], got["how"]) == ("10:50", 9.8, "11:00", 9.8, "time")
    assert ot.trade(late(16), 1.0) is None and ot.trade(late(17), 1.0) is None


def test_the_stop():
    at = lambda bar: {k: v for k, v in ot.trade(but(FELL, b6=bar), 1.0).items() if k in ("out", "exit", "how", "pct")}
    assert at((9.80, 9.82, 9.55, 9.60)) == {"out": "10:00", "exit": 9.55, "how": "stop", "pct": round(100 * (9.55 / 9.76 - 1), 3)}       # touched is enough
    assert at((9.80, 10.20, 9.50, 10.10))["how"] == "stop"                                  # both in one bar: the worse of the two
    assert at((9.40, 9.60, 9.30, 9.50)) == {"out": "10:00", "exit": 9.4, "how": "stop", "pct": round(100 * (9.4 / 9.76 - 1), 3)}         # opened below it: no better than that
    assert ot.trade(but(FELL, b5=(9.76, 9.85, 9.50, 9.80)), 1.0)["out"] == "9:55"           # in the very bar it was bought in


def test_the_goal_gives_its_own_price_however_far_beyond_it_opens():
    got = ot.trade(but(FELL, b6=(10.40, 10.50, 10.30, 10.45)), 1.0)
    assert (got["out"], got["exit"], got["how"]) == ("10:00", 10.05, "goal")


def test_neither_by_eleven_the_price_of_eleven():
    got = ot.trade([*FELL[:6]] + [(9.80, 9.90, 9.70, 9.80)] * 11 + [(9.80, 9.90, 9.70, 9.71)], 1.0)
    assert (got["out"], got["exit"], got["how"], got["pct"]) == ("11:00", 9.71, "time", round(100 * (9.71 / 9.76 - 1), 3))


@pytest.mark.parametrize("opened", [9.55, 9.5545, 9.40, 10.05, 10.30])
def test_opened_at_the_stop_or_past_the_goal_ends_the_day(opened):
    """The next trap of that day is not taken either: one try a stock and day."""
    again = [(9.80, 9.82, 9.60, 9.65), (9.65, 9.80, 9.50, 9.75), QUIET]
    assert ot.trade([*FELL[:5], (opened, 10.40, 9.30, 9.80), *again] + [QUIET] * 9, 1.0) is None
    assert ot.trade([*FELL[:5], (9.5551, 10.40, 9.56, 9.80), *again] + [QUIET] * 9, 1.0)["price"] == 9.5551      # just far enough from the stop


def test_only_the_first_trap_of_a_day():
    twice = [*FELL[:5], QUIET, (9.80, 9.82, 9.50, 9.52), (9.52, 9.80, 9.45, 9.78)] + [QUIET] * 10
    got = ot.trade(twice, 1.0)
    assert (got["in"], got["out"], got["how"]) == ("9:55", "10:00", "stop")


# CLSK on 2026-10-05 and 2026-10-02, from Yahoo's 5-minute bars
BOUGHT = [(12.88, 12.92, 12.47, 12.4855), (12.48, 12.52, 12.31, 12.3997), (12.4, 12.4299, 12.22, 12.284), (12.28, 12.28, 12.1, 12.19), (12.2, 12.295, 12.18, 12.201),
          (12.21, 12.21, 12.14, 12.16), (12.15, 12.245, 12.13, 12.215), (12.215, 12.43, 12.215, 12.3602), (12.37, 12.435, 12.32, 12.42), (12.425, 12.425, 12.335, 12.345),
          (12.345, 12.345, 12.235, 12.3), (12.295, 12.335, 12.2614, 12.3), (12.275, 12.325, 12.24, 12.2699), (12.275, 12.375, 12.265, 12.365), (12.365, 12.409, 12.3525, 12.385),
          (12.355, 12.39, 12.3347, 12.3505), (12.345, 12.375, 12.2906, 12.3), (12.305, 12.385, 12.3, 12.385)]
SHORT = [(12.945, 13.28, 12.91, 13.13), (13.14, 13.46, 13.13, 13.37), (13.37, 13.3795, 13.21, 13.34), (13.345, 13.3801, 13.23, 13.27), (13.265, 13.315, 13.155, 13.3),
         (13.29, 13.395, 13.24, 13.24), (13.23, 13.455, 13.1901, 13.4456), (13.445, 13.482, 13.405, 13.46), (13.465, 13.4651, 13.323, 13.34), (13.335, 13.34, 13.19, 13.235),
         (13.23, 13.29, 13.205, 13.265), (13.265, 13.2999, 13.23, 13.275), (13.27, 13.27, 13.13, 13.165), (13.165, 13.1999, 13.1318, 13.1568), (13.16, 13.22, 13.135, 13.165),
         (13.165, 13.2, 13.135, 13.17), (13.165, 13.165, 12.93, 12.93), (12.925, 13, 12.9102, 12.935)]


def test_two_mornings_of_clsk():
    """They opened from 12.88 to 12.22 and came back from 12.10; and from 12.91 to 13.46 and came back from 13.48."""
    assert ot.trade(BOUGHT, 0.8415) == {"up": True, "in": "10:10", "price": 12.37, "stop": 12.1, "goal": 12.92, "out": "11:00", "exit": 12.385, "how": "time", "pct": 0.121}
    assert ot.trade(SHORT, 0.8399) == {"up": False, "in": "10:15", "price": 13.335, "stop": 13.482, "goal": 12.91, "out": "11:00", "exit": 12.935, "how": "time", "pct": 3.0}


def second_way(bars, usual):
    """The rule written once more, from its description, without looking at the module."""
    o, h, l, c = zip(*bars)
    top, bottom = max(h[:3]), min(l[:3])
    if (top - bottom) / usual < 0.25 or c[2] == o[0]:
        return None
    if c[2] > o[0]:                                         # turned upside down a short is a purchase
        o, h, l, c, top, bottom = [-x for x in o], [-x for x in l], [-x for x in h], [-x for x in c], -bottom, -top
    below = [k for k in range(3, 18) if l[k] < bottom]
    back = [k for k in range(below[0], 18) if c[k] > bottom] if below else []
    if not back or back[0] > 15:
        return None
    k = back[0]
    paid, stop = o[k + 1], min(l[3:k + 1])
    if (paid - stop) / abs(paid) < 0.0005 or paid >= top:
        return None
    for m in range(k + 1, 18):
        if l[m] <= stop:
            return k + 1, 100 * (min(stop, o[m]) - paid) / abs(paid)
        if h[m] >= top:
            return k + 1, 100 * (top - paid) / abs(paid)
    return k + 1, 100 * (c[17] - paid) / abs(paid)


def by_lot(draw, start=10.0, step=0.06):
    price, bars = start, []
    for _ in range(ot.BARS):
        path = [price]
        for _ in range(5):
            path.append(round(path[-1] + draw.gauss(0, step), 2))
        bars.append((path[0], max(path), min(path), path[-1]))
        price = round(path[-1] + draw.choice((0, 0, 0, draw.gauss(0, step))), 2)
    return bars


def test_four_thousand_mornings_by_lot_come_out_as_with_a_second_program():
    draw, traded = random.Random(28), {"goal": 0, "stop": 0, "time": 0}
    for _ in range(4000):
        bars = by_lot(draw)
        got, want = ot.trade(bars, 1.2), second_way(bars, 1.2)
        assert (got is None) == (want is None), bars
        if got:
            traded[got["how"]] += 1
            assert got["in"] == ot.TIMES[want[0]] and got["pct"] == pytest.approx(want[1], abs=0.0006), bars
    assert min(traded.values()) > 60, traded                # each way out was there often enough to mean something


# ---- the usual day

def daily(rows, last=MONDAY - timedelta(days=4)):
    """Daily bars (open, high, low, close), the last one on `last`, a day apart."""
    days = [last - timedelta(days=len(rows) - 1 - i) for i in range(len(rows))]
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=days)


def test_the_usual_day_is_the_average_true_range_of_the_fourteen_sessions_before():
    rows = [(1, 90, 1, 50.0)] * 3 + [(10, 11, 9, 10.0)] * 13 + [(12, 13, 12, 12.5)]          # the last one opened 2 above the close before it
    assert ot.usual_day(daily(rows), MONDAY) == (pytest.approx(((50 - 9) + 12 * 2 + 3) / 14), 12.5)
    assert ot.usual_day(daily([*rows, (12, 99, 1, 12.0)], last=MONDAY), MONDAY)[1] == 12.5   # the day itself is not in it
    assert ot.usual_day(daily(rows[-15:]), MONDAY) is not None and ot.usual_day(daily(rows[-14:]), MONDAY) is None
    assert ot.usual_day(None, MONDAY) is None and ot.usual_day(pd.DataFrame(), MONDAY) is None


def test_a_session_is_worked_out_for_the_stocks_that_can_be():
    calm = daily([(10, 10.5, 9.5, 10.0)] * 15)
    got = ot.work_out(MONDAY, {"RIOT": FELL, "CLSK": turned(FELL), "HUT": FELL, "MARA": quiet(*FELL[:3]), "WULF": FELL}, {
        "RIOT": calm, "CLSK": calm, "MARA": calm, "HUT": daily([(10, 10.5, 9.5, 10.0)] * 14), "COIN": calm,
        "WULF": daily([(10, 10.5, 9.5, 10.0)] * 14 + [(7, 7.2, 6.9, 7.1)])})
    assert (got["id"], got["date"], got["stocks"]) == ("2026-12-28", "2026-12-28", 3)        # HUT has too short a past, WULF opened 41% above its last close
    assert [(t["symbol"], t["up"]) for t in got["trades"]] == [("CLSK", False), ("RIOT", True)]
    assert ot.work_out(MONDAY, {"WULF": FELL}, {"WULF": daily([(10, 10.5, 9.5, 10.0)] * 14 + [(7, 7.2, 6.9, 7.2)])})["stocks"] == 1       # 39%


# ---- the record

class Redis:
    def __init__(self):
        self.data, self.sets, self.broken = {}, 0, set()

    def get(self, key):
        if "get" in self.broken:
            raise ConnectionError("upstash unreachable")
        return self.data.get(key)

    def set(self, key, value, ex=None):
        if "set" in self.broken:
            raise ConnectionError("upstash unreachable")
        self.sets += 1
        self.data[key] = value


def close_of(day):
    return None if day.weekday() > 4 or day in HOLIDAYS else dtime(13) if day == date(2026, 12, 24) else dtime(16)


def closes(start, end):
    days = (start + timedelta(days=n) for n in range((end - start).days + 1))
    return {d: close_of(d) for d in days if close_of(d)}


@pytest.fixture
def env(monkeypatch):
    """The fourteen stocks from November on, each session's morning made by lot from its own seed."""
    from src.data import client, redis_store, sessions as calendar
    from src.scanner import scorecard
    st = SimpleNamespace(redis=Redis(), asked=[], calendar_to=date(2099, 1, 1), clock=1000.0, short={}, fail=set(), no_daily=set(), mix=False, around=False)

    def mornings(data_client, symbols, **fields):
        day = fields["start"].astimezone(ET).date()
        st.asked.append((day, tuple(symbols), fields))
        if day in st.fail:
            raise ConnectionError("alpaca unreachable")
        rows, index = [], []
        for sym in symbols:
            draw = random.Random(f"{sym} {day}")
            bars = by_lot(draw)[:ot.BARS - (1 if sym in st.short.get(day, ()) else 0)]
            around = {-1: (1.0, 99.0, 0.5, 50.0), ot.BARS: (99.0, 99.0, 0.5, 1.0)} if st.around else {}
            for k, bar in {**dict(enumerate(bars)), **around}.items():
                rows.append((*bar, 1000.0)), index.append((sym, pd.Timestamp(datetime.combine(day, dtime(9, 30), tzinfo=ET) + timedelta(minutes=5 * k)).tz_convert("UTC")))
        if st.mix:
            both = list(zip(rows, index))
            random.Random(1).shuffle(both)
            rows, index = map(list, zip(*both))
        frame = pd.DataFrame(rows, columns=["open", "high", "low", "close", "volume"], index=pd.MultiIndex.from_tuples(index, names=["symbol", "timestamp"]) if index else None)
        return list(symbols), frame

    def bars(symbols, timeframe=None, days=200, max_age=None):
        st.asked.append(("daily", tuple(symbols), days))
        first, out = st.now.date() - timedelta(days=days), {}
        for sym in symbols:
            if sym in st.no_daily:
                continue
            draw, when = random.Random(sym), [d for d in (date(2026, 11, 2) + timedelta(days=n) for n in range(150)) if close_of(d) and d <= st.now.date()]
            rows = [(10.0, 10 + 0.5 + draw.random() / 5, 10 - 0.5 - draw.random() / 5, 10.0, 1e6) for _ in when]
            frame = pd.DataFrame(rows, columns=["open", "high", "low", "close", "volume"], index=pd.to_datetime([f"{d}T05:00:00Z" for d in when]))
            frame = frame[[d >= first for d in when]]
            out[sym] = frame.sample(frac=1, random_state=1) if st.mix else frame
        return out

    monkeypatch.setattr(client, "_get_data_client", lambda: None)
    monkeypatch.setattr(client, "_stock_bars", mornings)
    monkeypatch.setattr(client, "get_multi_bars", bars)
    monkeypatch.setattr(redis_store, "_get_redis", lambda: st.redis)
    monkeypatch.setattr(scorecard, "_get_redis", lambda: st.redis)
    for name, fresh in (("_mem", None), ("_loaded_at", 0.0), ("_read_ok", False)):         # the main record, as other tests may have left it
        monkeypatch.setattr(scorecard, name, fresh)

    def read(start, end):
        if end > st.calendar_to:
            raise ConnectionError("alpaca unreachable")
        return closes(start, end)
    for name, fresh in (("_read", read), ("_closes", {}), ("_known", None), ("_retry_at", 0.0), ("_reading", False)):
        monkeypatch.setattr(calendar, name, fresh)
    monkeypatch.setattr(ot, "time", SimpleNamespace(monotonic=lambda: st.clock))

    def at(day, hour=11, minute=30):
        st.now = datetime.combine(day, dtime(hour, minute), tzinfo=ET)
        return st.now
    st.at = at
    st.run = lambda day, hour=11, minute=30: ot.run(at(day, hour, minute))
    st.saved = lambda: scorecard._unpack(st.redis.data[KEPT])
    st.restart = lambda: ot._mem.update(ot._start())
    st.view = lambda: ot.view(st.now)
    st.days = lambda: [r["date"] for r in st.saved()] if KEPT in st.redis.data else []
    return st


def test_nothing_before_the_first_session_it_follows(env):
    from src.data import sessions as calendar
    env.calendar_to = date(2026, 1, 1)                                     # nor is the calendar needed to know that
    for day, hour in ((date(2026, 12, 24), 15), (date(2026, 12, 27), 20), (MONDAY, 9), (MONDAY, 11)):
        assert not ot.due(env.at(day, hour, 29)) and env.run(day, hour, 29) is None and env.view()["waiting"] == [] and calendar._retry_at == 0.0
    assert env.asked == [] and env.redis.data == {}
    assert ot.SINCE == MONDAY and str(ot.SINCE) > ot.TESTED["to"]           # none of the sessions it was tested on


def test_a_morning_is_worked_out_once_when_its_prices_are_in(env):
    assert ot.due(env.at(MONDAY))
    said = env.run(MONDAY)
    (day, symbols, asked), = [a for a in env.asked if a[0] != "daily"]
    assert (day, symbols) == (MONDAY, ot.COINS) and len(set(ot.COINS)) == 14 and "CLSK" in ot.COINS
    assert (asked["start"], asked["end"]) == (datetime(2026, 12, 28, 9, 30, tzinfo=ET), datetime(2026, 12, 28, 10, 59, tzinfo=ET))   # half an hour old: the free feed gives them
    assert (asked["timeframe"].amount_value, asked["timeframe"].unit_value.value, asked["adjustment"].value) == (5, "Min", "all")
    (session,) = env.saved()
    assert (session["date"], session["stocks"]) == ("2026-12-28", 14) and 0 < len(session["trades"]) < 14
    assert said == f"{len(session['trades'])} trades on 2026-12-28"
    # what is saved is what the rule makes of that morning
    before = env.asked[:]
    usual = {s: ot.usual_day(ot_clean(env, s), MONDAY) for s in ot.COINS}
    want = {s: got for s in ot.COINS if (got := ot.trade(by_lot(random.Random(f"{s} {MONDAY}")), usual[s][0]))}
    assert {t["symbol"]: {k: v for k, v in t.items() if k != "symbol"} for t in session["trades"]} == want
    del env.asked[len(before):]
    # and nothing is asked for or written again, by this process or the next
    assert not ot.due(env.at(MONDAY, 15, 0)) and env.run(MONDAY, 15) is None
    env.restart()
    assert ot.due(env.at(MONDAY, 15, 10)) and env.run(MONDAY, 15, 10) is None and not ot.due(env.now)
    assert env.asked == before and env.redis.sets == 1


def ot_clean(env, sym):
    from src.data import client
    from src.scanner.probability_map import clean_bars
    return clean_bars(client.get_multi_bars([sym], days=60)[sym])


@pytest.mark.parametrize("how", ["mix", "around"])
def test_bars_in_any_order_or_from_around_the_morning_make_the_same_trades(env, how):
    env.short[MONDAY] = ("CLSK",)
    env.run(MONDAY)
    first = env.saved()
    assert first[0]["stocks"] == 13
    env.redis.data.clear(), env.restart()
    setattr(env, how, True)
    env.run(MONDAY)
    assert env.saved() == first


def test_sessions_the_server_slept_through_are_caught_up_on(env):
    want = ["2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31", "2027-01-04", "2027-01-05", "2027-01-06"]             # no New Year's Day, no weekend
    said = env.run(date(2027, 1, 6))
    assert said.endswith(" trades on " + ", ".join(want[:5])) and env.days() == want[:5]
    assert ot.due(env.now)                                                                   # two are left
    assert env.run(date(2027, 1, 6), 11, 40).endswith(", ".join(want[5:])) and env.days() == want and not ot.due(env.now)
    caught = env.saved()
    env.redis.data.clear(), env.restart()                                                    # day by day they come out the same
    for day in want:
        env.run(date.fromisoformat(day))
    assert env.saved() == caught


def test_a_hole_in_the_record_is_filled(env):
    for day in (MONDAY, TUESDAY, WEDNESDAY):
        env.run(day)
    whole = env.saved()
    env.redis.data[KEPT] = scorecard._pack([whole[0], whole[2]])
    env.restart()
    assert env.view()["waiting"] == ["2026-12-29"]
    assert env.run(WEDNESDAY, 13).endswith("on 2026-12-29") and sorted(env.saved(), key=lambda r: r["date"]) == whole != env.saved()
    got = env.view()                                                       # in the order of the days, however they came in
    assert got["latest"] == "2026-12-30" and got["waiting"] == [] and [t["day"] for t in got["trades"]] == sorted((t["day"] for t in got["trades"]), reverse=True)


def test_prices_that_cannot_be_read_are_asked_for_again_later(env):
    env.fail.add(MONDAY)
    with pytest.raises(ConnectionError):
        env.run(MONDAY)
    assert env.redis.data == {} and not ot.due(env.at(MONDAY, 11, 40))
    env.clock += 1799                                                      # half an hour, less a second
    assert not ot.due(env.at(MONDAY, 11, 59))
    env.clock += 1
    env.fail.clear()
    assert ot.due(env.at(MONDAY, 12, 0)) and env.run(MONDAY, 12) and env.days() == ["2026-12-28"]


def test_a_morning_most_stocks_lack_is_not_taken_for_a_quiet_one(env):
    env.run(MONDAY)
    env.short[TUESDAY] = ot.COINS[:7]                                      # a bar short: seven are left, half of them
    assert env.run(TUESDAY) and env.saved()[-1]["stocks"] == 7
    env.short[WEDNESDAY] = ot.COINS[:8]
    with pytest.raises(RuntimeError, match="only 6 stocks have their prices of 2026-12-30"):
        env.run(WEDNESDAY)
    assert env.days() == ["2026-12-28", "2026-12-29"]
    env.clock += ot.RETRY_EVERY
    env.short[THURSDAY] = ()
    with pytest.raises(RuntimeError, match="only 6"):
        env.run(date(2027, 1, 1), 12)                                      # two days later it is still waited for, and the ones after it with it
    assert env.days() == ["2026-12-28", "2026-12-29"]
    env.clock += ot.RETRY_EVERY
    assert env.run(date(2027, 1, 2), 12).endswith("on 2026-12-30, 2026-12-31")       # three days: what there is
    assert [r["stocks"] for r in env.saved()] == [14, 7, 6, 14]


def test_what_was_worked_out_before_such_a_morning_is_kept(env):
    env.short[TUESDAY] = ot.COINS
    with pytest.raises(RuntimeError, match="only 0 stocks have their prices of 2026-12-29"):
        env.run(TUESDAY)
    assert env.days() == ["2026-12-28"]


def test_without_daily_prices_nothing_is_kept_however_old_the_session(env):
    env.no_daily = set(ot.COINS[:8])
    with pytest.raises(RuntimeError, match="daily prices"):
        env.run(date(2027, 1, 20))
    assert env.redis.data == {}


def test_a_record_that_cannot_be_read_is_not_written_over(env):
    env.run(MONDAY)
    kept = env.redis.data[KEPT]
    env.restart()
    env.redis.broken = {"get"}
    with pytest.raises(RuntimeError, match="could not be read"):
        env.run(TUESDAY)
    assert env.redis.data[KEPT] == kept and env.redis.sets == 1 and env.view()["ok"] is False
    env.redis.broken, env.clock = set(), env.clock + ot.RETRY_EVERY
    assert env.run(TUESDAY, 12) and env.days() == ["2026-12-28", "2026-12-29"]


def test_a_session_that_could_not_be_stored_is_worked_out_again_after_a_restart(env):
    env.redis.broken = {"set"}
    env.run(MONDAY)
    assert env.redis.data == {} and ot.view()["sessions"] == 1             # shown from memory
    env.redis.broken = set()
    env.restart()
    assert env.run(MONDAY, 14) and env.days() == ["2026-12-28"]


def test_first_requests_at_the_same_moment_share_one_record(env, monkeypatch):
    """Each with a record of its own, all but the last to make one would say that it could not be read."""
    from src.scanner import scorecard
    made, slow, start = [], scorecard.Store, threading.Barrier(6)
    monkeypatch.setattr(scorecard, "Store", lambda *a: (made.append(a), time.sleep(0.05), slow(*a))[2])
    env.at(MONDAY)

    def one(_):
        start.wait(5)
        return env.view()["ok"], ot._store()
    with ThreadPoolExecutor(6) as pool:
        got = list(pool.map(one, range(6)))
    assert made == [(ot.KEY, ot.MOST, 3650)] and all(ok and store is got[0][1] for ok, store in got)


def test_it_does_not_bring_the_broker_along():
    """Every test's setup imports it: with the broker's library each of them would load that, and print its warning."""
    said = subprocess.run([sys.executable, "-c", "import sys, src.scanner.opening_trap as t; print('alpaca' in sys.modules, t._mem)"], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert said.stdout.strip() == "False {'done_for': None, 'failed_at': None, 'store': None}", said.stderr[-500:]


def test_no_calendar_no_work(env):
    """New Year's Day looks like any other Friday then: nothing is worked out, and no day is called missing."""
    env.calendar_to = date(2026, 12, 1)
    friday = date(2027, 1, 1)
    assert not ot.due(env.at(friday)) and env.run(friday) is None and env.asked == []
    assert env.view()["waiting"] is None and env.view()["ok"]


def test_a_holiday_is_not_called_missing_while_the_calendar_cannot_be_read(env, monkeypatch):
    from src.data import sessions as calendar
    morning = env.at(date(2027, 1, 20), 8)
    for _ in range(3):
        env.run(date(2027, 1, 19), 15)
    env.at(date(2027, 1, 20), 8)
    whole = env.view()
    assert whole["sessions"] == 15 and whole["waiting"] == []              # January 1 and 18 are holidays
    calendar_mem = (("_known", None), ("_closes", {}), ("_retry_at", 0.0))
    for name, fresh in calendar_mem:
        monkeypatch.setattr(calendar, name, fresh)
    env.calendar_to = date(2026, 12, 1)
    assert ot.view(morning) == {**whole, "waiting": None}                  # it cannot be read
    for name, fresh in (*calendar_mem, ("_reading", True), ("_reading_since", time.monotonic() - 60)):
        monkeypatch.setattr(calendar, name, fresh)
    env.calendar_to = date(2099, 1, 1)
    assert ot.view(morning) == {**whole, "waiting": None}                  # another part of the app has been reading it for a minute
    monkeypatch.setattr(calendar, "_reading", False)
    assert ot.view(morning) == whole


def test_a_calendar_that_does_not_reach_both_ends_will_not_do(env, monkeypatch):
    from src.data import sessions as calendar
    env.calendar_to = date(2027, 1, 15)                                    # the first session can be read, this day's months cannot
    assert not ot.due(env.at(date(2027, 2, 16))) and env.run(date(2027, 2, 16)) is None and env.view()["waiting"] is None
    start, end = date(2027, 1, 24), date(2027, 5, 18)                       # and the other way round: other parts of the app have read the last months
    for name, now in (("_known", (start, end)), ("_closes", closes(start, end)), ("_retry_at", 0.0)):
        monkeypatch.setattr(calendar, name, now)
    env.calendar_to = date(2026, 12, 1)
    assert not ot.due(env.at(date(2027, 5, 4))) and env.run(date(2027, 5, 4)) is None and env.view()["waiting"] is None and env.asked == []


def test_a_server_that_starts_months_later_still_knows_the_first_sessions(env):
    """One reading of the calendar goes back a hundred days."""
    june = date(2027, 6, 1)
    assert ot.due(env.at(june)) and env.run(june) and env.days() == ["2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31", "2027-01-04"]


@pytest.mark.parametrize("price", [math.nan, math.inf, 0.0, -9.8])
def test_a_bar_without_a_price_leaves_its_stock_out(env, monkeypatch, price):
    from src.data import client
    whole = client._stock_bars

    def spoiled(*a, **k):
        symbols, frame = whole(*a, **k)
        frame.iloc[[i for i, (sym, _) in enumerate(frame.index) if sym == "CLSK"][5], 3] = price
        return symbols, frame
    monkeypatch.setattr(client, "_stock_bars", spoiled)
    env.run(MONDAY)
    (session,) = env.saved()
    assert session["stocks"] == 13 and "CLSK" not in {t["symbol"] for t in session["trades"]}
    json.dumps(env.view(), allow_nan=False)


def test_a_day_of_failures_is_not_shown_as_a_quiet_one(env):
    assert (env.at(MONDAY, 11, 29), env.view()["waiting"])[1] == []
    assert (env.at(MONDAY), env.view()["waiting"])[1] == ["2026-12-28"]
    env.fail.add(MONDAY)
    for hour in (12, 13, 14):
        with pytest.raises(ConnectionError):
            env.run(MONDAY, hour)
        env.clock += 1800
    got = env.view()
    assert (got["ok"], got["sessions"], got["waiting"]) == (True, 0, ["2026-12-28"])
    env.fail.clear()
    env.run(TUESDAY)
    assert env.view()["waiting"] == [] and env.view()["sessions"] == 2


def test_it_ends_after_its_last_session(env, monkeypatch):
    monkeypatch.setattr(ot, "MOST", 3)
    env.run(date(2027, 1, 6))
    assert env.days() == ["2026-12-28", "2026-12-29", "2026-12-30"] and not ot.due(env.now)
    env.restart()
    assert env.run(date(2027, 2, 3)) is None and env.redis.sets == 1


def test_all_of_its_sessions_are_kept(env):
    """The main record keeps five weeks. This one is judged after sixty sessions, and a year of them has room."""
    store = ot._store()
    assert store.max_records >= ot.MOST > ot.NEEDED == 60 and store.keep_days > 366 and store.key == "mse:opening_trap:v1"


def test_no_alert_and_nothing_in_the_main_record(env, monkeypatch):
    from src.notifications import dispatcher
    from src.scanner import scorecard
    from src.trading import auto_trader, paper
    for module in (dispatcher, auto_trader, paper):
        for name, thing in vars(module).copy().items():
            if inspect.isfunction(thing) and thing.__module__ == module.__name__:
                monkeypatch.setattr(module, name, lambda *a, _n=name, **k: pytest.fail(f"{_n} was called"))
    assert env.run(MONDAY)
    assert list(env.redis.data) == [KEPT] and scorecard._load() == [] and scorecard.went_out() == []
    assert "notifications" not in inspect.getsource(ot) and "trading" not in inspect.getsource(ot).replace("trading_client", "")


# ---- how it is doing

def of(day, *pcts, how="time", symbol="RIOT"):
    return [{"day": f"2027-01-{day:02d}", "symbol": symbol, "pct": p, "how": how} for p in pcts]


def test_the_figures_by_hand():
    trades = of(4, 2.0, 1.0, how="goal") + of(5, -1.5, how="stop") + of(6, 0.0)
    assert ot.stats(trades) == {"n": 4, "won_pct": 50, "avg_pct": 0.38, "give_pct": None, "goal": 2, "stop": 1, "time": 1}
    assert ot.stats([]) is None


def test_give_or_take_counts_days_not_trades():
    """Ten stocks that move as one on a day say no more than one of them does."""
    draw = random.Random(3)
    days = [draw.gauss(0.3, 1.0) for _ in range(28)]
    one, ten = ([t for i, p in enumerate(days) for t in of(i + 1, *[p] * times)] for times in (1, 10))
    avg = sum(days) / 28
    want = round(2 * math.sqrt(sum((p - avg) ** 2 for p in days)) / 28, 2)
    assert ot.stats(one)["give_pct"] == ot.stats(ten)["give_pct"] == want > 0.2
    assert ot.stats(ten[::-1]) == ot.stats(ten) and ot.stats(ten)["n"] == 280
    assert ot.stats(one[:10])["give_pct"] is not None and ot.stats(one[:9])["give_pct"] is None


def sessions_with(*pcts):
    """A session a day with one trade each, of these results; None: without one."""
    days = [str(ot.SINCE + timedelta(days=n)) for n in range(len(pcts))]
    return [{"id": d, "date": d, "stocks": 14, "trades": [] if p is None else [{"symbol": "RIOT", "pct": p, "how": "time"}]} for d, p in zip(days, pcts)]


@pytest.mark.parametrize("avg,apart,give,holds", [
    (0.44, 1.162, 0.30, True), (0.31, 1.162, 0.30, True), (0.30, 1.162, 0.30, False), (0.21, 0.2, 0.05, True), (0.20, 0.2, 0.05, False),
    (0.0, 1.162, 0.30, False), (-0.9, 0.2, 0.05, False)])
def test_whether_it_holds_is_said_after_sixty_sessions_and_once(avg, apart, give, holds):
    """Above its give or take, and above the costs. Later sessions, however good or bad, are no second try."""
    first = [avg + apart, avg - apart] * 30
    said = {"holds": holds, "avg_pct": pytest.approx(avg), "give_pct": give}
    assert ot.verdict(sessions_with(*first)) == said and ot.verdict(sessions_with(*first[:59])) is None
    for later in (9.0, -9.0):
        assert ot.verdict(sessions_with(*first, *[later] * 190)) == said


@pytest.mark.parametrize("one", ot.COINS)
def test_every_stock_counts_in_whether_it_holds(one):
    """Thirteen that do nothing and one that gains 14% a day: 1% on average, whichever it is."""
    records = [{**r, "trades": [{"symbol": s, "pct": 14.0 if s == one else 0.1 if n % 2 else -0.1, "how": "time"} for s in ot.COINS]} for n, r in enumerate(sessions_with(*[None] * 60))]
    assert ot.verdict(records) == {"holds": True, "avg_pct": 1.0, "give_pct": round(2 * math.sqrt(60 * 1.3 ** 2) / 840, 2)}


def test_sixty_sessions_with_hardly_a_trade_prove_nothing():
    assert ot.verdict(sessions_with(*[None] * 60)) == {"holds": False, "avg_pct": None, "give_pct": None}
    assert ot.verdict(sessions_with(*[5.0] * 9, *[None] * 51)) == {"holds": False, "avg_pct": 5.0, "give_pct": None}
    assert ot.verdict([]) is None


def test_what_the_tests_said_is_what_these_figures_are_made_of():
    """The same shape as the live ones. The short test was enough to follow it: above twice its standard error and the costs.
    The long one, of every session before, found nothing: the card's "It does not work" is made for these figures."""
    for test in (ot.TESTED, ot.LONG):
        for t in (test["all"], test["clsk"]):
            assert set(t) == set(ot.stats(of(4, 1.0))) and t["goal"] + t["stop"] + t["time"] == t["n"]
        assert test["clsk"]["n"] < test["all"]["n"] <= test["sessions"] * len(ot.COINS)
    assert ot.TESTED["sessions"] == ot.NEEDED and ot.TESTED["all"]["avg_pct"] > max(ot.TESTED["all"]["give_pct"], ot.COSTS)
    assert all(abs(t["avg_pct"]) < t["give_pct"] for t in (ot.LONG["all"], ot.LONG["clsk"]))
    assert ot.LONG["from"] < ot.LONG["to"] < ot.TESTED["from"] < ot.TESTED["to"] < str(ot.SINCE)
    assert 0.95 < ot.LONG["sessions"] / len(pd.bdate_range(ot.LONG["from"], ot.LONG["to"])) < 0.97        # nine or ten holidays a year
    passed, stretches = map(int, re.search(r"(\d+) of the (\d+) stretches of 60 sessions in LONG pass", ot.__doc__).groups())
    assert stretches == ot.LONG["sessions"] - ot.NEEDED + 1 and ot.LONG["pass_pct"] == round(100 * passed / stretches) == 2


def test_the_page_before_the_first_session(env):
    env.at(MONDAY, 8)
    assert env.view() == {"ok": True, "since": "2026-12-28", "needed": 60, "costs_pct": 0.2, "stocks": list(ot.COINS), "tested": ot.TESTED, "long": ot.LONG,
                         "sessions": 0, "latest": None, "waiting": [], "judged": None, "all": None, "clsk": None, "trades": []}


def test_the_page_after_some(env):
    days = [MONDAY, TUESDAY, WEDNESDAY, THURSDAY, date(2027, 1, 4), date(2027, 1, 5), date(2027, 1, 6)]
    for day in days:
        env.run(day)
    trades = [{"day": r["date"], **t} for r in env.saved() for t in r["trades"]]
    got = env.view()
    assert (got["sessions"], got["latest"], got["judged"], got["waiting"]) == (7, "2027-01-06", None, [])
    assert got["all"] == ot.stats(trades) and got["clsk"] == ot.stats([t for t in trades if t["symbol"] == "CLSK"]) and got["all"]["n"] > ot.SHOWN
    assert len(got["trades"]) == ot.SHOWN and [t["day"] for t in got["trades"]] == sorted((t["day"] for t in trades), reverse=True)[:ot.SHOWN]
    latest = [t for t in got["trades"] if t["day"] == "2027-01-06"]
    assert latest == [t for t in trades if t["day"] == "2027-01-06"] and [t["symbol"] for t in latest] == sorted(t["symbol"] for t in latest)
    json.dumps(got, allow_nan=False)


def test_the_page_after_sixty_sessions(env):
    last = date(2027, 3, 26)                                                # Good Friday: the sixty-first session is the day before
    for _ in range(13):
        assert ot.due(env.at(last))
        ot.run(env.now)
    got = env.view()
    assert not ot.due(env.now) and got["sessions"] == len(env.saved()) == 61 and got["latest"] == "2027-03-25" and got["waiting"] == []
    first = ot.stats([{"day": r["date"], **t} for r in env.saved()[:60] for t in r["trades"]])
    assert {k: got["judged"][k] for k in ("avg_pct", "give_pct")} == {k: first[k] for k in ("avg_pct", "give_pct")} and got["judged"]["holds"] in (True, False)
    assert got["all"]["n"] > first["n"] and got["clsk"]["n"] > 10


def test_a_spoiled_record_does_not_break_the_page(env):
    env.redis.data[KEPT] = scorecard._pack([{"id": "2026-12-28", "date": "2026-12-28"}])
    assert ot.view()["ok"] is False and (ot.view()["tested"], ot.view()["long"]) == (ot.TESTED, ot.LONG)


def test_without_redis_it_is_kept_in_memory(env, monkeypatch):
    from src.data import redis_store
    from src.scanner import scorecard
    monkeypatch.setattr(redis_store, "_get_redis", lambda: None)
    monkeypatch.setattr(scorecard, "_get_redis", lambda: None)
    assert env.run(MONDAY) and ot.view()["sessions"] == 1 and env.run(TUESDAY) and ot.view()["sessions"] == 2


def test_its_address(env):
    from fastapi.testclient import TestClient
    from src.main import app
    env.run(MONDAY)
    got = TestClient(app).get("/scorecard/opening-trap")
    assert got.status_code == 200 and got.json() == json.loads(json.dumps(ot.view())) and got.json()["sessions"] == 1
