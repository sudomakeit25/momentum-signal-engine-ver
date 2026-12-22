"""Bitcoin points to the open (src/scanner/btc_open.py). No network."""

import threading
import time
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from src.scanner import btc_open as bo
from src.scanner.intraday_movers import ET


def at(y, m, d, hh, mm):
    return datetime(y, m, d, hh, mm, tzinfo=ET)


def bars(rows):
    """Bitcoin half-hour bars from {bar start: (open, close)}."""
    return pd.DataFrame([{"open": o, "close": c} for o, c in rows.values()], index=[pd.Timestamp(t) for t in rows],
                        columns=["open", "close"], dtype=float)


class FakeRedis:
    def __init__(self):
        self.data, self.ex, self.gets = {}, {}, 0
        self.get_delay = self.set_delay = 0.0
        self.get_errors = 0                       # how many reads fail before they work

    def get(self, key):
        self.gets += 1
        time.sleep(self.get_delay)
        if self.get_errors:
            self.get_errors -= 1
            raise ConnectionError("upstash unreachable")
        return self.data.get(key)

    def set(self, key, value, ex=None):
        self.locked_during_set = bo._lock.locked()
        time.sleep(self.set_delay)
        self.data[key], self.ex[key] = value, ex


def restart():
    """What a restart loses: everything in memory."""
    bo._cache.update(entry=None, loaded=False, load_failed_at=0.0, failed_at=0.0, bg_retry_at=0.0,
                     closes=None, closes_at=0.0, live=None, live_at=0.0)


@pytest.fixture(autouse=True)
def saved(monkeypatch):
    """Fresh memory, and a Redis that is only a dict: never the real one."""
    from src.data import redis_store
    monkeypatch.setattr(bo, "_cache", {"entry": None, "loaded": False, "load_failed_at": 0.0, "failed_at": 0.0,
                                       "bg_retry_at": 0.0, "closes": None, "closes_at": 0.0, "live": None, "live_at": 0.0})
    monkeypatch.setattr(bo, "_lock", threading.Lock())
    monkeypatch.setattr(bo, "_load_lock", threading.Lock())
    fake = FakeRedis()
    monkeypatch.setattr(redis_store, "_get_redis", lambda: fake)
    return fake


# ---- the maths

def test_fit_ratio_misses_and_direction():
    rng = np.random.default_rng(1)
    x = rng.normal(0, 2, 200)
    noise = rng.normal(0, 1, 200)
    f = bo.fit(x, 1.1 * x + noise)
    assert f["ratio"] == pytest.approx(1.1, abs=0.1) and f["n"] == 200
    miss = np.abs(1.1 * x + noise - f["ratio"] * x)
    assert f["typical_miss"] == pytest.approx(np.median(miss), abs=0.01)
    assert f["range_miss"] == pytest.approx(np.quantile(miss, 0.9), abs=0.01) and f["range_miss"] > f["typical_miss"]
    big = np.abs(x) >= bo.BIG_MOVE
    assert f["big_n"] == int(big.sum()) and f["big_same_pct"] > 80 and f["corr"] > 0.8


def test_fit_is_through_zero_and_needs_enough_nights():
    x = np.array([1.0, 2.0, -1.0] * 50)
    f = bo.fit(x, 2 * x + 0.5)
    assert f["ratio"] == pytest.approx(float(np.sum(x * (2 * x + 0.5)) / np.sum(x * x)), abs=0.001)
    assert bo.fit(x[:bo.MIN_FIT - 1], x[:bo.MIN_FIT - 1]) is None
    assert bo.fit(np.zeros(200), np.ones(200)) is None
    assert bo.fit(np.r_[x, np.nan], np.r_[x, 1.0])["n"] == 150      # unusable nights left out


def test_a_2_percent_night_counts_as_big():
    x = np.r_[np.full(150, 0.5), [2.0, -2.0]]
    f = bo.fit(x, x)
    assert f["big_n"] == 2 and f["big_same_pct"] == 100.0


def test_estimate_range_is_the_range_miss():
    e = bo.estimate({"ratio": 1.1, "typical_miss": 1.2, "range_miss": 2.5}, 0.44, 5.11)
    assert e == {"gap_pct": 0.48, "open": round(5.11 * 1.00484, 2), "low": round(5.11 * (1 + (0.484 - 2.5) / 100), 2),
                 "high": round(5.11 * (1 + (0.484 + 2.5) / 100), 2)}


def test_prices_under_a_dollar_keep_four_places():
    """A cent is 2% of BTBT at $0.54: "$0.55 (+1.5%)" would be +1.85%."""
    e = bo.estimate({"ratio": 1.0, "typical_miss": 1.0, "range_miss": 2.0}, 1.52, 0.5446)
    assert e["open"] == round(0.5446 * 1.0152, 4) and e["low"] == round(0.5446 * 0.9952, 4)
    assert e["high"] == round(0.5446 * 1.0352, 4)
    assert bo.estimate({"ratio": 1.0, "typical_miss": 1.0, "range_miss": 2.0}, 1.52, 1.0)["open"] == 1.02
    assert bo.price_digits(0.9999) == 4 and bo.price_digits(1.0) == 2


def test_price_at():
    b = bars({at(2026, 12, 18, 15, 0): (100.0, 100.5), at(2026, 12, 18, 15, 30): (101.0, 101.5),
              at(2026, 12, 18, 16, 30): (103.0, 103.5)})
    assert bo.price_at(b, at(2026, 12, 18, 15, 30)) == 101.0               # the bar starting then: its open
    assert bo.price_at(b, at(2026, 12, 18, 16, 0)) == 101.5                # none starts then: the close of the one ending then
    assert bo.price_at(b, at(2026, 12, 18, 17, 0)) == 103.5
    assert bo.price_at(b, at(2026, 12, 18, 17, 30)) is None                # neither
    assert bo.price_at(b, at(2026, 12, 18, 14, 0)) is None
    assert bo.price_at(b.iloc[:0], at(2026, 12, 18, 16, 0)) is None and bo.price_at(None, at(2026, 12, 18, 16, 0)) is None


def test_nights_follow_the_calendar_including_early_closes():
    sessions = [(date(2026, 12, 23), at(2026, 12, 23, 9, 30), at(2026, 12, 23, 16, 0)),
                (date(2026, 12, 24), at(2026, 12, 24, 9, 30), at(2026, 12, 24, 13, 0)),      # early close
                (date(2026, 12, 28), at(2026, 12, 28, 9, 30), at(2026, 12, 28, 16, 0))]
    prices = {at(2026, 12, 23, 16, 0): 100.0, at(2026, 12, 24, 9, 30): 102.0,
              at(2026, 12, 24, 13, 0): 104.0, at(2026, 12, 28, 9, 30): 101.92}
    stock = pd.DataFrame({"open": [10.0, 10.3, 9.9], "close": [10.0, 10.4, 10.0]},
                         index=[date(2026, 12, 23), date(2026, 12, 24), date(2026, 12, 28)])
    n = bo.nights(sessions, lambda t: prices.get(t), stock)
    assert list(n.index) == [date(2026, 12, 24), date(2026, 12, 28)]
    assert n.loc[date(2026, 12, 24), "btc"] == pytest.approx(2.0) and n.loc[date(2026, 12, 24), "gap"] == pytest.approx(3.0)
    # from the 13:00 close on the 24th, over the long weekend
    assert n.loc[date(2026, 12, 28), "btc"] == pytest.approx(-2.0) and n.loc[date(2026, 12, 28), "gap"] == pytest.approx(9.9 / 10.4 * 100 - 100)
    gone = {k: v for k, v in prices.items() if k != at(2026, 12, 24, 13, 0)}
    assert list(bo.nights(sessions, lambda t: gone.get(t), stock).index) == [date(2026, 12, 24)]   # no price, no night


def test_the_record_uses_only_earlier_nights():
    """Half a year at 1x bitcoin, then 3x: the first estimates of the new
    regime still use 1x, as they would have that morning."""
    x = np.tile([1.5, -1.5, 2.0, -2.0], 70)[:280]
    gap = np.r_[x[:250] * 1.0, x[250:] * 3.0]
    r = bo.record(pd.DataFrame({"btc": x, "gap": gap}), sessions=30)
    assert r["days"] == 30 and r["moved_days"] == 30 and r["same_direction_pct"] == 100.0
    assert bo.fit(x[:250], gap[:250])["ratio"] == pytest.approx(1.0)
    assert r["median_miss"] > 1.0
    small = pd.DataFrame({"btc": [0.5, -0.4] * 100, "gap": [0.6, -0.5] * 100})
    assert bo.record(small, sessions=10)["moved_days"] == 0 and bo.record(small, sessions=10)["same_direction_pct"] is None
    assert bo.record(small.iloc[:50], sessions=10) == {"days": 0}


def test_the_record_never_sees_the_night_it_estimates():
    """130 nights at exactly 1x bitcoin, then one at 3x: estimated from the
    nights before it, that night is 2.0 x 1 = 2.0 against an actual 6.0, and
    outside that morning's range (no misses before it, so no width)."""
    x = np.r_[np.tile([1.5, -1.5], 65), [2.0]]
    gap = np.r_[x[:130], [6.0]]
    r = bo.record(pd.DataFrame({"btc": x, "gap": gap}), sessions=1)
    assert r == {"days": 1, "median_miss": 4.0, "inside_pct": 0.0, "moved_days": 1, "same_direction_pct": 100.0}


def test_the_range_holds_most_opens():
    """The review found the median-miss band held only about 4 opens in 10.
    On steady normal noise the nine-in-ten range holds about nine in ten
    out of sample (real opens are wilder: about eight in ten)."""
    rng = np.random.default_rng(7)
    x = rng.normal(0, 2, 400)
    r = bo.record(pd.DataFrame({"btc": x, "gap": 1.1 * x + rng.normal(0, 1, 400)}), sessions=150)
    assert 83 <= r["inside_pct"] <= 96


# ---- data and the build

def test_daily_reads_alpaca_directly_up_to_the_feed_delay(monkeypatch):
    from alpaca.data.enums import Adjustment, DataFeed
    from src.data import client
    seen = {}
    idx = pd.MultiIndex.from_tuples([("CLSK", pd.Timestamp("2026-12-18 05:00", tz="UTC")),
                                     ("CLSK", pd.Timestamp("2026-12-21 05:00", tz="UTC")),
                                     ("MARA", pd.Timestamp("2026-12-21 05:00", tz="UTC"))], names=["symbol", "timestamp"])
    frame = {"df": pd.DataFrame({"open": [1.0, 2.0, 3.0], "close": [1.5, 2.5, 3.5]}, index=idx)}

    class Fake:
        def get_stock_bars(self, req):
            seen["req"] = req
            return type("R", (), {"df": frame["df"]})()

    monkeypatch.setattr(client, "_get_data_client", lambda: Fake())
    out = bo._daily(["CLSK", "MARA"], 10, at(2026, 12, 21, 9, 50))
    assert list(out["CLSK"].index) == [date(2026, 12, 18), date(2026, 12, 21)] and out["MARA"].loc[date(2026, 12, 21), "close"] == 3.5
    req = seen["req"]
    aware = lambda t: t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    assert aware(req.end) == at(2026, 12, 21, 9, 34) and aware(req.start) == at(2026, 12, 11, 9, 50)
    assert req.feed == DataFeed.SIP and req.adjustment == Adjustment.ALL
    frame["df"] = pd.DataFrame()
    assert bo._daily(["CLSK"], 10, at(2026, 12, 21, 9, 50)) == {}


def use_drivers(monkeypatch, mapping):
    """Stand-in stock lists: each stock's coin."""
    monkeypatch.setattr(bo, "DRIVERS", mapping)
    monkeypatch.setattr(bo, "SYMBOLS", [s for syms in mapping.values() for s in syms])
    monkeypatch.setattr(bo, "DRIVER_OF", {s: coin for coin, syms in mapping.items() for s in syms})


def history():
    """A year of sessions to 2026-12-18 where the stock gaps 1.1x bitcoin."""
    rng = np.random.default_rng(3)
    days = [d.date() for d in pd.bdate_range("2026-01-02", "2026-12-18")]
    sessions = [(d, at(d.year, d.month, d.day, 9, 30), at(d.year, d.month, d.day, 16, 0)) for d in days]
    rows, px, close, stock = {}, 100.0, 10.0, []
    for d, o, c in sessions:
        move = rng.normal(0, 2)
        px_open = px * (1 + move / 100)
        px = px_open * (1 + rng.normal(0, 1) / 100)
        rows[o], rows[c] = (px_open, px_open), (px, px)
        op = close * (1 + (1.1 * move + rng.normal(0, 0.5)) / 100)
        close = op * (1 + rng.normal(0, 2) / 100)
        stock.append({"open": op, "close": close})
    return sessions, bars(rows), pd.DataFrame(stock, index=days)


def test_build_leaves_out_stocks_whose_bars_stopped(monkeypatch):
    sessions, btc, stock = history()
    monkeypatch.setattr(bo, "_sessions", lambda start, end: sessions)
    monkeypatch.setattr(bo, "_coin_bars", lambda start, end: {bo.BTC: btc})
    stopped = stock[stock.index <= date(2026, 9, 1)]                   # like BITF's bars, which ended in April 2026
    monkeypatch.setattr(bo, "_daily", lambda syms, days, now_et: {"CLSK": stock, "BITF": stopped})
    use_drivers(monkeypatch, {bo.BTC: ["CLSK", "BITF"]})
    out = bo._build(at(2026, 12, 18, 17, 0))
    assert set(out["stocks"]) == {"CLSK"}
    s = out["stocks"]["CLSK"]
    assert s["fit"]["ratio"] == pytest.approx(1.1, abs=0.05) and s["record"]["days"] == bo.RECORD_SESSIONS
    assert s["last_night"][0] == date(2026, 12, 18) and 80 <= s["record"]["inside_pct"] <= 98
    # kept with the build: the stock list, and the last two weeks of sessions (the view needs the last close)
    assert out["symbols"] == ["CLSK", "BITF"] and out["drivers"] == {bo.BTC: ["CLSK", "BITF"]}
    assert out["sessions"][0][0] == date(2026, 12, 4)
    assert out["sessions"][-1][0] == date(2026, 12, 18)


def test_each_stock_is_fitted_to_its_own_coin(monkeypatch):
    """SBET gaps with ether and not with bitcoin, CLSK the other way round:
    fitted to the wrong coin, either ratio would be about zero."""
    rng = np.random.default_rng(5)
    days = [d.date() for d in pd.bdate_range("2026-01-02", "2026-12-18")]
    sessions = [(d, at(d.year, d.month, d.day, 9, 30), at(d.year, d.month, d.day, 16, 0)) for d in days]
    rows = {bo.BTC: {}, bo.ETH: {}}
    px = {bo.BTC: 100.0, bo.ETH: 50.0}
    close = {"CLSK": 10.0, "SBET": 20.0}
    stock = {"CLSK": [], "SBET": []}
    for d, o, c in sessions:
        move = {coin: rng.normal(0, 2) for coin in px}
        for coin in px:
            opened = px[coin] * (1 + move[coin] / 100)
            px[coin] = opened * (1 + rng.normal(0, 1) / 100)
            rows[coin][o], rows[coin][c] = (opened, opened), (px[coin], px[coin])
        for sym, coin, ratio in (("CLSK", bo.BTC, 1.1), ("SBET", bo.ETH, 0.9)):
            op = close[sym] * (1 + (ratio * move[coin] + rng.normal(0, 0.5)) / 100)
            close[sym] = op * (1 + rng.normal(0, 2) / 100)
            stock[sym].append({"open": op, "close": close[sym]})
    monkeypatch.setattr(bo, "_sessions", lambda start, end: sessions)
    monkeypatch.setattr(bo, "_coin_bars", lambda start, end: {coin: bars(r) for coin, r in rows.items()})
    monkeypatch.setattr(bo, "_daily", lambda syms, n, now_et: {s: pd.DataFrame(v, index=days) for s, v in stock.items()})
    use_drivers(monkeypatch, {bo.BTC: ["CLSK"], bo.ETH: ["SBET"]})
    out = bo._build(at(2026, 12, 18, 17, 0))
    assert out["stocks"]["CLSK"]["fit"]["ratio"] == pytest.approx(1.1, abs=0.05)
    assert out["stocks"]["SBET"]["fit"]["ratio"] == pytest.approx(0.9, abs=0.05)


def test_build_fails_rather_than_cache_an_empty_table(monkeypatch):
    sessions, btc, stock = history()
    monkeypatch.setattr(bo, "_sessions", lambda start, end: sessions)
    monkeypatch.setattr(bo, "_coin_bars", lambda start, end: {bo.BTC: btc.iloc[:0]})   # bitcoin bars came back empty
    monkeypatch.setattr(bo, "_daily", lambda syms, days, now_et: {"CLSK": stock})
    with pytest.raises(RuntimeError):
        bo._build(at(2026, 12, 18, 17, 0))


# ---- keeping a build: Redis, restarts, rebuilding in the background

# Fri 12-18 to Tue 12-29: Christmas Eve closes at 13:00, no session on Christmas Day
SESS = [(d, at(d.year, d.month, d.day, 9, 30), at(d.year, d.month, d.day, 13 if d == date(2026, 12, 24) else 16, 0))
        for d in (date(2026, 12, 18), date(2026, 12, 21), date(2026, 12, 22), date(2026, 12, 23),
                  date(2026, 12, 24), date(2026, 12, 28), date(2026, 12, 29))]


STOCK = {"fit": {"ratio": 1.0, "typical_miss": 1.0, "range_miss": 2.0, "corr": 0.7, "big_same_pct": 90.0, "big_n": 10},
         "record": {"days": 0}, "fit_before_last": None}


@pytest.fixture
def builds(monkeypatch):
    """Builds counted (n) and controlled: fail, busy, short of memory, and which stocks miss their latest open."""
    from src import heavy
    st = {"n": 0, "tries": 0, "fail": False, "busy": False, "skip": False, "missing": set(), "waits": [], "spawns": 0}

    def make(now_et):
        st["tries"] += 1
        if st["fail"]:
            raise RuntimeError("alpaca down")
        st["n"] += 1
        opened = [d for d, o, _ in SESS if o + bo.OPEN_DELAY <= now_et]
        latest = opened[-1] if opened else date(2026, 12, 17)
        stocks = {sym: {**STOCK, "last_night": (date(2026, 12, 1) if sym in st["missing"] else latest, 1.0, 1.0),
                        "n": st["n"]} for sym in ("CLSK", "MARA")}
        return {"stocks": stocks, "sessions": SESS, "symbols": list(bo.SYMBOLS),
                "drivers": {coin: list(syms) for coin, syms in bo.DRIVERS.items()}}

    def try_run(name, wait, fn, *args):
        st["waits"].append(wait)
        if st["busy"]:
            raise heavy.Busy("x")
        return fn(*args)

    def spawn(fn):                                                  # the background build, run in line
        st["spawns"] += 1
        fn()

    monkeypatch.setattr(bo, "_build", make)
    monkeypatch.setattr(heavy, "try_run", try_run)
    monkeypatch.setattr(heavy, "run", lambda *a, **k: pytest.fail("heavy.run can run beside another step"))
    monkeypatch.setattr(heavy, "should_skip", lambda name: st["skip"])
    monkeypatch.setattr(bo, "_spawn", spawn)
    return st


def n_of(built):
    return built["stocks"]["CLSK"].get("n")


def test_the_first_build_is_made_and_saved(builds, saved):
    b = bo._fits(at(2026, 12, 21, 17, 0))
    assert n_of(b) == 1 and b["built_at"] == "2026-12-21T17:00-05:00"
    assert saved.locked_during_set is False                             # saved after the build lock was let go
    bo._cache["entry"]["expires"] = time.time() - 1
    bo._fits(at(2026, 12, 21, 17, 5))                                    # the background build: the same
    assert saved.locked_during_set is False and builds["tries"] == 2
    assert saved.ex[bo.REDIS_KEY] == bo.SAVED_SECONDS and bo._parse(saved.data[bo.REDIS_KEY])["built"]["built_at"] == "2026-12-21T17:05-05:00"
    assert n_of(bo._fits(at(2026, 12, 21, 18, 0))) == 2 and builds["tries"] == 2       # fresh now: no other build


def test_a_build_is_good_until_the_next_open_is_in_the_data(builds):
    assert n_of(bo._fits(at(2026, 12, 21, 17, 0))) == 1                 # Monday evening
    assert n_of(bo._fits(at(2026, 12, 22, 8, 0))) == 1                  # the night and the morning: no new open
    assert n_of(bo._fits(at(2026, 12, 22, 9, 49))) == 1 and builds["tries"] == 1
    assert n_of(bo._fits(at(2026, 12, 22, 9, 50))) == 1                 # Tuesday's open is in: answered at once...
    assert builds["tries"] == 2 and n_of(bo._fits(at(2026, 12, 22, 9, 51))) == 2     # ...and made again behind it
    assert builds["waits"] == [bo.USER_WAIT_SECONDS, __import__("src.heavy", fromlist=["x"]).WAIT_LIMIT]
    assert n_of(bo._fits(at(2026, 12, 24, 17, 0))) == 2 and n_of(bo._fits(at(2026, 12, 24, 17, 1))) == 3
    assert n_of(bo._fits(at(2026, 12, 27, 12, 0))) == 3                 # Christmas Day and the weekend: no opens
    assert builds["tries"] == 3


def test_a_backstop_rebuild_after_max_age(builds):
    bo._fits(at(2026, 12, 24, 17, 0))
    bo._cache["entry"]["expires"] = time.time() - 1                    # three days on, still no open
    bo._fits(at(2026, 12, 27, 18, 0))
    assert builds["tries"] == 2


def test_after_a_restart_the_saved_build_is_answered_at_once(builds, saved):
    bo._fits(at(2026, 12, 21, 17, 0))
    assert saved.gets == 1                                              # looked for one first: nothing saved yet
    restart()
    b = bo._fits(at(2026, 12, 22, 8, 0))                               # woken in the morning
    assert n_of(b) == 1 and builds["tries"] == 1 and saved.gets == 2
    bo._fits(at(2026, 12, 22, 8, 1))
    assert saved.gets == 2                                              # read once a start, then from memory
    restart()
    assert n_of(bo._fits(at(2026, 12, 22, 10, 0))) == 1                 # woken after the open: the saved one at once...
    assert builds["tries"] == 2 and n_of(bo._fits(at(2026, 12, 22, 10, 1))) == 2     # ...and a new one behind it


def test_a_change_of_coin_makes_a_new_build(builds, monkeypatch):
    bo._fits(at(2026, 12, 21, 17, 0))
    use_drivers(monkeypatch, {bo.BTC: list(bo.SYMBOLS), bo.ETH: []})          # e.g. SBET moved to bitcoin
    assert n_of(bo._fits(at(2026, 12, 21, 17, 1))) == 1 and builds["tries"] == 2
    assert n_of(bo._fits(at(2026, 12, 21, 17, 2))) == 2


def test_a_saved_build_for_other_stocks_is_answered_and_made_again(builds, saved):
    old = {"built": {"stocks": {"BITF": {**STOCK, "last_night": None}}, "sessions": SESS, "symbols": ["BITF"]},
           "built_at": at(2026, 12, 21, 17, 0), "expires": time.time() + 3600}
    saved.data[bo.REDIS_KEY] = bo._dump(old)
    assert bo._fits(at(2026, 12, 21, 17, 30))["symbols"] == ["BITF"] and builds["tries"] == 1


def test_an_unreadable_saved_build_is_ignored(builds, saved):
    saved.data[bo.REDIS_KEY] = "{not json"
    assert n_of(bo._fits(at(2026, 12, 21, 17, 0))) == 1 and builds["tries"] == 1
    assert bo._parse('{"v": 2}') is None and bo._parse(None) is None


def test_a_saved_build_reads_back_the_same():
    entry = {"built": {**built(), "symbols": list(bo.SYMBOLS), "drivers": dict(bo.DRIVERS),
                       "built_at": "2026-12-21T17:00-05:00"},
             "built_at": at(2026, 12, 21, 17, 0), "expires": 123.5}
    back = bo._parse(bo._dump(entry))
    assert back == entry
    assert back["built"]["sessions"][1][2].utcoffset() == timedelta(hours=-5)


def test_redis_down_does_not_stop_anything(builds, monkeypatch):
    from src.data import redis_store
    monkeypatch.setattr(redis_store, "_get_redis", lambda: (_ for _ in ()).throw(ConnectionError("down")))
    assert n_of(bo._fits(at(2026, 12, 21, 17, 0))) == 1
    restart()
    assert n_of(bo._fits(at(2026, 12, 21, 17, 5))) == 2


def test_a_build_missing_an_open_is_made_again_soon_until_an_hour_after_it(builds):
    builds["missing"] = {"MARA"}                                        # its opening print is late
    bo._fits(at(2026, 12, 22, 9, 52))
    assert bo._cache["entry"]["expires"] <= time.time() + bo.OPEN_RETRY_SECONDS
    bo._fits(at(2026, 12, 22, 9, 53))
    assert builds["tries"] == 1
    bo._cache["entry"]["expires"] = time.time() - 1                    # five minutes on, still missing
    bo._fits(at(2026, 12, 22, 9, 57))
    assert builds["tries"] == 2 and bo._cache["entry"]["expires"] <= time.time() + bo.OPEN_RETRY_SECONDS
    builds["missing"] = set()
    bo._cache["entry"]["expires"] = time.time() - 1
    bo._fits(at(2026, 12, 22, 10, 2))
    assert builds["tries"] == 3 and bo._cache["entry"]["expires"] > time.time() + bo.MAX_AGE_SECONDS - 60


def test_no_more_retries_an_hour_after_the_open(builds):
    """A stock halted at the open would otherwise set off a build every five minutes all session."""
    builds["missing"] = {"MARA"}
    bo._fits(at(2026, 12, 22, 10, 29))
    assert bo._cache["entry"]["expires"] <= time.time() + bo.OPEN_RETRY_SECONDS
    bo._cache["entry"]["expires"] = time.time() - 1
    bo._fits(at(2026, 12, 22, 10, 30))
    assert builds["tries"] == 2 and bo._cache["entry"]["expires"] > time.time() + bo.MAX_AGE_SECONDS - 60
    bo._fits(at(2026, 12, 22, 14, 0))
    assert builds["tries"] == 2


def test_failures_back_off_and_the_last_build_is_still_answered(builds):
    builds["fail"] = True
    with pytest.raises(RuntimeError):
        bo._fits(at(2026, 12, 21, 17, 0))
    with pytest.raises(RuntimeError):
        bo._fits(at(2026, 12, 21, 17, 1))
    assert builds["tries"] == 1                                         # no new build inside the back-off
    bo._cache["failed_at"] -= bo.FAILURE_BACKOFF_SECONDS
    builds["fail"] = False
    assert n_of(bo._fits(at(2026, 12, 21, 17, 3))) == 1
    builds["fail"] = True
    assert n_of(bo._fits(at(2026, 12, 22, 9, 55))) == 1 and builds["tries"] == 3     # the background build failed
    assert n_of(bo._fits(at(2026, 12, 22, 9, 56))) == 1 and builds["tries"] == 3     # answered, not tried again yet
    bo._cache["failed_at"] -= bo.FAILURE_BACKOFF_SECONDS
    builds["fail"] = False
    bo._fits(at(2026, 12, 22, 9, 58))
    assert builds["tries"] == 4 and n_of(bo._fits(at(2026, 12, 22, 9, 59))) == 2


def test_busy_in_the_background_is_tried_again_in_a_minute(builds):
    bo._fits(at(2026, 12, 21, 17, 0))
    builds["busy"] = True                                               # another step held the guard all along
    assert n_of(bo._fits(at(2026, 12, 22, 10, 0))) == 1
    assert bo._cache["failed_at"] == 0.0 and bo._cache["bg_retry_at"] > time.time() + 50
    bo._fits(at(2026, 12, 22, 10, 0))
    assert builds["spawns"] == 1
    builds["busy"] = False
    bo._cache["bg_retry_at"] = time.time() - 1
    assert n_of(bo._fits(at(2026, 12, 22, 10, 1))) == 1 and n_of(bo._fits(at(2026, 12, 22, 10, 2))) == 2


def test_requests_during_the_first_redis_read_wait_for_it(builds, saved):
    """The review: a second request while the saved build was being read
    found nothing and was told the server was busy."""
    bo._fits(at(2026, 12, 21, 17, 0))
    restart()
    saved.get_delay = 0.3
    builds["busy"] = True                                               # the overnight screen holds the guard on waking
    got = {}

    def ask(i):
        try:
            got[i] = n_of(bo._fits(at(2026, 12, 21, 18, 0)))
        except Exception as e:
            got[i] = type(e).__name__

    threads = [threading.Thread(target=ask, args=(i,)) for i in range(2)]
    threads[0].start()
    time.sleep(0.05)
    threads[1].start()
    for th in threads:
        th.join(5)
    assert got == {0: 1, 1: 1} and saved.gets == 2                     # one read for the start


def test_a_failed_redis_read_is_tried_again(builds, saved):
    bo._fits(at(2026, 12, 21, 17, 0))
    restart()
    saved.get_errors = 1
    builds["busy"] = True
    from src import heavy
    with pytest.raises(heavy.Busy):
        bo._fits(at(2026, 12, 21, 18, 0))                               # Redis down and the guard held: nothing to show
    reads = saved.gets
    with pytest.raises(heavy.Busy):
        bo._fits(at(2026, 12, 21, 18, 0))
    assert saved.gets == reads                                          # not read again on every request
    bo._cache["load_failed_at"] -= bo.LOAD_RETRY_SECONDS
    assert n_of(bo._fits(at(2026, 12, 21, 18, 1))) == 1                 # read again once Redis is back


def test_a_hung_redis_is_given_up(builds, saved, monkeypatch):
    monkeypatch.setattr(bo, "REDIS_SECONDS", 0.05)
    saved.get_delay = saved.set_delay = 0.5
    t0 = time.monotonic()
    assert n_of(bo._fits(at(2026, 12, 21, 17, 0))) == 1                 # the read and the write both given up
    assert time.monotonic() - t0 < 0.4 and bo._cache["load_failed_at"] > 0
    bo._cache["entry"]["expires"] = time.time() - 1
    bo._fits(at(2026, 12, 21, 17, 5))                                    # a background build whose save hangs
    assert n_of(bo._fits(at(2026, 12, 21, 17, 6))) == 2
    assert bo._lock.acquire(blocking=False)                            # the lock was not held through the save
    bo._lock.release()


def test_a_saved_build_missing_a_field_the_view_reads_is_ignored(builds, saved):
    entry = {"built": {**built(), "symbols": list(bo.SYMBOLS)}, "built_at": at(2026, 12, 21, 17, 0), "expires": time.time() + 3600}
    raw = bo._dump(entry)
    assert bo._parse(raw) is not None
    for broken in (raw.replace('"range_miss"', '"spread"'), raw.replace('"record"', '"history"'),
                   raw.replace('"fit_before_last"', '"before"')):
        assert bo._parse(broken) is None
    saved.data[bo.REDIS_KEY] = raw.replace('"range_miss"', '"spread"')
    assert n_of(bo._fits(at(2026, 12, 21, 17, 30))) == 1                # built afresh, not a crash on every request


def test_busy_with_nothing_built(builds, saved, monkeypatch):
    from src import heavy
    builds["busy"] = True
    with pytest.raises(heavy.Busy):
        bo._fits(at(2026, 12, 21, 17, 0))
    with pytest.raises(heavy.Busy):
        bo._fits(at(2026, 12, 21, 17, 1))
    assert saved.gets == 1                                              # Redis looked at once, not on every request
    monkeypatch.setattr(bo, "USER_WAIT_SECONDS", 0.01)
    bo._lock.acquire()                                                  # another request is building
    try:
        with pytest.raises(heavy.Busy):
            bo._fits(at(2026, 12, 21, 17, 1))
    finally:
        bo._lock.release()


def test_one_background_build_at_a_time_and_nobody_waits(builds, monkeypatch):
    bo._fits(at(2026, 12, 21, 17, 0))
    monkeypatch.setattr(bo, "USER_WAIT_SECONDS", 5)
    bo._lock.acquire()                                                  # a background build is running
    try:
        t0 = time.monotonic()
        assert n_of(bo._fits(at(2026, 12, 22, 10, 0))) == 1 and time.monotonic() - t0 < 1
        assert builds["tries"] == 1
    finally:
        bo._lock.release()


def test_the_background_build_waits_for_memory_and_frees_the_lock(builds, monkeypatch):
    bo._fits(at(2026, 12, 21, 17, 0))
    builds["skip"] = True                                               # memory short once it holds the guard
    bo._fits(at(2026, 12, 22, 10, 0))
    assert builds["tries"] == 1 and bo._cache["failed_at"] == 0.0      # put off, not failed
    bo._fits(at(2026, 12, 22, 10, 0))
    assert builds["spawns"] == 1                                        # not a new try on every poll
    bo._cache["bg_retry_at"] = time.time() - 1
    builds["skip"] = False
    monkeypatch.setattr(bo, "_spawn", lambda fn: (_ for _ in ()).throw(RuntimeError("can't start new thread")))
    bo._fits(at(2026, 12, 22, 10, 1))
    assert bo._lock.acquire(blocking=False)                            # not left held
    bo._lock.release()


# ---- the view

FIT = {"ratio": 1.1, "typical_miss": 1.2, "range_miss": 2.4, "corr": 0.71, "big_same_pct": 96.0, "big_n": 76, "n": 250}
RECORD = {"days": 60, "median_miss": 1.55, "inside_pct": 80.0, "moved_days": 39, "same_direction_pct": 95.0}


def built(last_night=(date(2026, 12, 21), -1.48, -0.8)):
    """CLSK only; tests add others."""
    sessions = [(date(2026, 12, 18), at(2026, 12, 18, 9, 30), at(2026, 12, 18, 16, 0)),
                (date(2026, 12, 21), at(2026, 12, 21, 9, 30), at(2026, 12, 21, 16, 0)),
                (date(2026, 12, 22), at(2026, 12, 22, 9, 30), at(2026, 12, 22, 16, 0))]
    return {"stocks": {"CLSK": {"fit": FIT, "record": RECORD, "last_night": last_night, "fit_before_last": FIT}},
            "sessions": sessions}


@pytest.fixture
def world(monkeypatch):
    st = {"built": built(), "daily_calls": 0, "btc_calls": 0}
    monkeypatch.setattr(bo, "_fits", lambda now_et: st["built"])
    monkeypatch.setattr(bo, "_coin_bars", lambda start, end: {
        bo.BTC: bars({at(2026, 12, 18, 16, 0): (45537.0, 45500.0), at(2026, 12, 21, 16, 0): (44655.9, 44700.0)}),
        bo.ETH: bars({at(2026, 12, 18, 16, 0): (3000.0, 3001.0), at(2026, 12, 21, 16, 0): (2900.0, 2901.0)})})

    def coin_now():
        st["btc_calls"] += 1
        return {bo.BTC: 44850.88, bo.ETH: 2958.0}                       # bitcoin +0.44%, ether +2.00%

    def daily(syms, days, now_et):
        st["daily_calls"] += 1
        index = [date(2026, 12, 18), date(2026, 12, 21), date(2026, 12, 22)]   # 12-22: a partial pre-market bar
        return {"CLSK": pd.DataFrame({"close": [5.0, 5.11, 9.99]}, index=index),
                "SBET": pd.DataFrame({"close": [10.0, 10.5, 99.0]}, index=index)}

    monkeypatch.setattr(bo, "_coin_now", coin_now)
    monkeypatch.setattr(bo, "_daily", daily)
    return st


def test_before_the_open(world):
    v = bo.view(now=at(2026, 12, 21, 17, 10))
    assert v["ok"] and v["phase"] == "before_open" and v["closes_final"] is True
    assert v["last_close_at"] == "2026-12-21T16:00-05:00" and v["next_open_at"] == "2026-12-22T09:30-05:00"
    assert v["btc"] == {"at_close": 44655.9, "now": 44850.88, "move_pct": 0.44}
    (s,) = v["stocks"]
    move = (44850.88 / 44655.9 - 1) * 100
    assert s["last_close"] == 5.11 and s["gap_pct"] == pytest.approx(0.48, abs=0.01) and s["range_miss"] == 2.4
    assert s["low"] == round(5.11 * (1 + (1.1 * move - 2.4) / 100), 2) and s["high"] > s["open"]
    assert s["record"]["inside_pct"] == 80.0 and "today" not in s


def test_each_stock_follows_its_own_coin(world):
    world["built"]["stocks"]["SBET"] = {"fit": {**FIT, "ratio": 1.0}, "record": RECORD, "fit_before_last": FIT,
                                        "last_night": (date(2026, 12, 21), 1.0, 1.2)}
    v = bo.view(now=at(2026, 12, 21, 17, 10))
    assert v["coins"] == {bo.BTC: {"name": "bitcoin", "at_close": 44655.9, "now": 44850.88, "move_pct": 0.44},
                          bo.ETH: {"name": "ether", "at_close": 2900.0, "now": 2958.0, "move_pct": 2.0}}
    assert v["btc"] == {"at_close": 44655.9, "now": 44850.88, "move_pct": 0.44}      # for app builds before ether
    clsk, sbet = v["stocks"]
    assert (clsk["symbol"], clsk["driver"], clsk["driver_name"]) == ("CLSK", bo.BTC, "bitcoin")
    assert (sbet["symbol"], sbet["driver"], sbet["driver_name"]) == ("SBET", bo.ETH, "ether")
    assert clsk["gap_pct"] == pytest.approx(1.1 * 0.4366, abs=0.01) and sbet["gap_pct"] == pytest.approx(2.0, abs=0.01)
    assert sbet["last_close"] == 10.5 and sbet["open"] == round(10.5 * 1.02, 2)
    s = bo.view(now=at(2026, 12, 21, 11, 0))["stocks"][1]
    assert s["today"]["coin_pct"] == 1.0 and s["today"]["btc_pct"] == 1.0 and s["today"]["said_gap_pct"] == 1.1


def test_the_view_says_when_the_build_was_made(world):
    world["built"]["built_at"] = "2026-12-21T17:00-05:00"
    assert bo.view(now=at(2026, 12, 21, 17, 10))["built_at"] == "2026-12-21T17:00-05:00"


def test_a_stock_no_longer_listed_is_not_shown(world):
    world["built"]["stocks"]["BITF"] = world["built"]["stocks"]["CLSK"]
    assert [s["symbol"] for s in bo.view(now=at(2026, 12, 21, 17, 10))["stocks"]] == ["CLSK"]


def test_the_close_is_not_final_until_the_feed_delay_and_the_cache_have_passed(world):
    """Closes read up to 16 minutes ago and kept 5 minutes: a read at 16:16
    may miss the closing print and is kept to 16:21."""
    assert bo.FEED_DELAY.total_seconds() + bo.CLOSES_CACHE_SECONDS <= bo.CLOSE_SETTLES.total_seconds()
    assert bo.view(now=at(2026, 12, 21, 16, 5))["closes_final"] is False
    assert bo.view(now=at(2026, 12, 21, 16, 21))["closes_final"] is False
    assert bo.view(now=at(2026, 12, 21, 16, 22))["closes_final"] is True


def test_the_last_close_is_read_by_date_not_from_a_later_partial_bar(world):
    (s,) = bo.view(now=at(2026, 12, 22, 8, 0))["stocks"]
    assert s["last_close"] == 5.11


def test_live_prices_are_kept_30_seconds_and_closes_5_minutes(world):
    bo.view(now=at(2026, 12, 21, 17, 10))
    bo.view(now=at(2026, 12, 21, 17, 10))
    assert world["btc_calls"] == 1 and world["daily_calls"] == 1
    bo._cache["live_at"] -= bo.LIVE_CACHE_SECONDS
    bo.view(now=at(2026, 12, 21, 17, 11))
    assert world["btc_calls"] == 2 and world["daily_calls"] == 1
    bo._cache["closes_at"] -= bo.CLOSES_CACHE_SECONDS
    bo.view(now=at(2026, 12, 21, 17, 15))
    assert world["daily_calls"] == 2


def test_during_the_session_what_bitcoin_said_at_930(world):
    v = bo.view(now=at(2026, 12, 21, 11, 0))
    assert v["phase"] == "session" and world["btc_calls"] == 0 and world["daily_calls"] == 0
    (s,) = v["stocks"]
    assert s["today"] == {"date": "2026-12-21", "coin_pct": -1.48, "btc_pct": -1.48, "said_gap_pct": round(1.1 * -1.48, 2),
                          "actual_gap_pct": -0.8, "miss": round(-0.8 - 1.1 * -1.48, 2)}
    assert "gap_pct" not in s


def test_during_the_session_before_todays_open_is_in_the_data(world):
    world["built"] = built(last_night=(date(2026, 12, 18), 0.5, 0.7))     # 9:35: today's daily bar not there yet
    (s,) = bo.view(now=at(2026, 12, 21, 9, 35))["stocks"]
    assert "today" not in s


def test_over_the_weekend(world):
    world["built"]["sessions"] = world["built"]["sessions"][:2]
    v = bo.view(now=at(2026, 12, 20, 12, 0))                                  # Sunday
    assert v["phase"] == "before_open" and v["next_open_at"] == "2026-12-21T09:30-05:00"
    assert v["btc"]["move_pct"] == round((44850.88 / 45537.0 - 1) * 100, 2)
    assert v["stocks"][0]["last_close"] == 5.0                                # Friday's close


def test_busy_and_failures(world, monkeypatch):
    from src import heavy
    monkeypatch.setattr(bo, "_fits", lambda now_et: (_ for _ in ()).throw(heavy.Busy("x")))
    v = bo.view(now=at(2026, 12, 21, 17, 0))
    assert v["ok"] is False and v["retry"] is True and v["stocks"] == []
    monkeypatch.setattr(bo, "_fits", lambda now_et: 1 / 0)
    assert bo.view(now=at(2026, 12, 21, 17, 0))["ok"] is False
    monkeypatch.setattr(bo, "_fits", lambda now_et: built())
    monkeypatch.setattr(bo, "_coin_now", lambda: 1 / 0)
    v = bo.view(now=at(2026, 12, 21, 17, 0))
    assert v["ok"] and v["btc"]["move_pct"] is None and "gap_pct" not in v["stocks"][0]   # no live price, no estimate


def test_no_bitcoin_price_at_the_close_means_no_estimate(world, monkeypatch):
    monkeypatch.setattr(bo, "_coin_bars", lambda start, end: {bo.BTC: bars({}), bo.ETH: bars({})})
    v = bo.view(now=at(2026, 12, 21, 17, 10))
    assert v["ok"] and v["btc"]["at_close"] is None and v["btc"]["move_pct"] is None
    assert "gap_pct" not in v["stocks"][0]


def test_the_view_keeps_four_places_under_a_dollar(world, monkeypatch):
    monkeypatch.setattr(bo, "_daily", lambda syms, days, now_et: {
        "CLSK": pd.DataFrame({"close": [0.6, 0.5446]}, index=[date(2026, 12, 18), date(2026, 12, 21)])})
    (s,) = bo.view(now=at(2026, 12, 21, 17, 10))["stocks"]
    move = (44850.88 / 44655.9 - 1) * 100
    assert s["last_close"] == 0.5446 and s["open"] == round(0.5446 * (1 + 1.1 * move / 100), 4)


def test_route(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.api.routes import router
    monkeypatch.setattr(bo, "view", lambda: {"ok": True, "stocks": []})
    app = FastAPI()
    app.include_router(router)
    assert TestClient(app).get("/btc-open").json() == {"ok": True, "stocks": []}
