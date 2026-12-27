"""What the Next Green Day page says before each session, and how it is marked
afterwards (src/scanner/next_green_record.py). A made-up market on a clock of
the test's own; no network, and a Redis that is only a dict."""

import importlib.util
import inspect
import json
import math
import pathlib
import random
import threading
import time
from datetime import date, datetime, time as dtime, timedelta
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from src.scanner import next_green as ng
from src.scanner import next_green_record as rec

ET, ROOT = rec.ET, pathlib.Path(__file__).resolve().parent.parent
HOLIDAYS = {date(2026, 11, 26), date(2026, 12, 25), date(2027, 1, 1), date(2027, 1, 18), date(2027, 2, 15), date(2027, 3, 26)}
THURSDAY, MONDAY, TUESDAY, WEDNESDAY = date(2026, 12, 24), date(2026, 12, 28), date(2026, 12, 29), date(2026, 12, 30)


def close_of(day):
    return None if day.weekday() > 4 or day in HOLIDAYS else dtime(13) if day == THURSDAY else dtime(16)


def sessions(first: date, count: int) -> list[date]:
    out, day = [], first
    while len(out) < count:
        if close_of(day):
            out.append(day)
        day += timedelta(days=1)
    return out


DAYS = sessions(date(2025, 8, 1), 400)              # about 350 of them before Christmas 2026
AT = {d: i for i, d in enumerate(DAYS)}


class Redis:
    def __init__(self):
        self.data, self.sets, self.gets, self.broken = {}, 0, 0, set()

    def get(self, key):
        self.gets += 1
        if "get" in self.broken:
            raise ConnectionError("upstash unreachable")
        return self.data.get(key)

    def set(self, key, value, ex=None):
        if "set" in self.broken:
            raise ConnectionError("upstash unreachable")
        assert ex is None                           # the record never runs out
        self.sets += 1
        self.data[key] = value


@pytest.fixture
def env(monkeypatch):
    """Every tracked stock with 400 sessions of its own, served up to the clock."""
    from src.data import client, fmp_client, redis_store, sessions as calendar
    from src.scanner import btc_open
    st = SimpleNamespace(now=datetime.combine(THURSDAY, dtime(16, 30), tzinfo=ET), redis=Redis(), bars={}, missing=set(), trades={}, trades_fail=False,
                         results={}, asked=[], calendar=True, clock=1000.0)
    for i, sym in enumerate(("SPY", *ng.TRACKED, "AAPL")):
        draw, c, rows = random.Random(i), 40.0 + i, []
        for _ in DAYS:
            o = c * math.exp(draw.gauss(0, 0.015))
            c2 = o * math.exp(draw.gauss(0, 0.04))
            rows.append([o, max(o, c2) * 1.01, min(o, c2) * 0.99, c2, 1e6])
            c = c2
        st.bars[sym] = np.array(rows)

    def bars(symbols, timeframe=None, days=200, max_age=None):
        st.asked.append(("bars", tuple(symbols), days))
        upto = st.now.date() if st.now.time() >= dtime(9, 30) else st.now.date() - timedelta(days=1)
        out = {}
        for s in symbols:
            if s in st.bars:
                keep = [i for i, d in enumerate(DAYS) if d <= upto and (s, d) not in st.missing]
                out[s] = pd.DataFrame(st.bars[s][keep], columns=["open", "high", "low", "close", "volume"], index=pd.to_datetime([f"{DAYS[i]}T05:00:00Z" for i in keep]))
        return out

    def trades(symbols):
        st.asked.append(("trades", tuple(symbols)))
        if st.trades_fail:
            raise ConnectionError("alpaca unreachable")
        return {s: st.trades[s] for s in symbols if s in st.trades}

    def earnings(sym, today=None):
        st.asked.append(("results", sym, today))
        got = st.results.get(sym, (False, None))
        if isinstance(got, Exception):
            raise got
        return got

    monkeypatch.setattr(client, "get_multi_bars", bars)
    monkeypatch.setattr(btc_open, "_ext_trades", trades)
    monkeypatch.setattr(fmp_client, "get_symbol_next_earnings", earnings)
    monkeypatch.setattr(redis_store, "_get_redis", lambda: st.redis)
    monkeypatch.setattr(calendar, "close_of", lambda d: close_of(d))
    monkeypatch.setattr(calendar, "known", lambda d: st.calendar)
    monkeypatch.setattr(rec, "_mem", rec._start())
    monkeypatch.setattr(rec, "time", SimpleNamespace(monotonic=lambda: st.clock))

    def at(day, hour=16, minute=30):
        st.now = datetime.combine(day, dtime(hour, minute), tzinfo=ET)
        return st.now
    st.at = at
    st.evening = lambda day, hour=16, minute=30: rec.run_evening(at(day, hour, minute))
    st.morning = lambda day, hour=9, minute=16: rec.run_morning(at(day, hour, minute))
    st.saved = lambda: json.loads(st.redis.data[rec.KEY])
    st.close = lambda sym, day: float(st.bars[sym][AT[day], 3])
    st.move = lambda sym, day: (st.close(sym, day) / float(st.bars[sym][AT[day] - 1, 3]) - 1) * 100
    st.traded = lambda pct, day, at=dtime(8, 59), who=ng.TRACKED: st.trades.update(
        {s: (st.close(s, DAYS[AT[day] - 1]) * (1 + pct / 100), datetime.combine(day, at, tzinfo=ET)) for s in who})
    return st


def frame(env, sym, last):
    first = date.fromisoformat(ng.FIRST_DAY.get(sym, "1990-01-01"))
    rows = [i for i, d in enumerate(DAYS) if first <= d <= last]
    return pd.DataFrame(env.bars[sym][rows, :4], columns=["open", "high", "low", "close"])


# ---- the evening before

def test_the_first_evening_saves_what_is_said_of_the_next_session(env):
    assert env.evening(THURSDAY) == "saved 22 forecasts for 2026-12-28"
    state = env.saved()
    assert env.redis.sets == 1 and list(env.redis.data) == ["mse:next_green:v1"]
    asked = [(symbols, *days) for what, symbols, *days in env.asked if what == "bars" and symbols != ("SPY",)]
    assert [len(symbols) for symbols, _ in asked] == [11, 11] and sum((symbols for symbols, _ in asked), ()) == ng.TRACKED      # half of them at a time: little memory
    assert all(days * 252 / 365.25 > ng.WINDOW for _, days in asked)                        # all the sessions the pool is made of
    assert (state["as_of"], state["since"], state["marked"], state["totals"]) == ("2026-12-24", "2026-12-28", 0, {})
    assert state["ahead"][:4] == ["2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31"] and len(state["ahead"]) == rec.AHEAD
    assert "2027-01-01" not in state["ahead"]
    [day] = state["days"]
    assert (day["day"], day["after"], day["at"], day["am_at"], day["am"], day["came"]) == ("2026-12-28", "2026-12-24", "2026-12-24T16:30-05:00", None, {}, {})
    past = {s: ng.past(frame(env, s, THURSDAY)) for s in ng.TRACKED}
    whole = ng.pool([p["day"] for p in past.values()])
    assert state["pools"] == {"day": whole, "rest": ng.pool([p["rest"] for p in past.values()])}
    assert list(day["said"]) == list(ng.TRACKED)
    for s in ("CLSK", "NVDA", "SBET"):                                                      # SBET has had fewer days as it is now
        own = ng.usual(past[s]["move"])
        want = ng.next_session(past[s]["size"][-1], own, whole)
        assert day["said"][s] == pytest.approx([want[e] * 1e4 for e in ng.EVENTS], abs=0.6)
        assert day["own"][s] == pytest.approx([own[e] * 1e4 for e in ng.EVENTS], abs=0.6)
        for key, line in (("by", 0.5), ("sure", 0.8)):
            for (k, p), e in zip(day[key][s], rec.DATED):
                by = [1 - (1 - want[e]) ** n for n in range(1, rec.AHEAD + 1)]
                first = next((n for n, x in enumerate(by, 1) if x >= line), 0)
                assert k == first and p == pytest.approx(by[(first or 1) - 1] * 1e4, abs=2)


def test_the_days_before_a_company_was_what_it_is_do_not_count(env, monkeypatch):
    env.bars["SBET"][:AT[date(2026, 1, 5)], 0:4] *= np.linspace(1, 9, AT[date(2026, 1, 5)])[:, None]
    monkeypatch.setitem(ng.FIRST_DAY, "SBET", "2025-12-01")
    env.evening(THURSDAY)
    with_all = env.saved()["stocks"]["SBET"]["own"]
    assert with_all == pytest.approx(ng.usual(ng.past(frame(env, "SBET", THURSDAY))["move"]), abs=1e-5)
    monkeypatch.setitem(ng.FIRST_DAY, "SBET", "2026-02-02")                                 # 226 sessions: too few to say anything
    env.redis.data.clear()
    env.evening(THURSDAY)
    assert "SBET" not in env.saved()["stocks"] and "SBET" not in env.saved()["days"][0]["said"]


def test_the_next_evening_marks_it_and_says_the_next(env):
    env.evening(THURSDAY)
    said = env.saved()["days"][0]
    assert env.evening(MONDAY) == "marked 22 stocks, saved 22 forecasts for 2026-12-29"
    state = env.saved()
    assert state["marked"] == 1 and [d["day"] for d in state["days"]] == ["2026-12-28", "2026-12-29"] and state["since"] == "2026-12-28"
    for s in ("CLSK", "AMD"):
        move = env.move(s, MONDAY)
        assert state["days"][0]["came"][s] == pytest.approx(move, abs=1e-4)
        for j, e in enumerate(ng.EVENTS):
            p, own, came = said["said"][s][j] / 1e4, said["own"][s][j] / 1e4, int(ng.happened(e, move))
            assert state["totals"]["evening"][e]["stocks"][s] == pytest.approx([1, p, came, (p - came) ** 2, (own - came) ** 2], abs=1e-4)
    moves = [env.move(s, MONDAY) for s in ng.TRACKED]
    assert sum(t[2] for t in state["totals"]["evening"]["green"]["stocks"].values()) == sum(m > 0 for m in moves)
    assert sum(b[0] for b in state["totals"]["evening"]["up5"]["bins"]) == 22 == sum(b[0] for b in state["totals"]["evening"]["green"]["bins"])
    assert "morning" not in state["totals"]                                                 # none was made


def test_a_forecast_whose_session_is_not_over_is_left_alone(env):
    env.evening(THURSDAY)
    state = env.saved()
    before = json.dumps(state)
    for cal in (DAYS[:AT[THURSDAY] + 1], DAYS[:AT[THURSDAY]], []):                          # up to its evening, a session short of it, none
        assert rec._mark_due(state, {}, cal) == 0 and json.dumps(state) == before


def test_a_second_run_changes_nothing(env):
    env.evening(THURSDAY), env.evening(MONDAY)
    before = env.redis.data[rec.KEY]
    assert env.evening(MONDAY, 16, 50) is None and rec.run_evening(env.at(TUESDAY, 8, 0)) is None
    assert env.redis.data[rec.KEY] == before and env.redis.sets == 2
    assert rec.needs_work(env.at(TUESDAY, 8, 0)) is False and rec.needs_work(env.at(TUESDAY)) is True


def test_two_runs_at_once_leave_one_record(env, monkeypatch):
    """Both would work from the same state, and the second would write over what the first has marked."""
    from src.scanner import btc_open
    inside, real = [], rec._bars

    def slow(symbols, as_of):
        inside.append(as_of)
        time.sleep(0.1)
        return real(symbols, as_of)
    monkeypatch.setattr(rec, "_bars", slow)

    def twice(run):
        out = []
        both = [threading.Thread(target=lambda: out.append(run(env.now))) for _ in range(2)]
        [t.start() for t in both], [t.join(10) for t in both]
        return sorted(out, key=str)
    env.at(THURSDAY)
    assert twice(rec.run_evening) == [None, "saved 22 forecasts for 2026-12-28"] and inside == [THURSDAY] and env.redis.sets == 1
    env.traded(1.0, MONDAY)
    trades = btc_open._ext_trades
    monkeypatch.setattr(btc_open, "_ext_trades", lambda symbols: (time.sleep(0.1), trades(symbols))[1])
    env.asked.clear(), env.at(MONDAY, 9, 16)
    assert twice(rec.run_morning) == ["22 chances for today's session"] * 2 and env.redis.sets == 2
    assert env.asked == [("trades", ng.TRACKED)]                                            # the second found them said


def test_a_calendar_that_goes_back_a_session_changes_nothing(env, monkeypatch):
    from src.scanner import map_record
    env.evening(THURSDAY), env.evening(MONDAY)
    before = env.redis.data[rec.KEY]
    monkeypatch.setattr(map_record, "sessions", lambda now: DAYS[:AT[THURSDAY] + 1])
    assert env.evening(TUESDAY) is None and env.redis.data[rec.KEY] == before


def test_a_run_before_16_25_waits_for_the_close(env):
    env.evening(THURSDAY)
    assert env.evening(MONDAY, 16, 24) is None and len(env.saved()["days"]) == 1
    assert env.evening(MONDAY, 16, 25).startswith("marked 22")


def test_the_evening_s_run_may_come_in_the_morning_but_not_when_it_opens(env):
    assert env.evening(MONDAY, 9, 28) == "saved 22 forecasts for 2026-12-28"
    env.redis.data.clear()
    assert env.evening(MONDAY, 9, 29) == "no forecast for 2026-12-28: too late for it"
    state = env.saved()
    assert state["days"] == [] and state["since"] is None and state["as_of"] == "2026-12-24" and len(state["stocks"]) == 22
    env.redis.data.clear()                                  # first started during the session: its unfinished day is not one of the past
    assert env.evening(MONDAY, 11, 0) == "no forecast for 2026-12-28: too late for it" and env.saved()["stocks"] == state["stocks"]
    assert env.evening(MONDAY) == "saved 22 forecasts for 2026-12-29"                       # and nothing to mark
    assert env.saved()["totals"] == {} and env.saved()["since"] == "2026-12-29"


def test_evenings_the_server_slept_through_have_no_forecast_and_what_was_said_is_marked_on_its_own_day(env):
    env.evening(THURSDAY)
    said = env.saved()["days"][0]["said"]["CLSK"][0] / 1e4
    env.evening(WEDNESDAY)
    state = env.saved()
    assert [d["day"] for d in state["days"]] == ["2026-12-28", "2026-12-31"] and state["marked"] == 1
    came = int(env.move("CLSK", MONDAY) > 0)
    assert state["totals"]["evening"]["green"]["stocks"]["CLSK"][:3] == pytest.approx([1, said, came], abs=1e-4)
    assert state["days"][0]["came"]["CLSK"] == pytest.approx(env.move("CLSK", MONDAY), abs=1e-4)


def test_a_run_that_takes_long_sees_that_it_has_become_late(env, monkeypatch):
    """Begun at 9:27, with prices that take a minute, then two: by then the session is about to open."""
    real, takes = rec._bars, [60]

    def slow(symbols, as_of):
        env.clock += takes[0]
        return real(symbols, as_of)
    monkeypatch.setattr(rec, "_bars", slow)
    assert env.evening(MONDAY, 9, 27) == "saved 22 forecasts for 2026-12-28"
    assert env.saved()["days"][0]["at"] == "2026-12-28T09:28-05:00" == env.saved()["updated"]
    env.redis.data.clear()
    takes[0] = 120
    assert env.evening(MONDAY, 9, 27) == "no forecast for 2026-12-28: too late for it" and env.saved()["days"] == []


# ---- prices that are not there

def test_a_stock_without_the_day_s_bar_waits_one_session_for_it(env):
    env.evening(THURSDAY)
    env.missing.add(("HUT", MONDAY)), env.missing.add(("IREN", MONDAY))
    assert env.evening(MONDAY) == "marked 20 stocks, saved 20 forecasts for 2026-12-29"
    state = env.saved()
    assert "HUT" not in state["days"][0]["came"] and "HUT" not in state["days"][1]["said"] and "HUT" not in state["stocks"]
    assert state["pools"]["day"] == ng.pool([ng.past(frame(env, s, THURSDAY if s in ("HUT", "IREN") else MONDAY))["day"] for s in ng.TRACKED])     # their earlier days count
    got = rec.view("HUT", env.now)
    assert (got["stock"], got["note"], len(got["stocks"])) == (None, "No daily prices for HUT up to the last close.", 20)
    env.missing.discard(("IREN", MONDAY))                                                   # it came late; the other never did
    env.clock += rec.READ_AGAIN
    stock = rec.view("IREN", env.now)["stock"]
    assert (stock["tracked"], stock["saved"], [d["day"] for d in stock["days"]]) == (True, False, ["2026-12-28"])
    assert (stock["days"][0]["came"], stock["days"][0]["marked"]) == (None, False)          # nobody has marked it yet, and it did trade
    env.evening(TUESDAY)
    state = env.saved()
    assert state["days"][0]["came"]["HUT"] is None and state["days"][0]["came"]["IREN"] == pytest.approx(env.move("IREN", MONDAY), abs=1e-4)
    green = state["totals"]["evening"]["green"]["stocks"]
    assert "HUT" not in green and green["IREN"][0] == 1 and green["CLSK"][0] == 2 and state["marked"] == 2
    env.missing.clear()
    assert [(d["came"], d["marked"]) for d in rec.view("HUT", env.now)["stock"]["days"]][-1] == (None, True)


def test_too_many_without_it_and_nothing_is_written(env):
    env.evening(THURSDAY)
    before = env.redis.data[rec.KEY]
    env.missing |= {(s, MONDAY) for s in ("HUT", "IREN", "CIFR", "AMD")}
    with pytest.raises(RuntimeError, match="no bar of 2026-12-28 yet for HUT, IREN, CIFR, AMD"):
        env.evening(MONDAY)
    assert env.redis.data[rec.KEY] == before
    assert rec.due() is False and rec.needs_work(env.at(MONDAY, 16, 40)) is True
    env.clock += rec.RETRY_EVERY - 1
    assert rec.due() is False
    env.clock += 1
    assert rec.due() is True
    env.missing.clear()
    assert env.evening(MONDAY, 17, 0).startswith("marked 22") and rec.due() is True


def test_without_the_calendar_or_the_storage_nothing_is_written_and_nothing_marked_twice(env):
    env.evening(THURSDAY)
    before = env.redis.data[rec.KEY]
    env.calendar = False
    with pytest.raises(RuntimeError, match="calendar"):
        env.evening(MONDAY)
    env.calendar = True
    for broken in ("get", "set"):
        env.redis.broken = {broken}
        with pytest.raises(ConnectionError):
            env.evening(MONDAY)
        assert env.redis.data[rec.KEY] == before and rec._mem["state"]["as_of"] == "2026-12-24"
    env.redis.broken = set()
    env.evening(MONDAY)
    assert env.saved()["totals"]["evening"]["green"]["stocks"]["CLSK"][0] == 1


def test_no_sessions_no_work(env, monkeypatch):
    from src.scanner import map_record
    monkeypatch.setattr(map_record, "sessions", lambda now: [])
    assert rec.needs_work() is False and rec.run_evening() is None and env.redis.sets == 0


def test_without_redis_the_record_lives_in_memory_and_is_not_changed_by_a_run_that_fails(env, monkeypatch):
    from src.data import redis_store
    monkeypatch.setattr(redis_store, "_get_redis", lambda: None)
    env.evening(THURSDAY)
    kept = json.dumps(rec._mem["state"])
    env.missing |= {(s, MONDAY) for s in ng.TRACKED[:4]}
    with pytest.raises(RuntimeError):
        env.evening(MONDAY)
    assert json.dumps(rec._mem["state"]) == kept
    env.missing.clear()
    with monkeypatch.context() as m:
        m.setattr(rec, "_results", lambda *a: 1 / 0)                                        # what is over has been marked by then
        with pytest.raises(ZeroDivisionError):
            env.evening(MONDAY)
    assert json.dumps(rec._mem["state"]) == kept
    env.evening(MONDAY)
    assert rec._mem["state"]["marked"] == 1


# ---- the dates

def told(env, n, by={}, sure={}):
    """What the n-th evening said of dates: this, and nothing of any other stock."""
    state = env.saved()
    day = state["days"][n]
    for sym in day["said"]:
        day["by"][sym], day["sure"][sym] = by.get(sym, [[0, 0]] * 3), sure.get(sym, [[0, 0]] * 3)
        day["own"][sym][1] = 2000
    env.redis.data[rec.KEY] = json.dumps(state)


def test_a_date_is_marked_when_it_is_over_by_whether_such_a_day_came(env):
    """Three stocks told: a 5% day within three sessions. It comes on the third, on the fourth, and on the first."""
    for sym, on in (("CLSK", 3), ("MARA", 4), ("RIOT", 1)):
        c = env.close(sym, THURSDAY)
        for n in range(1, 6):
            c *= 1.06 if n == on else 1.001
            env.bars[sym][AT[THURSDAY] + n] = [c, c, c, c, 1e6]

    env.evening(THURSDAY)
    told(env, 0, {sym: [[0, 4000], [3, 5500], [0, 900]] for sym in ("CLSK", "MARA", "RIOT")}, {"MARA": [[0, 0], [4, 8100], [0, 0]]})
    for n, day in enumerate((MONDAY, TUESDAY), 1):
        env.evening(day)
        told(env, n)
        assert "date" not in env.saved()["totals"]          # not over yet, though it came for RIOT on the first
    env.evening(WEDNESDAY)
    totals = env.saved()["totals"]
    got = totals["date"]
    assert set(got) == {"up5"} and set(got["up5"]["stocks"]) == {"CLSK", "MARA", "RIOT"} and "sure" not in totals
    usual = 1 - 0.8 ** 3
    for sym, came in (("CLSK", 1), ("MARA", 0), ("RIOT", 1)):
        assert got["up5"]["stocks"][sym] == pytest.approx([1, 0.55, came, (0.55 - came) ** 2, (usual - came) ** 2], abs=1e-4)
    assert env.saved()["days"][0]["by"]["CLSK"] == [[0, 4000], [0, 5500], [0, 900]]
    told(env, 3)
    env.evening(date(2026, 12, 31))                         # the date of 80% is one of its own
    totals = env.saved()["totals"]
    assert totals["sure"]["up5"]["stocks"] == {"MARA": pytest.approx([1, 0.81, 1, 0.19 ** 2, 0.8 ** 8], abs=1e-4)} and totals["date"] == got


def test_a_date_waits_a_session_for_its_last_bar(env):
    """CLSK is told a 5% day within two sessions. It comes on the second, whose bar is an evening late; RIOT's never comes."""
    for sym in ("CLSK", "RIOT"):
        c = env.close(sym, THURSDAY)
        for n in range(1, 5):
            c *= 1.06 if n == 2 else 1.001
            env.bars[sym][AT[THURSDAY] + n] = [c, c, c, c, 1e6]
    env.missing |= {("CLSK", TUESDAY), ("RIOT", TUESDAY)}
    env.evening(THURSDAY)
    dates = {sym: [[0, 0], [2, 5500], [0, 0]] for sym in ("CLSK", "RIOT")}
    told(env, 0, dates, dates)
    for n, day in enumerate((MONDAY, TUESDAY), 1):
        env.evening(day)
        told(env, n)
        assert not {"date", "sure"} & set(env.saved()["totals"])
    env.missing.discard(("CLSK", TUESDAY))
    env.evening(WEDNESDAY)
    for kind in ("date", "sure"):
        assert {s: t[2] for s, t in env.saved()["totals"][kind]["up5"]["stocks"].items()} == {"CLSK": 1, "RIOT": 0}, kind


def test_a_date_of_a_stock_that_did_not_trade_is_not_marked(env):
    env.evening(THURSDAY)
    env.missing |= {("HUT", d) for d in DAYS if d > THURSDAY}
    for day in (MONDAY, TUESDAY, WEDNESDAY):
        env.evening(day)
    state = env.saved()
    assert state["days"][0]["by"]["HUT"][0][0] == 0 and "HUT" not in state["totals"]["date"]["green"]["stocks"]
    assert "CLSK" in state["totals"]["date"]["green"]["stocks"]


def test_every_date_is_marked_before_its_forecast_is_dropped(env, monkeypatch):
    assert rec.KEEP > rec.AHEAD                             # a date can lie that far ahead
    monkeypatch.setattr(rec, "AHEAD", 4), monkeypatch.setattr(rec, "KEEP", 5)
    over = {"by": 0, "sure": 0}                             # the dates that lie no later than the last of these evenings
    for left, day in zip(range(11, -1, -1), DAYS[AT[THURSDAY]:]):
        env.evening(day)
        state = env.saved()
        for key in over:
            over[key] += sum(0 < k <= left for dates in state["days"][-1][key].values() for k, _ in dates)
    assert len(state["days"]) == 5 and state["since"] == "2026-12-28" and state["marked"] == 11
    for key, kind in (("by", "date"), ("sure", "sure")):
        assert sum(t[0] for e in state["totals"][kind].values() for t in e["stocks"].values()) == over[key] > 100


# ---- 9:15

def test_the_chances_of_9_15_come_from_the_price_before_the_open(env):
    env.evening(THURSDAY)
    env.traded(3.0, MONDAY)
    env.trades["NVDA"] = (env.close("NVDA", THURSDAY) * 0.98, datetime.combine(MONDAY, dtime(4, 0), tzinfo=ET))
    assert env.morning(MONDAY) == "22 chances for today's session"
    state = env.saved()
    [day] = state["days"]
    assert day["am_at"] == "2026-12-28T09:16-05:00" and day["said"] and len(day["am"]) == 22
    for sym, pct in (("CLSK", 3.0), ("NVDA", -2.0)):
        want = ng.this_morning(state["stocks"][sym]["size"], math.log(1 + pct / 100), state["pools"]["rest"])
        assert day["am"][sym][:5] == pytest.approx([want[e] * 1e4 for e in ng.EVENTS], abs=0.6) and day["am"][sym][5] == pytest.approx(pct)
    assert day["am"]["CLSK"][0] > 5500 and day["am"]["NVDA"][0] < 4700
    env.traded(-9.0, MONDAY, dtime(9, 5))
    saved = env.redis.data[rec.KEY]
    assert env.morning(MONDAY, 9, 20) == "22 chances for today's session" and env.redis.data[rec.KEY] == saved       # said once
    env.evening(MONDAY)
    state, own = env.saved(), day["own"]["CLSK"][0] / 1e4
    p, came = day["am"]["CLSK"][0] / 1e4, int(env.move("CLSK", MONDAY) > 0)
    assert state["totals"]["morning"]["green"]["stocks"]["CLSK"] == pytest.approx([1, p, came, (p - came) ** 2, (own - came) ** 2], abs=1e-4)
    assert state["totals"]["evening"]["green"]["stocks"]["CLSK"][0] == 1


def test_it_is_said_from_9_15_until_the_open_only_and_of_that_session(env):
    env.evening(THURSDAY)
    env.traded(1.0, MONDAY)
    for hour, minute in ((9, 14), (9, 29), (9, 31), (16, 0)):
        assert env.morning(MONDAY, hour, minute) is None
    for day in (date(2026, 12, 25), TUESDAY):                                               # a holiday, and a day nothing was said of
        env.traded(1.0, MONDAY)
        env.trades = {s: (price, datetime.combine(day, dtime(8, 59), tzinfo=ET)) for s, (price, _) in env.trades.items()}
        assert env.morning(day) is None
    assert env.saved()["days"][0]["am_at"] is None and env.saved()["days"][0]["am"] == {} and env.redis.sets == 1
    env.traded(1.0, MONDAY)
    assert env.morning(MONDAY, 9, 28) is not None
    env.redis.data.clear()
    assert env.morning(MONDAY) is None                                                      # no record yet


def test_a_price_of_yesterday_or_after_the_open_is_none(env):
    env.evening(THURSDAY)
    env.traded(2.0, MONDAY, who=ng.TRACKED[:19])
    env.trades["AMD"] = (100.0, datetime.combine(THURSDAY, dtime(19, 59), tzinfo=ET))
    env.trades["SMCI"] = (env.close("SMCI", THURSDAY), datetime.combine(MONDAY, dtime(3, 59), tzinfo=ET))
    env.trades["PLTR"] = (env.close("PLTR", THURSDAY), datetime.combine(MONDAY, dtime(9, 30), tzinfo=ET))
    assert env.morning(MONDAY) == "19 chances for today's session"
    assert not {"AMD", "SMCI", "PLTR"} & set(env.saved()["days"][0]["am"])


def test_while_few_have_traded_it_waits_until_9_25(env):
    env.evening(THURSDAY)
    env.traded(2.0, MONDAY, who=ng.TRACKED[:18])
    assert env.morning(MONDAY, 9, 24) is None and env.redis.sets == 1 and rec._mem["morning_done"] is None      # the next minute asks again
    assert env.morning(MONDAY, 9, 25) == "18 chances for today's session"


def test_with_no_price_at_all_nothing_is_said(env):
    env.evening(THURSDAY)
    assert env.morning(MONDAY, 9, 28) is None and env.redis.sets == 1
    env.trades_fail = True
    with pytest.raises(ConnectionError):
        env.morning(MONDAY, 9, 28)
    assert env.redis.sets == 1


def test_the_answer_may_come_too_late(env, monkeypatch):
    from src.scanner import btc_open
    env.evening(THURSDAY)
    env.traded(1.0, MONDAY)
    real, takes = btc_open._ext_trades, [60]

    def slow(symbols):
        env.clock += takes[0]
        return real(symbols)
    monkeypatch.setattr(btc_open, "_ext_trades", slow)
    assert env.morning(MONDAY, 9, 28) is None and env.redis.sets == 1 and rec._mem["morning_done"] is None
    takes[0] = 0
    env.asked.clear()
    waiting = []
    with rec._lock:                                         # the evening's run is late, and this one waits for it until after the open
        t = threading.Thread(target=lambda: waiting.append(rec.run_morning(env.at(MONDAY, 9, 20))))
        t.start()
        time.sleep(0.05)
        env.clock += 601
    t.join(5)
    assert waiting == [None] and env.redis.sets == 1 and env.asked == []                    # nobody is asked for what would be too late
    takes[0] = 60
    assert env.morning(MONDAY, 9, 27) and env.saved()["days"][0]["am_at"] == "2026-12-28T09:28-05:00"


def test_a_split_overnight_is_no_gap_and_news_overnight_is_one(env):
    env.evening(THURSDAY)
    env.traded(1.0, MONDAY)
    prices = {"CLSK": 10, "MARA": 0.5, "HUT": 0.55, "NVDA": 0.1, "IREN": 2, "CIFR": 1.82,           # splits, some with a move of the day on top
              "AMD": 1.359, "RIOT": 0.67, "SMCI": 1.79, "COIN": 0.56}                               # AMD on 2025-10-06, at 9:00
    for s, x in prices.items():
        env.trades[s] = (env.close(s, THURSDAY) * x, datetime.combine(MONDAY, dtime(8, 59), tzinfo=ET))
    env.morning(MONDAY, 9, 25)
    am = env.saved()["days"][0]["am"]
    assert not {"CLSK", "MARA", "HUT", "NVDA", "IREN", "CIFR"} & set(am)
    assert {s: am[s][5] for s in ("AMD", "RIOT", "SMCI", "COIN")} == pytest.approx({"AMD": 35.9, "RIOT": -33.0, "SMCI": 79.0, "COIN": -44.0})
    assert am["AMD"][1] > 9000 and am["RIOT"][3] > 9000     # +5%, and -5%
    got = rec.view("AMD", env.at(MONDAY, 9, 29))
    assert (got["gap_from"], got["stock"]["gap_pct"]) == ("now", pytest.approx(35.9)) and rec.view("CLSK", env.now)["stock"]["gap_pct"] is None


def test_a_price_equal_to_the_close_is_a_price(env):
    env.evening(THURSDAY)
    env.traded(0.0, MONDAY, who=(*ng.TRACKED, "AAPL"))
    assert env.morning(MONDAY) == "22 chances for today's session" and env.saved()["days"][0]["am"]["CLSK"][5] == 0
    state = env.saved()
    for hour, minute, gap_from in ((9, 20, "now"), (11, 0, "9:15")):
        got = rec.view("CLSK", env.at(MONDAY, hour, minute))
        x = state["stocks"]["CLSK"]
        assert (got["gap_from"], got["stock"]["gap_pct"], got["stocks"][0]["gap_pct"]) == (gap_from, 0.0, 0.0)
        assert got["stock"]["chances"]["green"]["next"] == pytest.approx(ng.this_morning(x["size"], 0.0, state["pools"]["rest"])["green"], abs=1e-4)
        assert got["stock"]["chances"]["green"]["next"] != pytest.approx(x["own"]["green"], abs=1e-3)
    assert rec.view("AAPL", env.at(MONDAY, 9, 20))["stock"]["gap_pct"] == 0.0


# ---- the minute step

@pytest.fixture
def started(monkeypatch):
    out = []

    class Thread:
        def __init__(self, target, args, name, daemon):
            assert daemon is True and name == "next-green" and target is rec._morning
            self.args = args

        def start(self):
            out.append(self.args[0])
    monkeypatch.setattr(rec, "threading", SimpleNamespace(Thread=Thread))
    return out


def test_the_minute_step_starts_the_run_when_it_may_be_due(env, started):
    for day, hour, minute in ((MONDAY, 9, 14), (MONDAY, 9, 29), (date(2026, 12, 26), 9, 16), (MONDAY, 16, 30)):
        rec.minute(env.at(day, hour, minute))
    assert started == []
    rec.minute(env.at(MONDAY, 9, 15))
    assert started == [env.now]
    rec._mem["morning_done"] = MONDAY
    rec.minute(env.at(MONDAY, 9, 16))
    assert len(started) == 1
    rec.minute(env.at(TUESDAY, 9, 16))
    assert len(started) == 2
    with rec._lock:                                         # the evening's run is late and still at it
        rec.minute(env.at(TUESDAY, 9, 17))
    assert len(started) == 2


def test_the_minute_step_never_raises(env, monkeypatch, mse_logs):
    monkeypatch.setattr(rec, "threading", None)
    rec.minute(env.at(MONDAY, 9, 16))
    assert "the morning step was not started" in mse_logs.text
    env.evening(THURSDAY)
    env.trades_fail = True
    rec._morning(env.at(MONDAY, 9, 16))
    assert "the chances of this morning were not saved: ConnectionError" in mse_logs.text


def test_once_said_it_is_done_for_the_day_and_a_restart_finds_it(env):
    env.evening(THURSDAY)
    env.traded(1.0, MONDAY)
    env.morning(MONDAY)
    assert rec._mem["morning_done"] == MONDAY
    rec._mem.update(rec._start())
    asked = len(env.asked)
    assert env.morning(MONDAY, 9, 20) and rec._mem["morning_done"] == MONDAY and len(env.asked) == asked


# ---- when a company reports

def test_the_session_after_the_results_is_the_wild_one(env):
    env.results = {"NVDA": (True, "2026-12-29"), "AMD": (True, None), "TSLA": (False, None), "COIN": RuntimeError("x")}
    env.evening(THURSDAY)
    state = env.saved()
    assert [state["stocks"][s]["results"] for s in ("NVDA", "AMD", "TSLA", "COIN")] == ["2026-12-29", None, None, None]
    assert ("results", "NVDA", "2026-12-24") in env.asked
    stock = state["stocks"]["NVDA"]
    got = rec.card(stock, state)["up5"]
    plain, wild = (ng.next_session(stock["size"], stock["own"], state["pools"]["day"], r)["up5"] for r in (False, True))
    alone = [1 - (1 - b) / (1 - a) for a, b in zip([0.0] + got["by"], got["by"])]
    assert alone[:4] == pytest.approx([plain, plain, wild, plain]) and wild > 1.2 * plain              # Wednesday, after Tuesday's close
    env.evening(MONDAY)
    assert env.saved()["days"][1]["said"]["NVDA"][1] == pytest.approx(ng.next_session(*(env.saved()["stocks"]["NVDA"][k] for k in ("size", "own")), env.saved()["pools"]["day"])["up5"] * 1e4, abs=1)
    env.results["NVDA"] = (True, "2027-03-30")                                              # on the day itself the source may have moved on
    env.evening(TUESDAY)
    state = env.saved()
    assert state["stocks"]["NVDA"]["results"] == "2026-12-29"
    x = state["stocks"]["NVDA"]
    assert state["days"][2]["said"]["NVDA"][1] == pytest.approx(ng.next_session(x["size"], x["own"], state["pools"]["day"], True)["up5"] * 1e4, abs=1)
    env.evening(WEDNESDAY)
    assert env.saved()["stocks"]["NVDA"]["results"] == "2027-03-30"


def test_who_reports_before_the_open_has_the_wild_day_at_once(env):
    env.results = {"HUT": (True, "2026-12-29"), "CIFR": (True, "2026-12-27"), "GLXY": (True, "2027-06-01")}
    env.evening(THURSDAY)
    state = env.saved()
    assert {s: state["stocks"][s]["jump"] for s in ("HUT", "CIFR", "GLXY", "CLSK")} == {"HUT": "2026-12-29", "CIFR": "2026-12-28", "GLXY": None, "CLSK": None}
    assert (rec.view("HUT", env.now)["stock"]["results"], rec.view("HUT", env.now)["stock"]["jump"]) == ("2026-12-29", "2026-12-29")
    env.evening(TUESDAY)                                    # it has traded on them
    x = env.saved()["stocks"]["HUT"]
    assert x["jump"] is None
    assert env.saved()["days"][-1]["said"]["HUT"][1] == pytest.approx(ng.next_session(x["size"], x["own"], env.saved()["pools"]["day"])["up5"] * 1e4, abs=1)


def test_on_the_morning_after_the_results_the_price_counts(env):
    env.results["NVDA"] = (True, "2026-12-24")
    env.evening(THURSDAY)
    assert env.saved()["stocks"]["NVDA"]["jump"] == "2026-12-28"
    env.traded(6.0, MONDAY)
    state, got = env.saved(), rec.view("NVDA", env.at(MONDAY, 9, 0))
    want = ng.this_morning(state["stocks"]["NVDA"]["size"], math.log(1.06), state["pools"]["rest"])
    assert got["stock"]["gap_pct"] == pytest.approx(6.0) and {e: got["stock"]["chances"][e]["next"] for e in ng.EVENTS} == pytest.approx(want, abs=1e-4)


def test_a_date_known_stays_while_the_source_does_not_answer(env):
    day, had = date(2026, 12, 28), {"NVDA": {"results": "2027-02-24"}, "AMD": {"results": "2026-12-20"}, "TSLA": {}}
    assert rec._results(["NVDA", "AMD", "TSLA"], had, day) == {"NVDA": "2027-02-24", "AMD": None, "TSLA": None}
    env.results["NVDA"] = (True, None)                                                      # it says there is none
    assert rec._results(["NVDA"], had, day) == {"NVDA": None}


def test_asking_for_the_dates_ends_after_a_minute(env, monkeypatch):
    from src.data import fmp_client

    def slow(sym, today=None):
        env.clock += 25
        env.asked.append(sym)
        return True, "2027-02-01"
    monkeypatch.setattr(fmp_client, "get_symbol_next_earnings", slow)
    env.asked.clear()
    got = rec._results(["NVDA", "AMD", "TSLA", "COIN", "HOOD"], {"HOOD": {"results": "2027-02-10"}}, MONDAY)
    assert env.asked == ["NVDA", "AMD", "TSLA"]
    assert got == {"NVDA": "2027-02-01", "AMD": "2027-02-01", "TSLA": "2027-02-01", "COIN": None, "HOOD": "2027-02-10"}


# ---- the sessions ahead

def test_the_sessions_ahead(env):
    assert rec.sessions_after(THURSDAY, 6) == [MONDAY, TUESDAY, WEDNESDAY, date(2026, 12, 31), date(2027, 1, 4), date(2027, 1, 5)]
    for day in DAYS[300:310]:
        assert len(rec.sessions_after(day, rec.AHEAD)) == rec.AHEAD
    env.calendar = False
    assert rec.sessions_after(THURSDAY, 6) == []


@pytest.mark.parametrize("ahead", [0, rec.AHEAD - 1])
def test_a_long_run_of_holidays_is_not_taken_for_a_shorter_look_ahead(env, monkeypatch, ahead):
    from src.data import sessions as calendar
    known = sessions(MONDAY, ahead)
    monkeypatch.setattr(calendar, "close_of", lambda d: close_of(d) if d <= THURSDAY or d in known else None)
    assert len(rec.sessions_after(THURSDAY, rec.AHEAD)) == ahead
    with pytest.raises(RuntimeError, match="calendar"):
        env.evening(THURSDAY)


# ---- the totals

def test_the_summary():
    totals = {}
    for said, came in ((0.62, True), (0.68, False), (0.05, False), (1.0, True)):
        rec.mark(totals, "morning", "green", "CLSK", said, 0.5, came)
    rec.mark(totals, "morning", "green", "AMD", 0.65, 0.5, True)
    got = rec.summary(totals)["morning"]["green"]
    miss = 0.38 ** 2 + 0.68 ** 2 + 0.05 ** 2 + 0.35 ** 2
    assert (got["n"], got["said"], got["came"], got["better"]) == (5, 0.6, 0.6, round(100 * (1 - miss / 1.25), 1))
    assert got["bins"] == [{"from": 0.0, "n": 1, "said": 0.05, "came": 0.0}, {"from": 0.6, "n": 3, "said": 0.65, "came": 0.667}, {"from": 0.9, "n": 1, "said": 1.0, "came": 1.0}]
    one = rec.summary(totals, "AMD")["morning"]["green"]
    assert (one["n"], one["said"], one["came"], one["bins"]) == (1, 0.65, 1.0, [])
    assert rec.summary(totals, "NVDA") == rec.summary({}) == {}


def test_a_forecast_worse_than_the_usual_share_says_so():
    totals = {}
    rec.mark(totals, "evening", "up5", "CLSK", 0.9, 0.1, False)
    assert rec.summary(totals)["evening"]["up5"]["better"] == -8000.0
    totals = {}
    rec.mark(totals, "evening", "up5", "CLSK", 0.0, 0.0, False)
    assert rec.summary(totals)["evening"]["up5"]["better"] is None                          # nothing to be better than


def test_the_dated_ones_are_the_first_of_the_events():
    """The marking reads the usual shares of both lists by place."""
    assert rec.DATED == tuple(ng.EVENTS)[:3]


# ---- the page

def test_before_there_is_a_record(env):
    got = rec.view("clsk ", env.at(THURSDAY))
    assert (got["ok"], got["symbol"], got["stock"], got["stocks"], got["record"]) == (False, "CLSK", None, [], None)
    assert got["note"] == "Nothing has been worked out yet: the first forecasts are made after the next close."
    assert got["tested"]["all"] and got["tested"]["stock"]


def test_while_redis_does_not_answer(env):
    env.redis.broken = {"get"}
    assert rec.view("CLSK", env.now)["note"] == "The saved forecasts could not be read just now."
    gets = env.redis.gets
    env.clock += rec.FAILED_AGAIN - 1
    rec.view("CLSK", env.now)
    assert env.redis.gets == gets                           # not on every request
    env.redis.broken = set()
    env.evening(THURSDAY)
    rec._mem.update(rec._start())
    env.redis.broken = {"get"}
    rec.view("CLSK", env.now)
    env.redis.broken = set()
    env.clock += rec.FAILED_AGAIN
    assert rec.view("CLSK", env.now)["ok"] is True
    env.redis.broken = {"get"}
    env.clock += rec.READ_AGAIN
    assert rec.view("CLSK", env.now)["ok"] is True          # what is known stands


def test_the_page_asks_redis_again_after_five_minutes_and_keeps_the_newer(env):
    env.evening(THURSDAY)
    rec.view("CLSK", env.now)
    assert env.redis.gets == 1                              # the evening's own
    old = env.redis.data[rec.KEY]
    env.evening(MONDAY)
    env.redis.data[rec.KEY] = old                           # read just before the run saved
    env.clock += rec.READ_AGAIN
    assert rec.view("CLSK", env.now)["as_of"] == "2026-12-28"
    newer = json.loads(old)
    newer.update(as_of="2026-12-29", updated="2026-12-29T16:30-05:00")
    env.redis.data[rec.KEY] = json.dumps(newer)
    env.clock += rec.READ_AGAIN
    assert rec.view("CLSK", env.now)["as_of"] == "2026-12-29"


def test_what_the_page_is_told(env):
    env.evening(THURSDAY)
    got = rec.view("CLSK", env.at(date(2026, 12, 27), 6, 0))
    state = env.saved()
    assert (got["ok"], got["note"], got["as_of"], got["stage"], got["gap_from"]) == (True, None, "2026-12-24", "ahead", None)
    assert got["sessions"] == state["ahead"] and got["updated"] == "2026-12-24T16:30-05:00"
    stock, day = got["stock"], state["days"][0]
    assert (stock["tracked"], stock["saved"], stock["gap_pct"], stock["results"], stock["jump"]) == (True, True, None, None, None)
    assert stock["close"] == pytest.approx(env.close("CLSK", THURSDAY))
    assert stock["moves_pct"] == pytest.approx(100 * state["stocks"]["CLSK"]["size"] / 1.2533, abs=0.06)
    for j, e in enumerate(ng.EVENTS):
        c = stock["chances"][e]
        assert c["next"] == pytest.approx(day["said"]["CLSK"][j] / 1e4, abs=1e-4) == c["by"][0] and len(c["by"]) == rec.AHEAD
        assert c["by"] == sorted(c["by"])
        for level, at in ((0.5, c["likely"]), (0.8, c["sure"])):
            assert at is None or (c["by"][at - 1] >= level and (at == 1 or c["by"][at - 2] < level))
    assert stock["days"] == [{"day": "2026-12-28", "said": [p / 1e4 for p in day["said"]["CLSK"][:3]], "am": None, "came": None, "marked": False}]
    assert [r["symbol"] for r in got["stocks"]] == list(ng.TRACKED)
    row = got["stocks"][0]
    assert row["next"] == {e: stock["chances"][e]["next"] for e in ng.EVENTS} and row["likely"] == {e: stock["chances"][e]["likely"] for e in rec.DATED}
    assert got["record"] == {"since": "2026-12-28", "sessions": 0, "all": {}, "stock": {}}
    json.dumps(got, allow_nan=False)


def test_how_it_did_is_on_the_page(env):
    for day in (THURSDAY, MONDAY, TUESDAY):
        env.evening(day)
    got = rec.view("CLSK", env.now)
    assert got["record"]["sessions"] == 2 and got["record"]["all"]["evening"]["green"]["n"] == 44 and got["record"]["stock"]["evening"]["green"]["n"] == 2
    assert [d["day"] for d in got["stock"]["days"]] == ["2026-12-30", "2026-12-29", "2026-12-28"]
    assert [d["came"] for d in got["stock"]["days"]] == [None, pytest.approx(env.move("CLSK", TUESDAY), abs=1e-4), pytest.approx(env.move("CLSK", MONDAY), abs=1e-4)]


def test_the_page_has_the_last_twenty_sessions_of_the_stock(env):
    env.evening(THURSDAY)
    state = env.saved()
    state["days"] = [{**state["days"][0], "day": str(d)} for d in DAYS[AT[MONDAY] - 24:AT[MONDAY] + 1]]
    env.redis.data[rec.KEY] = json.dumps(state)
    rec._mem.update(rec._start())
    assert [d["day"] for d in rec.view("CLSK", env.now)["stock"]["days"]] == [str(d) for d in DAYS[AT[MONDAY]:AT[MONDAY] - 20:-1]]


def test_before_the_open_the_page_goes_by_the_price(env):
    env.evening(THURSDAY)
    env.traded(4.0, MONDAY, dtime(7, 40))
    assert rec.view("CLSK", env.at(MONDAY, 3, 59))["gap_from"] is None and ("trades", ng.TRACKED) not in env.asked
    got = rec.view("CLSK", env.at(MONDAY, 8, 0))
    state = env.saved()
    want = ng.this_morning(state["stocks"]["CLSK"]["size"], math.log(1.04), state["pools"]["rest"])
    c = got["stock"]["chances"]
    assert got["gap_from"] == "now" and got["stock"]["gap_pct"] == pytest.approx(4.0) == got["stocks"][0]["gap_pct"]
    assert {e: c[e]["next"] for e in ng.EVENTS} == pytest.approx(want, abs=1e-4)
    plain = ng.next_session(state["stocks"]["CLSK"]["size"], state["stocks"]["CLSK"]["own"], state["pools"]["day"])
    assert c["up5"]["by"][1] == pytest.approx(1 - (1 - want["up5"]) * (1 - plain["up5"]), abs=1e-4)     # the days after it as before
    env.clock += 60
    rec.view("CLSK", env.at(MONDAY, 8, 1))
    assert env.asked.count(("trades", ng.TRACKED)) == 1                                     # kept a minute
    env.clock += 1
    env.trades_fail = True
    got = rec.view("CLSK", env.at(MONDAY, 8, 3))
    assert got["ok"] is True and got["gap_from"] == "failed" and got["stock"]["chances"]["green"]["next"] == pytest.approx(plain["green"], abs=1e-4)


def test_during_the_session_the_page_keeps_what_was_said_at_9_15(env):
    env.evening(THURSDAY)
    env.traded(4.0, MONDAY)
    env.morning(MONDAY)
    asked = len(env.asked)
    got = rec.view("CLSK", env.at(MONDAY, 11, 0))
    assert (got["stage"], got["gap_from"]) == ("open", "9:15") and got["stock"]["gap_pct"] == pytest.approx(4.0)
    assert got["stock"]["chances"]["green"]["next"] == pytest.approx(got["stock"]["days"][0]["am"][0], abs=2e-4)
    assert len(env.asked) == asked                                                          # no price is asked for
    assert rec.view("CLSK", env.at(MONDAY, 16, 10))["stage"] == "over"
    env.evening(MONDAY)
    got = rec.view("CLSK", env.now)
    assert (got["stage"], got["gap_from"], got["stock"]["gap_pct"]) == ("ahead", None, None)


def test_a_session_nothing_was_said_of_at_9_15(env):
    env.evening(THURSDAY)
    got = rec.view("CLSK", env.at(MONDAY, 11, 0))
    assert (got["stage"], got["gap_from"], got["stock"]["gap_pct"]) == ("open", None, None)


@pytest.mark.parametrize("day,at,stage", [
    (date(2026, 12, 23), (17, 0), "ahead"), (THURSDAY, (9, 29), "ahead"), (THURSDAY, (9, 30), "open"), (THURSDAY, (12, 59), "open"),
    (THURSDAY, (13, 0), "over"), (date(2026, 12, 27), (12, 0), "over"),
])
def test_where_the_session_ahead_stands(env, day, at, stage):
    assert rec._stage("2026-12-24", datetime.combine(day, dtime(*at), tzinfo=ET)) == stage


def test_a_stock_that_is_not_tracked(env):
    env.evening(THURSDAY)
    env.traded(1.0, MONDAY)
    env.trades["AAPL"] = (env.close("AAPL", THURSDAY) * 0.97, datetime.combine(MONDAY, dtime(8, 0), tzinfo=ET))
    got = rec.view("aapl", env.at(MONDAY, 8, 30))
    size = ng.past(frame(env, "AAPL", THURSDAY))["size"][-1]
    want = ng.this_morning(size, math.log(0.97), env.saved()["pools"]["rest"])
    assert (got["ok"], got["note"], got["stock"]["tracked"], got["stock"]["days"], got["tested"]["stock"], got["record"]["stock"]) == (True, None, False, [], None, {})
    assert got["stock"]["gap_pct"] == pytest.approx(-3.0) and got["stock"]["chances"]["green"]["next"] == pytest.approx(want["green"], abs=1e-3)
    assert "AAPL" not in [r["symbol"] for r in got["stocks"]] and len(got["stocks"]) == 22
    assert "AAPL" not in env.saved()["stocks"] and got["stock"]["saved"] is False
    env.trades["AAPL"] = (env.close("AAPL", THURSDAY) * 0.97, datetime.combine(THURSDAY, dtime(19, 59), tzinfo=ET))
    got = rec.view("AAPL", env.at(MONDAY, 8, 30))
    assert (got["gap_from"], got["stock"]["gap_pct"]) == ("now", None)                      # a trade of the evening before is no price of today


def test_a_stock_there_is_nothing_to_say_of(env):
    env.evening(THURSDAY)
    for sym, note in (("ZZZZ", "No daily prices for ZZZZ up to the last close."), ("SHEL.L", "That does not look like a US ticker."), ("", "That does not look like a US ticker."),
                      ("a b;", "That does not look like a US ticker.")):
        got = rec.view(sym, env.now)
        assert (got["ok"], got["stock"], got["note"]) == (True, None, note) and len(got["stocks"]) == 22
    env.bars["NEWCO"] = env.bars["AAPL"]
    env.missing |= {("NEWCO", d) for d in DAYS[:AT[THURSDAY] - 200]}
    assert rec.view("NEWCO", env.now)["note"] == "Too little history for NEWCO: 250 sessions are needed."
    env.missing.add(("AAPL", THURSDAY))
    assert rec.view("AAPL", env.now)["note"] == "No daily prices for AAPL up to the last close."


def test_what_breaks_on_the_way_is_said_and_never_raised(env, monkeypatch, mse_logs):
    env.evening(THURSDAY)
    monkeypatch.setattr(rec, "card", lambda *a: 1 / 0)
    got = rec.view("CLSK", env.now)
    assert (got["ok"], got["note"], got["stock"]) == (False, "CLSK could not be worked out just now.", None) and "ZeroDivisionError" in mse_logs.text


def test_only_one_reads_and_the_others_wait_for_a_first_answer(env, monkeypatch):
    env.evening(THURSDAY)
    rec._mem.update(rec._start())
    inside, go, got = threading.Event(), threading.Event(), []
    real = env.redis.get

    def slow(key):
        inside.set()
        assert go.wait(5)
        return real(key)
    monkeypatch.setattr(env.redis, "get", slow)
    ask = [threading.Thread(target=lambda: got.append(rec.view("CLSK", env.now)["ok"])) for _ in range(3)]
    ask[0].start()
    assert inside.wait(5)
    ask[1].start(), ask[2].start()
    time.sleep(0.05)
    assert got == []
    gets = env.redis.gets
    go.set()
    [t.join(5) for t in ask]
    assert got == [True] * 3 and env.redis.gets == gets + 1


# ---- what the method would have said before

def test_the_figures_of_the_last_two_years_are_there():
    got = rec.tested()
    assert got["from"] < got["to"] and got["sessions"] > 450 and set(got["stocks"]) == set(ng.TRACKED)
    assert {k: list(v) for k, v in got["all"].items()} == {"morning": list(ng.EVENTS), "evening": list(ng.EVENTS), "date": list(rec.DATED), "sure": list(rec.DATED)}
    for of in (got["all"], got["stocks"]["CLSK"]):
        for events in of.values():
            for x in events.values():
                assert x["n"] > 0 and 0 <= x["said"] <= 1 and 0 <= x["came"] <= 1 and isinstance(x["better"], float)
    green = got["all"]["morning"]["green"]
    assert sum(b["n"] for b in green["bins"]) == green["n"] and [b["from"] for b in green["bins"]] == sorted(b["from"] for b in green["bins"])


def test_another_method_starts_a_record_of_its_own():
    """The live figures count for one method alone. Whoever changes a number of it raises rec.VERSION (a new key, a new record),
    runs scripts/next_green_check.py for the figures beside it, and adds a line here. Which stocks there are, from which day on
    and which of them report before the open follows the companies: that may change within a record."""
    method = (ng.WINDOW, ng.MIN_SESSIONS, (ng.SHORT, ng.LONG, ng.RANGE), (ng.SHORT_PART, ng.RANGE_PART, ng.LONG_PART), ng.SMALLEST, ng.RESULTS_JUMP,
              (ng.GAP_WIDENS, ng.GAP_MOST), ng.POINTS, round(float(ng.SHARES[0]), 7), ng.LEAST, ng.EVENTS, rec.DATED, rec.AHEAD, round(math.exp(rec.LARGEST_GAP), 6))
    assert {1: (1515, 250, (10, 160, 3), (0.25, 0.25, 0.5), 0.0016, 0.07, (0.5, 4.0), 401, 3.17e-5, 0.0001,
                {"green": 0.0, "up5": 5.0, "up10": 10.0, "down5": -5.0, "down10": -10.0}, ("green", "up5", "up10"), 40, 1.8)}[rec.VERSION] == method
    assert rec.KEY == f"mse:next_green:v{rec.VERSION}"


@pytest.mark.parametrize("text", [None, "{", "[]", "{}", '{"version": 0, "stocks": {}}', '{"stocks": {}}'])
def test_without_figures_of_this_method_the_page_still_works(env, monkeypatch, tmp_path, text):
    rec.tested.cache_clear()
    monkeypatch.setattr(rec, "TESTED", tmp_path / "tested.json")
    if text is not None:
        rec.TESTED.write_text(text)
    try:
        env.evening(THURSDAY)
        got = rec.view("CLSK", env.now)
        assert got["ok"] is True and got["tested"] is None
    finally:
        rec.tested.cache_clear()


def test_the_script_that_makes_them(env, monkeypatch, tmp_path):
    """Fed with this file's market as Yahoo gives it, it marks what the app's own runs mark. It asks nobody."""
    spec = importlib.util.spec_from_file_location("next_green_check", ROOT / "scripts" / "next_green_check.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    from src.scanner import btc_open, map_record
    for module, names in ((rec, ("_load", "_save", "_results", "_bars", "sessions_after")), (map_record, ("sessions",)), (btc_open, ("_ext_trades",))):
        for name in names:
            monkeypatch.setattr(module, name, getattr(module, name))                        # put back when the test ends
    monkeypatch.setattr(script.requests, "get", lambda *a, **k: 1 / 0)
    first, last = AT[MONDAY], AT[MONDAY] + 8
    stamp = lambda d, h, m=0: datetime.combine(d, dtime(h, m), tzinfo=ET).timestamp()
    for s in ("SPY", *ng.TRACKED):
        b = env.bars[s][:last + 1]
        quote = {k: b[:, i].tolist() for i, k in enumerate(("open", "high", "low", "close"))}
        (tmp_path / f"{s}_1d.json").write_text(json.dumps({"chart": {"result": [{"timestamp": [stamp(d, 9, 30) for d in DAYS[:last + 1]], "indicators": {
            "quote": [quote], "adjclose": [{"adjclose": quote["close"]}]}}]}}))
        hours = [(stamp(d, h), env.close(s, DAYS[AT[d] - 1]) * f) for d in DAYS[first:last + 1] for h, f in ((3, 9.0), (7, 1.01), (8, 1.02), (9, 7.0))]
        (tmp_path / f"{s}_1h.json").write_text(json.dumps({"chart": {"result": [{"timestamp": [t for t, _ in hours], "indicators": {"quote": [{"close": [c for _, c in hours]}]}}]}}))

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2027, 3, 1, 12, 0, tzinfo=tz)
    monkeypatch.setattr(script, "datetime", Later)
    totals, years, test = script.run(tmp_path)
    assert test == DAYS[first:last + 1] and env.redis.sets == 0
    n = len(test) * 22
    assert sum(t[0] for t in totals["evening"]["green"]["stocks"].values()) == n == sum(t[0] for t in totals["morning"]["green"]["stocks"].values())
    greens = sum(env.move(s, d) > 0 for s in ng.TRACKED for d in test)
    assert sum(t[2] for t in totals["evening"]["green"]["stocks"].values()) == greens
    assert sorted(years) == [2026, 2027] and sum(t[0] for y in years.values() for t in y["evening"]["green"]["stocks"].values()) == n
    assert all(t[1] / t[0] > 0.5 for t in totals["morning"]["green"]["stocks"].values())    # each opened its days 2% up


# ---- wired in

def test_the_loops_run_it():
    from src import main
    from src.notifications import event_alerts
    src = inspect.getsource(main._refresh_loop)
    block = src[src.index("next_green_record.due()"):src.index("Next green day failed")]
    assert "next_green_record.needs_work()" in block and 'heavy.should_skip("next green day")' in block
    assert 'heavy.run("next green day", next_green_record.run_evening)' in block
    assert src.index("Background refresh failed") < src.index("next_green_record.due()")    # a failed scan does not skip it
    assert "next_green_record.minute()" in inspect.getsource(event_alerts.run)


def test_the_event_alerts_thread_gives_it_its_minute(monkeypatch):
    from config.settings import settings
    from src.notifications import event_alerts, morning_message
    did = []
    monkeypatch.setattr(settings, "event_alerts_enabled", False)
    monkeypatch.setattr(morning_message, "minute", lambda: did.append("message"))
    monkeypatch.setattr(rec, "minute", lambda: did.append("chances"))
    waits = iter((False, False, True))

    class Stop:
        over = False

        def wait(self, seconds):
            self.over = next(waits)
            return self.over

        def is_set(self):
            return self.over
    event_alerts.run(Stop())
    assert did == ["message", "chances"] * 2


@pytest.fixture
def web(monkeypatch):
    """The address, with the page's answer stood in for."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from src.api import routes
    st = {"asked": [], "ok": True, "clock": 5000.0}
    monkeypatch.setattr(routes, "_scan_cache", {})
    monkeypatch.setattr(routes.time, "time", lambda: st["clock"])
    monkeypatch.setattr(rec, "view", lambda s: st["asked"].append(s) or {"ok": st["ok"], "symbol": s, "n": len(st["asked"])})
    app = FastAPI()
    app.include_router(routes.router)
    st["get"] = lambda path: TestClient(app).get(path)
    return st


def test_an_answer_is_kept_a_minute(web):
    from src.api import routes
    first = web["get"]("/next-green").json()
    assert first == {"ok": True, "symbol": "CLSK", "n": 1}
    web["clock"] += 59
    assert web["get"]("/next-green?symbol=%20clsk").json() == first and web["asked"] == ["CLSK"]
    assert web["get"]("/next-green?symbol=nvda").json()["symbol"] == "NVDA"
    web["clock"] += 1
    assert web["get"]("/next-green").json()["n"] == 3
    before = list(routes._scan_cache)
    for bad in ("SHEL.L", "ABCDEFGH", "x;y", ""):
        assert web["get"](f"/next-green?symbol={bad}").status_code == 200
    assert list(routes._scan_cache) == before == ["next_green_CLSK", "next_green_NVDA"]      # what is no ticker is not kept


def test_the_real_app_has_the_address(env):
    from fastapi.testclient import TestClient

    from src.api import routes
    from src.main import app
    env.evening(THURSDAY)
    routes._scan_cache.pop("next_green_CLSK", None)
    got = TestClient(app).get("/next-green").json()
    assert got["ok"] is True and got["symbol"] == "CLSK" and got["stock"]["chances"]["green"]["next"] > 0.3
    routes._scan_cache.pop("next_green_CLSK", None)
