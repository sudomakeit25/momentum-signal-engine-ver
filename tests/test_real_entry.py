"""Alerts priced from the delayed bars are graded from the first trade after
the alert (src/scanner/scorecard.py: bar_priced, alert_time, real_entry,
_regrade_old), and pattern alerts without a live price say so
(trade_plan.attach, dispatcher)."""

from __future__ import annotations

import inspect
from datetime import date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from src.scanner import scorecard as sc
from src.scanner import trade_plan as tp
from src.scanner.intraday_patterns import IntradayPattern

ET = ZoneInfo("America/New_York")
DAY = date(2026, 12, 22)
NEXT = date(2026, 12, 23)


@pytest.fixture(autouse=True)
def _no_days_set_aside(monkeypatch):
    monkeypatch.setattr(sc, "_regrade_retry_at", {})


def bars(rows, day="2026-12-22"):
    """5-minute bars: [("HH:MM", open, high, low, close)]."""
    idx = pd.DatetimeIndex([pd.Timestamp(f"{day} {t}", tz=ET) for t, *_ in rows])
    return pd.DataFrame([{"open": o, "high": h, "low": lo, "close": c, "volume": 100} for _, o, h, lo, c in rows],
                        index=idx)


def daily(closes, start="2026-12-22", opens=None):
    days = pd.bdate_range(start, periods=len(closes))
    idx = pd.DatetimeIndex([pd.Timestamp(d.date(), tz="UTC") + pd.Timedelta(hours=5) for d in days])
    return pd.DataFrame({"open": opens or closes, "close": closes}, index=idx)


def rec(**kw):
    """EZGO's V on 2026-12-22: sent at 11:03 at the 10:45 bar's $2.70."""
    base = {"id": "2026-12-22:EZGO:v_reversal:up", "ts": "2026-12-22T11:03:00-05:00", "date": "2026-12-22",
            "symbol": "EZGO", "kind": "v_reversal", "direction": "up", "price": 2.70, "signal_price": 2.70,
            "stop": None, "target": None, "outcome": {}, "final": False}
    base.update(kw)
    return base


# EZGO's real 5-minute bars that morning: up to $3.45 by 10:55, no trades 11:00-11:15 (halted), reopened at $4.08
EZGO = bars([("10:45", 2.45, 2.70, 2.31, 2.70), ("10:55", 3.14, 3.45, 3.14, 3.45),
             ("11:20", 4.08, 4.49, 4.08, 4.49), ("11:35", 4.50, 4.60, 4.40, 4.55),
             ("15:55", 4.80, 4.85, 4.75, 4.78)])


# --- which records, and when they went out ------------------------------------------

@pytest.mark.parametrize("record, bar", [
    (rec(), True),                                                   # no live trade: price == signal price
    (rec(price=2.75), False),                                        # a live price
    (rec(signal_price=None, date="2026-12-10"), True),               # before live prices began
    (rec(signal_price=None, date="2026-12-14"), False),              # every real record since has a signal price
    (rec(priced="live"), False),                                     # said outright: wins
    (rec(price=2.75, priced="bar"), True),
    (rec(kind="v_reversal_wide"), True),
    (rec(kind="inverted_v", direction="down"), True),
    (rec(kind="higher_low", signal_price=None), True),               # movers and spike setups: always
    (rec(kind="failed_breakdown", signal_price=None), True),
    (rec(kind="failed_breakout", signal_price=None), True),
    (rec(kind="volume_ignition", signal_price=None), True),
    (rec(kind="premarket_gap", signal_price=None), False),           # not in scope
    (rec(kind="v_bottom", signal_price=None), False),
    (rec(kind="buy_check", signal_price=2.70), False),
    (rec(signal_price="x"), False),
])
def test_which_records_are_bar_priced(record, bar):
    assert sc.bar_priced(record) is bar


def test_when_the_alert_went_out():
    assert sc.alert_time(rec()) == datetime(2026, 12, 22, 11, 3, tzinfo=ET)
    movers = rec(kind="higher_low", ts="2026-12-22T10:30:00-05:00")        # the bar's start
    assert sc.alert_time(movers) == datetime(2026, 12, 22, 10, 50, tzinfo=ET)
    assert sc.alert_time({**movers, "logged_at": "2026-12-22T10:52:10-05:00"}) == datetime(
        2026, 12, 22, 10, 52, 10, tzinfo=ET)
    # a pattern alert's own time is when it went out, logged_at or not
    assert sc.alert_time({**rec(), "logged_at": "2026-12-22T12:00:00-05:00"}).hour == 11


# --- grading from the first trade after the alert -------------------------------------

def test_ezgo_is_graded_from_the_reopen_not_the_delayed_price():
    out = sc.evaluate(rec(), EZGO, daily([4.78, 5.0]), NEXT)
    assert out["entry"] == {"price": 4.08, "at": "2026-12-22T11:20:00-05:00"}
    assert out["eod"] == 17.16                    # not +77% from $2.70
    assert out["m15"] == 11.52                    # the 11:35 bar, 15 minutes after the real entry
    assert out["h1"] == 17.16
    assert "d1" not in out                        # the next session has not closed yet


def test_unsorted_bars_give_the_same_entry():
    shuffled = EZGO.iloc[[3, 0, 4, 2, 1]]
    assert sc.evaluate(rec(), shuffled, daily([4.78]), NEXT) == sc.evaluate(rec(), EZGO, daily([4.78]), NEXT)


def test_results_from_the_delayed_price_are_dropped_and_the_beta_kept():
    stale = {"m15": 50.0, "h1": 60.0, "eod": 77.04, "r": 3.0,
             "spy": {"entry": 600.0, "m15": 0.1, "eod": 0.3, "beta": 1.4}}
    out = sc.evaluate(rec(outcome=stale), EZGO, daily([4.78]), NEXT)
    assert out["eod"] == 17.16 and out["m15"] == 11.52 and "r" not in out
    assert out["spy"] == {"beta": 1.4}
    # once the real entry is in, later passes keep it and add to it
    again = sc.evaluate(rec(outcome=out), EZGO, daily([4.78, 5.0], ), date(2026, 12, 24))
    assert again["entry"] == out["entry"] and again["eod"] == 17.16 and again["d1"] == 22.55


@pytest.mark.parametrize("five", [None, pd.DataFrame(), bars([("10:45", 2.45, 2.70, 2.31, 2.70)])])
def test_nothing_is_graded_until_a_trade_after_the_alert_is_in(five):
    """The same day the bars after 11:03 are not in yet (about 15 minutes late)."""
    assert sc.evaluate(rec(), five, daily([4.78]), DAY) == {}
    kept = {"m15": 50.0}
    assert sc.evaluate(rec(outcome=kept), five, None, DAY) == kept


def test_pre_market_trades_are_not_the_entry_and_coverage_decides_no_trade():
    premarket_only = bars([("08:00", 2.0, 2.1, 1.9, 2.0), ("10:45", 2.45, 2.70, 2.31, 2.70)])
    assert sc.real_entry(rec(), premarket_only, NEXT) == {"price": None, "at": None}
    early = rec(ts="2026-12-22T09:10:00-05:00")                       # before the open
    assert sc.real_entry(early, bars([("08:00", 2.0, 2.1, 1.9, 2.0), ("09:15", 2.2, 2.3, 2.1, 2.2),
                                      ("09:30", 2.5, 2.6, 2.4, 2.5)]),
                         NEXT) == {"price": 2.5, "at": "2026-12-22T09:30:00-05:00"}
    # no bar that day but some later: covered, no trade after; only earlier days: not known
    later = bars([("09:30", 5.0, 5.2, 4.9, 5.1)], day="2026-12-23")
    assert sc.real_entry(rec(), later, date(2026, 12, 24)) == {"price": None, "at": None}
    earlier = bars([("09:30", 5.0, 5.2, 4.9, 5.1)], day="2026-12-21")
    assert sc.real_entry(rec(), earlier, date(2026, 12, 24)) is None


def test_after_hours_and_next_day_trades_are_not_the_entry():
    """Halted to the close: a print at 16:05 or the next morning's open is not
    the price the alert could be acted on at that day."""
    five = pd.concat([bars([("10:45", 2.45, 2.70, 2.31, 2.70), ("16:05", 4.0, 4.1, 3.9, 4.0)]),
                      bars([("09:30", 5.0, 5.2, 4.9, 5.1)], day="2026-12-23")])
    assert sc.real_entry(rec(), five, date(2026, 12, 24)) == {"price": None, "at": None}


def test_the_entry_bar_itself_can_hit_the_stop():
    """The real entry is its bar's open; the rest of that bar comes after it."""
    five = bars([("11:05", 10.2, 10.3, 9.4, 9.6), ("15:55", 10.5, 10.6, 10.4, 10.5)])
    out = sc.evaluate(_v(), five, daily([10.5]), NEXT)
    assert out["entry"]["price"] == 10.2 and out["first_touch"] == "stop" and out["r"] == -1.0


def test_a_halt_to_the_close_leaves_it_ungraded():
    before_only = bars([("10:45", 2.45, 2.70, 2.31, 2.70), ("10:55", 3.14, 3.45, 3.14, 3.45)])
    out = sc.evaluate(rec(stop=1.60), before_only, daily([4.78, 5.0]), date(2026, 12, 24))
    assert out == {"entry": {"price": None, "at": None}}
    assert sc.evaluate(rec(stop=1.60, outcome=out), EZGO, daily([4.78, 5.0]), date(2026, 12, 24)) == out
    assert sc.summarize([{**rec(), "outcome": out}])[0]["eod"]["n"] == 0


def test_a_live_priced_alert_is_graded_as_before():
    live = rec(price=2.75)
    out = sc.evaluate(live, EZGO, daily([4.78]), NEXT)
    assert "entry" not in out
    assert out["eod"] == round((4.78 / 2.75 - 1) * 100, 2)


def test_a_movers_setup_is_graded_from_its_alert_not_its_bar():
    movers = rec(kind="higher_low", symbol="NVDA", ts="2026-12-22T10:30:00-05:00", price=100.0, signal_price=None)
    five = bars([("10:30", 99.0, 100.5, 98.9, 100.0), ("10:45", 101.0, 102.0, 100.8, 101.5),
                 ("10:50", 103.0, 103.5, 102.5, 103.0), ("15:55", 104.0, 104.2, 103.9, 104.0)])
    out = sc.evaluate(movers, five, daily([104.0]), NEXT)
    assert out["entry"] == {"price": 103.0, "at": "2026-12-22T10:50:00-05:00"}
    assert out["eod"] == round((104.0 / 103.0 - 1) * 100, 2)


# --- the plan from the real entry --------------------------------------------------

def _v(**kw):
    return rec(**{"symbol": "ABC", "price": 10.0, "signal_price": 10.0, "stop": 9.5,
                  "ts": "2026-12-22T11:00:00-05:00", **kw})


def test_an_entry_already_under_the_stop_has_no_plan_result():
    five = bars([("11:05", 9.4, 9.6, 9.3, 9.5), ("15:55", 9.8, 9.9, 9.7, 9.8)])
    out = sc.evaluate(_v(), five, daily([9.8]), NEXT)
    assert out["entry"]["price"] == 9.4 and out["first_touch"] == "past stop" and "r" not in out
    row = sc.summarize([{**_v(), "outcome": out}])[0]
    assert row["first_touch"] is None and row["r"] is None and row["eod"]["n"] == 1


def test_a_target_the_real_entry_already_passed_is_dropped():
    """A 2R target from the delayed $10 was $10.40; the first trade after was $10.60."""
    five = bars([("11:05", 10.6, 10.9, 10.5, 10.8), ("15:55", 10.9, 11.0, 10.8, 10.9)])
    out = sc.evaluate(_v(stop=9.8, target=10.4), five, daily([10.9]), NEXT)
    assert out["first_touch"] == "neither"
    assert out["r"] == round(round((10.9 / 10.6 - 1) * 100, 2) / ((10.6 - 9.8) / 10.6 * 100), 2)


def test_a_real_entry_more_than_15_pct_from_the_stop_has_no_plan_result():
    """trade_plan never makes a plan with over 15% risk: EZGO from $4.08 against
    its V low of $2.31 is 43%."""
    out = sc.evaluate(rec(stop=2.31), EZGO, daily([4.78]), NEXT)
    assert out["first_touch"] == "stop too far" and "r" not in out and out["eod"] == 17.16
    assert sc.summarize([{**rec(stop=2.31), "outcome": out}])[0]["first_touch"] is None
    # exactly 15% is still a plan; just over is not
    edge = rec(symbol="ABC", price=10.0, signal_price=10.0, ts="2026-12-22T11:00:00-05:00", stop=8.5)
    five = bars([("11:05", 10.0, 10.1, 9.9, 10.0), ("15:55", 10.2, 10.3, 10.1, 10.2)])
    assert sc.evaluate(edge, five, daily([10.2]), NEXT)["first_touch"] == "neither"
    assert sc.evaluate({**edge, "stop": 8.49}, five, daily([10.2]), NEXT)["first_touch"] == "stop too far"
    # an alert's own price is never held to it (trade_plan already was)
    assert sc._plan_at({**edge, "stop": 8.0}, 10.0) == (8.0, None, 2.0)
    # R holds to it on its own, whatever the touch says
    wide = {"entry": {"price": 4.08, "at": "2026-12-22T11:20:00-05:00"}, "first_touch": "neither", "eod": 17.16}
    assert sc._r_multiple(rec(stop=2.31), wide) is None
    assert sc._r_multiple(rec(stop=3.9), {**wide}) == round(17.16 / ((4.08 - 3.9) / 4.08 * 100), 2)


def test_a_target_still_ahead_is_measured_from_the_real_entry():
    five = bars([("11:05", 10.2, 10.3, 10.1, 10.25), ("11:30", 10.6, 11.1, 10.6, 11.0),
                 ("15:55", 10.9, 11.0, 10.8, 10.9)])
    out = sc.evaluate(_v(target=11.0), five, daily([10.9]), NEXT)
    assert out["first_touch"] == "target" and out["r"] == round((11.0 - 10.2) / (10.2 - 9.5), 2)


def test_a_sell_is_mirrored():
    short = rec(symbol="XYZ", kind="inverted_v", direction="down", price=50.0, signal_price=50.0, stop=52.0,
                ts="2026-12-22T11:00:00-05:00")
    five = bars([("11:05", 49.0, 49.5, 48.5, 48.8), ("15:55", 47.2, 47.3, 46.9, 47.0)])
    out = sc.evaluate(short, five, daily([47.0]), NEXT)
    assert out["entry"]["price"] == 49.0 and out["eod"] == round(-(47.0 / 49.0 - 1) * 100, 2)
    assert out["first_touch"] == "neither"
    assert out["r"] == round(out["eod"] / ((52.0 - 49.0) / 49.0 * 100), 2)


def test_spy_is_measured_from_the_real_entry_time_too():
    five = bars([(f"{h}:{m:02d}", 0, 0, 0, 599.0 + i) for i, (h, m) in enumerate(
        [(10, 50), (10, 55), (11, 0), (11, 5), (11, 10), (11, 15), (11, 20)])])
    spy = sc.prepare_spy(five, daily([610.0, 611.0]))
    graded = {"entry": {"price": 4.08, "at": "2026-12-22T11:20:00-05:00"}, "eod": 17.16}
    moves = sc.spy_moves(rec(), graded, spy)
    assert moves["entry"] == 604.0               # SPY at 11:20 (its 11:15 bar), not at the 11:03 alert
    assert moves["eod"] == round((610.0 / 604.0 - 1) * 100, 2)


# --- the refresh ----------------------------------------------------------------------

def _store(monkeypatch, records):
    store = list(records)
    monkeypatch.setattr(sc, "_load", lambda: [dict(r, outcome=dict(r.get("outcome") or {})) for r in store])
    monkeypatch.setattr(sc, "_save", lambda recs: store.__setitem__(slice(None), recs))
    monkeypatch.setattr(sc, "_spy_data", lambda: None)
    return store


def test_todays_alert_from_before_this_change_is_regraded_by_the_refresh(monkeypatch):
    store = _store(monkeypatch, [rec(outcome={"m15": 50.0, "h1": 60.0})])
    asked = []

    def multi(symbols, timeframe=None, days=None, **kw):
        asked.append(str(timeframe))
        if timeframe is not None and "Min" in str(timeframe):
            return {"EZGO": EZGO}
        return {"EZGO": daily([4.78])}

    monkeypatch.setattr(sc.client, "get_multi_bars", multi)
    assert sc.refresh_outcomes(now=datetime(2026, 12, 22, 16, 30, tzinfo=ET)) == 1
    out = store[0]["outcome"]
    assert out["entry"]["price"] == 4.08 and out["m15"] == 11.52 and out["h1"] == 17.16
    assert any("Min" in tf for tf in asked)


def _old(symbol, day, **kw):
    return {**rec(symbol=symbol, date=day, ts=f"{day}T11:03:00-05:00", id=f"{day}:{symbol}",
                  signal_price=None, outcome={"eod": 77.0, "spy": {"beta": 2.0}}, final=True), **kw}


def _day_feed(monkeypatch, fail_days=(), missing=()):
    fetched = []

    def day_bars(symbols, day):
        fetched.append(day)
        if day in fail_days:
            raise RuntimeError("alpaca error")
        d = day.isoformat()
        return {s: bars([("11:05", 10.0, 10.5, 9.9, 10.4), ("15:55", 11.0, 11.1, 10.9, 11.0)], day=d)
                for s in symbols if s not in missing}

    monkeypatch.setattr(sc, "_day_bars", day_bars)
    monkeypatch.setattr(sc.client, "get_multi_bars",
                        lambda symbols, timeframe=None, days=None, **kw: {
                            s: daily([11.0, 11.5, 12.0], start="2026-12-01") for s in symbols} | {
                            s: daily([11.0, 11.5], start="2026-12-08") for s in symbols if s == "B"})
    return fetched


def test_graded_records_stop_asking_for_five_minute_bars(monkeypatch):
    """A movers setup timed 14:40 and graded from 15:00 can never get a 1-hour
    result; one with no trade after it gets nothing more from 5-minute bars."""
    movers = rec(kind="higher_low", symbol="NVDA", ts="2026-12-21T14:40:00-05:00", date="2026-12-21",
                 id="m", signal_price=None, price=100.0,
                 outcome={"entry": {"price": 101.0, "at": "2026-12-21T15:00:00-05:00"}, "m15": 0.5})
    halted = rec(id="h", date="2026-12-21", ts="2026-12-21T11:03:00-05:00",
                 outcome={"entry": {"price": None, "at": None}})
    _store(monkeypatch, [movers, halted])
    asked = []
    monkeypatch.setattr(sc.client, "get_multi_bars",
                        lambda symbols, timeframe=None, days=None, **kw: asked.append(str(timeframe)) or {})
    sc.refresh_outcomes(now=datetime(2026, 12, 22, 10, 0, tzinfo=ET))
    assert not any("Min" in tf for tf in asked)
    # the same movers setup still waiting for its 15-minute result does ask
    _store(monkeypatch, [{**movers, "outcome": {"entry": movers["outcome"]["entry"]}}])
    asked.clear()
    sc.refresh_outcomes(now=datetime(2026, 12, 22, 10, 0, tzinfo=ET))
    assert any("Min" in tf for tf in asked)


def test_the_buy_check_prices_its_cost_from_the_graded_entry():
    from src.scanner import buy_check as bc
    graded = {**rec(stop=3.9), "outcome": {"entry": {"price": 4.08, "at": "x"}, "r": 1.0}}
    assert bc._cost_in_r(graded, 0.2) == pytest.approx(0.2 / ((4.08 - 3.9) / 4.08 * 100))
    assert bc._cost_in_r(rec(price=10.0, stop=9.5), 0.2) == pytest.approx(0.2 / 5.0)


def test_old_records_are_regraded_a_few_days_at_a_time(monkeypatch):
    records = [_old("A", "2026-12-01"), _old("B", "2026-12-08"), _old("C", "2026-12-10"),
               _old("D", "2026-12-10", priced="live"),               # live: left alone
               _old("E", "2026-11-01")]                               # past REGRADE_DAYS: left alone
    fetched = _day_feed(monkeypatch)
    changed = sc._regrade_old(records, DAY)
    assert fetched == [date(2026, 12, 10), date(2026, 12, 8)]       # the newest days first
    assert changed == {"2026-12-10:C", "2026-12-08:B"}
    by = {r["symbol"]: r for r in records}
    assert by["B"]["outcome"]["entry"] == {"price": 10.0, "at": "2026-12-08T11:05:00-05:00"}
    assert by["B"]["outcome"]["eod"] == 10.0 and by["B"]["outcome"]["spy"] == {"beta": 2.0}
    assert by["B"]["final"] is True
    assert by["A"]["outcome"]["eod"] == 77.0                          # next call
    assert by["D"]["outcome"]["eod"] == 77.0 and by["E"]["outcome"]["eod"] == 77.0
    assert sc._regrade_old(records, DAY) == {"2026-12-01:A"}
    assert sc._regrade_old(records, DAY) == set()


def test_a_day_whose_bars_fail_is_tried_again_and_a_stock_with_no_bars_is_ungraded(monkeypatch):
    records = [_old("A", "2026-12-01"), _old("B", "2026-12-08"), _old("C", "2026-12-10"), _old("Z", "2026-12-10")]
    _day_feed(monkeypatch, fail_days=(date(2026, 12, 10),))
    assert sc._regrade_old(records, DAY) == {"2026-12-08:B"}
    assert records[2]["outcome"]["eod"] == 77.0
    # set aside for a while, so the older day goes next instead of the failing one again
    fetched = _day_feed(monkeypatch, missing=("Z",))
    assert sc._regrade_old(records, DAY) == {"2026-12-01:A"} and fetched == [date(2026, 12, 1)]
    assert sc._regrade_old(records, DAY) == set()
    sc._regrade_retry_at.clear()                                     # 30 minutes later
    assert sc._regrade_old(records, DAY) == {"2026-12-10:C", "2026-12-10:Z"}
    assert records[3]["outcome"] == {"entry": {"price": None, "at": None}, "spy": {"beta": 2.0}}


def test_a_record_that_cannot_be_graded_sets_its_day_aside(monkeypatch):
    records = [_old("A", "2026-12-01"), _old("B", "2026-12-08"), _old("C", "2026-12-10")]
    _day_feed(monkeypatch)
    real = sc.evaluate

    def flaky(r, *a, **kw):
        if r["symbol"] == "C":
            raise ValueError("bad bar")
        return real(r, *a, **kw)

    monkeypatch.setattr(sc, "evaluate", flaky)
    assert sc._regrade_old(records, DAY) == {"2026-12-08:B"}
    assert sc._regrade_old(records, DAY) == {"2026-12-01:A"}          # not C's day again


def test_a_day_whose_daily_bars_fail_is_tried_again(monkeypatch):
    records = [_old("B", "2026-12-08")]
    fetched = _day_feed(monkeypatch)

    def down(*a, **kw):
        raise RuntimeError("alpaca down")

    monkeypatch.setattr(sc.client, "get_multi_bars", down)
    assert sc._regrade_old(records, DAY) == set() and fetched == []
    assert records[0]["outcome"]["eod"] == 77.0 and records[0]["final"] is True
    _day_feed(monkeypatch)
    assert sc._regrade_old(records, DAY) == set()                    # set aside
    sc._regrade_retry_at.clear()
    assert sc._regrade_old(records, DAY) == {"2026-12-08:B"}


def test_one_request_per_50_stocks_a_day(monkeypatch):
    records = [_old(f"S{i:03d}", "2026-12-08") for i in range(120)]
    fetched = _day_feed(monkeypatch)
    sizes = []
    real = sc._day_bars
    monkeypatch.setattr(sc, "_day_bars", lambda symbols, day: sizes.append(len(symbols)) or real(symbols, day))
    assert len(sc._regrade_old(records, DAY)) == 120
    assert sizes == [50, 50, 20] and len(fetched) == 3


def test_recent_pending_records_are_left_to_the_regular_refresh(monkeypatch):
    fetched = _day_feed(monkeypatch)
    recent = _old("A", "2026-12-18", final=False, signal_price=2.70)  # no live price, 4 days old, still pending
    assert sc.bar_priced(recent)
    assert sc._regrade_old([recent], DAY) == set() and fetched == []
    today = _old("A", "2026-12-22", final=False, signal_price=2.70)
    assert sc._regrade_old([today], DAY) == set() and fetched == []
    # the same record once final, or past 6 days, is the back-fill's
    assert sc._regrade_old([{**recent, "final": True}], DAY) == {"2026-12-18:A"}
    assert sc._regrade_old([_old("A", "2026-12-15", final=False, signal_price=2.70)], DAY) == {"2026-12-15:A"}


def test_the_refresh_saves_regraded_records(monkeypatch):
    store = _store(monkeypatch, [_old("B", "2026-12-08")])
    _day_feed(monkeypatch)
    assert sc.refresh_outcomes(now=datetime(2026, 12, 22, 12, 0, tzinfo=ET)) == 1
    assert store[0]["outcome"]["entry"]["price"] == 10.0 and store[0]["final"] is True


# --- logging and the alert -----------------------------------------------------------

def test_the_record_keeps_how_it_was_priced_and_when_a_bar_timed_one_was_logged(monkeypatch):
    saved = []
    monkeypatch.setattr(sc, "_load", lambda: [])
    monkeypatch.setattr(sc, "_save", lambda recs: saved.extend(recs))
    now = datetime(2026, 12, 22, 10, 52, 10, tzinfo=ET)
    sc.log_alerts([{"symbol": "AMD", "kind": "v_reversal", "direction": "up", "price": 99.0,
                    "signal_price": 99.0, "priced": "bar"},
                   {"symbol": "NVDA", "kind": "higher_low", "direction": "up", "price": 100.0,
                    "time": "2026-12-22T10:30:00-05:00"}], now=now)
    pattern, movers = saved
    assert pattern["priced"] == "bar" and "logged_at" not in pattern
    assert movers["ts"] == "2026-12-22T10:30:00-05:00" and movers["logged_at"] == "2026-12-22T10:52:10-05:00"
    assert sc.alert_time(movers) == now


def _p(symbol="AMD"):
    return IntradayPattern(symbol=symbol, pattern_type="v_reversal", action="BUY", trigger_price=98.0,
                           extreme_price=95.0, move_pct=-5.0, recovery_pct=40.0, volume_confirmed=True,
                           detected_at=datetime(2026, 12, 22, 16, 0, tzinfo=ET))


def test_attach_says_whether_the_price_is_live():
    live, stale = _p("AMD"), _p("EZGO")
    tp.attach([live, stale], {"AMD": 99.0})
    assert live.priced_live is True and stale.priced_live is False
    assert stale.entry_price == 98.0 and stale.to_dict()["priced_live"] is False
    assert _p().priced_live is None


def test_an_alert_without_a_live_price_says_so():
    from src.notifications import dispatcher
    live, stale = _p("AMD"), _p("EZGO")
    tp.attach([live, stale], {"AMD": 99.0})
    body = dispatcher._format_intraday_body([live, stale])
    lines = body.splitlines()
    ezgo = next(x for x in lines if "EZGO" in x)
    assert ezgo.endswith("stop $95.00, sell by the close (price 15+ min old, check before trading)")
    assert "15+ min" not in next(x for x in lines if "AMD" in x)
    assert "15+ min" not in dispatcher._format_intraday_body([_p()])       # not planned: nothing said


def test_the_loop_records_how_each_pattern_was_priced():
    from src import main
    loop = inspect.getsource(main._intraday_scan_loop)
    assert '"priced": "live" if p.priced_live else "bar",' in loop


def test_the_v_page_shows_the_price_it_was_graded_from():
    from src.scanner import v_page
    graded = v_page._row({**rec(), "outcome": {"entry": {"price": 4.08, "at": "x"}, "eod": 17.16}})
    assert graded["price"] == 2.70 and graded["graded_from"] == 4.08 and graded["no_trade_after"] is False
    halted = v_page._row({**rec(), "outcome": {"entry": {"price": None, "at": None}}})
    assert halted["no_trade_after"] is True
    live = v_page._row(rec(price=2.75))
    assert live["graded_from"] == 2.75 and live["no_trade_after"] is False
