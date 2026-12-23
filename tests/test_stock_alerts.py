"""CLSK's 5%/10% alerts (src/scanner/stock_alerts.py). No network, no Telegram, no real Redis."""

import threading
from datetime import date, datetime, time as dtime

import pandas as pd
import pytest

from src.scanner import stock_alerts as sa
from src.scanner.intraday_movers import ET


def at(y, m, d, hh, mm):
    return datetime(y, m, d, hh, mm, tzinfo=ET)


class FakeRedis:
    def __init__(self):
        self.data, self.ex, self.get_errors, self.sets = {}, {}, 0, 0

    def get(self, key):
        if self.get_errors:
            self.get_errors -= 1
            raise ConnectionError("upstash unreachable")
        return self.data.get(key)

    def set(self, key, value, ex=None):
        self.sets += 1
        self.data[key], self.ex[key] = value, ex


@pytest.fixture(autouse=True)
def env(monkeypatch):
    """Fresh memory, a dict for Redis, sends captured, a stand-in calendar
    (Christmas Day closed, Christmas Eve closing at 13:00)."""
    from src.data import redis_store
    monkeypatch.setattr(sa, "_mem", {"sent": None, "sent_read": False, "sent_failed_at": 0.0, "prev_close": {}, "wild": {}})
    monkeypatch.setattr(sa, "_lock", threading.Lock())
    fake = FakeRedis()
    monkeypatch.setattr(redis_store, "_get_redis", lambda: fake)
    st = {"redis": fake, "bodies": [], "send_ok": True}
    monkeypatch.setattr(sa, "_send", lambda body: st["bodies"].append(body) or st["send_ok"])
    monkeypatch.setattr(sa, "_session", lambda d: {"trading": d.weekday() < 5 and d != date(2026, 12, 25),
                                                   "close": dtime(13, 0) if d == date(2026, 12, 24) else dtime(16, 0)})
    monkeypatch.setattr(sa, "_gap_view", lambda now_et: {"ok": False})
    monkeypatch.setattr(sa, "_live_prices", lambda syms: {})
    monkeypatch.setattr(sa, "_wild_daily", lambda sym, now_et: None)
    return st


# ---- levels

def test_levels():
    assert sa.level_reached(4.99) is None and sa.level_reached(-4.99) is None
    assert sa.level_reached(5.0) == 5.0 and sa.level_reached(-7.2) == 5.0
    assert sa.level_reached(10.0) == 10.0 and sa.level_reached(-12.0) == 10.0


# ---- the bitcoin gap

def view(gap, phase="before_open", symbol="CLSK", last_close="2026-12-21T16:00-05:00", next_open="2026-12-22T09:30-05:00"):
    close = 5.11
    return {"ok": True, "phase": phase, "last_close_at": last_close, "next_open_at": next_open,
            "coins": {"BTC/USD": {"name": "bitcoin", "move_pct": round(gap / 1.1, 2)}},
            "stocks": [{"symbol": symbol, "driver": "BTC/USD", "driver_name": "bitcoin", "gap_pct": gap,
                        "last_close": close, "open": round(close * (1 + gap / 100), 2),
                        "low": round(close * (1 + (gap - 3.2) / 100), 2), "high": round(close * (1 + (gap + 3.2) / 100), 2),
                        "big_same_pct": 96.0, "big_n": 76,
                        "record": {"days": 60, "median_miss": 0.9, "inside_pct": 93.0, "moved_days": 46,
                                   "same_direction_pct": 98.0}}]}


def test_the_gap_alert_window_runs_from_30_minutes_after_the_close_to_5_before_the_open():
    assert sa.gap_alerts(view(5.3), at(2026, 12, 21, 16, 29)) == []        # closing prices not final yet
    assert len(sa.gap_alerts(view(5.3), at(2026, 12, 21, 16, 30))) == 1
    assert len(sa.gap_alerts(view(5.3), at(2026, 12, 22, 9, 25))) == 1
    assert sa.gap_alerts(view(5.3), at(2026, 12, 22, 9, 26)) == []
    assert sa.gap_alerts(view(5.3, phase="session"), at(2026, 12, 21, 18, 0)) == []
    assert sa.gap_alerts({**view(5.3), "ok": False}, at(2026, 12, 21, 18, 0)) == []
    assert sa.gap_alerts(view(4.9), at(2026, 12, 21, 18, 0)) == []
    assert sa.gap_alerts(view(8.0, symbol="MARA"), at(2026, 12, 21, 18, 0)) == []     # only the listed stocks
    no_gap = view(5.3)
    no_gap["stocks"][0]["gap_pct"] = None
    assert sa.gap_alerts(no_gap, at(2026, 12, 21, 18, 0)) == []


def test_the_gap_alert_says_what_bitcoin_points_to_and_its_record():
    (a,) = sa.gap_alerts(view(5.3), at(2026, 12, 21, 18, 0))
    assert a["key"] == "gap:CLSK:2026-12-22:up:5" and a["keys"] == ["gap:CLSK:2026-12-22:up:5"]
    # the record quoted is the walk-forward one (98% of 46), not the fit's own nights (96% of 76)
    assert a["body"] == ("CLSK: bitcoin +4.82% since the close points to a +5.3% open, about $5.38 (range $5.22 to $5.54), "
                         "from $5.11. Over the last 60 sessions, when the estimate at 9:30 called 1%+, CLSK opened that "
                         "way 98% of 46 times. An estimate from past nights, not a promise.")
    bare = view(5.3)
    bare["stocks"][0]["record"] = {"days": 0}                           # no record yet: nothing quoted
    (c,) = sa.gap_alerts(bare, at(2026, 12, 21, 18, 0))
    assert c["body"] == ("CLSK: bitcoin +4.82% since the close points to a +5.3% open, about $5.38 (range $5.22 to $5.54), "
                         "from $5.11. An estimate from past nights, not a promise.")
    (b,) = sa.gap_alerts(view(-10.4), at(2026, 12, 21, 18, 0))
    assert b["keys"] == ["gap:CLSK:2026-12-22:down:5", "gap:CLSK:2026-12-22:down:10"]
    assert b["body"].startswith("CLSK: bitcoin -9.45% since the close points to a -10.4% open")


def test_the_gap_alert_names_the_chip_stocks_when_they_count():
    v = view(-5.3)
    v["chip"] = {"symbol": "SMH", "name": "chip stocks", "move_pct": -3.42}
    v["stocks"][0].update(chip_ratio=0.92, method="model")
    (a,) = sa.gap_alerts(v, at(2026, 12, 21, 18, 0))
    assert a["body"] == ("CLSK: bitcoin -4.82% and chip stocks -3.42% since the close point to a -5.3% open, about $4.84 "
                         "(range $4.68 to $5.00), from $5.11. Over the last 60 sessions, when the estimate at 9:30 called "
                         "1%+, CLSK opened that way 98% of 46 times. An estimate from past nights, not a promise.")
    v["chip"]["move_pct"] = None                                       # not traded since the close yet
    (b,) = sa.gap_alerts(v, at(2026, 12, 21, 18, 0))
    assert b["body"].startswith("CLSK: bitcoin -4.82% since the close points to a -5.3% open")
    v["chip"]["move_pct"] = -3.42
    v["stocks"][0]["chip_ratio"] = 0.0                                 # a stock that follows its coin alone
    (c,) = sa.gap_alerts(v, at(2026, 12, 21, 18, 0))
    assert c["body"].startswith("CLSK: bitcoin -4.82% since the close points to a -5.3% open")
    del v["chip"]                                                      # a view from before the chip stocks
    v["stocks"][0]["chip_ratio"] = 0.92
    (d,) = sa.gap_alerts(v, at(2026, 12, 21, 18, 0))
    assert d["body"].startswith("CLSK: bitcoin -4.82% since the close points to a -5.3% open")


def test_a_gap_alert_on_a_space_stock_would_name_the_markets_move(monkeypatch):
    """Not alerted on today (SYMBOLS is CLSK), but a stock whose driver is the
    market reads the market's move, which the view sends apart from the coins."""
    monkeypatch.setattr(sa, "SYMBOLS", ["CLSK", "RKLB"])
    v = view(-5.3, symbol="RKLB")
    v["stocks"][0].update(driver="QQQ", driver_name="the Nasdaq 100", chip_ratio=0.0, method="model")
    v["markets"] = {"QQQ": {"symbol": "QQQ", "name": "the Nasdaq 100", "move_pct": -2.74}}
    (a,) = sa.gap_alerts(v, at(2026, 12, 21, 18, 0))
    assert a["key"] == "gap:RKLB:2026-12-22:down:5"
    assert a["body"].startswith("RKLB: the Nasdaq 100 -2.74% since the close points to a -5.3% open, about $4.84")
    del v["markets"]                                                   # a view from before the market: no number, no crash
    (b,) = sa.gap_alerts(v, at(2026, 12, 21, 18, 0))
    assert b["body"].startswith("RKLB: the Nasdaq 100's move since the close points to a -5.3% open")


def test_the_gap_alert_from_the_stocks_own_price_says_so():
    v = view(-5.3)
    v["stocks"][0].update(method="own", own_price=4.84, own_at="2026-12-22T08:45-05:00", model_gap_pct=-4.1, chip_ratio=0.92)
    (a,) = sa.gap_alerts(v, at(2026, 12, 22, 9, 0))
    assert a["key"] == "gap:CLSK:2026-12-22:down:5"
    # the trade's own time is given: it can be up to an hour older than the feed's 15 minutes
    assert a["body"] == ("CLSK last traded at $4.84 before the open, at 08:45 New York time: -5.3% from $5.11 "
                         "(range $4.68 to $5.00). Its coin and the chip stocks point to -4.1%. "
                         "Its own last trade, not a promise.")
    del v["stocks"][0]["model_gap_pct"], v["stocks"][0]["own_at"]       # no coin price, no time
    (b,) = sa.gap_alerts(v, at(2026, 12, 22, 9, 0))
    assert b["body"] == ("CLSK last traded at $4.84 before the open: -5.3% from $5.11 (range $4.68 to $5.00). "
                         "Its own last trade, not a promise.")


def test_each_gap_level_is_sent_once_a_night_and_each_way(env, monkeypatch):
    gap = {"v": view(5.3)}
    monkeypatch.setattr(sa, "_gap_view", lambda now_et: gap["v"])
    assert sa.tick(at(2026, 12, 21, 18, 0)) == ["gap:CLSK:2026-12-22:up:5"]
    assert sa.tick(at(2026, 12, 21, 18, 5)) == []
    gap["v"] = view(10.6)
    assert sa.tick(at(2026, 12, 21, 23, 0)) == ["gap:CLSK:2026-12-22:up:10"]
    gap["v"] = view(11.0)
    assert sa.tick(at(2026, 12, 22, 7, 0)) == []
    gap["v"] = view(-5.2)                                                    # bitcoin turned round
    assert sa.tick(at(2026, 12, 22, 8, 0)) == ["gap:CLSK:2026-12-22:down:5"]
    # the next night: straight to 10%, then back to 6%: one alert
    gap["v"] = view(10.4, last_close="2026-12-22T16:00-05:00", next_open="2026-12-23T09:30-05:00")
    assert sa.tick(at(2026, 12, 22, 18, 0)) == ["gap:CLSK:2026-12-23:up:10"]
    gap["v"] = view(6.0, last_close="2026-12-22T16:00-05:00", next_open="2026-12-23T09:30-05:00")
    assert sa.tick(at(2026, 12, 22, 19, 0)) == []
    assert len(env["bodies"]) == 4


def test_no_gap_check_during_the_session(monkeypatch):
    calls = []
    monkeypatch.setattr(sa, "_gap_view", lambda now_et: calls.append(now_et) or view(6.0))
    sa.tick(at(2026, 12, 21, 11, 0))
    assert calls == []
    sa.tick(at(2026, 12, 21, 16, 40))
    assert len(calls) == 1


# ---- the wild-days heads-up

def daily_bars(ranges, start="2024-01-01", extra_today=None):
    """Daily bars with the given high-to-low swings (%), one per business day."""
    days = [d.date() for d in pd.bdate_range(start, periods=len(ranges))]
    df = pd.DataFrame({"low": 100.0, "high": [100 * (1 + r / 100) for r in ranges], "close": 100.0}, index=days)
    if extra_today is not None:
        df.loc[extra_today] = {"low": 100.0, "high": 150.0, "close": 100.0}     # today's partial bar: left out
    return df


def blocks(n_blocks, end_wild_days=None):
    """Ten 12% days then ten 4% days, repeated; optionally ending inside a wild block."""
    r = ([12.0] * 10 + [4.0] * 10) * n_blocks
    return r + [12.0] * end_wild_days if end_wild_days else r


def test_wild_stats_measure_what_followed_wild_stretches():
    """Per block: days 5 to 10 of the wild run follow a stretch averaging 10%+
    (day 5's is 10.4%), all wild, and so do the first two calm days, not wild:
    6 of 8, against 10 of 20 on any day."""
    rng = blocks(30)
    d = daily_bars(rng)
    today = (pd.Timestamp(d.index[-1]) + pd.offsets.BDay(1)).date()
    s = sa.wild_stats(daily_bars(rng, extra_today=today), today)
    assert s["n_base"] == 500 and s["n_after"] == 25 * 8
    assert s["p_after"] == pytest.approx(75.0) and s["p_base"] == pytest.approx(50.0)
    assert s["avg"] == pytest.approx(4.0)                                    # the last 5 days were calm
    assert sa.wild_alert("CLSK", s, today) is None


def test_the_heads_up_when_the_last_five_days_were_wild():
    rng = blocks(30, end_wild_days=10)
    d = daily_bars(rng)
    today = (pd.Timestamp(d.index[-1]) + pd.offsets.BDay(1)).date()
    s = sa.wild_stats(d, today)
    assert s["avg"] == pytest.approx(12.0)
    a = sa.wild_alert("CLSK", s, today)
    assert a["key"] == f"wild:CLSK:{today.isoformat()}"
    assert a["body"] == (f"CLSK heads-up: its last 5 sessions averaged a 12.0% high-to-low range. After stretches like "
                         f"that, a 10%+ swing day followed {s['p_after']:.0f}% of the time ({s['n_after']} days in the last "
                         f"500 sessions), against {s['p_base']:.0f}% on any day. It says nothing about which way.")
    # odds no better than an ordinary day's: no heads-up
    assert sa.wild_alert("CLSK", {**s, "p_after": s["p_base"]}, today) is None
    assert sa.wild_stats(d.iloc[:30], today) is None                         # too little history
    assert sa.wild_stats(d.iloc[:3], today) is None


def test_a_calm_morning_fetches_the_bars_once(env, monkeypatch):
    d = daily_bars(blocks(30))                                               # last 5 days calm
    fetches = []
    monkeypatch.setattr(sa, "_wild_daily", lambda sym, now_et: fetches.append(now_et) or d)
    today = (pd.Timestamp(d.index[-1]) + pd.offsets.BDay(1)).date()
    y, m, dd = today.year, today.month, today.day
    for hh, mm in ((8, 30), (8, 35), (9, 0), (10, 25)):
        assert sa.tick(at(y, m, dd, hh, mm)) == []
    assert len(fetches) == 1


def test_the_heads_up_goes_once_on_trading_mornings(env, monkeypatch):
    rng = blocks(30, end_wild_days=10)
    d = daily_bars(rng, start="2024-09-02")
    fetches = []
    monkeypatch.setattr(sa, "_wild_daily", lambda sym, now_et: fetches.append(now_et) or d)
    today = (pd.Timestamp(d.index[-1]) + pd.offsets.BDay(1)).date()
    y, m, dd = today.year, today.month, today.day
    assert sa.tick(at(y, m, dd, 8, 29)) == [] and fetches == []
    assert sa.tick(at(y, m, dd, 8, 30)) == [f"wild:CLSK:{today.isoformat()}"]
    assert sa.tick(at(y, m, dd, 9, 0)) == [] and len(fetches) == 1        # not fetched again once sent
    assert sa.tick(at(y, m, dd, 10, 30)) == []
    assert sa.tick(at(2026, 12, 25, 9, 0)) == [] and len(fetches) == 1    # Christmas Day


# ---- the live move

@pytest.fixture
def live(monkeypatch):
    from src.scanner import btc_open
    st = {"price": None, "daily_calls": 0}
    monkeypatch.setattr(sa, "_live_prices", lambda syms: {"CLSK": st["price"]} if st["price"] else {})

    def daily(syms, days, now_et):
        st["daily_calls"] += 1
        return {"CLSK": pd.DataFrame({"close": [5.0, 5.11, 9.99]},             # 12-21: today's partial bar
                                     index=[date(2026, 12, 18), date(2026, 12, 19), date(2026, 12, 21)])}

    monkeypatch.setattr(btc_open, "_daily", daily)
    return st


def test_the_live_move_from_the_previous_close(env, live):
    live["price"] = 5.39                                                     # +5.5% from 5.11
    assert sa.tick(at(2026, 12, 21, 10, 42)) == ["move:CLSK:2026-12-21:up:5"]
    assert env["bodies"][-1] == "CLSK +5.48% today at $5.39 (previous close $5.11), 10:42 ET. A move that happened, not a forecast."
    assert sa.tick(at(2026, 12, 21, 10, 47)) == []
    live["price"] = 5.65                                                     # +10.6%
    assert sa.tick(at(2026, 12, 21, 11, 0)) == ["move:CLSK:2026-12-21:up:10"]
    live["price"] = 4.80                                                     # -6.1%
    assert sa.tick(at(2026, 12, 21, 14, 0)) == ["move:CLSK:2026-12-21:down:5"]
    live["price"] = 5.2
    assert sa.tick(at(2026, 12, 21, 15, 0)) == []
    assert live["daily_calls"] == 1                                         # the previous close is kept for the day


def test_the_live_move_only_in_the_session(env, live):
    live["price"] = 5.6
    assert sa.tick(at(2026, 12, 21, 9, 29)) == []
    assert sa.tick(at(2026, 12, 21, 16, 0)) == []
    assert sa.tick(at(2026, 12, 24, 13, 30)) == []                          # Christmas Eve closed at 13:00
    assert sa.tick(at(2026, 12, 21, 9, 30)) == ["move:CLSK:2026-12-21:up:5"]


def test_no_live_price_or_close_no_alert():
    assert sa.move_alert("CLSK", None, 5.11, date(2026, 12, 21), at(2026, 12, 21, 11, 0)) is None
    assert sa.move_alert("CLSK", 5.6, None, date(2026, 12, 21), at(2026, 12, 21, 11, 0)) is None
    assert sa.move_alert("CLSK", 5.3, 5.11, date(2026, 12, 21), at(2026, 12, 21, 11, 0)) is None     # +3.7%
    a = sa.move_alert("BTBT", 0.5719, 0.5446, date(2026, 12, 21), at(2026, 12, 21, 11, 0))
    assert a["body"].startswith("BTBT +5.01% today at $0.5719 (previous close $0.5446)")
    # just under 10% reads as such, not "+10.0%"
    assert sa.move_alert("CLSK", 5.62, 5.11, date(2026, 12, 21), at(2026, 12, 21, 10, 5))["body"].startswith("CLSK +9.98% today")


def test_a_split_is_not_a_move():
    """An adjusted previous close against a raw live price on a split day."""
    assert sa.move_alert("CLSK", 2.6, 5.11, date(2026, 12, 21), at(2026, 12, 21, 9, 30)) is None      # 2-for-1: -49%
    assert sa.move_alert("CLSK", 51.1, 5.11, date(2026, 12, 21), at(2026, 12, 21, 9, 30)) is None     # 1-for-10
    assert sa.move_alert("CLSK", 5.11 * 1.34, 5.11, date(2026, 12, 21), at(2026, 12, 21, 9, 30)) is not None   # a real 34% day


# ---- what was sent

def test_what_was_sent_is_kept_in_redis_across_a_restart(env, monkeypatch):
    monkeypatch.setattr(sa, "_gap_view", lambda now_et: view(5.3))
    sa.tick(at(2026, 12, 21, 18, 0))
    assert env["redis"].ex[sa.SENT_KEY] == sa.SENT_KEEP_DAYS * 86400
    sa._mem.update(sent=None, prev_close={})                                 # a restart
    assert sa.tick(at(2026, 12, 21, 18, 30)) == [] and len(env["bodies"]) == 1


def test_old_entries_are_dropped(env, monkeypatch):
    monkeypatch.setattr(sa, "_gap_view", lambda now_et: view(5.3))
    sa.tick(at(2026, 12, 21, 18, 0))
    monkeypatch.setattr(sa, "_gap_view", lambda now_et: view(5.3, last_close="2026-12-28T16:00-05:00",
                                                             next_open="2026-12-29T09:30-05:00"))
    sa.tick(at(2026, 12, 28, 18, 0))
    assert list(sa._load_sent()) == ["gap:CLSK:2026-12-29:up:5"]


def test_alerts_switched_off_are_still_marked(env, monkeypatch):
    """Turning alerts back on must not send a backlog."""
    env["send_ok"] = False
    monkeypatch.setattr(sa, "_gap_view", lambda now_et: view(5.3))
    assert sa.tick(at(2026, 12, 21, 18, 0)) == ["gap:CLSK:2026-12-22:up:5"]
    assert sa.tick(at(2026, 12, 21, 18, 5)) == []


def test_a_failed_read_of_what_was_sent_is_tried_again_and_merged(env, monkeypatch):
    """The review: one failed read kept an empty list for good, and the next
    save overwrote what an earlier start had sent."""
    import json
    env["redis"].data[sa.SENT_KEY] = json.dumps({"gap:CLSK:2026-12-22:up:5": "2026-12-21T17:00-05:00"})
    env["redis"].get_errors = 1
    monkeypatch.setattr(sa, "_gap_view", lambda now_et: view(-5.4))
    assert sa.tick(at(2026, 12, 21, 18, 0)) == ["gap:CLSK:2026-12-22:down:5"]
    assert env["redis"].sets == 0                                             # not written over before a good read
    assert sa.tick(at(2026, 12, 21, 18, 0)) == []                            # inside the retry wait: memory
    sa._mem["sent_failed_at"] -= sa.SENT_RETRY_SECONDS
    monkeypatch.setattr(sa, "_gap_view", lambda now_et: view(5.3))
    assert sa.tick(at(2026, 12, 21, 18, 5)) == []                            # read again: the earlier start's key is there
    saved = json.loads(env["redis"].data[sa.SENT_KEY])
    assert set(saved) == {"gap:CLSK:2026-12-22:up:5", "gap:CLSK:2026-12-22:down:5"}


def test_redis_down_still_alerts_once(env, monkeypatch):
    from src.data import redis_store
    monkeypatch.setattr(redis_store, "_get_redis", lambda: (_ for _ in ()).throw(ConnectionError("down")))
    monkeypatch.setattr(sa, "_gap_view", lambda now_et: view(5.3))
    assert sa.tick(at(2026, 12, 21, 18, 0)) == ["gap:CLSK:2026-12-22:up:5"]
    assert sa.tick(at(2026, 12, 21, 18, 5)) == []


# ---- failures stay apart

def test_one_failing_check_does_not_stop_the_others(env, monkeypatch, live):
    monkeypatch.setattr(sa, "_gap_view", lambda now_et: 1 / 0)
    sa.tick(at(2026, 12, 21, 18, 0))                                          # no crash
    live["price"] = 5.6
    monkeypatch.setattr(sa, "_wild_daily", lambda sym, now_et: 1 / 0)
    assert sa.tick(at(2026, 12, 21, 9, 45)) == ["move:CLSK:2026-12-21:up:5"]
    monkeypatch.setattr(sa, "_session", lambda d: 1 / 0)
    assert sa.tick(at(2026, 12, 21, 12, 0)) == []
    monkeypatch.setattr(sa, "candidates", lambda now_et: 1 / 0)
    assert sa.tick(at(2026, 12, 21, 12, 5)) == []


def test_one_tick_at_a_time():
    sa._lock.acquire()
    try:
        assert sa.tick(at(2026, 12, 21, 18, 0)) == []
    finally:
        sa._lock.release()


# ---- status, route, sending

def test_status_sends_nothing(env, monkeypatch):
    monkeypatch.setattr(sa, "_gap_view", lambda now_et: view(5.3))
    s = sa.status(at(2026, 12, 21, 18, 0))
    assert s["ok"] and s["symbols"] == ["CLSK"] and s["levels"] == [5.0, 10.0]
    assert [(d["key"], d["sent"]) for d in s["due"]] == [("gap:CLSK:2026-12-22:up:5", False)] and env["bodies"] == []
    sa.tick(at(2026, 12, 21, 18, 0))
    assert sa.status(at(2026, 12, 21, 18, 5))["due"][0]["sent"] is True


def test_route(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.api.routes import router
    monkeypatch.setattr(sa, "status", lambda: {"ok": True, "due": []})
    app = FastAPI()
    app.include_router(router)
    assert TestClient(app).get("/stock-alerts").json() == {"ok": True, "due": []}


def test_dispatch_follows_the_auto_alert_switch(monkeypatch):
    from src.notifications import dispatcher
    sent = []
    monkeypatch.setattr(dispatcher, "_send_telegram", lambda kind, body: sent.append((kind, body)) or True)
    monkeypatch.setattr(dispatcher, "load_config", lambda: type("C", (), {"auto_alerts_enabled": False})())
    assert dispatcher.dispatch_stock_alert("x") is False and sent == []
    monkeypatch.setattr(dispatcher, "load_config", lambda: type("C", (), {"auto_alerts_enabled": True})())
    assert dispatcher.dispatch_stock_alert("x") is True and sent == [("stock_alert", "x")]
    monkeypatch.setattr(dispatcher, "load_config", lambda: 1 / 0)
    assert dispatcher.dispatch_stock_alert("x") is False
