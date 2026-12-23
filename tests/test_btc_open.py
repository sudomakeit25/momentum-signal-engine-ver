"""Bitcoin points to the open (src/scanner/btc_open.py). No network."""

import threading
import time
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from src.scanner import btc_open as bo
from src.scanner.intraday_movers import ET

REAL_EXT_TRADES = bo._ext_trades          # the conftest stands in for it in every test (no network)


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
    y = 1.1 * x + noise
    big = np.abs(np.sum(x * y) / np.sum(x * x) * x) >= bo.BIG_MOVE      # the nights the estimate called 2%+
    assert f["big_n"] == int(big.sum()) and f["big_same_pct"] > 80 and f["corr"] > 0.8
    assert f["chip_ratio"] == 0.0                                       # no chip moves given: the coin alone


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
    # (120 nights now, not 250: the ratios come out within about 0.1)
    assert out["stocks"]["CLSK"]["fit"]["ratio"] == pytest.approx(1.1, abs=0.1)
    assert out["stocks"]["SBET"]["fit"]["ratio"] == pytest.approx(0.9, abs=0.1)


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


STOCK = {"fit": {"ratio": 1.0, "chip_ratio": 0.0, "typical_miss": 1.0, "range_miss": 2.0, "corr": 0.7,
                 "big_same_pct": 90.0, "big_n": 10},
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

FIT = {"ratio": 1.1, "chip_ratio": 0.0, "typical_miss": 1.2, "range_miss": 2.4, "corr": 0.71, "big_same_pct": 96.0,
       "big_n": 76, "n": 120}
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
    # 16 h 20 min before the open: the range is wider than the fit's own at 9:30
    band = bo.widened(2.4, 16 + 20 / 60)
    assert s["band"] == round(band, 2) and band == pytest.approx(2.4 * (1 + 0.12 * (16 + 20 / 60)) ** 0.5)
    assert s["low"] == round(5.11 * (1 + (1.1 * move - band) / 100), 2) and s["high"] > s["open"]
    assert s["record"]["inside_pct"] == 80.0 and "today" not in s
    assert s["method"] == "model" and s["coin_part"] == round(1.1 * move, 2) and s["chip_part"] is None
    assert v["chip"] == {"symbol": "SMH", "name": "chip stocks", "at_close": None, "now": None, "move_pct": None,
                         "as_of": None}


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


# ---- the chip stocks, the stock's own price and the widening range

def two_factor(n=200, seed=11, k_coin=0.5, k_chip=1.1, noise=0.6):
    """Nights where the gap follows the coin and the chip stocks."""
    rng = np.random.default_rng(seed)
    x, c = rng.normal(0, 2, n), rng.normal(0, 1.5, n)
    return x, c, k_coin * x + k_chip * c + rng.normal(0, noise, n)


def test_fit_with_the_chip_stocks_finds_both_ratios():
    x, c, y = two_factor()
    f = bo.fit(x, y, c)
    assert f["ratio"] == pytest.approx(0.5, abs=0.08) and f["chip_ratio"] == pytest.approx(1.1, abs=0.1) and f["n"] == 200
    alone = bo.fit(x, y)
    assert alone["chip_ratio"] == 0.0 and f["typical_miss"] < alone["typical_miss"] and f["range_miss"] < alone["range_miss"]
    # the numbers: least squares through zero on both at once
    both = np.column_stack([x, c])
    beta, *_ = np.linalg.lstsq(both, y, rcond=None)
    est = both @ beta
    assert f["ratio"] == round(float(beta[0]), 3) and f["chip_ratio"] == round(float(beta[1]), 3)
    assert f["typical_miss"] == round(float(np.median(np.abs(y - est))), 2)
    assert f["range_miss"] == round(float(np.quantile(np.abs(y - est), 0.9)), 2)
    big = np.abs(est) >= bo.BIG_MOVE                                    # the nights the estimate called 2%+
    assert f["big_n"] == int(big.sum()) and f["big_n"] != int((np.abs(x) >= bo.BIG_MOVE).sum())
    assert f["big_same_pct"] == round(float((np.sign(est[big]) == np.sign(y[big])).mean() * 100), 0)
    assert f["corr"] == round(float(np.corrcoef(est, y)[0, 1]), 2) and f["corr"] > alone["corr"]
    # the coin alone on the same nights, kept for when the chips' move is not known
    assert f["coin_ratio"] == alone["ratio"] == round(float(np.sum(x * y) / np.sum(x * x)), 3) and f["coin_ratio"] != f["ratio"]
    assert f["coin_range_miss"] == alone["range_miss"] > f["range_miss"]
    assert alone["coin_ratio"] == alone["ratio"] and alone["coin_range_miss"] == alone["range_miss"]
    # handed the other way round, the ratios swap with them
    swapped = bo.fit(c, y, x)
    assert swapped["ratio"] == pytest.approx(f["chip_ratio"], abs=0.002) and swapped["chip_ratio"] == pytest.approx(f["ratio"], abs=0.002)
    # a stock the chips pull the other way
    assert bo.fit(x, 0.5 * x - 1.1 * c, c)["chip_ratio"] == pytest.approx(-1.1, abs=0.001)


def test_fit_is_the_coin_alone_without_enough_chip_nights():
    x, c, y = two_factor()
    alone = bo.fit(x, y)
    assert bo.fit(x, y, np.full(200, np.nan)) == alone                  # the chip ETF's bars missing
    few = np.r_[c[:bo.MIN_FIT - 1], np.full(200 - bo.MIN_FIT + 1, np.nan)]
    assert bo.fit(x, y, few) == alone                                   # one night short: every coin night still counts
    enough = np.r_[c[:bo.MIN_FIT], np.full(200 - bo.MIN_FIT, np.nan)]
    f = bo.fit(x, y, enough)
    assert f["n"] == bo.MIN_FIT and f["chip_ratio"] != 0.0              # only the nights with both
    assert bo.fit(x, y, 2 * x) == alone                                 # chips that only repeat the coin: not told apart
    assert bo.fit(x, y, np.zeros(200)) == alone
    assert bo.fit(np.array([]), np.array([]), np.array([])) is None
    assert bo.fit(np.zeros(200), y, c) is None                          # a coin that never moved: no fit


def test_estimate_adds_the_chips_and_takes_a_band():
    f = {"ratio": 0.5, "chip_ratio": 0.9, "typical_miss": 1.0, "range_miss": 2.0}
    e = bo.estimate(f, 2.0, 5.0, chip_move=-4.0)
    assert e["gap_pct"] == -2.6 and e["open"] == round(5.0 * 0.974, 2)
    assert e["low"] == round(5.0 * (1 - 4.6 / 100), 2) and e["high"] == round(5.0 * (1 - 0.6 / 100), 2)
    wide = bo.estimate(f, 2.0, 5.0, chip_move=-4.0, band=3.5)
    assert wide["gap_pct"] == e["gap_pct"] and wide["open"] == e["open"]
    assert wide["low"] == round(5.0 * (1 - 6.1 / 100), 2) and wide["high"] == round(5.0 * (1 + 0.9 / 100), 2)
    assert bo.estimate(f, -2.0, 5.0, chip_move=4.0)["gap_pct"] == 2.6   # mirrored
    assert bo.estimate(f, 2.0, 5.0, chip_move=0.0)["gap_pct"] == 1.0    # chips known and flat: the coin's share
    assert bo.estimate({"ratio": 0.5, "range_miss": 2.0}, 2.0, 5.0, chip_move=-4.0)["gap_pct"] == 1.0   # a fit from before chips
    # the chips' move not known: the coin alone at the coin-alone ratio and its wider range, not half the coin's effect
    full = {**f, "coin_ratio": 1.1, "coin_range_miss": 3.0}
    unknown = bo.estimate(full, 2.0, 5.0)
    assert unknown["gap_pct"] == 2.2 and unknown["low"] == round(5.0 * (1 + (2.2 - 3.0) / 100), 2)
    assert bo.estimate(full, 2.0, 5.0, chip_move=float("nan")) == unknown
    assert bo.estimate(full, 2.0, 5.0, chip_move=-4.0)["gap_pct"] == -2.6 and bo.base_range(full, -4.0) == 2.0
    assert bo.base_range(full, None) == 3.0 and bo.base_range(f, None) == 2.0       # no coin-alone range kept: the fit's
    assert bo.estimate(f, 2.0, 5.0)["gap_pct"] == 1.0                   # and no coin-alone ratio kept: the fit's ratio


def test_the_range_widens_with_the_hours_left():
    assert bo.widened(2.4, 0) == 2.4 and bo.widened(2.4, -3) == 2.4
    assert bo.widened(2.4, 13.5) == pytest.approx(2.4 * (1 + 0.12 * 13.5) ** 0.5)
    assert bo.widened(2.4, 5) < bo.widened(2.4, 13.5) < bo.widened(2.4, 61.5)       # a weekend is wider still
    assert bo.own_range(2.4, 0.5) == pytest.approx(2.4 * (0.30 + 0.30 * 0.5) ** 0.5)
    assert bo.own_range(2.4, -1) == pytest.approx(2.4 * 0.30 ** 0.5)
    for hours in (0.5, 1.5, 2.5):
        assert bo.own_range(2.4, hours) < bo.widened(2.4, hours)        # its own price says more than the fit


def test_estimate_from_its_own_price():
    e = bo.estimate_from_price(4.86, 5.11, 1.5)
    gap = (4.86 / 5.11 - 1) * 100
    assert e == {"gap_pct": round(gap, 2), "open": 4.86, "low": round(5.11 * (1 + (gap - 1.5) / 100), 2),
                 "high": round(5.11 * (1 + (gap + 1.5) / 100), 2)}
    assert e["low"] < e["open"] < e["high"]
    up = bo.estimate_from_price(5.36, 5.11, 1.5)
    assert up["gap_pct"] > 0 and up["low"] < up["open"] < up["high"]
    assert bo.estimate_from_price(0.5201, 0.5446, 2.0)["open"] == 0.5201           # four places under a dollar


def test_what_a_fit_says_for_a_night():
    f = {"ratio": 0.5, "chip_ratio": 0.9, "coin_ratio": 1.1}
    assert bo.said(f, 2.0, -4.0) == pytest.approx(-2.6) and bo.said(f, 2.0, 0.0) == 1.0
    # the chips' move not known: the coin alone, at the ratio fitted for it alone
    assert bo.said(f, 2.0, None) == 2.2 and bo.said(f, 2.0, float("nan")) == 2.2
    assert bo.said({"ratio": 0.5, "chip_ratio": 0.9}, 2.0, None) == 1.0             # none kept: the fit's ratio
    assert bo.said({"ratio": 1.1}, -1.48, -3.0) == pytest.approx(1.1 * -1.48)        # a fit from before chips


def test_nights_carry_the_chip_stocks_own_gap():
    d23, d24, d28 = date(2026, 12, 23), date(2026, 12, 24), date(2026, 12, 28)
    sessions = [(d23, at(2026, 12, 23, 9, 30), at(2026, 12, 23, 16, 0)),
                (d24, at(2026, 12, 24, 9, 30), at(2026, 12, 24, 13, 0)),
                (d28, at(2026, 12, 28, 9, 30), at(2026, 12, 28, 16, 0))]
    prices = {at(2026, 12, 23, 16, 0): 100.0, at(2026, 12, 24, 9, 30): 102.0,
              at(2026, 12, 24, 13, 0): 104.0, at(2026, 12, 28, 9, 30): 101.92}
    stock = pd.DataFrame({"open": [10.0, 10.3, 9.9], "close": [10.0, 10.4, 10.0]}, index=[d23, d24, d28])
    chip = pd.DataFrame({"open": [440.0, 431.2, 444.0], "close": [440.0, 436.0, 445.0]}, index=[d23, d24, d28])
    n = bo.nights(sessions, lambda t: prices.get(t), stock, chip)
    assert n.loc[d24, "chip"] == pytest.approx(-2.0) and n.loc[d28, "chip"] == pytest.approx(444.0 / 436.0 * 100 - 100)
    assert n.loc[d24, "gap"] == pytest.approx(3.0)                              # the stock's own, as before
    assert np.isnan(bo.nights(sessions, lambda t: prices.get(t), stock)["chip"]).all()          # no chip bars given
    # a day missing from the chip bars leaves both nights that touch it without a chip move, and still in the table
    part = bo.nights(sessions, lambda t: prices.get(t), stock, chip.drop(index=d24))
    assert list(part.index) == [d24, d28] and np.isnan(part["chip"]).all()
    zero = chip.copy()
    zero.loc[d23, "close"] = 0.0
    assert np.isnan(bo.nights(sessions, lambda t: prices.get(t), stock, zero).loc[d24, "chip"])


def test_the_record_replays_the_coin_and_the_chips_together():
    x, c, y = two_factor(n=260, seed=13)
    both = bo.record(pd.DataFrame({"btc": x, "gap": y, "chip": c}), sessions=60)
    alone = bo.record(pd.DataFrame({"btc": x, "gap": y}), sessions=60)
    assert both["days"] == alone["days"] == 60 and both["median_miss"] < alone["median_miss"]
    assert 75 <= both["inside_pct"] <= 100


def test_the_records_direction_is_what_the_estimate_called_not_what_the_coin_did():
    """Bitcoin up 1.5% and the chip stocks down 3%: the fit calls -2.25%, and a
    gap of -2.25% is the right way (the coin alone pointed up)."""
    rng = np.random.default_rng(19)
    x, c = rng.normal(0, 2, 130), rng.normal(0, 1.5, 130)
    df = pd.DataFrame({"btc": np.r_[x, 1.5], "chip": np.r_[c, -3.0], "gap": np.r_[0.5 * x + 1.0 * c, -2.25]})
    r = bo.record(df, sessions=1)
    assert r == {"days": 1, "median_miss": 0.0, "inside_pct": 100.0, "moved_days": 1, "same_direction_pct": 100.0}
    # the chips' move not known that night: the coin alone at its own ratio, too small to count as a call
    df.loc[df.index[-1], "chip"] = np.nan
    r = bo.record(df, sessions=1)
    hist = df.iloc[-121:-1]                                             # the 120 nights before it
    coin_alone = float((hist["btc"] * hist["gap"]).sum() / (hist["btc"] ** 2).sum())
    assert 0.3 < coin_alone < 0.7 and coin_alone != 0.5
    assert r["moved_days"] == 0 and r["same_direction_pct"] is None
    assert r["median_miss"] == round(abs(-2.25 - round(coin_alone, 3) * 1.5), 2)


def history_with_chips(k_coin=0.4, k_chip=1.0):
    """A year of sessions to 2026-12-18 where the stock gaps with bitcoin and with the chip ETF's own gap."""
    rng = np.random.default_rng(17)
    days = [d.date() for d in pd.bdate_range("2026-01-02", "2026-12-18")]
    sessions = [(d, at(d.year, d.month, d.day, 9, 30), at(d.year, d.month, d.day, 16, 0)) for d in days]
    rows, px, close, chip_close, stock, chip = {}, 100.0, 10.0, 400.0, [], []
    for d, o, c in sessions:
        move, chip_gap = rng.normal(0, 2), rng.normal(0, 1.2)
        px_open = px * (1 + move / 100)
        px = px_open * (1 + rng.normal(0, 1) / 100)
        rows[o], rows[c] = (px_open, px_open), (px, px)
        chip_open = chip_close * (1 + chip_gap / 100)
        chip_close = chip_open * (1 + rng.normal(0, 1) / 100)
        chip.append({"open": chip_open, "close": chip_close})
        op = close * (1 + (k_coin * move + k_chip * chip_gap + rng.normal(0, 0.4)) / 100)
        close = op * (1 + rng.normal(0, 2) / 100)
        stock.append({"open": op, "close": close})
    return sessions, bars(rows), pd.DataFrame(stock, index=days), pd.DataFrame(chip, index=days)


def test_build_fits_each_stock_to_its_coin_and_the_chip_stocks(monkeypatch):
    sessions, btc, stock, chip = history_with_chips()
    asked = []
    monkeypatch.setattr(bo, "_sessions", lambda start, end: sessions)
    monkeypatch.setattr(bo, "_coin_bars", lambda start, end: {bo.BTC: btc})
    monkeypatch.setattr(bo, "_daily", lambda syms, days, now_et: asked.append(list(syms)) or {"CLSK": stock, bo.CHIP: chip})
    use_drivers(monkeypatch, {bo.BTC: ["CLSK"]})
    s = bo._build(at(2026, 12, 18, 17, 0))["stocks"]["CLSK"]
    assert asked == [["CLSK", "SMH"]]                                   # the chip ETF's bars with the stocks'
    assert s["fit"]["ratio"] == pytest.approx(0.4, abs=0.08) and s["fit"]["chip_ratio"] == pytest.approx(1.0, abs=0.12)
    assert s["fit_before_last"]["chip_ratio"] == pytest.approx(1.0, abs=0.12)
    assert s["last_night"][0] == date(2026, 12, 18)
    assert s["last_night_chip"] == pytest.approx((chip.loc[date(2026, 12, 18), "open"] / chip.loc[date(2026, 12, 17), "close"] - 1) * 100)
    assert s["record"]["days"] == bo.RECORD_SESSIONS and s["record"]["median_miss"] < 0.6
    # without the chip ETF's bars: the coin alone, and nothing kept about the chips
    monkeypatch.setattr(bo, "_daily", lambda syms, days, now_et: {"CLSK": stock})
    alone = bo._build(at(2026, 12, 18, 17, 0))["stocks"]["CLSK"]
    assert alone["fit"]["chip_ratio"] == 0.0 and alone["last_night_chip"] is None
    assert alone["record"]["median_miss"] > 2 * s["record"]["median_miss"]


def test_a_saved_build_keeps_the_chips_and_one_from_before_them_is_made_again(builds, saved):
    b = built()
    b["stocks"]["CLSK"]["last_night_chip"] = -4.5
    entry = {"built": {**b, "symbols": list(bo.SYMBOLS), "drivers": dict(bo.DRIVERS), "built_at": "2026-12-21T17:00-05:00"},
             "built_at": at(2026, 12, 21, 17, 0), "expires": time.time() + 3600}
    raw = bo._dump(entry)
    back = bo._parse(raw)
    assert back == entry and back["built"]["stocks"]["CLSK"]["last_night_chip"] == -4.5
    # one saved before the chip stocks: it still says what it said then, so it is answered at once
    # (no waiting for a build after the deploy) and made again behind the answer
    old = raw.replace('"chip_ratio":0.0,', "")
    assert '"chip_ratio"' not in old and '"ratio"' in old
    parsed = bo._parse(old)
    assert parsed["expires"] == 0.0 and parsed["built"]["stocks"]["CLSK"]["fit"]["ratio"] == 1.1
    saved.data[bo.REDIS_KEY] = old
    first = bo._fits(at(2026, 12, 21, 17, 30))
    assert n_of(first) is None and first["stocks"]["CLSK"]["fit"]["ratio"] == 1.1      # the saved one, at once
    assert builds["tries"] == 1 and builds["spawns"] == 1                              # and a new one behind it
    assert n_of(bo._fits(at(2026, 12, 21, 17, 31))) == 1
    assert bo.estimate(parsed["built"]["stocks"]["CLSK"]["fit"], 2.0, 5.0, chip_move=-4.0)["gap_pct"] == 2.2   # as before the chips


def test_the_latest_trades_come_from_the_delayed_consolidated_feed(monkeypatch):
    from alpaca.data.enums import DataFeed
    from src.data import client
    seen = {}

    def trade(price, stamp):
        return type("Trade", (), {"price": price, "timestamp": stamp})()

    noon = datetime(2026, 12, 22, 12, 10, tzinfo=timezone.utc)
    trades = {"SMH": trade(431.2, datetime(2026, 12, 22, 1, 30, tzinfo=timezone.utc)),      # 20:30 the evening before
              "CLSK": trade(4.86, datetime(2026, 12, 22, 12, 10)),                          # no zone given: UTC
              "MARA": trade(0, noon), "RIOT": trade(None, noon), "HUT": trade(-1.0, noon), "IREN": trade(True, noon),
              "CIFR": trade(5.0, None), "WULF": trade(float("nan"), noon), "CORZ": trade("9.1", noon)}

    class Fake:
        def get_stock_latest_trade(self, req):
            seen["req"] = req
            return trades

    monkeypatch.setattr(client, "_get_data_client", lambda: Fake())
    asked = ["SMH", "CLSK", "MARA", "RIOT", "HUT", "IREN", "CIFR", "WULF", "CORZ", "GONE"]
    out = REAL_EXT_TRADES(asked)
    assert out == {"SMH": (431.2, at(2026, 12, 21, 20, 30)), "CLSK": (4.86, at(2026, 12, 22, 7, 10))}
    assert out["SMH"][1].utcoffset() == timedelta(hours=-5)                   # New York time
    assert seen["req"].feed == DataFeed.DELAYED_SIP and list(seen["req"].symbol_or_symbols) == asked
    monkeypatch.setattr(Fake, "get_stock_latest_trade", lambda self, req: None)
    assert REAL_EXT_TRADES(["SMH"]) == {}


def test_trades_since_the_close_are_kept_a_minute(monkeypatch):
    calls = []

    def trades(symbols):
        calls.append(list(symbols))
        return {"SMH": (431.2, at(2026, 12, 21, 20, 30)), "CLSK": (5.0, at(2026, 12, 21, 15, 59)),
                "MARA": (4.6, at(2026, 12, 21, 16, 0))}

    monkeypatch.setattr(bo, "_ext_trades", trades)
    close = at(2026, 12, 21, 16, 0)
    # a trade at or before the close is the session's, not news since it
    assert bo._ext(close) == {"SMH": (431.2, at(2026, 12, 21, 20, 30))}
    assert calls == [bo.SYMBOLS + [bo.CHIP, bo.MARKET]]                # the stocks, the chip ETF and the market
    bo._ext(close)
    assert len(calls) == 1
    bo._cache["ext_at"] -= bo.EXT_CACHE_SECONDS
    bo._ext(close)
    assert len(calls) == 2
    assert bo._ext(at(2026, 12, 18, 16, 0)) == {"SMH": (431.2, at(2026, 12, 21, 20, 30)), "CLSK": (5.0, at(2026, 12, 21, 15, 59)),
                                               "MARA": (4.6, at(2026, 12, 21, 16, 0))}
    assert len(calls) == 3                                               # another close: read again, not the old night's


COIN_MOVE = (44850.88 / 44655.9 - 1) * 100                              # the world's bitcoin: +0.44%


def with_chips(world, monkeypatch, trades, smh_close=440.0):
    """A chip ratio in CLSK's fit, the chip ETF's close in the daily bars, and trades outside the session."""
    fit = {**FIT, "ratio": 0.5, "chip_ratio": 0.9, "coin_ratio": 1.0, "coin_range_miss": 3.0}
    world["built"]["stocks"]["CLSK"] = {"fit": fit, "record": RECORD, "fit_before_last": fit,
                                        "last_night": (date(2026, 12, 21), -1.48, -0.8), "last_night_chip": -2.0}
    index = [date(2026, 12, 18), date(2026, 12, 21), date(2026, 12, 22)]       # 12-22: a partial pre-market bar
    monkeypatch.setattr(bo, "_daily", lambda syms, days, now_et: {
        "CLSK": pd.DataFrame({"close": [5.0, 5.11, 9.99]}, index=index),
        "SMH": pd.DataFrame({"close": [450.0, smh_close, 999.0]}, index=index)})
    monkeypatch.setattr(bo, "_ext_trades", lambda symbols: trades)
    bo._cache.update(ext=None, closes=None)


def test_the_chip_stocks_move_since_the_close_is_added(world, monkeypatch):
    with_chips(world, monkeypatch, {"SMH": (431.2, at(2026, 12, 21, 20, 30))})          # -2.0% after hours
    v = bo.view(now=at(2026, 12, 21, 21, 0))
    assert v["chip"] == {"symbol": "SMH", "name": "chip stocks", "at_close": 440.0, "now": 431.2, "move_pct": -2.0,
                         "as_of": "2026-12-21T20:30-05:00"}
    assert v["own_from"] == "08:00"
    (s,) = v["stocks"]
    gap = 0.5 * COIN_MOVE + 0.9 * -2.0
    assert s["method"] == "model" and s["chip_ratio"] == 0.9 and s["coin_weight"] == 0.5
    assert s["ratio"] == 1.0                                            # the coin alone: what older app builds show
    assert s["coin_part"] == round(0.5 * COIN_MOVE, 2) and s["chip_part"] == -1.8
    assert s["gap_pct"] == round(gap, 2) and s["open"] == round(5.11 * (1 + gap / 100), 2) and s["gap_pct"] < 0
    band = bo.widened(2.4, 12.5)                                        # 21:00 to 9:30
    assert s["band"] == round(band, 2)
    assert s["low"] == round(5.11 * (1 + (gap - band) / 100), 2) and s["high"] == round(5.11 * (1 + (gap + band) / 100), 2)
    assert "own_price" not in s and "model_gap_pct" not in s


def test_a_stock_that_does_not_follow_the_chips_shows_no_chip_part(world, monkeypatch):
    """A chip ratio of 0 (an old saved build, or a fit on the coin alone): no "chips -0.0%"."""
    with_chips(world, monkeypatch, {"SMH": (431.2, at(2026, 12, 21, 20, 30))})          # the chips' move is known: -2.0%
    world["built"]["stocks"]["CLSK"]["fit"] = dict(FIT)                                 # chip_ratio 0.0
    v = bo.view(now=at(2026, 12, 21, 21, 0))
    (s,) = v["stocks"]
    assert v["chip"]["move_pct"] == -2.0 and s["chip_ratio"] == 0.0
    assert s["chip_part"] is None and s["coin_part"] == round(1.1 * COIN_MOVE, 2) and s["gap_pct"] == round(1.1 * COIN_MOVE, 2)


def test_the_chip_etfs_close_is_read_with_the_stocks(world, monkeypatch):
    asked = []
    index = [date(2026, 12, 18), date(2026, 12, 21)]
    monkeypatch.setattr(bo, "_daily", lambda syms, days, now_et: asked.append(list(syms)) or {
        "CLSK": pd.DataFrame({"close": [5.0, 5.11]}, index=index), "SMH": pd.DataFrame({"close": [450.0, 440.0]}, index=index)})
    v = bo.view(now=at(2026, 12, 21, 17, 10))
    assert asked == [bo.SYMBOLS + [bo.CHIP, bo.MARKET]] and v["chip"]["at_close"] == 440.0


def test_a_chip_trade_from_the_session_or_a_wild_one_is_not_used(world, monkeypatch):
    with_chips(world, monkeypatch, {"SMH": (431.2, at(2026, 12, 21, 16, 0))})           # at the close: the session's
    v = bo.view(now=at(2026, 12, 21, 17, 10))
    assert v["chip"] == {"symbol": "SMH", "name": "chip stocks", "at_close": 440.0, "now": None, "move_pct": None, "as_of": None}
    # the chips' move not known: the coin alone at its own ratio (1.0, not its 0.5 share) and its own wider range
    s = v["stocks"][0]
    assert s["gap_pct"] == round(1.0 * COIN_MOVE, 2) and s["chip_part"] is None and s["coin_part"] == round(1.0 * COIN_MOVE, 2)
    assert s["band"] == round(bo.widened(3.0, 16 + 20 / 60), 2)
    with_chips(world, monkeypatch, {"SMH": (540.0, at(2026, 12, 21, 20, 0))})           # +22.7%: a bad print
    v = bo.view(now=at(2026, 12, 21, 21, 0))
    assert v["chip"]["move_pct"] is None and v["chip"]["now"] is None and v["stocks"][0]["chip_part"] is None
    assert v["stocks"][0]["gap_pct"] == round(1.0 * COIN_MOVE, 2)
    with_chips(world, monkeypatch, {"SMH": (374.5, at(2026, 12, 21, 20, 0))})           # -14.9%: wild, but taken
    v = bo.view(now=at(2026, 12, 21, 21, 0))
    assert v["chip"]["move_pct"] == round((374.5 / 440 - 1) * 100, 2) and v["stocks"][0]["chip_part"] < -13
    # no close for the chip ETF: no move, and no price shown beside nothing
    with_chips(world, monkeypatch, {"SMH": (431.2, at(2026, 12, 21, 20, 30))}, smh_close=None)
    monkeypatch.setattr(bo, "_daily", lambda syms, days, now_et: {
        "CLSK": pd.DataFrame({"close": [5.0, 5.11]}, index=[date(2026, 12, 18), date(2026, 12, 21)])})
    v = bo.view(now=at(2026, 12, 21, 21, 0))
    assert v["chip"]["at_close"] is None and v["chip"]["move_pct"] is None and v["stocks"][0]["method"] == "model"


def test_from_8_on_the_morning_of_the_open_a_stock_is_estimated_from_its_own_price(world, monkeypatch):
    with_chips(world, monkeypatch, {"SMH": (431.2, at(2026, 12, 22, 8, 5)), "CLSK": (4.86, at(2026, 12, 22, 8, 10))})
    v = bo.view(now=at(2026, 12, 22, 8, 30))
    (s,) = v["stocks"]
    gap = (4.86 / 5.11 - 1) * 100
    band = bo.own_range(2.4, 1 + 20 / 60)                               # from that trade (8:10) to the open, not from now
    assert s["method"] == "own" and s["own_price"] == 4.86 and s["own_at"] == "2026-12-22T08:10-05:00"
    assert s["open"] == 4.86 and s["gap_pct"] == round(gap, 2) and s["band"] == round(band, 2) and s["last_close"] == 5.11
    assert s["low"] == round(5.11 * (1 + (gap - band) / 100), 2) and s["high"] == round(5.11 * (1 + (gap + band) / 100), 2)
    # what its coin and the chips say stays beside it
    assert s["model_gap_pct"] == round(0.5 * COIN_MOVE - 1.8, 2)
    assert s["coin_part"] == round(0.5 * COIN_MOVE, 2) and s["chip_part"] == -1.8
    assert band < bo.widened(2.4, 1.0) and band != bo.own_range(2.4, 1.0)


@pytest.mark.parametrize("now, trade_at, price, method", [
    (at(2026, 12, 22, 8, 0), at(2026, 12, 22, 7, 40), 4.86, "own"),          # from 8:00 exactly
    (at(2026, 12, 22, 7, 59), at(2026, 12, 22, 7, 40), 4.86, "model"),       # a minute early
    (at(2026, 12, 22, 7, 3), at(2026, 12, 22, 6, 19), 4.86, "model"),        # 7:03: the fit still (it missed less then)
    (at(2026, 12, 21, 20, 0), at(2026, 12, 21, 19, 40), 4.86, "model"),      # the evening before: after-hours prints say less
    (at(2026, 12, 22, 8, 30), at(2026, 12, 22, 7, 14), 4.86, "own"),         # within the hour before the feed's 16 minutes
    (at(2026, 12, 22, 8, 30), at(2026, 12, 22, 7, 13), 4.86, "model"),       # a minute older: stale
    (at(2026, 12, 22, 8, 30), at(2026, 12, 21, 19, 59), 4.86, "model"),      # last traded the evening before
    (at(2026, 12, 22, 8, 30), at(2026, 12, 22, 8, 10), 6.85, "own"),         # +34%
    (at(2026, 12, 22, 8, 30), at(2026, 12, 22, 8, 10), 6.95, "model"),       # +36%: a split or a bad print
    (at(2026, 12, 22, 8, 30), at(2026, 12, 22, 8, 10), 0.511, "model"),      # a tenth of the close
    (at(2026, 12, 22, 8, 30), at(2026, 12, 22, 8, 10), 3.37, "own"),         # -34%
])
def test_when_its_own_price_counts(world, monkeypatch, now, trade_at, price, method):
    with_chips(world, monkeypatch, {"CLSK": (price, trade_at)})
    (s,) = bo.view(now=now)["stocks"]
    assert s["method"] == method and ("own_price" in s) == (method == "own")
    if method == "model":                                               # no chip trade here: the coin alone
        assert s["gap_pct"] == round(1.0 * COIN_MOVE, 2) and "model_gap_pct" not in s


def test_a_weekend_morning_is_not_the_morning_of_the_open(world, monkeypatch):
    with_chips(world, monkeypatch, {"CLSK": (4.86, at(2026, 12, 20, 8, 10))})            # a Sunday print
    world["built"]["sessions"] = world["built"]["sessions"][:2]
    monkeypatch.setattr(bo, "_daily", lambda syms, days, now_et: {
        "CLSK": pd.DataFrame({"close": [5.0]}, index=[date(2026, 12, 18)])})
    v = bo.view(now=at(2026, 12, 20, 8, 30))
    assert v["next_open_at"] == "2026-12-21T09:30-05:00" and v["stocks"][0]["method"] == "model"
    # and its range is that of 25 hours to go (the coin alone here: the chip ETF has not traded since Friday's close)
    assert v["stocks"][0]["band"] == round(bo.widened(3.0, 25.0), 2)


def test_its_own_price_stands_without_a_coin_price(world, monkeypatch):
    with_chips(world, monkeypatch, {"CLSK": (4.86, at(2026, 12, 22, 8, 10))})
    monkeypatch.setattr(bo, "_coin_now", lambda: 1 / 0)
    (s,) = bo.view(now=at(2026, 12, 22, 8, 30))["stocks"]
    assert s["method"] == "own" and s["open"] == 4.86 and s["last_close"] == 5.11
    assert "model_gap_pct" not in s and "coin_part" not in s and "chip_part" not in s


def test_no_trades_outside_the_session_costs_only_the_chips_and_its_own_price(world, monkeypatch):
    with_chips(world, monkeypatch, {})
    monkeypatch.setattr(bo, "_ext_trades", lambda symbols: 1 / 0)
    v = bo.view(now=at(2026, 12, 22, 8, 30))
    (s,) = v["stocks"]
    assert v["ok"] and v["chip"]["move_pct"] is None and v["chip"]["at_close"] == 440.0
    assert s["method"] == "model" and s["chip_part"] is None and s["gap_pct"] == round(1.0 * COIN_MOVE, 2)


def test_the_range_narrows_as_the_open_nears(world):
    evening = bo.view(now=at(2026, 12, 21, 17, 10))["stocks"][0]
    morning = bo.view(now=at(2026, 12, 22, 9, 0))["stocks"][0]
    assert evening["band"] == round(bo.widened(2.4, 16 + 20 / 60), 2) and morning["band"] == round(bo.widened(2.4, 0.5), 2)
    assert morning["band"] < evening["band"] and morning["high"] - morning["low"] < evening["high"] - evening["low"]
    assert evening["range_miss"] == morning["range_miss"] == 2.4        # the fit's own, at 9:30


def test_during_the_session_what_the_fit_said_includes_the_chips(world, monkeypatch):
    with_chips(world, monkeypatch, {"SMH": (431.2, at(2026, 12, 21, 20, 30))})
    v = bo.view(now=at(2026, 12, 21, 11, 0))
    assert v["phase"] == "session" and v["chip"] is None                # nothing about the next open yet
    (s,) = v["stocks"]
    called = 0.5 * -1.48 + 0.9 * -2.0
    assert s["today"] == {"date": "2026-12-21", "coin_pct": -1.48, "btc_pct": -1.48, "chip_pct": -2.0,
                          "said_gap_pct": round(called, 2), "actual_gap_pct": -0.8, "miss": round(-0.8 - called, 2)}
    assert "gap_pct" not in s and "method" not in s
    world["built"]["stocks"]["CLSK"]["last_night_chip"] = None          # the chip ETF's gap not known that night
    (s,) = bo.view(now=at(2026, 12, 21, 11, 0))["stocks"]
    assert s["today"]["said_gap_pct"] == round(1.0 * -1.48, 2) and "chip_pct" not in s["today"]     # the coin alone


# ---- the space stocks: the market is their driver

def test_every_stock_has_one_driver_a_group_and_a_name():
    assert len(bo.SYMBOLS) == len(set(bo.SYMBOLS)) == 32
    assert bo._coins() == [bo.BTC, bo.ETH] and bo._etf_drivers() == [bo.MARKET] and bo._other_symbols() == ["SMH", "QQQ"]
    assert set(bo.GROUP_OF) == set(bo.COIN_NAMES) == set(bo.DRIVERS)
    assert {bo.GROUP_OF[bo.DRIVER_OF[s]] for s in ("CLSK", "SBET")} == {"crypto"}
    assert {bo.GROUP_OF[bo.DRIVER_OF[s]] for s in bo.DRIVERS[bo.MARKET]} == {"space"}
    assert bo.DRIVER_OF["SPCX"] == bo.DRIVER_OF["RKLB"] == "QQQ"       # SpaceX is a stock here, not the others' driver
    assert set(bo.CHIP_FOR) == set(bo.COINS) and bo.MARKET not in bo.CHIP_FOR
    assert bo.MARKET not in bo.SYMBOLS and bo.CHIP not in bo.SYMBOLS


def test_nights_for_a_stock_whose_driver_is_an_etf():
    d23, d24, d28 = date(2026, 12, 23), date(2026, 12, 24), date(2026, 12, 28)
    sessions = [(d23, at(2026, 12, 23, 9, 30), at(2026, 12, 23, 16, 0)),
                (d24, at(2026, 12, 24, 9, 30), at(2026, 12, 24, 13, 0)),
                (d28, at(2026, 12, 28, 9, 30), at(2026, 12, 28, 16, 0))]
    stock = pd.DataFrame({"open": [10.0, 10.3, 9.9], "close": [10.0, 10.4, 10.0]}, index=[d23, d24, d28])
    qqq = pd.DataFrame({"open": [600.0, 606.0, 594.0], "close": [600.0, 600.0, 599.0]}, index=[d23, d24, d28])
    n = bo.nights(sessions, None, stock, driver=qqq)                    # no coin: the ETF's own gap is its move
    assert list(n.index) == [d24, d28]
    assert n.loc[d24, "btc"] == pytest.approx(1.0) and n.loc[d28, "btc"] == pytest.approx(-1.0)
    assert n.loc[d24, "gap"] == pytest.approx(3.0) and np.isnan(n["chip"]).all()
    # a night the ETF has no bar for is left out (both nights touch the 24th)
    assert list(bo.nights(sessions, None, stock, driver=qqq.drop(index=d24)).index) == []
    assert list(bo.nights(sessions, None, stock, driver=qqq.drop(index=d28)).index) == [d24]
    assert list(bo.nights(sessions, None, stock, driver=pd.DataFrame()).index) == []
    # and with the chip ETF's bars too, both columns are there
    both = bo.nights(sessions, None, stock, qqq, driver=qqq)
    assert both.loc[d24, "chip"] == pytest.approx(1.0) and both.loc[d24, "btc"] == pytest.approx(1.0)


def market_history(ratio=1.2):
    """A year of sessions where the stock gaps `ratio` times the market ETF's own gap."""
    sessions, btc, clsk, chip = history_with_chips()
    rng = np.random.default_rng(23)
    days = list(chip.index)
    qqq_close, close, qqq, stock = 600.0, 50.0, [], []
    for d in days:
        gap = rng.normal(0, 0.8)
        qqq_open = qqq_close * (1 + gap / 100)
        qqq_close = qqq_open * (1 + rng.normal(0, 0.8) / 100)
        qqq.append({"open": qqq_open, "close": qqq_close})
        op = close * (1 + (ratio * gap + rng.normal(0, 0.3)) / 100)
        close = op * (1 + rng.normal(0, 2) / 100)
        stock.append({"open": op, "close": close})
    return sessions, btc, clsk, chip, pd.DataFrame(qqq, index=days), pd.DataFrame(stock, index=days)


def test_build_fits_the_markets_stocks_to_the_markets_own_gap(monkeypatch):
    sessions, btc, clsk, chip, qqq, rklb = market_history()
    asked = []
    monkeypatch.setattr(bo, "_sessions", lambda start, end: sessions)
    monkeypatch.setattr(bo, "_coin_bars", lambda start, end: {bo.BTC: btc})
    monkeypatch.setattr(bo, "_daily", lambda syms, days, now_et: asked.append(list(syms)) or {
        "CLSK": clsk, "RKLB": rklb, "SMH": chip, "QQQ": qqq})
    use_drivers(monkeypatch, {bo.BTC: ["CLSK"], bo.MARKET: ["RKLB"]})
    out = bo._build(at(2026, 12, 18, 17, 0))
    assert asked == [["CLSK", "RKLB", "SMH", "QQQ"]]
    s = out["stocks"]["RKLB"]
    # one driver, the market; not fitted to the chips though their bars are there
    assert s["fit"]["ratio"] == pytest.approx(1.2, abs=0.1) and s["fit"]["chip_ratio"] == 0.0 and s["last_night_chip"] is None
    assert s["fit"]["coin_ratio"] == s["fit"]["ratio"] and s["fit"]["coin_range_miss"] == s["fit"]["range_miss"]
    d18, d17 = date(2026, 12, 18), date(2026, 12, 17)
    assert s["last_night"][0] == d18
    assert s["last_night"][1] == pytest.approx((qqq.loc[d18, "open"] / qqq.loc[d17, "close"] - 1) * 100)
    assert s["last_night"][2] == pytest.approx((rklb.loc[d18, "open"] / rklb.loc[d17, "close"] - 1) * 100)
    assert s["record"]["days"] == bo.RECORD_SESSIONS and s["record"]["median_miss"] < 0.5
    # the coin's stock beside it is as before: its coin and the chips
    assert out["stocks"]["CLSK"]["fit"]["chip_ratio"] == pytest.approx(1.0, abs=0.12)
    assert out["drivers"] == {bo.BTC: ["CLSK"], bo.MARKET: ["RKLB"]}


def test_a_market_stock_without_the_markets_bars_is_left_out_and_no_coins_means_no_crypto_feed(monkeypatch):
    sessions, btc, clsk, chip, qqq, rklb = market_history()
    monkeypatch.setattr(bo, "_sessions", lambda start, end: sessions)
    monkeypatch.setattr(bo, "_coin_bars", lambda start, end: pytest.fail("no coin among the drivers: the crypto feed is not asked"))
    use_drivers(monkeypatch, {bo.MARKET: ["RKLB"]})
    monkeypatch.setattr(bo, "_daily", lambda syms, days, now_et: {"RKLB": rklb, "QQQ": qqq})
    assert set(bo._build(at(2026, 12, 18, 17, 0))["stocks"]) == {"RKLB"}
    monkeypatch.setattr(bo, "_daily", lambda syms, days, now_et: {"RKLB": rklb})          # the market's bars missing
    with pytest.raises(RuntimeError):
        bo._build(at(2026, 12, 18, 17, 0))
    assert bo._live(at(2026, 12, 18, 16, 0), at(2026, 12, 18, 17, 0)) == {}


def test_the_crypto_feed_is_asked_for_the_coins_only(monkeypatch):
    import alpaca.data.historical as hist
    seen = {}

    class Fake:
        def get_crypto_bars(self, req):
            seen["bars"] = list(req.symbol_or_symbols)
            return type("R", (), {"df": pd.DataFrame()})()

        def get_crypto_latest_trade(self, req):
            seen["trades"] = list(req.symbol_or_symbols)
            return {bo.BTC: type("T", (), {"price": 45000.0})()}

    monkeypatch.setattr(hist, "CryptoHistoricalDataClient", Fake)
    out = bo._coin_bars(at(2026, 12, 18, 15, 0), at(2026, 12, 18, 17, 0))
    assert seen["bars"] == [bo.BTC, bo.ETH] and set(out) == {bo.BTC, bo.ETH}          # the market is not a coin
    assert bo._coin_now() == {bo.BTC: 45000.0, bo.ETH: None} and seen["trades"] == [bo.BTC, bo.ETH]


def with_space(world, monkeypatch, trades, qqq_close=600.0):
    """RKLB beside CLSK: fitted to the market alone (1.2 x QQQ), with the market's close in the daily bars."""
    fit = {**FIT, "ratio": 1.2, "coin_ratio": 1.2, "coin_range_miss": 2.4}
    world["built"]["stocks"]["RKLB"] = {"fit": fit, "record": RECORD, "fit_before_last": fit,
                                        "last_night": (date(2026, 12, 21), -0.5, -1.3), "last_night_chip": None}
    index = [date(2026, 12, 18), date(2026, 12, 21), date(2026, 12, 22)]       # 12-22: a partial pre-market bar
    closes = {"CLSK": [5.0, 5.11, 9.99], "RKLB": [55.0, 56.0, 99.0], "SMH": [450.0, 440.0, 999.0]}
    if qqq_close is not None:
        closes["QQQ"] = [660.0, qqq_close, 999.0]
    monkeypatch.setattr(bo, "_daily", lambda syms, days, now_et: {s: pd.DataFrame({"close": c}, index=index) for s, c in closes.items()})
    monkeypatch.setattr(bo, "_ext_trades", lambda symbols: trades)
    bo._cache.update(ext=None, closes=None)


def test_a_space_stock_is_estimated_from_the_markets_move(world, monkeypatch):
    with_space(world, monkeypatch, {"QQQ": (597.0, at(2026, 12, 21, 20, 30)), "SMH": (431.2, at(2026, 12, 21, 20, 30))})
    v = bo.view(now=at(2026, 12, 21, 21, 0))
    assert v["markets"] == {"QQQ": {"symbol": "QQQ", "name": "the Nasdaq 100", "at_close": 600.0, "now": 597.0,
                                    "move_pct": -0.5, "as_of": "2026-12-21T20:30-05:00"}}
    assert set(v["coins"]) == {bo.BTC, bo.ETH}                          # the coins only, as older app builds read them
    clsk, rklb = v["stocks"]
    assert (clsk["symbol"], clsk["group"], clsk["driver"]) == ("CLSK", "crypto", bo.BTC)
    assert (rklb["symbol"], rklb["group"], rklb["driver"], rklb["driver_name"]) == ("RKLB", "space", "QQQ", "the Nasdaq 100")
    assert rklb["method"] == "model" and rklb["gap_pct"] == -0.6 and rklb["open"] == round(56.0 * (1 - 0.6 / 100), 2)
    assert rklb["coin_part"] == -0.6 and rklb["chip_part"] is None and rklb["chip_ratio"] == 0.0 and rklb["ratio"] == 1.2
    # its range widens far less with the hours left than a coin's stock's
    band = bo.widened(2.4, 12.5, 0.02)
    assert rklb["band"] == round(band, 2) == round(2.4 * (1 + 0.02 * 12.5) ** 0.5, 2) and band < bo.widened(2.4, 12.5)
    assert rklb["low"] == round(56.0 * (1 + (-0.6 - band) / 100), 2) and rklb["high"] == round(56.0 * (1 + (-0.6 + band) / 100), 2)
    # the coin's stock is untouched by the market's move, and the market's stock by the coin's and the chips'
    assert clsk["gap_pct"] == round(1.1 * COIN_MOVE, 2) and clsk["band"] == round(bo.widened(2.4, 12.5), 2)


def test_no_estimate_for_a_space_stock_until_the_market_has_traded_since_the_close(world, monkeypatch):
    with_space(world, monkeypatch, {"QQQ": (597.0, at(2026, 12, 21, 16, 0))})            # at the close: the session's
    v = bo.view(now=at(2026, 12, 21, 16, 30))
    clsk, rklb = v["stocks"]
    assert v["markets"]["QQQ"] == {"symbol": "QQQ", "name": "the Nasdaq 100", "at_close": 600.0, "now": None,
                                   "move_pct": None, "as_of": None}
    assert "gap_pct" not in rklb and "method" not in rklb and "last_close" not in rklb
    assert clsk["method"] == "model"                                    # bitcoin trades on: its stocks have theirs
    with_space(world, monkeypatch, {"QQQ": (700.0, at(2026, 12, 21, 20, 0))})            # +16.7%: a bad print
    v = bo.view(now=at(2026, 12, 21, 21, 0))
    assert v["markets"]["QQQ"]["move_pct"] is None and "gap_pct" not in v["stocks"][1]
    with_space(world, monkeypatch, {"QQQ": (597.0, at(2026, 12, 21, 20, 30))}, qqq_close=None)   # no close for the market
    v = bo.view(now=at(2026, 12, 21, 21, 0))
    assert v["markets"]["QQQ"]["at_close"] is None and "gap_pct" not in v["stocks"][1]


def test_a_space_stock_too_is_estimated_from_its_own_last_trade_from_8(world, monkeypatch):
    with_space(world, monkeypatch, {"QQQ": (597.0, at(2026, 12, 22, 8, 12)), "RKLB": (55.2, at(2026, 12, 22, 8, 10))})
    v = bo.view(now=at(2026, 12, 22, 8, 30))
    rklb = v["stocks"][1]
    gap = (55.2 / 56.0 - 1) * 100
    band = bo.own_range(2.4, 1 + 20 / 60)
    assert rklb["method"] == "own" and rklb["open"] == 55.2 and rklb["gap_pct"] == round(gap, 2) and rklb["band"] == round(band, 2)
    assert rklb["model_gap_pct"] == -0.6 and rklb["own_at"] == "2026-12-22T08:10-05:00"
    v = bo.view(now=at(2026, 12, 22, 7, 59))                            # a minute before 8: the market's move still
    assert v["stocks"][1]["method"] == "model" and v["stocks"][1]["gap_pct"] == -0.6
    # even without the market's move, its own trade stands
    with_space(world, monkeypatch, {"RKLB": (55.2, at(2026, 12, 22, 8, 10))})
    rklb = bo.view(now=at(2026, 12, 22, 8, 30))["stocks"][1]
    assert rklb["method"] == "own" and "model_gap_pct" not in rklb and "coin_part" not in rklb


def test_the_view_does_not_raise_without_a_coin_among_the_drivers(world, monkeypatch):
    with_space(world, monkeypatch, {"QQQ": (597.0, at(2026, 12, 21, 20, 30))})
    use_drivers(monkeypatch, {bo.MARKET: ["RKLB"]})
    monkeypatch.setattr(bo, "_coin_bars", lambda start, end: pytest.fail("the crypto feed is not asked"))
    v = bo.view(now=at(2026, 12, 21, 21, 0))
    assert v["ok"] and v["coins"] == {} and v["btc"] == {"at_close": None, "now": None, "move_pct": None}
    (rklb,) = v["stocks"]
    assert rklb["gap_pct"] == -0.6 and rklb["group"] == "space"
    assert "Nasdaq" not in v["note"] and "QQQ" in v["note"]


def test_during_the_session_a_space_stock_shows_what_the_market_said(world, monkeypatch):
    with_space(world, monkeypatch, {"QQQ": (597.0, at(2026, 12, 21, 20, 30))})
    v = bo.view(now=at(2026, 12, 21, 11, 0))
    assert v["phase"] == "session" and v["markets"] == {} and v["chip"] is None
    rklb = v["stocks"][1]
    assert rklb["group"] == "space"
    assert rklb["today"] == {"date": "2026-12-21", "coin_pct": -0.5, "btc_pct": -0.5, "said_gap_pct": -0.6,
                             "actual_gap_pct": -1.3, "miss": -0.7}
    assert "gap_pct" not in rklb


def test_route(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.api.routes import router
    monkeypatch.setattr(bo, "view", lambda: {"ok": True, "stocks": []})
    app = FastAPI()
    app.include_router(router)
    assert TestClient(app).get("/btc-open").json() == {"ok": True, "stocks": []}
