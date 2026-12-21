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


@pytest.fixture(autouse=True)
def fresh_cache(monkeypatch):
    monkeypatch.setattr(bo, "_cache", {"fits": None, "expires": 0.0, "stage": None, "failed_at": 0.0,
                                       "closes": None, "closes_at": 0.0, "live": None, "live_at": 0.0})
    monkeypatch.setattr(bo, "_lock", threading.Lock())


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
    monkeypatch.setattr(bo, "_btc_bars", lambda start, end: btc)
    stopped = stock[stock.index <= date(2026, 9, 1)]                   # like BITF's bars, which ended in April 2026
    monkeypatch.setattr(bo, "_daily", lambda syms, days, now_et: {"CLSK": stock, "BITF": stopped})
    monkeypatch.setattr(bo, "SYMBOLS", ["CLSK", "BITF"])
    out = bo._build(at(2026, 12, 18, 17, 0))
    assert set(out["stocks"]) == {"CLSK"}
    s = out["stocks"]["CLSK"]
    assert s["fit"]["ratio"] == pytest.approx(1.1, abs=0.05) and s["record"]["days"] == bo.RECORD_SESSIONS
    assert s["last_night"][0] == date(2026, 12, 18) and 80 <= s["record"]["inside_pct"] <= 98


def test_build_fails_rather_than_cache_an_empty_table(monkeypatch):
    sessions, btc, stock = history()
    monkeypatch.setattr(bo, "_sessions", lambda start, end: sessions)
    monkeypatch.setattr(bo, "_btc_bars", lambda start, end: btc.iloc[:0])          # bitcoin bars came back empty
    monkeypatch.setattr(bo, "_daily", lambda syms, days, now_et: {"CLSK": stock})
    with pytest.raises(RuntimeError):
        bo._build(at(2026, 12, 18, 17, 0))


def test_the_stage(monkeypatch):
    from src.scanner import overnight_picks
    monkeypatch.setattr(overnight_picks, "session_info", lambda d: {"trading": d != date(2026, 12, 25)})
    assert bo._stage(at(2026, 12, 21, 9, 49)) == (date(2026, 12, 21), False)
    assert bo._stage(at(2026, 12, 21, 9, 50)) == (date(2026, 12, 21), True)
    assert bo._stage(at(2026, 12, 25, 12, 0)) == (date(2026, 12, 25), False)        # a holiday: no rebuild
    monkeypatch.setattr(overnight_picks, "session_info", lambda d: 1 / 0)
    assert bo._stage(at(2026, 12, 26, 12, 0)) == (date(2026, 12, 26), False)        # no calendar: Saturday by the weekday
    assert bo._stage(at(2026, 12, 28, 12, 0)) == (date(2026, 12, 28), True)


# ---- building once, retrying, backing off

@pytest.fixture
def builds(monkeypatch):
    from src import heavy
    monkeypatch.setattr(bo, "_stage", lambda now: (now.date(), now.time() >= bo.OPEN_IN_DATA))
    st = {"n": 0, "tries": 0, "today": True, "fail": False, "busy": False}

    def run(name, wait, fn, now_et):
        st["tries"] += 1
        if st["busy"]:
            raise heavy.Busy("x")
        if st["fail"]:
            raise RuntimeError("alpaca down")
        st["n"] += 1
        today, before = now_et.date(), now_et.date() - timedelta(days=1)
        # st["today"]: True, every stock's open is in; "some", only CLSK's; False, none
        clsk = today if st["today"] else before
        mara = today if st["today"] is True else before
        return {"n": st["n"], "stocks": {"CLSK": {"last_night": (clsk, 1.0, 1.1)}, "MARA": {"last_night": (mara, 1.0, 1.0)}},
                "sessions": []}

    monkeypatch.setattr(heavy, "try_run", run)
    return st


def test_fits_are_built_once_a_day_and_again_once_the_open_is_in(builds):
    assert bo._fits(at(2026, 12, 21, 8, 0))["n"] == 1
    assert bo._cache["expires"] > time.time() + bo.FIT_CACHE_SECONDS - 60          # kept for hours
    assert bo._fits(at(2026, 12, 21, 9, 49))["n"] == 1                              # same stage
    assert bo._fits(at(2026, 12, 21, 9, 50))["n"] == 2                              # today's open now in the data
    assert bo._fits(at(2026, 12, 21, 17, 0))["n"] == 2
    assert bo._fits(at(2026, 12, 22, 8, 0))["n"] == 3                               # a new day


def test_a_build_after_the_open_without_todays_open_is_tried_again_soon(builds):
    builds["today"] = False                                     # the delayed bar is not there yet
    assert bo._fits(at(2026, 12, 21, 9, 52))["n"] == 1
    assert bo._cache["expires"] <= time.time() + bo.OPEN_RETRY_SECONDS
    assert bo._fits(at(2026, 12, 21, 9, 53))["n"] == 1
    bo._cache["expires"] = time.time() - 1                      # five minutes on
    builds["today"] = "some"                                    # CLSK's open is in, MARA's not yet
    assert bo._fits(at(2026, 12, 21, 9, 57))["n"] == 2
    assert bo._cache["expires"] <= time.time() + bo.OPEN_RETRY_SECONDS
    bo._cache["expires"] = time.time() - 1
    builds["today"] = True
    assert bo._fits(at(2026, 12, 21, 10, 2))["n"] == 3
    assert bo._cache["expires"] > time.time() + bo.FIT_CACHE_SECONDS - 60


def test_the_retries_for_a_missing_open_stop_at_1030(builds):
    """A stock halted at the open would otherwise set off a build every
    five minutes all session."""
    builds["today"] = "some"
    assert bo._fits(at(2026, 12, 21, 10, 29))["n"] == 1
    assert bo._cache["expires"] <= time.time() + bo.OPEN_RETRY_SECONDS
    bo._cache["expires"] = time.time() - 1
    assert bo._fits(at(2026, 12, 21, 10, 30))["n"] == 2
    assert bo._cache["expires"] > time.time() + bo.FIT_CACHE_SECONDS - 60
    assert bo._fits(at(2026, 12, 21, 14, 0))["n"] == 2


def test_a_failure_backs_off_and_serves_the_days_earlier_build(builds):
    builds["fail"] = True
    with pytest.raises(RuntimeError):
        bo._fits(at(2026, 12, 21, 8, 0))
    with pytest.raises(RuntimeError):
        bo._fits(at(2026, 12, 21, 8, 1))
    assert builds["tries"] == 1                                 # no new build inside the back-off
    bo._cache["failed_at"] -= bo.FAILURE_BACKOFF_SECONDS
    builds["fail"] = False
    assert bo._fits(at(2026, 12, 21, 8, 3))["n"] == 1
    builds["fail"] = True
    assert bo._fits(at(2026, 12, 21, 9, 55))["n"] == 1          # the morning's build, not an error
    assert bo._fits(at(2026, 12, 21, 9, 56))["n"] == 1 and builds["tries"] == 3


def test_busy_serves_the_days_earlier_build_without_waiting(builds, monkeypatch):
    from src import heavy
    builds["busy"] = True
    with pytest.raises(heavy.Busy):
        bo._fits(at(2026, 12, 21, 8, 0))                        # nothing to show yet
    builds["busy"] = False
    assert bo._fits(at(2026, 12, 21, 8, 1))["n"] == 1
    builds["busy"] = True
    assert bo._fits(at(2026, 12, 21, 9, 55))["n"] == 1
    monkeypatch.setattr(bo, "USER_WAIT_SECONDS", 5)
    bo._lock.acquire()                                          # another request is building
    try:
        t0 = time.monotonic()
        assert bo._fits(at(2026, 12, 21, 9, 56))["n"] == 1 and time.monotonic() - t0 < 1
        monkeypatch.setattr(bo, "USER_WAIT_SECONDS", 0.01)
        with pytest.raises(heavy.Busy):
            bo._fits(at(2026, 12, 22, 8, 0))                    # yesterday's build is not served
    finally:
        bo._lock.release()


# ---- the view

FIT = {"ratio": 1.1, "typical_miss": 1.2, "range_miss": 2.4, "corr": 0.71, "big_same_pct": 96.0, "big_n": 76, "n": 250}
RECORD = {"days": 60, "median_miss": 1.55, "inside_pct": 80.0, "moved_days": 39, "same_direction_pct": 95.0}


def built(last_night=(date(2026, 12, 21), -1.48, -0.8)):
    sessions = [(date(2026, 12, 18), at(2026, 12, 18, 9, 30), at(2026, 12, 18, 16, 0)),
                (date(2026, 12, 21), at(2026, 12, 21, 9, 30), at(2026, 12, 21, 16, 0)),
                (date(2026, 12, 22), at(2026, 12, 22, 9, 30), at(2026, 12, 22, 16, 0))]
    return {"stocks": {"CLSK": {"fit": FIT, "record": RECORD, "last_night": last_night, "fit_before_last": FIT}},
            "sessions": sessions}


@pytest.fixture
def world(monkeypatch):
    st = {"built": built(), "daily_calls": 0, "btc_calls": 0}
    monkeypatch.setattr(bo, "_fits", lambda now_et: st["built"])
    monkeypatch.setattr(bo, "_btc_bars", lambda start, end: bars({at(2026, 12, 18, 16, 0): (45537.0, 45500.0),
                                                                  at(2026, 12, 21, 16, 0): (44655.9, 44700.0)}))

    def btc_now():
        st["btc_calls"] += 1
        return 44850.88

    def daily(syms, days, now_et):
        st["daily_calls"] += 1
        return {"CLSK": pd.DataFrame({"close": [5.0, 5.11, 9.99]},          # 12-22: a partial pre-market bar
                                     index=[date(2026, 12, 18), date(2026, 12, 21), date(2026, 12, 22)])}

    monkeypatch.setattr(bo, "_btc_now", btc_now)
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
    assert s["today"] == {"date": "2026-12-21", "btc_pct": -1.48, "said_gap_pct": round(1.1 * -1.48, 2),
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
    monkeypatch.setattr(bo, "_btc_now", lambda: 1 / 0)
    v = bo.view(now=at(2026, 12, 21, 17, 0))
    assert v["ok"] and v["btc"]["move_pct"] is None and "gap_pct" not in v["stocks"][0]   # no live price, no estimate


def test_no_bitcoin_price_at_the_close_means_no_estimate(world, monkeypatch):
    monkeypatch.setattr(bo, "_btc_bars", lambda start, end: bars({}))
    v = bo.view(now=at(2026, 12, 21, 17, 10))
    assert v["ok"] and v["btc"]["at_close"] is None and v["btc"]["move_pct"] is None
    assert "gap_pct" not in v["stocks"][0]


def test_route(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.api.routes import router
    monkeypatch.setattr(bo, "view", lambda: {"ok": True, "stocks": []})
    app = FastAPI()
    app.include_router(router)
    assert TestClient(app).get("/btc-open").json() == {"ok": True, "stocks": []}
