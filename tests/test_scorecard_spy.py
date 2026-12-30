"""Scorecard against the market (src/scanner/scorecard.py): SPY's move over
each alert's windows, each stock's beta to SPY, and the share of alerts that
beat the market. No network."""

import json
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from src.scanner import scorecard as sc

ET = ZoneInfo("America/New_York")
MON = date(2026, 11, 9)
MON_10 = datetime(2026, 11, 9, 10, 0, tzinfo=ET)


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    monkeypatch.setattr(sc, "_get_redis", lambda: None)
    monkeypatch.setattr(sc, "_mem", None)
    monkeypatch.setattr(sc, "_last_refresh", 0.0)
    monkeypatch.setattr(sc, "_KEEP_DAYS", 100_000)


def weekdays(start: date, n: int) -> list[date]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def five_min(day: date, closes, start=(9, 30)):
    t0 = datetime(day.year, day.month, day.day, *start, tzinfo=ET)
    idx = pd.DatetimeIndex([t0 + timedelta(minutes=5 * i) for i in range(len(closes))])
    return pd.DataFrame({"open": closes, "high": closes, "low": closes, "close": closes, "volume": 1}, index=idx)


def daily(rows):
    """rows: [(date, open, close)], stamped the way Alpaca stamps daily bars."""
    idx = pd.DatetimeIndex([pd.Timestamp(d, tz="UTC") + pd.Timedelta(hours=5) for d, _, _ in rows])
    return pd.DataFrame({"open": [o for _, o, _ in rows], "high": 0.0, "low": 0.0,
                         "close": [c for _, _, c in rows], "volume": 1}, index=idx)


DAYS = weekdays(MON, 7)
# SPY: 400.0 at 9:30 rising 0.1 a bar (and an after-hours bar that must not count); closes 410, 412, ...; opens 1 below
SPY_FIVE = pd.concat([five_min(MON, [400 + 0.1 * i for i in range(78)]), five_min(MON, [999.0], start=(16, 30)),
                      five_min(DAYS[1], [411 + 0.1 * i for i in range(78)])])
SPY_DAILY = daily([(d, 410 + 2 * i - 1, 410 + 2 * i) for i, d in enumerate(DAYS)])


def pct(a, b):
    return round((a / b - 1) * 100, 2)


def rec(direction="up", ts=MON_10):
    return {"id": "x", "ts": ts.isoformat(timespec="seconds"), "date": ts.date().isoformat(), "symbol": "NVDA",
            "kind": "higher_low", "direction": direction, "price": 100.0, "outcome": {}, "final": False,
            "priced": "live"}   # graded from its own price (test_real_entry.py has the delayed-price path)


ALL = {"m15": 1.0, "h1": 1.0, "eod": 1.0, "d1": 1.0, "d5": 1.0, "night": 1.0}


# ---- SPY's bars

def test_prepare_spy_needs_both_and_keeps_the_regular_session():
    assert sc.prepare_spy(None, SPY_DAILY) is None and sc.prepare_spy(SPY_FIVE, None) is None
    assert sc.prepare_spy(SPY_FIVE.iloc[:0], SPY_DAILY) is None
    spy = sc.prepare_spy(SPY_FIVE, SPY_DAILY)
    assert len(spy["bars"][MON]) == 78 and spy["bars"][MON].max() < 999          # 16:30 left out
    assert spy["days"] == DAYS and spy["close"][0] == 410 and spy["open"][1] == 411
    assert spy["daily_close"][DAYS[2]] == 414


def test_a_late_starting_first_day_is_dropped():
    """The request starts 40 days back at the time it ran: that first day's
    bars may begin at 10:00 instead of 4:00."""
    late = pd.concat([five_min(MON, [400.0] * 70, start=(10, 0)), five_min(DAYS[1], [411.0] * 144, start=(4, 0)),
                      five_min(DAYS[2], [412.0] * 144, start=(4, 0))])
    assert MON not in sc.prepare_spy(late, SPY_DAILY)["bars"]
    whole = pd.concat([five_min(MON, [400.0] * 144, start=(4, 0)), five_min(DAYS[1], [411.0] * 144, start=(4, 0))])
    assert MON in sc.prepare_spy(whole, SPY_DAILY)["bars"]
    # the latest day also has overnight bars from 0:00: the usual start is still 4:00
    overnight = pd.concat([five_min(MON, [400.0] * 144, start=(4, 0)), five_min(DAYS[1], [411.0] * 144, start=(4, 0)),
                           five_min(DAYS[2], [412.0] * 192, start=(0, 0))])
    assert MON in sc.prepare_spy(overnight, SPY_DAILY)["bars"]


# ---- SPY at the alert's time and over its windows

def test_spy_entry_is_the_last_bar_ended_by_the_alert():
    spy = sc.prepare_spy(SPY_FIVE, SPY_DAILY)
    assert sc._spy_entry(spy, MON_10) == pytest.approx(400.5)                     # the 9:55 bar, ended 10:00
    assert sc._spy_entry(spy, MON_10 + timedelta(minutes=3)) == pytest.approx(400.5)    # 10:00's ends 10:05
    assert sc._spy_entry(spy, datetime(2026, 11, 9, 18, 32, tzinfo=ET)) == pytest.approx(407.7)   # after the close: 16:00
    assert sc._spy_entry(spy, datetime(2026, 11, 10, 8, 0, tzinfo=ET)) == 410     # before the first bar: the last close
    assert sc._spy_entry(spy, datetime(2026, 11, 9, 8, 0, tzinfo=ET)) is None     # no earlier session in the data
    assert sc._spy_entry(spy, datetime(2026, 11, 12, 10, 0, tzinfo=ET)) is None   # a day without 5-minute bars


def test_spy_over_the_alerts_windows():
    spy = sc.prepare_spy(SPY_FIVE, SPY_DAILY)
    assert sc.spy_moves(rec(), ALL, spy) == {
        "entry": 400.5,
        "m15": pct(400.9, 400.5),        # the first bar starting 15 minutes on
        "h1": pct(401.8, 400.5),
        "eod": pct(410, 400.5), "d1": pct(412, 400.5), "d5": pct(420, 400.5),
        "night": pct(411, 410)}          # the next open against that day's close


def test_a_down_alert_is_signed_the_other_way():
    spy = sc.prepare_spy(SPY_FIVE, SPY_DAILY)
    up, down = sc.spy_moves(rec("up"), ALL, spy), sc.spy_moves(rec("down"), ALL, spy)
    assert all(down[h] == -up[h] for h in sc.HORIZONS)


def test_only_the_windows_the_alert_has_and_nothing_twice():
    spy = sc.prepare_spy(SPY_FIVE, SPY_DAILY)
    assert set(sc.spy_moves(rec(), {"eod": 1.0}, spy)) == {"entry", "eod"}
    kept = sc.spy_moves(rec(), {"eod": 1.0, "d1": 2.0, "spy": {"entry": 400.5, "eod": 9.99}}, spy)
    assert kept["eod"] == 9.99 and kept["d1"] == pct(412, 400.5)
    late = sc.prepare_spy(SPY_FIVE, SPY_DAILY.iloc[:3])                          # later sessions not in yet
    assert set(sc.spy_moves(rec(), ALL, late)) == {"entry", "m15", "h1", "eod", "d1", "night"}


def test_no_spy_price_at_the_time_means_nothing():
    spy = sc.prepare_spy(SPY_FIVE, SPY_DAILY)
    assert sc.spy_moves(rec(ts=datetime(2026, 11, 12, 10, 0, tzinfo=ET)), ALL, spy) == {}


# ---- beta

def closes(returns, start=date(2026, 3, 2), first=100.0):
    days = weekdays(start, len(returns) + 1)
    px = [first]
    for r in returns:
        px.append(px[-1] * (1 + r))
    return pd.Series(px, index=days)


def test_beta_is_the_slope_of_daily_returns():
    rng = np.random.default_rng(4)
    m = rng.normal(0, 0.01, 120)
    spy = closes(m)
    stock = closes(2.0 * m + rng.normal(0, 0.002, 120))
    day = spy.index[-1] + timedelta(days=1)
    assert sc.beta_before(stock, spy, day) == pytest.approx(2.0, abs=0.1)
    assert sc.beta_before(closes(0.5 * m), spy, day) == pytest.approx(0.5, abs=0.01)


def test_beta_uses_only_the_sessions_before_the_alert():
    """The last 60 sessions before the day: here 1x, then 3x after it."""
    rng = np.random.default_rng(5)
    m = rng.normal(0, 0.01, 160)
    spy = closes(m)
    stock = closes(np.r_[1.0 * m[:100], 3.0 * m[100:]])
    split = spy.index[101]                                                   # returns 1..100 are before it
    assert sc.beta_before(stock, spy, split) == pytest.approx(1.0, abs=0.01)
    assert sc.beta_before(stock, spy, spy.index[-1] + timedelta(days=1)) == pytest.approx(3.0, abs=0.01)


def test_no_beta_without_enough_history_or_movement():
    rng = np.random.default_rng(6)
    m = rng.normal(0, 0.01, 40)
    spy = closes(m)
    day = spy.index[-1] + timedelta(days=1)
    assert sc.beta_before(closes(m[:sc.BETA_MIN - 2]), spy, day) is None    # a new listing
    assert sc.beta_before(closes(m), closes(np.zeros(40)), day) is None     # SPY never moved
    assert sc.beta_before(closes(m), spy, spy.index[5]) is None             # too early in the data


# ---- which records still want SPY

def test_what_still_wants_spy():
    spy = sc.prepare_spy(SPY_FIVE, SPY_DAILY)
    done = {"entry": 1, "eod": 2.0, "beta": 2.0}
    assert sc._wants_spy({**rec(), "outcome": {"eod": 1.0}}, spy) is True
    assert sc._wants_spy({**rec(), "outcome": {}}, spy) is False                          # nothing to compare yet
    assert sc._wants_spy({**rec(), "outcome": {"eod": 1.0, "spy": done}}, spy) is False
    assert sc._wants_spy({**rec(), "outcome": {"eod": 1.0, "spy": {**done, "beta": None}}}, spy) is False
    assert sc._wants_spy({**rec(), "outcome": {"eod": 1.0, "spy": {"entry": 1, "eod": 2.0}}}, spy) is True   # no beta yet
    uncovered = {**rec(ts=datetime(2026, 11, 12, 10, 0, tzinfo=ET)), "outcome": {"eod": 1.0}}
    assert sc._wants_spy(uncovered, spy) is False


def test_windows_past_the_close_are_not_waited_for():
    """Records from before 2026-12-12 kept 1-hour results from after-hours bars."""
    spy = sc.prepare_spy(SPY_FIVE, SPY_DAILY)
    late = {**rec(ts=datetime(2026, 11, 9, 15, 30, tzinfo=ET)),
            "outcome": {"m15": 1.0, "h1": 1.0, "eod": 1.0, "spy": {"entry": 1, "m15": 0.5, "eod": 0.4, "beta": 2.0}}}
    assert sc._wants_spy(late, spy) is False
    assert sc._spy_can("m15", datetime(2026, 11, 9, 15, 40, tzinfo=ET)) is True     # 15:55: the last bar
    assert sc._spy_can("m15", datetime(2026, 11, 9, 15, 41, tzinfo=ET)) is False
    assert sc._spy_can("h1", datetime(2026, 11, 9, 14, 55, tzinfo=ET)) is True
    assert sc._spy_can("h1", datetime(2026, 11, 9, 15, 0, tzinfo=ET)) is False
    assert sc._spy_can("eod", datetime(2026, 11, 9, 18, 0, tzinfo=ET)) is True


# ---- beating the market

def scored(outcome, direction="up"):
    return {**rec(direction), "outcome": outcome}


def test_against_the_market_is_after_beta_and_against_spy_is_plain():
    items = [scored({"eod": 3.0, "spy": {"entry": 1, "eod": 1.0, "beta": 2.0}}),     # 3 - 2x1 = +1 ; plain +2
             scored({"eod": 1.0, "spy": {"entry": 1, "eod": 1.0, "beta": 1.5}}),     # 1 - 1.5 = -0.5 ; plain 0
             scored({"eod": -1.0, "spy": {"entry": 1, "eod": -2.0, "beta": 0.25}}),  # -1 + 0.5 = -0.5 ; plain +1
             scored({"eod": 2.0, "spy": {"entry": 1, "eod": 1.0, "beta": None}}),    # no beta: plain only (+1)
             scored({"eod": 5.0})]                                                    # SPY not measured
    h = sc._horizon(items, "eod")
    assert h["n"] == 5 and h["win_pct"] == 80.0 and h["avg_pct"] == 2.0
    assert h["vs_market"] == {"n": 3, "avg": 0.0, "beat_pct": 33.0, "beta": 1.25, "left_out": 0}
    assert h["vs_spy"] == {"n": 4, "avg": 1.0, "beat_pct": 75.0}


def test_leveraged_and_inverse_funds_are_left_out_of_vs_market():
    """Betas of -9 to +9 (UVIX, KORU) decided the averages (review, 2026-12-21)."""
    items = [scored({"eod": 3.0, "spy": {"entry": 1, "eod": 1.0, "beta": 2.0}}),        # +1
             scored({"eod": 8.0, "spy": {"entry": 1, "eod": 1.0, "beta": 7.0}}),        # a 3x fund: left out
             scored({"eod": -2.0, "spy": {"entry": 1, "eod": 1.0, "beta": -4.5}}),      # an inverse one: left out
             scored({"eod": -4.0, "spy": {"entry": 1, "eod": 1.0, "beta": -4.0}})]      # -4 is still in: 0
    h = sc._horizon(items, "eod")
    assert h["vs_market"] == {"n": 2, "avg": 0.5, "beat_pct": 50.0, "beta": -1.0, "left_out": 2}
    assert h["vs_spy"]["n"] == 4                                                          # plain SPY keeps them all
    only_funds = sc._horizon(items[1:3], "eod")
    assert only_funds["vs_market"] is None and only_funds["vs_spy"]["n"] == 2


def test_no_vs_market_within_the_hour():
    """A daily beta over-subtracts there: these stocks moved about 1.5x SPY
    within the hour against a daily beta of about 2."""
    o = {"m15": 2.0, "h1": 3.0, "eod": 3.0, "spy": {"entry": 1, "m15": 0.5, "h1": 1.0, "eod": 1.0, "beta": 2.0}}
    for h in ("m15", "h1"):
        x = sc._horizon([scored(o)], h)
        assert x["vs_market"] is None and x["vs_spy"]["n"] == 1
    assert sc._horizon([scored(o)], "eod")["vs_market"]["avg"] == 1.0
    assert set(sc.MARKET_HORIZONS) == {"eod", "d1", "d5", "night"}


def test_a_tie_is_not_beating():
    h = sc._horizon([scored({"eod": 2.0, "spy": {"entry": 1, "eod": 1.0, "beta": 2.0}})], "eod")
    assert h["vs_market"] == {"n": 1, "avg": 0.0, "beat_pct": 0.0, "beta": 2.0, "left_out": 0}


def test_no_pairs_nothing_against_the_market():
    for items in ([], [scored({"eod": 1.0})], [scored({"spy": {"eod": 1.0, "beta": 2.0}})]):
        h = sc._horizon(items, "eod")
        assert h["vs_market"] is None and h["vs_spy"] is None


def test_a_rising_market_no_longer_flatters_buys_or_punishes_sells():
    """In a rising market every buy looks right and every sell wrong. A buy
    of a beta-2 stock that only did twice SPY's move added nothing; a sell of
    one that rose less than twice SPY's move was right against the market."""
    buy = scored({"d1": 4.0, "spy": {"entry": 1, "d1": 2.0, "beta": 2.0}})
    sell = scored({"d1": -1.0, "spy": {"entry": 1, "d1": -2.0, "beta": 2.0}}, direction="down")
    rows = {r["direction"]: r for r in sc.summarize([buy, sell])}
    assert rows["up"]["d1"]["win_pct"] == 100.0 and rows["up"]["d1"]["vs_market"]["avg"] == 0.0
    assert rows["up"]["d1"]["vs_spy"]["avg"] == 2.0                                     # plain SPY: flattered
    assert rows["down"]["d1"]["win_pct"] == 0.0
    assert rows["down"]["d1"]["vs_market"] == {"n": 1, "avg": 3.0, "beat_pct": 100.0, "beta": 2.0, "left_out": 0}


def test_by_chop_has_it_too():
    r = {**scored({"eod": 3.0, "spy": {"entry": 1, "eod": 1.0, "beta": 2.0}}), "choppy": False}
    row = sc.summarize_by_chop([r])[0]["eod"]
    assert row["vs_market"]["avg"] == 1.0 and row["vs_spy"]["avg"] == 2.0


# ---- through the real refresh

def history_daily(symbol_factor=2.0, n=90):
    """SPY and a stock moving symbol_factor x SPY, daily, ending on DAYS[-1]."""
    rng = np.random.default_rng(7)
    m = rng.normal(0, 0.01, n)
    start = DAYS[-1] - timedelta(days=int(n * 1.5))
    days = [d for d in weekdays(start, n * 2) if d <= DAYS[-1]][-(n + 1):]
    spy_px, st_px = [400.0], [100.0]
    for r in m[:len(days) - 1]:
        spy_px.append(spy_px[-1] * (1 + r))
        st_px.append(st_px[-1] * (1 + symbol_factor * r))
    return daily([(d, p, p) for d, p in zip(days, spy_px)]), daily([(d, p, p) for d, p in zip(days, st_px)])


def feeds(monkeypatch, stock_daily, spy_five=SPY_FIVE, spy_daily=SPY_DAILY, spy_fails=False, betas_fail=False):
    calls = []

    def multi(symbols, days=200, timeframe=None):
        calls.append((list(symbols), "5m" if timeframe is not None else "1d", days))
        if "SPY" in symbols:
            if spy_fails:
                raise RuntimeError("alpaca down")
            return {"SPY": spy_five if timeframe is not None else spy_daily}
        if betas_fail and days == sc.SPY_DAYS + sc.BETA_DAYS:
            raise RuntimeError("alpaca down")
        return {s: stock_daily for s in symbols if s == "NVDA"} if timeframe is None else {}

    monkeypatch.setattr(sc.client, "get_multi_bars", multi)
    return calls


def stock_daily():
    return daily([(d, 100 + i, 100 + i) for i, d in enumerate(DAYS)])


def log_one():
    sc.log_alerts([{"symbol": "NVDA", "kind": "higher_low", "direction": "up", "price": 100.0,
                    "priced": "live"}], now=MON_10)


NOW = datetime(2026, 11, 20, 12, 0, tzinfo=ET)


def test_the_refresh_adds_spy_and_a_beta_once(monkeypatch):
    log_one()
    spy_d, stock_d = history_daily(2.0)
    feeds(monkeypatch, stock_d.loc[stock_d.index <= pd.Timestamp(DAYS[-1], tz="UTC") + pd.Timedelta(hours=5)],
          spy_daily=spy_d)
    assert sc.refresh_outcomes(now=NOW) == 1
    out = sc._load()[0]["outcome"]
    assert set(out["spy"]) == {"entry", "eod", "d1", "d5", "night", "beta"}
    assert out["spy"]["beta"] == pytest.approx(2.0, abs=0.01)
    assert sc.refresh_outcomes(now=NOW) == 0                                 # complete: nothing to do
    row = sc.summarize(sc._load())[0]["d1"]
    assert row["vs_market"]["n"] == 1 and row["vs_market"]["beta"] == pytest.approx(2.0, abs=0.01)


def test_too_little_history_gives_no_beta_and_is_not_asked_again(monkeypatch):
    log_one()
    calls = feeds(monkeypatch, stock_daily())                                # 7 sessions: no beta
    assert sc.refresh_outcomes(now=NOW) == 1
    assert sc._load()[0]["outcome"]["spy"]["beta"] is None
    calls.clear()
    assert sc.refresh_outcomes(now=NOW) == 0
    assert all(syms == ["SPY"] for syms, _, _ in calls)                     # no stock bars fetched again


def test_a_stock_with_no_bars_gets_no_beta(monkeypatch):
    sc.log_alerts([{"symbol": "ZZZZ", "kind": "higher_low", "direction": "up", "price": 100.0,
                    "priced": "live"}], now=MON_10)
    sc._mem[0].update(outcome={"eod": 0.0}, final=True)
    feeds(monkeypatch, stock_daily())
    assert sc.refresh_outcomes(now=NOW) == 1
    assert sc._load()[0]["outcome"]["spy"]["beta"] is None


def test_unreadable_bars_for_betas_leave_the_beta_for_later(monkeypatch):
    log_one()
    feeds(monkeypatch, stock_daily(), betas_fail=True)
    assert sc.refresh_outcomes(now=NOW) == 1
    out = sc._load()[0]["outcome"]
    assert "eod" in out["spy"] and "beta" not in out["spy"]
    feeds(monkeypatch, stock_daily())
    assert sc.refresh_outcomes(now=NOW) == 1 and "beta" in sc._load()[0]["outcome"]["spy"]


def test_final_records_from_before_get_spy_filled_in(monkeypatch):
    log_one()
    sc._mem[0].update(outcome={"eod": 0.0, "d1": 1.0, "d5": 5.0, "night": 1.0}, final=True)
    feeds(monkeypatch, stock_daily())
    assert sc.refresh_outcomes(now=NOW) == 1
    r = sc._load()[0]
    assert r["final"] is True and r["outcome"]["d5"] == 5.0 and r["outcome"]["spy"]["d5"] == pct(420, 400.5)


def test_a_result_arriving_later_gets_its_spy_counterpart(monkeypatch):
    log_one()
    sc._mem[0].update(outcome={"eod": 0.0, "d1": 1.0, "spy": {"entry": 400.5, "eod": pct(410, 400.5), "beta": 2.0}},
                      final=True)
    calls = feeds(monkeypatch, stock_daily())
    assert sc.refresh_outcomes(now=NOW) == 1
    spy = sc._load()[0]["outcome"]["spy"]
    assert spy["d1"] == pct(412, 400.5) and spy["beta"] == 2.0                # the beta kept
    assert not [c for c in calls if c[0] == ["NVDA"]]                       # no bars fetched for a beta it has


def test_a_day_spy_does_not_cover_is_left_alone(monkeypatch):
    log_one()
    sc._mem[0].update(outcome={"eod": 0.0}, final=True)
    feeds(monkeypatch, stock_daily(), spy_five=five_min(DAYS[1], [411.0] * 78))   # no bars for the alert's day
    assert sc.refresh_outcomes(now=NOW) == 0
    assert "spy" not in sc._load()[0]["outcome"]


def test_spy_failing_costs_only_spy(monkeypatch):
    log_one()
    feeds(monkeypatch, stock_daily(), spy_fails=True)
    assert sc.refresh_outcomes(now=NOW) == 1
    out = sc._load()[0]["outcome"]
    assert out["d5"] == 5.0 and "spy" not in out


class FakeRedis:
    def __init__(self):
        self.data = {}

    def get(self, k):
        return self.data.get(k)

    def set(self, k, v):
        self.data[k] = v


def test_spy_for_final_records_is_saved_when_reads_are_fresh_copies(monkeypatch):
    """With Redis each read is a new copy, as in production: the SPY numbers
    of a final record must be merged into what is written."""
    r = FakeRedis()
    monkeypatch.setattr(sc, "_get_redis", lambda: r)
    monkeypatch.setattr(sc, "FRESH_SECONDS", 0)
    log_one()
    saved = sc._unpack(r.data[sc._KEY + sc.PACKED])
    saved[0].update(outcome={"eod": 0.0, "d1": 1.0, "d5": 5.0, "night": 1.0}, final=True)
    r.data[sc._KEY + sc.PACKED] = sc._pack(saved)
    feeds(monkeypatch, stock_daily())
    assert sc.refresh_outcomes(now=NOW) == 1
    assert sc._unpack(r.data[sc._KEY + sc.PACKED])[0]["outcome"]["spy"]["d5"] == pct(420, 400.5)
