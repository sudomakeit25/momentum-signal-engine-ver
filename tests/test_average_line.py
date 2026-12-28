"""Whether a stock is under its 20-day average, and what came a month after it
closed under it before (src/scanner/average_line.py). No network."""

import copy
import math
import random
from datetime import date, datetime, time as dtime, timedelta
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from src.scanner import average_line as al

ET = al.ET
MONDAY, FRIDAY = date(2026, 12, 28), date(2026, 12, 25)


def weekdays(last: date, count: int) -> list[date]:
    out, day = [], last
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day)
        day -= timedelta(days=1)
    return out[::-1]


def named(count: int) -> list[str]:
    return [f"d{i}" for i in range(count)]


def slowly(closes, days) -> dict:
    """read() again in plain loops, straight from what its docstring says."""
    c, n = list(closes), len(closes)
    average = [None] * 19 + [sum(c[i - 19:i + 1]) / 20 for i in range(19, n)]
    side = [None if a is None else "under" if a - x > 1e-9 * a else "over" for x, a in zip(c, average)]

    def in_a_row(i):
        k = 0
        while i - k >= 19 and side[i - k] == side[i]:
            k += 1
        return k
    signs = [i for i in range(24, n) if side[i] == "under" and side[i - 5:i] == ["over"] * 5]

    def after(at):
        at = [i for i in at if i + 21 <= n - 1]
        return {"n": len(at), "fell": sum(c[i + 21] <= 0.8 * c[i] + 1e-9 for i in at), "rose": sum(c[i + 21] >= 1.2 * c[i] - 1e-9 for i in at)}
    run = in_a_row(n - 1)
    before = in_a_row(n - 1 - run) if n - 1 - run >= 19 else None
    near = lambda x: pytest.approx(x, abs=6e-5)                     # rounded to four digits
    turn = sum(c[-19:]) / 19
    step = 0.01 if turn >= 1 else 0.0001
    return {"as_of": days[-1], "close": round(c[-1], 4), "average": near(average[-1]), "under": side[-1] == "under", "run": run, "since": days[n - run],
            "before": before, "sign": n - run in signs, "turn": near(step * math.ceil(turn / step - 1e-6)), "from": days[24], "last": days[signs[-1]] if signs else None,
            "after": after(signs), "any": after(range(24, n))}


# ---- the counting

def test_a_sign_by_hand():
    """24 closes at 10, the last five of which have an average (and are on it), then one at 9: that is a sign."""
    got = al.read([10.0] * 24 + [9.0], named(25))
    assert got == {"as_of": "d24", "close": 9.0, "average": 9.95, "under": True, "run": 1, "since": "d24", "before": 5, "sign": True,
                   "turn": 9.95, "from": "d24", "last": "d24", "after": {"n": 0, "fell": 0, "rose": 0}, "any": {"n": 0, "fell": 0, "rose": 0}}
    # a month later: exactly 20% lower and exactly 20% higher count, a cent less does not
    for end, fell, rose in ((7.2, 1, 0), (7.21, 0, 0), (10.79, 0, 0), (10.8, 0, 1)):
        closes = [10.0] * 24 + [9.0] + [8.0] * 20 + [end]
        assert al.read(closes, named(46))["after"] == {"n": 1, "fell": fell, "rose": rose}, end
        assert al.read(closes[:-1], named(45))["after"]["n"] == 0                           # one session short of the month


def test_exactly_a_fifth_counts_whatever_the_last_digit_of_a_division_says():
    for close in (5.0, 2.6, 2.4, 1.3, 0.7, 3.3, 17.77):
        for by, key in ((1.2, "rose"), (0.8, "fell")):
            closes = [close * 1.1] * 24 + [close] + [close] * 20 + [round(close * by, 6)]
            assert al.read(closes, named(46))["after"][key] == 1, (close, by)


def test_five_closes_over_it_make_the_next_one_under_it_a_sign_and_four_do_not():
    fall, back = [10.0] * 24 + [9.0], [11.0]                        # under for one close, then over again
    for over, sign in ((3, False), (4, False), (5, True), (6, True)):
        closes = fall + back * over + [9.0]
        got = al.read(closes, named(len(closes)))
        assert (got["under"], got["run"], got["before"], got["sign"]) == (True, 1, over, sign), over
        assert got["last"] == ("d24" if not sign else f"d{len(closes) - 1}")


def test_the_sign_stays_the_one_of_its_run():
    closes = [10.0] * 24 + [9.0, 8.9, 8.8]
    got = al.read(closes, named(27))
    assert (got["run"], got["since"], got["before"], got["sign"], got["last"]) == (3, "d24", 5, True, "d24")
    got = al.read(closes + [12.0], named(28))
    assert (got["under"], got["run"], got["since"], got["before"], got["sign"], got["last"]) == (False, 1, "d27", 3, False, "d24")


def test_nothing_at_all_and_too_little():
    assert [al.read(x, named(len(x))) for x in ([], [5.0], [5.0] * 24)] == [None] * 3
    assert al.read([5.0] * 25, named(25)) is not None


def test_the_same_close_every_day_is_never_under():
    for close in (10.0, 0.1, 3.3, 1234.56):
        got = al.read([close] * 80, named(80))
        assert (got["under"], got["run"], got["since"], got["before"], got["last"], got["after"]["n"]) == (False, 61, "d19", None, None, 0), close


def test_always_falling_and_always_rising():
    down, up = [100 * 0.99 ** i for i in range(100)], [100 * 1.01 ** i for i in range(100)]
    got = al.read(down, named(100))
    assert (got["under"], got["run"], got["before"], got["sign"], got["last"]) == (True, 81, None, False, None)     # never over it, so no sign
    assert got["any"] == {"n": 55, "fell": 0, "rose": 0}                                                         # 19% lower a month later
    got = al.read(up, named(100))
    assert (got["under"], got["before"], got["last"], got["any"]) == (False, None, None, {"n": 55, "fell": 0, "rose": 55})
    assert al.read(up[::-1], named(100))["under"] is True                                                        # the other way round it is another story


def walks(count: int):
    draw = random.Random(7)
    for k in range(count):
        close, out, size, digits = draw.choice((1.2, 5.0, 40.0)), [], draw.choice((0.002, 0.02, 0.06)), draw.choice((2, 4))
        for _ in range(draw.choice((25, 26, 45, 46, 47, 120, 400))):
            close = max(0.02, close * (1 + draw.gauss(0, size)))
            out.append(round(close, digits))
        yield out


def test_against_plain_loops():
    seen = {"signs": 0, "fell": 0, "rose": 0, "under": 0, "no new sign": 0}
    for closes in walks(400):
        days = named(len(closes))
        got = al.read(closes, days)
        assert got == slowly(closes, days), closes
        seen["signs"] += got["after"]["n"]
        seen["fell"] += got["after"]["fell"]
        seen["rose"] += got["after"]["rose"]
        seen["under"] += got["under"]
        seen["no new sign"] += got["under"] and not got["sign"]
    assert min(seen.values()) >= 20, seen                           # the cases came up


def test_the_turn_is_the_lowest_price_that_is_not_under_the_average():
    """In whole cents, and under a dollar in hundredths of one: a cent less is under it."""
    cheap = 0
    for closes in walks(300):
        days, turn = named(len(closes) + 1), al.read(closes, named(len(closes)))["turn"]
        step = 0.01 if np.mean(closes[-19:]) >= 1 else 0.0001
        cheap += step < 0.01
        assert turn / step == pytest.approx(round(turn / step), abs=1e-6)
        assert [al.read([*closes, turn + n * step], days)["under"] for n in (-1, 0, 1)] == [True, False, False], (closes[-19:], turn)
    assert 20 < cheap < 280
    for closes, turn in (([5.0] * 25, 5.0), ([5.02] * 25, 5.02), ([0.1234] * 25, 0.1234), ([1.0] * 25, 1.0)):       # on it is not under it
        assert al.read(closes, named(25))["turn"] == turn


# ---- the answer

@pytest.fixture
def market(monkeypatch):
    """Prices of the test's own, up to the clock. SPY's days are the calendar."""
    from src.data import client, sessions
    st = SimpleNamespace(now=datetime.combine(MONDAY, dtime(16, 30), tzinfo=ET), bars={}, asked=[], fail=False)
    days = weekdays(MONDAY, 1900)
    draw = random.Random(3)
    closes = [20.0]
    for _ in days[1:]:
        closes.append(round(closes[-1] * (1 + draw.gauss(0.0005, 0.05)), 2))
    st.days, st.closes = days, closes

    def frame(sym):
        rows = st.bars.get(sym, list(zip(st.days, st.closes)) if sym in ("CLSK", "MSTR", "BTBT") else [])
        return pd.DataFrame({"open": [c for _, c in rows], "high": [c for _, c in rows], "low": [c for _, c in rows], "close": [c for _, c in rows], "volume": 1e6},
                            index=pd.to_datetime([f"{d}T05:00:00Z" for d, _ in rows]))

    def bars(symbols, timeframe=None, days=200, max_age=None):
        st.asked.append((tuple(symbols), days, max_age))
        if st.fail:
            raise ConnectionError("alpaca unreachable")
        if symbols == ["SPY"]:
            return {"SPY": pd.DataFrame({k: 1.0 for k in ("open", "high", "low", "close", "volume")}, index=pd.to_datetime([f"{d}T05:00:00Z" for d in st.days[-70:]]))}
        return {s: frame(s) for s in symbols if s in st.bars or s in ("CLSK", "MSTR", "BTBT")}
    monkeypatch.setattr(client, "get_multi_bars", bars)
    monkeypatch.setattr(sessions, "close_of", lambda d: dtime(16, 0) if d.weekday() < 5 else None)
    st.view = lambda sym="CLSK": al.view(sym, st.now)
    st.want = lambda first, last=None: slowly(*zip(*[(c, str(d)) for d, c in zip(st.days, st.closes) if first <= d <= (last or MONDAY)]))
    return st


def test_the_answer_counts_from_a_fixed_day(market):
    """A window that moves would drop old cases without a word."""
    assert market.days[0] < al.SINCE == date(2020, 1, 1)
    got = market.view()
    assert got == {"ok": True, "symbol": "CLSK", "note": None, **market.want(al.SINCE)}
    assert (got["as_of"], got["from"]) == ("2026-12-28", "2020-02-04") and got["after"]["n"] >= 20
    assert market.view(" clsk ") == got
    asked = [days for symbols, days, _ in market.asked if symbols == ("CLSK",)][0]
    assert market.now.date() - timedelta(days=asked) <= al.SINCE
    market.now = market.now.replace(year=2031)
    market.view()
    assert market.now.date() - timedelta(days=market.asked[-1][1]) <= al.SINCE              # five years on too


def test_the_days_before_a_company_was_what_it_is_do_not_count(market):
    from src.scanner import next_green as ng
    assert al.FIRST_DAY == {"MSTR": "2020-08-11", "BTBT": "2020-10-01", **ng.FIRST_DAY}
    for sym, first in (("MSTR", date(2020, 8, 11)), ("BTBT", date(2020, 10, 1)), ("CLSK", al.SINCE)):
        assert market.view(sym) == {"ok": True, "symbol": sym, "note": None, **market.want(first)}


def test_the_forecasts_and_their_record_are_left_alone(market, monkeypatch):
    from src.data import redis_store
    from src.scanner import next_green_record as rec
    asked = []
    monkeypatch.setattr(redis_store, "_get_redis", lambda: asked.append("redis"))
    rec._mem.update(state={"as_of": "2026-12-28", "stocks": {"CLSK": {"close": 5.34}}}, done_for=MONDAY, read_at=1.0)
    before = copy.deepcopy(rec._mem)
    assert market.view()["ok"] is True and asked == [] and rec._mem == before


def test_a_session_counts_once_its_close_is_final(market):
    market.now = datetime.combine(MONDAY, dtime(16, 24), tzinfo=ET)
    got = market.view()
    assert (got["as_of"], got["close"]) == ("2026-12-25", market.closes[-2]) and got == {"ok": True, "symbol": "CLSK", "note": None, **market.want(al.SINCE, FRIDAY)}
    market.now += timedelta(minutes=1)
    got = market.view()
    assert (got["as_of"], got["close"]) == ("2026-12-28", market.closes[-1])
    # prices read before that close was in the feed (16:16) are not taken for it
    assert [age for symbols, _, age in market.asked if symbols == ("CLSK",)][-1] == 9 * 60


def test_bars_in_any_order_and_twice(market):
    want = market.view()
    rows = list(zip(market.days, market.closes))
    for other in (rows[::-1], random.Random(1).sample(rows, len(rows)), rows + rows[-30:]):
        market.bars["CLSK"] = other
        assert market.view() == want


def test_when_there_is_nothing_to_say(market):
    rows = list(zip(market.days, market.closes))
    said = lambda sym="CLSK": (lambda got: (got["ok"], sorted(got), got["note"]))(market.view(sym))
    nothing = [False, ["note", "ok", "symbol"]]
    assert said("ZZZZ") == (*nothing, "No daily prices for ZZZZ up to the last close.")
    market.bars["CLSK"] = rows[:-1]                                                         # not traded in the last session, or not in yet
    assert said() == (*nothing, "No daily prices for CLSK up to the last close.")
    market.bars["CLSK"] = rows[-24:]
    assert said() == (*nothing, "Too few closes of CLSK for it: 25 are needed.")
    market.bars["CLSK"] = rows[-25:]
    assert market.view()["ok"] is True
    market.fail = True
    assert said() == (*nothing, "It could not be worked out just now.")
    market.fail, market.days = False, []                                                    # no calendar
    assert said() == (*nothing, "It could not be worked out just now.")
    market.asked.clear()
    for bad in ("", "SHEL.L", "ABCDEFGH", "x;y", "GCUSD", None):
        assert al.view(bad, market.now)["note"] == "That does not look like a US ticker."
    assert market.asked == []


# ---- the address

@pytest.fixture
def web(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from src.api import routes
    st = {"asked": [], "ok": True, "clock": 5000.0}
    monkeypatch.setattr(routes, "_scan_cache", {})
    monkeypatch.setattr(routes.time, "time", lambda: st["clock"])
    monkeypatch.setattr(al, "view", lambda s: st["asked"].append(s) or {"ok": st["ok"], "symbol": s, "n": len(st["asked"])})
    app = FastAPI()
    app.include_router(routes.router)
    st["get"] = lambda path: TestClient(app).get(path)
    return st


def test_an_answer_is_kept_ten_minutes_and_a_failure_is_not(web):
    from src.api import routes
    first = web["get"]("/average-line").json()
    assert first == {"ok": True, "symbol": "CLSK", "n": 1}
    web["clock"] += 599
    assert web["get"]("/average-line?symbol=%20clsk").json() == first and web["asked"] == ["CLSK"]
    web["clock"] += 1
    assert web["get"]("/average-line").json()["n"] == 2
    web["ok"] = False
    assert web["get"]("/average-line?symbol=nvda").json() == {"ok": False, "symbol": "NVDA", "n": 3}
    web["clock"] += routes._FAILED_HOLD_SECONDS
    assert web["get"]("/average-line?symbol=nvda").json()["n"] == 4
    before = list(routes._scan_cache)
    for bad in ("SHEL.L", "ABCDEFGH", "x;y", ""):
        assert web["get"](f"/average-line?symbol={bad}").status_code == 200
    assert list(routes._scan_cache) == before == ["average_line_CLSK", "average_line_NVDA"]      # what is no ticker is not kept


def test_the_real_app_has_the_address(market, monkeypatch):
    from fastapi.testclient import TestClient

    from src.api import routes
    from src.main import app

    class Then(datetime):
        @classmethod
        def now(cls, tz=None):
            return market.now
    monkeypatch.setattr(al, "datetime", Then)
    monkeypatch.setattr(routes, "_scan_cache", {})
    got = TestClient(app).get("/average-line").json()
    assert got == {"ok": True, "symbol": "CLSK", "note": None, **market.want(al.SINCE)}
