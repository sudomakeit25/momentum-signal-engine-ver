"""The breadth thrust (src/scanner/breadth_thrust.py): its rule on averages made
by hand and by lot, its count on prices made for it, and its record and its
messages on a clock, a calendar, a Redis and a Telegram of the test's own."""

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

import numpy as np
import pandas as pd
import pytest

from src.scanner import breadth_thrust as bt
from src.scanner import scorecard
from tests.test_opening_trap import Redis, close_of, closes

ROOT = Path(__file__).resolve().parent.parent
ET = bt.ET
KEPT = bt.KEY + scorecard.PACKED              # where its record is stored
THURSDAY, MONDAY, TUESDAY, WEDNESDAY = (date(2026, 12, d) for d in (24, 28, 29, 30))       # Christmas Eve, a short day, and the next three
N, LEAST = bt.SETTLE, bt.LEAST
FLAT = [0.5] * N                                    # what the average needs before anything is read from it
DOWN, UP = (0.44, 0.39), (0.45, 0.51, 0.57, 0.62)   # averages a day apart that shares between 0 and 1 can make


# ---- the rule

def found(*avg, ease=0.0):
    return [(low - N, at - N) for low, at in bt.fires([*FLAT, *avg], ease)[0]]


def test_the_average_is_the_usual_exponential_one():
    draw = random.Random(1)
    days = [{"up": draw.randint(100, 2500), "down": draw.randint(100, 2500)} for _ in range(300)]
    want = pd.Series([d["up"] / (d["up"] + d["down"]) for d in days]).ewm(span=10, adjust=False).mean().tolist()
    assert bt.averages(days) == pytest.approx(want, abs=1e-12)
    assert bt.averages([]) == [] and bt.averages(days[:1]) == want[:1]
    assert abs(bt.averages(days[::-1])[-1] - want[-1]) > 0.01                       # the last days count most


@pytest.mark.parametrize("avg,want", [
    ((), []),
    ((0.39, 0.45, 0.50, 0.55, 0.62), [(0, 4)]),
    ((0.62, 0.55, 0.50, 0.45, 0.39), []),                                           # the other way round
    ((0.3999, 0.6151), [(0, 1)]), ((0.40, 0.62), []), ((0.39, 0.615), []),          # past the lines, not on them
    ((0.39, *[0.5] * 9, 0.62), [(0, 10)]), ((0.39, *[0.5] * 10, 0.62), []),         # ten sessions, not eleven
    ((0.39, 0.5, 0.5, 0.39, *[0.5] * 9, 0.62), [(3, 13)]),                          # counted from the last one under the line
    ((0.39, 0.62, 0.5, 0.63), [(0, 1)]),                                            # a second time only after a second fall
    ((0.39, 0.62, 0.39, 0.62), [(0, 1), (2, 3)]),
    ((0.39, *[0.5] * 10, 0.62, 0.5, 0.63), []),
    ((0.62, 0.39, 0.62), [(1, 2)]),
])
def test_when_it_fires(avg, want):
    assert found(*avg) == want


def test_nothing_is_read_from_an_average_that_has_not_settled():
    """It starts as the first day's share, which can be anything."""
    assert bt.fires([]) == bt.fires([0.39, 0.62] * (N // 2)) == bt.fires([*FLAT[1:], 0.39, 0.62]) == ([], None)
    assert bt.fires([*FLAT, 0.39, 0.62]) == ([(N, N + 1)], None) and bt.fires([*FLAT, 0.39]) == ([], N)
    wild = [[{"up": up, "down": 100 - up}] + [{"up": 50, "down": 50}] * N for up in (10, 90)]
    assert abs(bt.averages(wild[0])[N] - bt.averages(wild[1])[N]) < 0.002           # by then it hardly matters
    begun_low = bt.reading([{"date": str(MONDAY), **d} for d in wild[0]])
    assert (begun_low["low"], begun_low["best"], begun_low["state"]) == (None, None, "waiting")
    assert bt.reading([{"date": str(MONDAY), "up": 1, "down": 1}] * N) is None and bt.reading([]) is None


def second_way(avg):
    """The rule written once more, from its description."""
    out = []
    for i in range(30, len(avg)):
        under, over = ([j for j in range(30, i) if past(avg[j])] for past in (lambda a: a < 0.40, lambda a: a > 0.615))
        if avg[i] > 0.615 and under and i - under[-1] <= 10 and (not over or over[-1] < under[-1]):
            out.append((under[-1], i))
    return out


def test_a_thousand_walks_by_lot_come_out_as_with_a_second_program():
    draw, fired = random.Random(7), 0
    for _ in range(1000):
        avg = [0.5]
        while len(avg) < 90:
            avg.append(min(0.75, max(0.25, avg[-1] + draw.gauss(0, 0.06))))
        got = bt.fires(avg)[0]
        assert got == second_way(avg), avg
        fired += len(got)
    assert fired > 200


@pytest.mark.parametrize("left", range(1, 11))
@pytest.mark.parametrize("avg", [0.10, 0.383, 0.41, 0.50, 0.593, 0.6149])
def test_the_share_that_is_needed_is_just_enough(avg, left):
    def after(share):
        a = avg
        for _ in range(left):
            a += 2 / 11 * (share - a)
        return a
    share = bt.needed(avg, left)
    if share is None:
        assert after(1.0) <= bt.HIGH
    else:
        assert after(share) == pytest.approx(bt.HIGH, abs=1e-12) and bt.HIGH <= share < 1


def test_how_often_that_is_enough():
    assert (round(bt.needed(0.593, 3), 3), round(bt.needed(0.593, 1), 3)) == (0.642, 0.714)         # after Christmas Eve 2026
    assert (bt.chance(0.593, 3), bt.chance(0.593, 1), bt.chance(0.383, 10), bt.chance(0.30, 1)) == (23, 14, 2, 0)
    assert len(bt.CHANCE) == bt.WITHIN and {len(row) for row in bt.CHANCE} == {len(bt.STOOD)} and bt.STOOD[-1] == 100 * bt.HIGH
    # from higher up it is more often enough, and with more sessions
    steps = [x / 1000 for x in range(300, 616)]
    for left in range(1, 11):
        every = [bt.chance(a, left) for a in steps]
        assert every == sorted(every) and every[0] < 2 and every[-1] >= 30
        assert left == 1 or all(more >= less for more, less in zip(every, (bt.chance(a, left - 1) for a in steps)))
    assert list(bt.STOOD) == sorted(set(bt.STOOD)) and all(list(row) == sorted(row) for row in (*bt.CHANCE, *zip(*bt.CHANCE)))


@pytest.mark.parametrize("avg,fired,close", [
    ((), None, None),
    ((0.39, 0.5, 0.606), None, (0, 2)), ((0.405, 0.5, 0.62), None, (0, 2)), ((0.405, 0.5, 0.606), None, (0, 2)),       # by less than a point at either line, or both
    ((0.39, 0.5, 0.604), None, None), ((0.411, 0.5, 0.62), None, None),
    ((0.62, 0.5, 0.405), None, None),
    ((0.39, 0.405, 0.5, 0.606), None, (0, 3)),                                      # the low that needs no easing is named
    ((0.39, *[0.405] * 8, 0.5, 0.606), None, (0, 10)), ((0.39, *[0.405] * 9, 0.5, 0.606), None, (9, 11)),              # while it is within reach
    ((0.39, 0.62), (0, 1), None), ((0.39, 0.606, 0.62), (0, 2), None),              # it fired: no question any more
    ((0.39, 0.62, 0.39, 0.62), (2, 3), None), ((0.39, 0.606, 0.39, 0.606), None, (2, 3)),                              # the latest of two
    ((0.39, 0.62, 0.405, 0.606), (0, 1), (2, 3)),                                   # and a new one after that, from a low of its own
])
def test_too_close_to_call(avg, fired, close):
    """The app's count can be a point off the exchange's."""
    assert tuple(e and (e[0] - N, e[1] - N) for e in bt.events([*FLAT, *avg])) == (fired, close)


def test_a_low_from_before_the_average_settled_is_not_named():
    assert bt.events([*FLAT[1:], 0.39, 0.405, 0.5, 0.606]) == (None, (N, N + 2)) and bt.events([*FLAT, 0.39, 0.405, 0.5, 0.606]) == (None, (N, N + 3))


@pytest.mark.parametrize("avg,clear", [
    ((0.389, 0.5, 0.626), True), ((0.389, 0.5, 0.624), False), ((0.391, 0.5, 0.626), False),
    ((0.389, 0.5, 0.62, 0.63), True),                                               # it went on rising
    ((0.389, 0.399, 0.5, 0.626), True),                                             # the last one under the line is hardly under it, one before was
    ((0.389, *[0.5] * 9, 0.62, 0.63), False),                                       # but not in time
    ((0.391, 0.5, 0.62, 0.389, 0.5, 0.6), False), ((0.38, 0.5, 0.63, 0.5, 0.391, 0.5, 0.62), False),               # what a fall after it did, or one before, is not this one's
])
def test_a_signal_is_clear_when_a_point_changes_nothing(avg, clear):
    avg = [*FLAT, *avg]
    assert bt.clear(avg, bt.events(avg)[0]) is clear


def test_of_two_signals_each_is_clear_by_itself():
    avg = [*FLAT, 0.391, 0.5, 0.62, 0.5, 0.38, 0.5, 0.63]
    first, second = bt.fires(avg)[0]
    assert (first, second) == ((N, N + 2), (N + 4, N + 6)) and (bt.clear(avg, first), bt.clear(avg, second)) == (False, True)


# ---- where it stands

def day(i):
    return str(date(2026, 9, 1) + timedelta(days=N + i))


def days_for(*avg):
    """Sessions with these averages, after the quiet ones; day(0) is the first of them."""
    out, at = [], 0.5
    for i, a in enumerate([*FLAT, *avg]):
        share = at + (a - at) * 11 / 2
        assert 0 <= share <= 1, (i, a)
        out.append({"date": day(i - N), "up": round(1e6 * share), "down": 10 ** 6 - round(1e6 * share)})
        at = a
    return out


def test_it_fired():
    got = bt.reading(days_for(*DOWN, *UP))
    assert got["state"] == "fired" and got["close"] is None
    assert got["fired"] == {"day": day(5), "average_pct": 62.0, "low": {"day": day(1), "average_pct": 39.0}, "sessions": 4, "clear": False}
    assert bt.reading(days_for(0.44, 0.38, *UP, 0.63))["fired"]["clear"] is True
    assert (got["day"], got["average_pct"], got["low"], got["best"]) == (day(5), 62.0, got["fired"]["low"], {"day": day(5), "average_pct": 62.0})
    assert (got["left"], got["needs_pct"], got["next_pct"], got["chance_pct"], got["next_chance_pct"]) == (0, None, None, None, None)
    # for a month that is the state of things, and the latest one is named ever after
    states = [bt.reading(days_for(*DOWN, *UP, *[0.55] * n)) for n in (1, 20, 21, 90)]
    assert [s["state"] for s in states] == ["fired", "fired", "waiting", "waiting"] and all(s["fired"] == got["fired"] for s in states)
    again = bt.reading(days_for(*DOWN, *UP, 0.55, 0.47, 0.39, *UP))
    assert (again["fired"]["day"], again["fired"]["low"]["day"]) == (day(12), day(8))


def test_it_can_fire():
    got = bt.reading(days_for(*DOWN, 0.45, 0.51))
    assert (got["state"], got["left"], got["low"], got["best"], got["fired"], got["close"]) == (
        "armed", 8, {"day": day(1), "average_pct": 39.0}, {"day": day(3), "average_pct": 51.0}, None, None)
    assert (got["needs_pct"], got["chance_pct"]) == (round(100 * bt.needed(0.51, 8), 1), bt.chance(0.51, 8)) == (64.1, 6)
    assert got["next_pct"] is None and got["next_chance_pct"] is None               # one day alone cannot do it from there
    low = bt.reading(days_for(*DOWN))
    assert (low["state"], low["left"], low["best"], low["low"]["day"]) == ("armed", 10, None, low["day"])
    last = bt.reading(days_for(*DOWN, 0.45, 0.51, *[0.57] * 7))
    assert (last["state"], last["left"], last["needs_pct"], last["chance_pct"]) == ("armed", 1, last["next_pct"], last["next_chance_pct"]) and last["chance_pct"] == 3
    assert last["needs_pct"] == pytest.approx(100 * (0.615 - 9 / 11 * 0.57) * 11 / 2, abs=0.06)


def test_it_cannot_any_more():
    """With a session left, when all stocks rising would not do; and when none is left."""
    got = bt.reading(days_for(*DOWN, 0.45, *[0.5] * 8))
    assert (got["state"], got["left"], got["needs_pct"], got["best"]) == ("waiting", 1, None, {"day": day(3), "average_pct": 50.0})
    over = bt.reading(days_for(*DOWN, 0.45, 0.51, *[0.57] * 8, 0.6, 0.63))
    assert (over["state"], over["left"], over["fired"], over["close"], over["best"]["average_pct"]) == ("waiting", 0, None, None, 57.0)
    never = bt.reading(days_for(*[0.5] * 40))
    assert (never["state"], never["low"], never["best"], never["fired"], never["left"]) == ("waiting", None, None, None, 0)


def test_a_near_miss_is_shown_at_its_best_and_for_a_month():
    near = (*DOWN, 0.45, 0.51, 0.57, 0.606, 0.612, 0.609)
    got = bt.reading(days_for(*near))
    want = {"day": day(6), "average_pct": 61.2, "low": {"day": day(1), "average_pct": 39.0}, "sessions": 5}
    assert (got["state"], got["left"], got["close"], got["best"]) == ("armed", 4, want, {"day": day(6), "average_pct": 61.2})
    later = [bt.reading(days_for(*near, *[0.55] * n)) for n in (4, 19, 20)]
    assert [(r["state"], r["close"]) for r in later] == [("close", want), ("close", want), ("waiting", None)]
    # what comes after its ten sessions is no part of it
    late = bt.reading(days_for(*DOWN, 0.45, 0.51, *[0.57] * 6, 0.606, 0.606, 0.614))
    assert (late["close"]["average_pct"], late["close"]["day"], late["best"], late["state"]) == (60.6, day(10), {"day": day(10), "average_pct": 60.6}, "close")
    # a new fall under the line is what counts then
    again = bt.reading(days_for(*near, *[0.55] * 4, 0.46, 0.38))
    assert (again["state"], again["left"], again["close"], again["low"]["average_pct"]) == ("armed", 10, want, 38.0)


def test_an_average_that_is_not_on_a_line_does_not_look_as_if_it_were():
    got = [bt.reading(days_for(*DOWN, *UP[:3], a))["average_pct"] for a in (0.6146, 0.6144, 0.6154, 0.61)]
    assert got == [61.46, 61.4, 61.54, 61.0]
    assert [bt.reading(days_for(0.45, a))["average_pct"] for a in (0.3996, 0.4004, 0.3994)] == [39.96, 40.04, 39.9]


def test_the_record_is_what_its_signals_say():
    r = bt.RECORD
    after, days = list(zip(*(s["after"] for s in r["signals"]))), [s["day"] for s in r["signals"]]
    assert [sum(one) / len(one) for one in after] == pytest.approx(r["average"], abs=0.06)          # theirs is of the unrounded ones
    assert [sum(v > 0 for v in one) for one in after] == [14, 12, 14, 14]
    assert days == sorted(set(days)) and all(date.fromisoformat(d).weekday() < 5 for d in days)
    assert sum(r["from"] <= d <= r["to"] for d in days) == r["fired"] == 11 and r["dips"] == 164
    # as two programs gave them that were written apart
    assert days == ["1971-12-03", "1974-10-10", "1975-01-03", "1982-08-20", "1984-08-03", "2004-05-25", "2009-03-18", "2011-10-14", "2013-10-18", "2015-10-08", "2019-01-07",
                    "2023-03-31", "2023-11-03", "2025-04-24"]
    assert (r["any_day"], r["any_day_up_pct"]) == ([0.7, 2.1, 4.3, 8.8], [61, 65, 69, 75])
    assert r["nearly"] == {"times": 8, "average": [-1.8, -0.5, 3.0, 4.4], "worst": {"day": "2008-02-01", "pct": -40.8}}


# ---- the count

D = [date(2026, 12, d) for d in (21, 22, 23, 24)]


def bars_of(rows):
    """Daily bars as Alpaca sends them: midnight in New York."""
    stamps = [pd.Timestamp(datetime.combine(d, dtime(0), ET)).tz_convert("UTC") for _, d in rows]
    index = pd.MultiIndex.from_arrays([[s for s, _ in rows], stamps], names=["symbol", "timestamp"])
    return pd.DataFrame({"open": 7.0, "close": list(rows.values()), "volume": 1.0}, index=index)


def test_who_rose_and_who_fell():
    rows = {("UP", D[0]): 10.0, ("UP", D[1]): 10.0001, ("UP", D[2]): 10.0002, ("DOWN", D[0]): 10.0, ("DOWN", D[1]): 9.99, ("DOWN", D[2]): 9.98,
            ("SAME", D[0]): 10.1, ("SAME", D[1]): 10.1, ("SAME", D[2]): 10.1,
            ("SLEPT", D[0]): 10.0, ("SLEPT", D[2]): 9.0,                            # no trade on the 22nd: held against the 21st
            ("NEW", D[2]): 50.0, ("ZERO", D[0]): 5.0, ("ZERO", D[1]): 0.0, ("ZERO", D[2]): 6.0, ("NAN", D[0]): 5.0, ("NAN", D[1]): math.nan, ("NAN", D[2]): 4.0}
    want = {D[1]: (1, 1), D[2]: (2, 3)}
    assert bt.moves(bars_of(rows), D[1:3]) == want
    mixed = list(rows.items())
    random.Random(4).shuffle(mixed)
    assert bt.moves(bars_of(dict(mixed)), D[1:3]) == want                          # in whatever order they come
    assert bt.moves(bars_of(rows), [D[0], D[3]]) == {D[0]: (0, 0), D[3]: (0, 0)}    # the first has nothing before it, the last no prices
    summer = {(s, date(2026, 7, d.day)): c for (s, d), c in rows.items()}
    assert bt.moves(bars_of(summer), [date(2026, 7, 22), date(2026, 7, 23)]) == {date(2026, 7, 22): (1, 1), date(2026, 7, 23): (2, 3)}


ISSUES = [f"{chr(65 + i // 26)}{chr(65 + i % 26)}{'' if i % 7 else '.PRA'}" for i in range(250)]


@pytest.fixture
def env(monkeypatch):
    """An exchange of 250 issues. On each day a share of them rises 1% and the rest fall 1%: half, unless the test says otherwise."""
    from src.data import client, redis_store, sessions as calendar
    from src.notifications import dispatcher, telegram
    from src.scanner import scorecard, whole_market
    st = SimpleNamespace(redis=Redis(), asked=[], exchanges=[], sent=[], slept=[], fail=[], clock=1000.0, calendar_to=date(2099, 1, 1), share={}, quiet={}, on=True, bot=True,
                         takes=True, issues=ISSUES, others=[("AAPL", "NASDAQ"), ("0123CVR01", "NYSE"), (None, "NYSE"), ("SPY", "ARCA")])

    def assets(exchange=None):
        st.exchanges.append(exchange)
        return [{"symbol": s, "exchange": e} for s, e in [*((s, "NYSE") for s in reversed(st.issues)), *st.others]]

    def bars(data_client, symbols, **fields):
        st.asked.append((tuple(symbols), fields))
        if st.fail and (error := st.fail.pop(0)):
            if error == "empty":
                return list(symbols), pd.DataFrame()
            raise error
        first, last = fields["start"].astimezone(ET).date(), fields["end"].astimezone(ET)
        days = [d for d in (first + timedelta(days=n) for n in range((last.date() - first).days + 1)) if close_of(d) and last >= datetime.combine(d, close_of(d), ET)]
        place = np.array([st.issues.index(s) for s in symbols])
        up = np.array([place < round(st.share.get(d, 0.5) * len(st.issues)) for d in days])
        there = np.array([place >= st.quiet.get(d, 0) for d in days])
        prices = 100 * np.cumprod(np.where(up, 1.01, 1 / 1.01), axis=0)
        index = pd.MultiIndex.from_product([symbols, [pd.Timestamp(datetime.combine(d, dtime(0), ET)).tz_convert("UTC") for d in days]], names=["symbol", "timestamp"])
        frame = pd.DataFrame({"close": prices.T.ravel()}, index=index)[there.T.ravel()]
        return list(symbols), frame

    monkeypatch.setattr(whole_market, "_assets", assets)
    monkeypatch.setattr(client, "_get_data_client", lambda: None)
    monkeypatch.setattr(client, "_stock_bars", bars)
    monkeypatch.setattr(redis_store, "_get_redis", lambda: st.redis)
    monkeypatch.setattr(scorecard, "_get_redis", lambda: st.redis)
    monkeypatch.setattr(dispatcher, "load_config", lambda strict=False: dispatcher.NotificationConfig(auto_alerts_enabled=st.on))
    monkeypatch.setattr(telegram, "configured", lambda: st.bot)
    monkeypatch.setattr(telegram, "send_text", lambda body: st.sent.append(body) or st.takes)

    def read(start, end):
        if end > st.calendar_to:
            raise ConnectionError("alpaca unreachable")
        return closes(start, end)
    for name, fresh in (("_read", read), ("_closes", {}), ("_known", None), ("_retry_at", 0.0), ("_reading", False)):
        monkeypatch.setattr(calendar, name, fresh)
    monkeypatch.setattr(bt, "time", SimpleNamespace(monotonic=lambda: st.clock, sleep=st.slept.append))
    monkeypatch.setattr(bt, "LEAST", 150)

    def at(day, hour=16, minute=30):
        st.now = datetime.combine(day, dtime(hour, minute), tzinfo=ET)
        return st.now

    def follow(last, *avg):
        """Shares that take the average there from a half, the last of them on that session."""
        days, d = [], last
        while len(days) < len(avg):
            days, d = [d] * bool(close_of(d)) + days, d - timedelta(days=1)
        for a, before, d in zip(avg, (0.5, *avg), days):
            st.share[d] = before + (a - before) * 11 / 2
            assert 0 <= st.share[d] <= 1
    st.at, st.follow = at, follow
    st.run = lambda day, hour=16, minute=30: bt.run(at(day, hour, minute))
    st.saved = lambda: scorecard._unpack(st.redis.data[KEPT])
    st.restart = lambda: bt._mem.update(bt._start())
    st.view = lambda: bt.view(st.now)
    st.days = lambda: [r["date"] for r in st.saved()] if KEPT in st.redis.data else []
    st.kinds = lambda: ["fired" if "it fired" in m else "close" if "too close to call" in m else m for m in st.sent]
    return st


def sessions_to(last, count):
    out, d = [], last
    while len(out) < count:
        out, d = [str(d)] * bool(close_of(d)) + out, d - timedelta(days=1)
    return out


def test_the_first_count_goes_back_far_enough_and_the_next_only_adds_a_day(env):
    env.share[THURSDAY] = 0.784
    said = env.run(MONDAY, 10)
    assert said == "70 counted, the average 55.2% on 2026-12-24" and env.sent == []
    assert env.days() == sessions_to(THURSDAY, 70) and bt.FIRST == bt.SETTLE + bt.SHOWN == 70 and env.days()[0] == "2026-09-17"
    assert env.saved()[0]["first"] is True and env.saved()[-1] == {"id": "2026-12-24", "date": "2026-12-24", "up": 196, "down": 54} and all((r["up"], r["down"]) == (125, 125) for r in env.saved()[:-1])
    # all issues of that exchange that the data address can take, and no others, two hundred at a time
    assert env.exchanges == ["NYSE"] and [len(symbols) for symbols, _ in env.asked] == [200, 50]
    assert sorted(s for symbols, _ in env.asked for s in symbols) == sorted(ISSUES) and env.slept == [bt.PAUSE] and 60 / bt.PAUSE <= 100          # of the 200 a minute that all share
    for _, asked in env.asked:
        assert (asked["start"], asked["end"]) == (datetime(2026, 9, 5, tzinfo=ET), datetime(2026, 12, 28, 10, 14, tzinfo=ET))        # the free feed is 15 minutes behind
        assert (asked["timeframe"].amount_value, asked["timeframe"].unit_value.value, asked["adjustment"].value, asked["feed"].value) == (1, "Day", "split", "sip")
    del env.asked[:]
    env.share[MONDAY] = 0.6
    assert env.run(MONDAY) == "1 counted, the average 56.0% on 2026-12-28" and env.days() == sessions_to(MONDAY, 71)
    assert {asked["start"] for _, asked in env.asked} == {datetime(2026, 12, 16, tzinfo=ET)} and env.saved()[-1]["up"] == 150


def test_it_is_due_once_after_each_close(env):
    dues = lambda day, *times: [bt.due(env.at(day, hour, minute)) for hour, minute in times]
    assert dues(THURSDAY, (13, 24)) == [True]                               # nothing is counted yet: the 23rd is due
    env.run(THURSDAY, 13, 24)
    assert env.days()[-1] == "2026-12-23" and dues(THURSDAY, (13, 24), (13, 25)) == [False, True]               # it closed at one
    env.run(THURSDAY, 13, 25)
    assert env.days()[-1] == "2026-12-24"
    for day in (date(2026, 12, 25), date(2026, 12, 26), date(2026, 12, 27)):
        assert dues(day, (0, 5), (12, 0), (23, 55)) == [False] * 3
    assert dues(MONDAY, (9, 30), (16, 0), (16, 24), (16, 25), (23, 59)) == [False, False, False, True, True] and bt.READY < timedelta(minutes=40)
    env.run(MONDAY)
    assert dues(TUESDAY, (4, 0), (16, 24), (16, 25)) == [False, False, True]


def test_a_restart_counts_nothing_twice(env):
    env.run(MONDAY)
    asked, sets = len(env.asked), env.redis.sets
    assert env.run(MONDAY, 16, 40) is None
    env.restart()
    assert bt.due(env.at(MONDAY, 17)) and env.run(MONDAY, 17) is None and not bt.due(env.now)
    assert (len(env.asked), env.redis.sets) == (asked, sets) == (2, 1)


def test_sessions_the_server_slept_through_are_counted_later_and_the_same(env):
    env.follow(date(2027, 1, 5), 0.44, 0.40, 0.47, 0.53, 0.55, 0.52)
    env.run(THURSDAY)
    assert env.run(date(2027, 1, 5)).startswith("6 counted, the average 52.0% on 2027-01-05")
    assert env.days() == sessions_to(date(2027, 1, 5), 76)                   # no New Year's Day, no weekend
    caught = env.saved()
    env.redis.data.clear(), env.restart()
    env.run(THURSDAY)
    for d in caught[-6:]:
        env.run(date.fromisoformat(d["date"]))
    assert env.saved() == caught


def test_however_long_it_slept_there_is_no_gap_in_what_is_kept(env):
    """The average would go on over it as if nothing had been there; and 500 sessions at once do not fit into the server."""
    env.run(THURSDAY)
    fresh = env.saved()
    for missing, kept in ((63, 133), (70, 140), (71, 70), (125, 70)):
        env.redis.data.clear(), env.restart(), env.asked.clear()
        env.run(date.fromisoformat(sessions_to(THURSDAY, missing + 1)[0]))
        before = len(env.asked)
        assert env.run(THURSDAY).startswith(f"{min(missing, 70)} counted") and env.days() == sessions_to(THURSDAY, kept), missing
        assert all((fields["end"] - fields["start"]).days < 130 for _, fields in env.asked[before:]), missing
        assert kept != 70 or env.saved() == fresh                           # as if it had never been there


def test_the_order_they_are_stored_in_does_not_matter(env):
    env.follow(THURSDAY, *DOWN, 0.45, 0.51, 0.57)
    env.run(THURSDAY)
    kept, seen = env.saved(), env.view()
    for mixed in (kept[::-1], random.Random(5).sample(kept, len(kept))):
        env.redis.data[KEPT] = scorecard._pack(mixed)
        env.restart()
        assert mixed != kept and env.view() == seen and bt._records() == kept


def test_old_counts_do_not_come_back_when_a_fresh_start_is_not_stored(env):
    """Redis still has them then, and what is read there is put together with what is held here."""
    old = date.fromisoformat(sessions_to(THURSDAY, 91)[0])
    env.run(old)
    env.restart()
    env.redis.broken = {"set"}
    assert env.run(THURSDAY).startswith("70 counted") and env.days()[-1] == str(old)
    env.redis.broken = set()
    bt._mem["store"].loaded_at = 0.0                                        # minutes later
    assert [r["date"] for r in bt._records()] == sessions_to(THURSDAY, 70)
    env.run(MONDAY)
    env.restart()                                                           # whatever is stored now
    assert [r["date"] for r in bt._records()] == sessions_to(MONDAY, 71) and env.run(TUESDAY).startswith("1 counted")


def test_issues_that_are_gone_for_good_stop_it_for_two_weeks_at_most(env):
    """What is usual is learned from the new sessions too."""
    env.run(THURSDAY)
    env.issues = env.issues[:187]                                           # as when the broker drops a class of them: under eight in ten of before
    *days, last = (date.fromisoformat(d) for d in sessions_to(date(2027, 1, 11), 10))
    for d in days:
        with pytest.raises(RuntimeError, match="only 187 of 187 issues have a change on "):
            env.run(d)
    assert days[0] == MONDAY and env.run(last).startswith("10 counted") and env.view()["waiting"] == [] and env.days() == sessions_to(last, 80)


def test_a_session_with_too_few_prices_is_not_kept(env):
    env.run(THURSDAY)
    kept = env.redis.data[KEPT]
    env.quiet[MONDAY] = 51                                                  # under eight in ten of those that rise or fall on other days
    with pytest.raises(RuntimeError, match="only 199 of 250 issues have a change on 2026-12-28"):
        env.run(MONDAY)
    assert env.redis.data[KEPT] == kept and env.view()["waiting"] == ["2026-12-28"] and env.view()["now"]["day"] == "2026-12-24"
    env.clock += bt.RETRY_EVERY - 1
    assert not bt.due(env.at(MONDAY, 16, 39))
    env.clock += 1
    env.quiet[MONDAY] = 50
    assert bt.due(env.at(MONDAY, 16, 40)) and env.run(MONDAY, 16, 40).startswith("1 counted") and env.view()["waiting"] == []
    assert env.saved()[-1]["up"] + env.saved()[-1]["down"] == 200
    env.quiet[WEDNESDAY] = 51                                               # nor is any day of the run it is in
    with pytest.raises(RuntimeError, match="on 2026-12-30"):
        env.run(WEDNESDAY)
    assert env.days()[-1] == "2026-12-28" and env.view()["waiting"] == ["2026-12-29", "2026-12-30"]


def test_a_session_whose_prices_never_come_does_not_stop_the_others(env, mse_logs):
    env.run(THURSDAY)
    env.quiet[MONDAY] = 101                                                 # 149: too few to say anything of the exchange
    for d in (MONDAY, TUESDAY, WEDNESDAY):
        with pytest.raises(RuntimeError, match="on 2026-12-28"):
            env.run(d)
    assert env.days()[-1] == "2026-12-24"
    assert env.run(date(2026, 12, 31), 4).startswith("2 counted") and env.days()[-3:] == ["2026-12-24", "2026-12-29", "2026-12-30"] and env.view()["waiting"] == []
    assert "Breadth thrust: left out, too few prices: 2026-12-28" in mse_logs.text


def test_what_there_is_of_an_old_session_has_to_do(env):
    env.run(THURSDAY)
    env.quiet[MONDAY] = 100                                                 # 150: enough of the exchange, though not all that should be there
    with pytest.raises(RuntimeError, match="only 150 of 250 issues have a change on 2026-12-28"):
        env.run(WEDNESDAY)
    assert env.run(date(2026, 12, 31), 4).startswith("3 counted") and env.saved()[-3]["up"] + env.saved()[-3]["down"] == 150


def test_the_last_session_is_waited_for_however_old(env):
    """Nothing would be left to say where it stands: Thursday's prices on Monday morning, four days later."""
    env.quiet[THURSDAY] = 101
    with pytest.raises(RuntimeError, match="only 149 of 250 issues have a change on 2026-12-24"):
        env.run(MONDAY, 4)
    assert env.redis.data == {}
    assert env.run(MONDAY).startswith("69 counted") and env.days()[-2:] == ["2026-12-23", "2026-12-28"]


def test_an_answer_without_any_prices_is_a_failure(env):
    """Two hundred issues, and nobody traded one of them in twelve days. Of the last few that can be."""
    env.fail = ["empty"]
    assert env.run(THURSDAY).startswith("70 counted") and [len(s) for s, _ in env.asked] == [200, 200, 50]
    env.fail = ["empty", "empty"]
    with pytest.raises(RuntimeError, match="no prices at all of 200 issues"):
        env.run(MONDAY)
    env.fail = [None, "empty"]
    assert env.run(MONDAY).startswith("1 counted") and env.saved()[-1]["up"] + env.saved()[-1]["down"] == 200


def test_four_runs_at_the_same_moment_count_and_tell_once(env, monkeypatch):
    env.follow(MONDAY, *DOWN, *UP[:3], 0.63)
    start, issues = threading.Barrier(4), bt._issues
    monkeypatch.setattr(bt, "_issues", lambda: (time.sleep(0.05), issues())[1])         # long enough for all four to be in it, if they could

    def one(_):
        start.wait(5)
        return bt.run(env.now)
    env.at(MONDAY)
    with ThreadPoolExecutor(4) as pool:
        got = [said for said in pool.map(one, range(4)) if said]
    assert len(got) == 1 and got[0].endswith("told: fired on 2026-12-28") and len(env.sent) == 1 and len(env.asked) == 2 and len(env.days()) == 70


def test_there_is_time_for_three_tries_before_the_server_goes_to_sleep():
    """It is up until about an hour after the close (src/keepalive.py)."""
    assert bt.READY + 3 * timedelta(seconds=bt.RETRY_EVERY) < timedelta(hours=1)


def test_an_issue_without_a_price_for_a_day_is_left_out_of_that_day_alone(env):
    env.quiet[WEDNESDAY] = 50                                               # fifty that would have risen
    env.run(date(2026, 12, 31))
    assert [(r["up"], r["down"]) for r in env.saved()[-4:]] == [(125, 125), (125, 125), (75, 125), (125, 125)]


def test_a_request_that_fails_is_made_once_more(env):
    env.fail = [None, ConnectionError("reset")]
    assert env.run(THURSDAY).startswith("70 counted") and [len(s) for s, _ in env.asked] == [200, 50, 50] and env.slept == [bt.PAUSE, 5 * bt.PAUSE]


def test_two_failures_in_a_row_end_the_run_and_nothing_is_kept(env):
    env.fail = [None, ConnectionError("reset"), ConnectionError("reset again")]
    with pytest.raises(ConnectionError, match="reset again"):
        env.run(THURSDAY)
    assert env.redis.data == {} and not bt.due(env.now) and env.view()["now"] is None and env.view()["ok"]
    env.clock += bt.RETRY_EVERY
    assert bt.due(env.now) and env.run(THURSDAY)


def test_a_record_that_cannot_be_read_is_not_written_over(env):
    env.run(THURSDAY)
    kept, asked = env.redis.data[KEPT], len(env.asked)
    env.restart()
    env.redis.broken = {"get"}
    with pytest.raises(RuntimeError, match="could not be read"):
        env.run(MONDAY)
    assert env.redis.data[KEPT] == kept and len(env.asked) == asked and env.view() == {**bt.view(env.now), "ok": False, "now": None, "days": []}
    env.redis.broken = set()
    assert env.run(MONDAY).startswith("1 counted") and env.view()["ok"]


def test_what_could_not_be_stored_is_shown_and_counted_again_after_a_restart(env):
    env.redis.broken = {"set"}
    env.run(THURSDAY)
    assert env.redis.data == {} and env.view()["now"]["day"] == "2026-12-24"
    env.redis.broken = set()
    env.restart()
    assert env.run(THURSDAY, 14).startswith("70 counted") and len(env.days()) == 70


def test_without_redis_it_is_kept_in_memory(env, monkeypatch):
    from src.data import redis_store
    from src.scanner import scorecard
    for module in (redis_store, scorecard):
        monkeypatch.setattr(module, "_get_redis", lambda: None)
    assert env.run(THURSDAY) and env.view()["now"]["day"] == "2026-12-24" and env.run(MONDAY).startswith("1 counted")


def test_no_calendar_no_count(env):
    """New Year's Day looks like any other Friday then."""
    env.calendar_to = date(2026, 12, 1)
    friday = date(2027, 1, 1)
    assert not bt.due(env.at(friday)) and env.run(friday) is None and env.asked == [] and env.redis.data == {}


def test_what_is_counted_is_shown_while_the_calendar_cannot_be_read(env, monkeypatch):
    from src.data import sessions as calendar
    env.follow(THURSDAY, *DOWN, 0.45, 0.51)
    env.run(THURSDAY)
    whole = env.view()
    assert (whole["next"], whole["until"], whole["waiting"]) == ("2026-12-28", "2027-01-07", [])
    env.calendar_to = date(2026, 12, 1)
    # none of it, no more than the last close that is counted, no more than one that is not
    for at, known, waiting in ((THURSDAY, None, None), (THURSDAY, (THURSDAY, THURSDAY), []), (MONDAY, (MONDAY, MONDAY), None)):
        env.at(at)
        for name, now in (("_known", known), ("_closes", closes(*known) if known else {}), ("_retry_at", 0.0)):
            monkeypatch.setattr(calendar, name, now)
        assert env.view() == {**whole, "next": None, "until": None, "waiting": waiting}


def test_a_calendar_that_does_not_reach_back_will_not_do(env, monkeypatch):
    from src.data import sessions as calendar
    start = date(2026, 12, 23)
    for name, now in (("_known", (start, date(2027, 2, 1))), ("_closes", closes(start, date(2027, 2, 1)))):
        monkeypatch.setattr(calendar, name, now)
    env.calendar_to = date(2026, 12, 1)
    with pytest.raises(RuntimeError, match="calendar could not be read"):
        env.run(MONDAY)
    assert env.asked == [] and env.redis.data == {}


def test_first_requests_at_the_same_moment_share_one_record(env, monkeypatch):
    from src.scanner import scorecard
    made, slow, start = [], scorecard.Store, threading.Barrier(6)
    monkeypatch.setattr(scorecard, "Store", lambda *a: (made.append(a), time.sleep(0.05), slow(*a))[2])
    env.at(MONDAY)

    def one(_):
        start.wait(5)
        return env.view()["ok"], bt._store()
    with ThreadPoolExecutor(6) as pool:
        got = list(pool.map(one, range(6)))
    assert made == [(bt.KEY, bt.MOST, 3650)] and all(ok and store is got[0][1] for ok, store in got) and bt.MOST > 2 * 252


def test_it_does_not_bring_the_broker_along():
    said = subprocess.run([sys.executable, "-c", "import sys, src.scanner.breadth_thrust as t; print('alpaca' in sys.modules, t._mem)"], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert said.stdout.strip() == "False {'done_for': None, 'failed_at': None, 'sends': Counter(), 'store': None}", said.stderr[-500:]


def test_the_list_of_one_exchange_is_asked_for_by_its_name(monkeypatch):
    from src.scanner import whole_market
    import alpaca.trading.client as trading
    asked = []

    class Client:
        def __init__(self, *a, **k):
            assert k["raw_data"] is True                                    # its own model refuses an exchange it does not know

        def get_all_assets(self, request):
            asked.append(request)
            return [{"symbol": "CLSK"}] if len(asked) < 3 else None
    monkeypatch.setattr(trading, "TradingClient", Client)
    assert whole_market._assets("NYSE") == whole_market._assets() == [{"symbol": "CLSK"}] and whole_market._assets() == []
    assert [(r.exchange and r.exchange.value, r.status.value, r.asset_class.value) for r in asked] == [("NYSE", "active", "us_equity")] + [(None, "active", "us_equity")] * 2


def test_an_exchange_as_large_as_the_real_one(env, monkeypatch):
    monkeypatch.setattr(bt, "LEAST", LEAST)
    env.issues = ["".join(chr(65 + (i // 26 ** k) % 26) for k in range(3)) for i in range(2850)]
    env.share[THURSDAY] = 0.785
    assert env.run(THURSDAY) == "70 counted, the average 55.2% on 2026-12-24"
    assert len(env.asked) == 15 and max(len(s) for s, _ in env.asked) == 200 and (env.saved()[-1]["up"], env.saved()[-1]["down"]) == (2237, 613)
    env.quiet[MONDAY] = 571
    with pytest.raises(RuntimeError, match="only 2279 of 2850"):             # nor are four fifths of it
        env.run(MONDAY)
    env.redis.data.clear(), env.restart(), env.quiet.clear()
    env.issues = env.issues[:1499]                                          # a list that is cut short says so at the first count
    with pytest.raises(RuntimeError, match="only 1499 of 1499"):
        env.run(MONDAY)


# ---- the message

def test_it_is_told_on_the_day_it_fires_and_once(env):
    env.follow(MONDAY, *DOWN, *UP[:3], 0.63)
    env.run(THURSDAY)
    assert env.sent == []
    assert env.run(MONDAY) == "1 counted, the average 63.0% on 2026-12-28; told: fired on 2026-12-28"
    assert env.sent == ["Breadth thrust: it fired at the close of Mon Dec 28.\n"
                        "The share of NYSE stocks that rose, averaged over about 10 days, went from 39.0% on Mon Dec 21 to 63.0%.\n"
                        "It is rare: 14 times from 1965 to 2025. A year later the S&P 500 was higher each time, by 24.5% on average (from any day: 8.8%). "
                        "14 cases are few, and it says nothing about a single stock.\n"
                        "This is the app's own count, which can be a point off the exchange's: see whether others report it too. More on the Index Outlook page."]
    assert env.saved()[-1]["told"] == "fired" and "told" not in env.saved()[-2]
    for d in (MONDAY, TUESDAY, WEDNESDAY):
        env.restart()
        env.run(d, 17)
    assert len(env.sent) == 1 and env.view()["now"]["state"] == "fired" and env.view()["now"]["fired"]["day"] == "2026-12-28"


def test_the_message_says_what_the_record_says():
    r, low, at = bt.RECORD, {"day": "2026-12-15", "average_pct": 38.3}, {"day": "2026-12-30", "average_pct": 61.9}
    fired, close = (bt.message(kind, low, at) for kind in ("fired", "close"))
    assert f"{len(r['signals'])} times from {r['from'][:4]} to {r['signals'][-1]['day'][:4]}" in fired and all(s["after"][3] > 0 for s in r["signals"])
    assert f"by {r['average'][3]}% on average (from any day: {r['any_day'][3]}%)" in fired and f"up {r['nearly']['average'][3]}% on average (from any day: {r['any_day'][3]}%)" in close
    assert f"{r['nearly']['times']} times from {r['from'][:4]} to {r['to'][:4]}" in close and "no signal" in close and "exchange's: see whether others report it" in close and "exchange's: see whether others report it" in fired
    for text in (fired, close):
        assert len(text) < 700 and not set(text) & set("\u2013\u2014\u2019") and "38.3% on Tue Dec 15" in text and "Wed Dec 30" in text and "61.9%" in text


def test_a_near_miss_has_its_own_message_and_the_signal_after_it_another(env):
    env.follow(TUESDAY, *DOWN, 0.45, 0.51, 0.57, 0.609, 0.62)
    env.run(THURSDAY)
    assert env.run(MONDAY).endswith("told: close on 2026-12-28") and env.kinds() == ["close"]
    assert env.sent[0] == ("Breadth thrust: too close to call at the close of Mon Dec 28.\n"
                           "The share of NYSE stocks that rose, averaged over about 10 days, went from 39.0% on Mon Dec 21 to 60.9%. It has to go from under 40% to over 61.5%, "
                           "and the app's count can be a point off the exchange's: see whether others report it. By the app's count it can still fire until Wed Jan 6 (6 sessions left).\n"
                           "Without that it is no signal: 8 times from 1965 to 2020 it came this close and no further. A year later the S&P 500 was up 4.4% on average (from any day: 8.8%), "
                           "and down 40.8% after February 2008.")
    env.restart()
    assert env.run(MONDAY, 17) is None and env.view()["now"]["close"]["average_pct"] == 60.9
    assert env.run(TUESDAY).endswith("told: fired on 2026-12-29") and env.kinds() == ["close", "fired"] and env.view()["now"]["close"] is None
    assert [r.get("told") for r in env.saved()[-3:]] == [None, "close", "fired"]


@pytest.mark.parametrize("last,avg,until", [
    (MONDAY, (*DOWN, 0.45, 0.51, *[0.57] * 6, 0.61), "Tue Dec 29 (1 session left)"),
    (WEDNESDAY, (*DOWN, 0.45, 0.51, 0.56, 0.609, 0.58, 0.56), "Wed Jan 6 (4 sessions left)"),           # told two days late
    (MONDAY, (*DOWN, 0.45, 0.51, *[0.57] * 7, 0.61), None),                 # its ten sessions are over
    (WEDNESDAY, (*DOWN, 0.45, 0.51, *[0.57] * 4, 0.609, 0.58, 0.52), None),             # one is left, and all stocks rising would not do
    (MONDAY, (0.45, 0.405, 0.45, 0.51, 0.57, 0.62), None),                  # it was not under the line by the app's count
])
def test_a_near_miss_says_until_when_it_can_still_fire(env, last, avg, until):
    env.follow(last, *avg)
    env.run(last)
    said = env.sent[0].splitlines()
    assert env.kinds() == ["close"] and said[0].endswith("at the close of Mon Dec 28.") and re.search(r" went from \d\d\.\d% on \w{3} Dec \d+ to 6[012]\.\d%\. ", said[1])
    assert said[1].endswith("see whether others report it." + (f" By the app's count it can still fire until {until}." if until else ""))
    assert env.view()["now"]["state"] == ("armed" if until else "close") and (not until or f"{date.fromisoformat(env.view()['until']):%b %-d}" in until)


def test_without_the_calendar_ahead_the_near_miss_still_says_how_long(env):
    env.follow(MONDAY, *DOWN, 0.45, 0.51, 0.57, 0.609)
    env.calendar_to = date(2027, 1, 11)                                     # as far as the run itself reads; the days ahead take more
    env.run(MONDAY)
    assert env.sent[0].splitlines()[1].endswith("see whether others report it. By the app's count it can still fire (6 sessions left).")
    assert env.view()["now"]["left"] == 6 and env.view()["until"] is None


def test_a_near_miss_by_a_hair_does_not_read_as_if_it_were_over_the_line(env):
    env.follow(MONDAY, *DOWN, 0.45, 0.51, 0.57, 0.6147)
    said = env.run(MONDAY)
    assert "the average 61.48% on 2026-12-28; told: close" in said and " to 61.48%. It has to go" in env.sent[0]          # 61.5% would read as the line itself


def test_a_near_miss_that_goes_on_rising_is_told_once(env):
    env.follow(WEDNESDAY, *DOWN, 0.45, 0.51, 0.57, 0.606, 0.610, 0.612)
    for d in (THURSDAY, MONDAY, TUESDAY, WEDNESDAY):
        env.run(d)
    assert env.kinds() == ["close"] and env.view()["now"]["close"]["average_pct"] == 61.2


@pytest.mark.parametrize("last,sent", [(date(2026, 12, 31), ["fired"]), (date(2027, 1, 4), [])])
def test_what_is_older_than_three_sessions_is_no_news(env, last, sent):
    env.follow(TUESDAY, *DOWN, *UP[:3], 0.63)
    env.run(last)                                                           # the first count, after days without a server
    assert env.kinds() == sent and env.view()["now"]["state"] == "fired"


def test_a_message_that_is_held_back_goes_out_when_it_can(env):
    env.follow(MONDAY, *DOWN, *UP[:3], 0.63)
    for switch, why in (("on", "auto alerts are off"), ("bot", "no Telegram bot is set up")):
        setattr(env, switch, False)
        with pytest.raises(RuntimeError, match=f"fired on 2026-12-28, but not told: {why}"):
            env.run(MONDAY)
        setattr(env, switch, True)
        assert env.days()[-1] == "2026-12-28" and not bt.due(env.now)       # the count itself is kept
        env.clock += bt.RETRY_EVERY
    asked = len(env.asked)
    assert bt.due(env.now) and env.run(MONDAY, 16, 50) == "told: fired on 2026-12-28" and env.kinds() == ["fired"] and len(env.asked) == asked


def test_a_message_telegram_does_not_take_is_not_sent_all_day(env):
    """It may have come through with only its answer lost."""
    env.follow(MONDAY, *DOWN, *UP[:3], 0.63)
    env.takes = False
    for n in range(bt.MOST_SENDS):
        with pytest.raises(RuntimeError, match="Telegram did not take the message"):
            env.run(MONDAY)
        env.clock += bt.RETRY_EVERY
        assert bt.due(env.now)
    assert env.run(MONDAY) == "fired on 2026-12-28, given up: Telegram did not take the message" and not bt.due(env.now)
    env.run(TUESDAY)
    assert len(env.sent) == bt.MOST_SENDS == 4 and "told" not in env.saved()[-2]
    env.takes = True
    env.restart()                                                           # as every morning
    assert env.run(TUESDAY, 17) == "told: fired on 2026-12-28" and len(env.sent) == 5


def test_the_signal_has_tries_of_its_own(env):
    """Those of the near miss the day before can be used up."""
    env.follow(TUESDAY, *DOWN, 0.45, 0.51, 0.57, 0.609, 0.62)
    env.takes = False
    for n in range(bt.MOST_SENDS):
        with pytest.raises(RuntimeError, match="close on 2026-12-28"):
            env.run(MONDAY)
    assert "close on 2026-12-28, given up" in env.run(MONDAY)
    env.takes = True
    assert env.run(TUESDAY).endswith("told: fired on 2026-12-29") and env.kinds() == ["close"] * 4 + ["fired"]


def test_each_near_miss_has_tries_of_its_own(env):
    env.follow(WEDNESDAY, *DOWN, 0.45, 0.51, 0.57, 0.609, 0.52, 0.44, 0.39, 0.47, 0.54, 0.609)
    env.takes = False
    for n in range(bt.MOST_SENDS):
        with pytest.raises(RuntimeError, match="close on 2026-12-21"):
            env.run(date(2026, 12, 21))
    assert "given up" in env.run(date(2026, 12, 21))
    env.takes = True
    assert env.run(WEDNESDAY).endswith("told: close on 2026-12-30") and env.kinds() == ["close"] * 5


def test_a_message_whose_mark_is_not_stored_goes_out_once_more(env):
    """Better twice than never."""
    env.follow(MONDAY, *DOWN, *UP[:3], 0.63)
    env.run(THURSDAY)
    env.redis.broken = {"set"}
    assert env.run(MONDAY).endswith("told: fired on 2026-12-28") and env.run(MONDAY, 17) is None
    env.redis.broken = set()
    for d in (TUESDAY, WEDNESDAY):
        env.restart()
        env.run(d)
    assert env.kinds() == ["fired", "fired"] and [r.get("told") for r in env.saved()[-3:]] == ["fired", None, None]


# ---- the page

def test_the_page_before_the_first_count(env):
    env.at(MONDAY, 10)
    assert env.view() == {"ok": True, "low_pct": 40.0, "high_pct": 61.5, "within": 10, "margin_pct": 1.0, "now": None, "next": None, "until": None, "days": [], "waiting": [],
                          "record": bt.RECORD}


def test_the_page_while_it_can_fire(env):
    env.follow(THURSDAY, *DOWN, 0.45, 0.51)
    env.run(THURSDAY)
    got = env.view()
    assert (got["next"], got["until"]) == ("2026-12-28", "2027-01-07") and got["now"]["left"] == 8          # eight sessions, New Year's Day not among them
    assert len(got["days"]) == bt.SHOWN and got["days"][-1] == {"day": "2026-12-24", "up": 195, "down": 55, "share_pct": 78.0, "average_pct": 51.0}
    assert [d["day"] for d in got["days"]] == env.days()[-40:] and got["now"] == bt.reading(env.saved())
    json.dumps(got, allow_nan=False)
    env.at(MONDAY, 16, 24)
    assert env.view()["waiting"] == []
    env.at(MONDAY, 16, 25)
    assert env.view()["waiting"] == ["2026-12-28"]
    env.at(WEDNESDAY, 17)
    assert env.view()["waiting"] == ["2026-12-28", "2026-12-29", "2026-12-30"]


def test_the_page_when_it_cannot(env):
    env.run(THURSDAY)
    assert (env.view()["next"], env.view()["until"], env.view()["now"]["state"]) == (None, None, "waiting")


def test_a_spoiled_record_does_not_break_the_page(env):
    env.redis.data[KEPT] = scorecard._pack([{"id": "2026-12-24", "date": "2026-12-24"}] * 40)
    env.at(MONDAY)
    assert env.view()["ok"] is False and env.view()["record"] == bt.RECORD


def test_its_address(env):
    from fastapi.testclient import TestClient
    from src.main import app
    env.follow(THURSDAY, *DOWN, 0.45, 0.51)
    env.run(THURSDAY)
    got = TestClient(app).get("/market/breadth-thrust")
    want = json.loads(json.dumps(bt.view()))
    assert got.status_code == 200 and got.json() == want and want["now"]["average_pct"] == 51.0
