"""Trade plans on intraday pattern alerts, the live price they start from,
and their result in multiples of the risk (R)."""

from __future__ import annotations

import inspect
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pandas as pd
import pytest

from src.scanner import scorecard as sc
from src.scanner import trade_plan as tp
from src.scanner.intraday_patterns import IntradayPattern

NOW = datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc)


def _p(kind, action, trigger, extreme, move_pct=-4.0, symbol="AMD"):
    return IntradayPattern(symbol=symbol, pattern_type=kind, action=action, trigger_price=trigger,
                           extreme_price=extreme, move_pct=move_pct, recovery_pct=40.0,
                           volume_confirmed=True, detected_at=NOW)


# --- where the stop goes -----------------------------------------------------------

@pytest.mark.parametrize("kind, action, extreme, move, stop", [
    ("v_reversal", "BUY", 95.0, -5.0, 95.0),         # the V's low
    ("gap_recovery", "BUY", 90.0, -10.0, 90.0),      # the gap's low
    ("inverted_v", "SELL", 105.0, 5.0, 105.0),       # the top
    ("breakdown", "SELL", 106.0, -6.0, 106.0),       # where the drop started
    ("breakout", "BUY", 106.0, 6.0, 100.0),          # where the run started: 106 / 1.06
])
def test_stop_is_where_the_pattern_is_proven_wrong(kind, action, extreme, move, stop):
    assert tp.stop_level(_p(kind, action, 100.0, extreme, move)) == pytest.approx(stop)


def test_unknown_pattern_has_no_stop():
    assert tp.stop_level(_p("something_new", "BUY", 100.0, 95.0)) is None
    assert tp.stop_level(_p("breakout", "BUY", 100.0, 106.0, move_pct=-100.0)) is None


# --- the plan ----------------------------------------------------------------------

def test_buy_plan_from_the_live_price():
    plan = tp.make_plan(_p("gap_recovery", "BUY", 98.0, 95.0), live=99.0)
    assert plan == {"entry": 99.0, "stop": 95.0, "target": 107.0}        # risk 4, target 2R


@pytest.mark.parametrize("kind", ["v_reversal", "v_reversal_wide"])
def test_a_v_reversal_keeps_its_stop_and_is_held_to_the_close(kind):
    """No target: the V's gains kept building to the close, and a 2R target sold
    the winners early (166 real alerts, 11-27 to 12-18)."""
    assert tp.make_plan(_p(kind, "BUY", 98.0, 95.0), live=99.0) == {"entry": 99.0, "stop": 95.0, "target": None}
    assert tp.make_plan(_p(kind, "BUY", 98.0, 95.0), live=None) == {"entry": 98.0, "stop": 95.0, "target": None}
    # the same limits as any plan: none past the stop or over 15% away
    assert tp.make_plan(_p(kind, "BUY", 98.0, 95.0), live=94.0) is None
    assert tp.make_plan(_p(kind, "BUY", 100.0, 84.0), live=100.0) is None


@pytest.mark.parametrize("kind, action, extreme, move", [
    ("breakout", "BUY", 103.0, 6.0), ("gap_recovery", "BUY", 95.0, -5.0),      # breakout stop 103 / 1.06
    ("inverted_v", "SELL", 105.0, 5.0), ("breakdown", "SELL", 104.0, -4.0)])
def test_every_other_pattern_keeps_its_2r_target(kind, action, extreme, move):
    plan = tp.make_plan(_p(kind, action, 100.0, extreme, move), live=100.0)
    assert plan is not None
    risk = abs(100.0 - plan["stop"])
    assert plan["target"] == pytest.approx(100.0 + (2 if action == "BUY" else -2) * risk, abs=1e-3)


def test_sell_plan_mirrors():
    plan = tp.make_plan(_p("inverted_v", "SELL", 102.0, 105.0, 5.0), live=101.0)
    assert plan == {"entry": 101.0, "stop": 105.0, "target": 93.0}


@pytest.mark.parametrize("live", [None, 0, -1.0, "x"])
def test_without_a_live_price_the_plan_starts_from_the_trigger(live):
    assert tp.make_plan(_p("v_reversal", "BUY", 98.0, 95.0), live=live)["entry"] == 98.0


@pytest.mark.parametrize("kind, action, extreme, live", [
    ("v_reversal", "BUY", 95.0, 94.9),     # fell back under the V's low before the alert went out
    ("v_reversal", "BUY", 95.0, 95.0),     # no risk, no plan
    ("inverted_v", "SELL", 105.0, 105.1),  # back over the top
])
def test_no_plan_once_the_pattern_has_broken(kind, action, extreme, live):
    assert tp.make_plan(_p(kind, action, 100.0, extreme, 5.0), live=live) is None


def test_risk_limit_boundary():
    assert tp.make_plan(_p("gap_recovery", "BUY", 100.0, 85.0), live=100.0) is not None     # 15.0%
    assert tp.make_plan(_p("gap_recovery", "BUY", 100.0, 84.99), live=100.0) is None        # 15.01%


def test_sell_risk_limit_boundary():
    assert tp.make_plan(_p("inverted_v", "SELL", 10.0, 11.5, 5.0), live=10.0) is not None   # 15%
    assert tp.make_plan(_p("inverted_v", "SELL", 10.0, 11.51, 5.0), live=10.0) is None


def test_attach_sets_the_fields_and_counts():
    a, b = _p("v_reversal", "BUY", 98.0, 95.0, symbol="A"), _p("v_reversal", "BUY", 98.0, 95.0, symbol="B")
    assert tp.attach([a, b], {"A": 99.0, "B": 94.0}) == 1
    assert (a.entry_price, a.stop_price, a.target_price) == (99.0, 95.0, None)      # a V: held to the close
    # B fell under its V's low: no plan, but the live price is still its entry
    assert (b.entry_price, b.stop_price, b.target_price) == (94.0, None, None)
    assert a.to_dict()["stop_price"] == 95.0 and a.to_dict()["target_price"] is None and b.to_dict()["stop_price"] is None
    g = _p("gap_recovery", "BUY", 98.0, 95.0, symbol="G")
    assert tp.attach([g], {"G": 99.0}) == 1 and (g.stop_price, g.target_price) == (95.0, 107.0)


def test_the_live_price_is_the_entry_even_without_a_plan():
    wide = _p("gap_recovery", "BUY", 100.0, 80.0)              # 20% risk: no plan
    tp.attach([wide], {"AMD": 101.0})
    assert (wide.entry_price, wide.stop_price, wide.target_price) == (101.0, None, None)
    assert not tp.broken(wide)
    none = _p("gap_recovery", "BUY", 98.0, 95.0)                # no live price: planned from the trigger
    tp.attach([none], {})
    assert (none.entry_price, none.stop_price, none.target_price) == (98.0, 95.0, 104.0)


@pytest.mark.parametrize("kind, action, extreme, move, live, is_broken", [
    ("v_reversal", "BUY", 95.0, -5.0, 94.0, True),
    ("v_reversal", "BUY", 95.0, -5.0, 95.0, True),       # at the low is broken too
    ("v_reversal", "BUY", 95.0, -5.0, 95.01, False),
    ("inverted_v", "SELL", 105.0, 5.0, 105.0, True),
    ("inverted_v", "SELL", 105.0, 5.0, 104.99, False),
    ("breakout", "BUY", 106.0, 6.0, 99.0, True),          # back under the run's start
])
def test_broke_before_sending(kind, action, extreme, move, live, is_broken):
    p = _p(kind, action, 100.0, extreme, move)
    tp.attach([p], {"AMD": live})
    assert tp.broken(p) is is_broken
    keep, gone = tp.split_broken([p])
    assert (gone == [p]) is is_broken and (keep == [p]) is (not is_broken)


def test_no_live_price_is_never_broken():
    p = _p("v_reversal", "BUY", 98.0, 95.0)
    assert not tp.broken(p) and tp.split_broken([p]) == ([p], [])


# --- the live price ----------------------------------------------------------------

@pytest.fixture
def trades(monkeypatch):
    seen = {}

    class Client:
        def get_stock_latest_trade(self, req):
            seen["symbols"], seen["feed"] = req.symbol_or_symbols, str(req.feed)
            if seen.get("raise"):
                raise ConnectionError("down")
            return seen.get("reply", {})

    from src.data import client as data_client
    monkeypatch.setattr(data_client, "_get_data_client", lambda: Client())
    return seen


def _t(price, age_s, naive=False):
    ts = NOW - timedelta(seconds=age_s)
    return SimpleNamespace(price=price, timestamp=ts.replace(tzinfo=None) if naive else ts)


def test_live_prices_from_iex_recent_trades_only(trades):
    from src.data import live_price as lp
    trades["reply"] = {"A": _t(10.0, 5), "B": _t(20.0, lp.MAX_AGE_SECONDS), "C": _t(30.0, lp.MAX_AGE_SECONDS + 1),
                       "D": _t(0.0, 1), "E": _t(None, 1), "F": _t(40.0, 5, naive=True)}
    out = lp.last_trades(["A", "B", "C", "D", "E", "F", "G", "A"], now=NOW)
    assert out == {"A": 10.0, "B": 20.0, "F": 40.0}
    assert "iex" in trades["feed"].lower() and trades["symbols"] == ["A", "B", "C", "D", "E", "F", "G"]


def test_only_plain_tickers_are_asked_for(trades):
    """A crypto pair or a dotted symbol in the watchlist must not make Alpaca
    refuse the request for every alert."""
    from src.data import live_price as lp
    trades["reply"] = {"AMD": _t(10.0, 1)}
    assert lp.last_trades(["AMD", "BTC/USD", "BRK.B", "amd", ""], now=NOW) == {"AMD": 10.0}
    assert trades["symbols"] == ["AMD"]


def test_live_prices_never_raise(trades):
    from src.data import live_price as lp
    trades["raise"] = True
    assert lp.last_trades(["A"], now=NOW) == {}
    trades.clear()
    assert lp.last_trades([], now=NOW) == {} and "symbols" not in trades


# --- the result in R -------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _no_spy(monkeypatch):
    """SPY's bars (scorecard._spy_data) would add requests to the ones these tests count."""
    monkeypatch.setattr(sc, "_spy_data", lambda: None)


def _rec(direction="up", price=100.0, stop=95.0, target=110.0, day="2026-12-14", ts="2026-12-14T10:00:00-05:00"):
    return {"id": "x", "ts": ts, "date": day, "symbol": "AMD", "kind": "v_reversal", "direction": direction,
            "price": price, "stop": stop, "target": target, "outcome": {}, "final": False}


def _bars(rows, start="2026-12-14 10:05"):
    idx = pd.date_range(pd.Timestamp(start, tz="America/New_York"), periods=len(rows), freq="5min")
    return pd.DataFrame([{"open": c, "high": h, "low": l, "close": c, "volume": 1} for h, l, c in rows], index=idx)


def _daily(close, day="2026-12-14"):
    return pd.DataFrame({"close": [close]}, index=pd.DatetimeIndex([pd.Timestamp(day, tz="UTC") + pd.Timedelta(hours=5)]))


@pytest.mark.parametrize("bars, close, r", [
    ([(111, 100, 110)], 105.0, 2.0),            # target first
    ([(101, 94, 96)], 105.0, -1.0),             # stop first
    ([(112, 94, 100)], 105.0, -1.0),            # both in one bar: the worse
    ([(104, 97, 103)], 103.0, 0.6),             # neither: +3% at the close over 5% risk
    ([(104, 97, 98)], 98.0, -0.4),
])
def test_r_at_the_end_of_the_day(bars, close, r):
    out = sc.evaluate(_rec(), _bars(bars), _daily(close), today=date(2026, 12, 15))
    assert out["r"] == r


def test_r_for_a_sell():
    rec = _rec(direction="down", price=100.0, stop=105.0, target=90.0)
    assert sc.evaluate(rec, _bars([(101, 89, 90)]), _daily(92.0), today=date(2026, 12, 15))["r"] == 2.0
    assert sc.evaluate(rec, _bars([(104, 98, 99)]), _daily(98.0), today=date(2026, 12, 15))["r"] == 0.4


def test_no_r_on_the_day_or_without_a_plan():
    assert "r" not in sc.evaluate(_rec(), _bars([(111, 100, 110)]), _daily(105.0), today=date(2026, 12, 14))
    assert "r" not in sc.evaluate(_rec(stop=None, target=None), _bars([(111, 100, 110)]), _daily(105.0),
                                  today=date(2026, 12, 15))
    assert sc._r_multiple(_rec(stop=100.0), {"first_touch": "neither", "eod": 1.0}) is None   # no risk


def test_after_hours_prints_do_not_touch_the_stop():
    """Closed between stop and target; a thin print through the stop at 16:05
    is not the stop being hit."""
    bars = _bars([(104, 97, 103)] * 71 + [(103, 90, 92)], start="2026-12-14 10:05")
    assert bars.index[-1].strftime("%H:%M") == "16:00"
    out = sc.evaluate(_rec(), bars, _daily(103.0), today=date(2026, 12, 15))
    assert out["first_touch"] == "neither" and out["r"] == 0.6


def test_r_arrives_through_the_real_refresh_the_day_after(monkeypatch):
    """The 15-minute and 1-hour results come in on the alert's own day; the
    first touch and R need the day's 5-minute bars again the next day."""
    rec = {**_rec(), "outcome": {"m15": 1.0, "h1": 2.0}}
    store = [rec]
    monkeypatch.setattr(sc, "_load", lambda: [dict(r, outcome=dict(r["outcome"])) for r in store])
    monkeypatch.setattr(sc, "_save", lambda recs: store.__setitem__(slice(None), recs))
    asked = []

    def multi_bars(symbols, timeframe=None, days=None, **kw):
        asked.append((tuple(symbols), str(timeframe)))
        if timeframe is not None and "Min" in str(timeframe):
            return {"AMD": _bars([(111, 100, 110)])}
        return {"AMD": _daily(105.0)}

    monkeypatch.setattr(sc.client, "get_multi_bars", multi_bars)
    assert sc.refresh_outcomes(now=datetime(2026, 12, 15, 10, 0, tzinfo=sc.ET)) == 1
    out = store[0]["outcome"]
    assert out["first_touch"] == "target" and out["r"] == 2.0 and out["eod"] == 5.0
    assert any("Min" in tf for _, tf in asked)
    # once the first touch is in, no more 5-minute bars for it
    asked.clear()
    sc.refresh_outcomes(now=datetime(2026, 12, 16, 10, 0, tzinfo=sc.ET))
    assert not any("Min" in tf for _, tf in asked)


def test_no_five_minute_bars_for_alerts_without_a_plan_the_day_after(monkeypatch):
    rec = {**_rec(stop=None, target=None), "outcome": {"m15": 1.0, "h1": 2.0}}
    monkeypatch.setattr(sc, "_load", lambda: [rec])
    monkeypatch.setattr(sc, "_save", lambda recs: None)
    asked = []
    monkeypatch.setattr(sc.client, "get_multi_bars",
                        lambda symbols, timeframe=None, days=None, **kw: asked.append(str(timeframe)) or {})
    sc.refresh_outcomes(now=datetime(2026, 12, 15, 10, 0, tzinfo=sc.ET))
    assert not any("Min" in tf for tf in asked)


def test_summary_reports_r():
    recs = [{"kind": "v_reversal", "direction": "up", "outcome": {"r": v}} for v in (2.0, -1.0, -1.0, 0.5)]
    row = sc.summarize(recs)[0]
    assert row["r"] == {"n": 4, "avg": 0.12, "win_pct": 50.0}
    assert sc.summarize([{"kind": "x", "direction": "up", "outcome": {}}])[0]["r"] is None


def test_the_record_keeps_the_signal_price(monkeypatch):
    saved = []
    monkeypatch.setattr(sc, "_load", lambda: [])
    monkeypatch.setattr(sc, "_save", lambda recs: saved.extend(recs))
    sc.log_alerts([{"symbol": "AMD", "kind": "v_reversal", "direction": "up", "price": 99.0,
                    "signal_price": 98.0, "stop": 95.0, "target": 107.0}])
    assert saved[0]["price"] == 99.0 and saved[0]["signal_price"] == 98.0 and saved[0]["target"] == 107.0


# --- the message and the wiring ----------------------------------------------------------

def test_message_shows_the_live_entry_and_the_plan():
    from src.notifications import dispatcher
    p = _p("v_reversal", "BUY", 98.0, 95.0, -5.0)
    tp.attach([p], {"AMD": 99.0})
    assert "V↑ AMD BUY $99.00 (-5.0%/+40.0%) stop $95.00, sell by the close" in dispatcher._format_intraday_body([p])
    assert "target" not in dispatcher._format_intraday_body([p])
    g = _p("gap_recovery", "BUY", 98.0, 95.0, -5.0)
    tp.attach([g], {"AMD": 99.0})
    assert "stop $95.00, target $107.00" in dispatcher._format_intraday_body([g])
    assert "close" not in dispatcher._format_intraday_body([g])
    bare = _p("v_reversal", "BUY", 98.0, 95.0, -5.0)
    assert "V↑ AMD BUY $98.00 (-5.0%/+40.0%)" in dispatcher._format_intraday_body([bare])
    assert "stop" not in dispatcher._format_intraday_body([bare])


def test_a_sell_says_so_so_its_target_below_reads_right():
    """A breakdown expects a fall: target below the price, stop above."""
    from src.notifications import dispatcher
    p = _p("breakdown", "SELL", 100.0, 103.0, -3.0, symbol="KORU")
    tp.attach([p], {"KORU": 100.0})
    assert "↓ KORU SELL $100.00 (-3.0%/+40.0%) stop $103.00, target $94.00" in dispatcher._format_intraday_body([p])
    unknown = _p("breakdown", "", 100.0, 103.0, -3.0, symbol="KORU")
    assert "↓ KORU $100.00 (" in dispatcher._format_intraday_body([unknown])        # no side when it is not known


def test_the_loop_plans_before_it_saves_scores_and_sends():
    from src import main
    loop = inspect.getsource(main._intraday_scan_loop)
    plan = loop.index("trade_plan.attach(patterns, live_price.last_trades([p.symbol for p in patterns]))")
    assert plan < loop.index('save_intraday_latest([p.to_dict() for p in patterns if p.universe != "wide"])') < loop.index(
        "_score(scorecard, [")
    assert '"price": p.entry_price or p.trigger_price, "signal_price": p.trigger_price,' in loop
    assert '"stop": p.stop_price, "target": p.target_price,' in loop
    broke = loop.index("new_patterns, broke = trade_plan.split_broken(new_patterns)")
    assert loop.index("new_patterns, _ = alert_mute.split(") < broke < loop.index(
        "new_patterns, held = alert_rules.claim(new_patterns)")
    assert loop.index("_score(scorecard, [") < broke


# --- a plan without a target: the stop, otherwise the close (V-reversals) -----------------

@pytest.mark.parametrize("bars, close, touch, r", [
    ([(120, 97, 118)], 104.0, "neither", 0.8),     # ran past where a 2R target was: still held, +4% / 5%
    ([(101, 94, 96)], 105.0, "stop", -1.0),        # stop first, even though it closed up
    ([(112, 94, 100)], 105.0, "stop", -1.0),       # a high and the stop in one bar: the stop
    ([(104, 97, 98)], 97.0, "neither", -0.6),      # closed down without touching the stop
])
def test_a_plan_without_a_target_is_the_stop_or_the_close(bars, close, touch, r):
    out = sc.evaluate(_rec(target=None), _bars(bars), _daily(close), today=date(2026, 12, 15))
    assert out["first_touch"] == touch and out["r"] == r


def test_a_sell_without_a_target_is_mirrored():
    rec = _rec(direction="down", price=100.0, stop=105.0, target=None)
    out = sc.evaluate(rec, _bars([(101, 80, 90)]), _daily(97.0), today=date(2026, 12, 15))
    assert out["first_touch"] == "neither" and out["r"] == 0.6           # fell 3% over 5% risk
    assert sc.evaluate(rec, _bars([(106, 99, 104)]), _daily(97.0), today=date(2026, 12, 15))["r"] == -1.0


def test_no_r_without_a_stop_or_before_the_close_even_without_a_target():
    assert "r" not in sc.evaluate(_rec(stop=None, target=None), _bars([(104, 97, 103)]), _daily(103.0),
                                  today=date(2026, 12, 15))
    assert "r" not in sc.evaluate(_rec(target=None), _bars([(104, 97, 103)]), _daily(103.0), today=date(2026, 12, 14))
    assert sc._r_multiple(_rec(target=None), {"eod": 1.0}) is None                     # no first touch yet
    assert sc._r_multiple(_rec(target=None), {"first_touch": "neither"}) is None       # no close yet
    assert sc._r_multiple(_rec(target=None), {"first_touch": "target", "eod": 3.0}) == 0.6   # cannot happen; no crash


def test_a_v_without_a_target_gets_its_r_through_the_real_refresh(monkeypatch):
    """The day after, its 5-minute bars are fetched for the stop, like any plan."""
    rec = {**_rec(target=None), "outcome": {"m15": 1.0, "h1": 2.0}}
    store = [rec]
    monkeypatch.setattr(sc, "_load", lambda: [dict(r, outcome=dict(r["outcome"])) for r in store])
    monkeypatch.setattr(sc, "_save", lambda recs: store.__setitem__(slice(None), recs))

    def multi_bars(symbols, timeframe=None, days=None, **kw):
        if timeframe is not None and "Min" in str(timeframe):
            return {"AMD": _bars([(111, 100, 110)])}
        return {"AMD": _daily(105.0)}

    monkeypatch.setattr(sc.client, "get_multi_bars", multi_bars)
    assert sc.refresh_outcomes(now=datetime(2026, 12, 15, 10, 0, tzinfo=sc.ET)) == 1
    out = store[0]["outcome"]
    assert out["first_touch"] == "neither" and out["eod"] == 5.0 and out["r"] == 1.0


def test_a_v_is_logged_without_a_target(monkeypatch):
    saved = []
    monkeypatch.setattr(sc, "_load", lambda: [])
    monkeypatch.setattr(sc, "_save", lambda recs: saved.extend(recs))
    p = _p("v_reversal", "BUY", 98.0, 95.0)
    tp.attach([p], {"AMD": 99.0})
    sc.log_alerts([{"symbol": "AMD", "kind": "v_reversal", "direction": "up", "price": p.entry_price,
                    "stop": p.stop_price, "target": p.target_price}])
    assert (saved[0]["stop"], saved[0]["target"]) == (95.0, None)


def test_r_at_the_target_uses_the_alerts_own_target():
    """Movers-screen setups carry their own target: 1.5R here."""
    rec = _rec(price=100.0, stop=98.0, target=103.0)
    assert sc.evaluate(rec, _bars([(103.5, 99, 103)]), _daily(102.0), today=date(2026, 12, 15))["r"] == 1.5


@pytest.mark.parametrize("ts, outcome, plan, day, fetches", [
    ("2026-12-14T15:30:00-05:00", {"m15": 1.0}, False, 15, False),   # 1-hour result can't arrive
    ("2026-12-14T15:00:00-05:00", {"m15": 1.0}, False, 15, False),   # 16:00 is past the 15:55 bar
    ("2026-12-14T14:55:00-05:00", {"m15": 1.0}, False, 15, True),    # 15:55 bar: still reachable
    ("2026-12-14T15:41:00-05:00", {}, False, 15, False),             # neither can arrive
    ("2026-12-14T15:40:00-05:00", {}, False, 15, True),              # the 15:55 bar gives m15
    ("2026-12-14T15:30:00-05:00", {"m15": 1.0}, True, 15, True),     # planned: first touch the day after
    ("2026-12-14T15:57:00-05:00", {}, True, 15, False),              # after the last bar: no first touch
    ("2026-12-14T10:00:00-05:00", {"m15": 1.0, "h1": 1.0}, True, 21, False),   # past 6 days
])
def test_bars_are_fetched_only_for_results_that_can_still_arrive(monkeypatch, ts, outcome, plan, day, fetches):
    rec = {**_rec(ts=ts), "outcome": dict(outcome)}
    if not plan:
        rec.update(stop=None, target=None)
    monkeypatch.setattr(sc, "_load", lambda: [dict(rec, outcome=dict(rec["outcome"]))])
    monkeypatch.setattr(sc, "_save", lambda recs: None)
    asked = []
    monkeypatch.setattr(sc.client, "get_multi_bars",
                        lambda symbols, timeframe=None, days=None, **kw: asked.append(str(timeframe)) or {})
    sc.refresh_outcomes(now=datetime(2026, 12, day, 10, 0, tzinfo=sc.ET))
    assert any("Min" in tf for tf in asked) is fetches
