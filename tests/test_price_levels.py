"""The chart's price levels: broken trendlines dropped, patterns confirmed
before their targets count, Fibonacci levels labelled for what they are
(src/signals/trendlines.py, chart_patterns.py, price_projection.py)."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.signals import chart_patterns as cp
from src.signals import price_projection as pp
from src.signals import trendlines as tl

FIXTURE = Path(__file__).parent / "fixtures" / "sndk_daily_2026-12-18.json"


def frame(closes, highs=None, lows=None, start="2026-06-01"):
    closes = np.asarray(closes, dtype=float)
    highs = closes * 1.01 if highs is None else np.asarray(highs, dtype=float)
    lows = closes * 0.99 if lows is None else np.asarray(lows, dtype=float)
    idx = pd.bdate_range(start, periods=len(closes), tz="UTC")
    return pd.DataFrame({"open": closes, "high": highs, "low": lows, "close": closes, "volume": 1e6}, index=idx)


def sndk():
    bars = json.loads(FIXTURE.read_text())
    return pd.DataFrame([{k: b[k] for k in ("open", "high", "low", "close", "volume")} for b in bars],
                        index=pd.to_datetime([b["timestamp"] for b in bars]))


def line(trend, start_idx, start, end_idx, end):
    slope = (end - start) / (end_idx - start_idx)
    return {"trend_type": trend, "start_idx": start_idx, "end_idx": end_idx, "slope": slope,
            "intercept": start - slope * start_idx, "touches": 3}


# ---- broken lines

def test_an_uptrend_line_breaks_on_a_close_3_percent_below_it():
    up = line("uptrend", 0, 100.0, 10, 110.0)                     # +1 a bar: 120 at bar 20
    holding = frame([100 + i for i in range(20)] + [117.0])        # 117 vs 120: 2.5% below
    assert tl.broken_at(up, holding) is None
    broke = frame([100 + i for i in range(20)] + [116.0])          # 3.3% below
    assert tl.broken_at(up, broke) == 20


def test_a_downtrend_line_breaks_on_a_close_3_percent_above_it():
    down = line("downtrend", 0, 120.0, 10, 110.0)                  # -1 a bar: 100 at bar 20
    assert tl.broken_at(down, frame([120 - i for i in range(20)] + [102.9])) is None
    assert tl.broken_at(down, frame([120 - i for i in range(20)] + [103.1])) == 20


def test_only_closes_after_the_last_touch_count_and_a_line_through_zero_is_broken():
    up = line("uptrend", 0, 100.0, 10, 110.0)
    early_dip = frame([100.0, 50.0] + [102 + i for i in range(19)])  # the dip is before the last touch
    assert tl.broken_at(up, early_dip) is None
    falling = line("downtrend", 0, 10.0, 5, 5.0)                    # reaches zero at bar 10
    under = [max(0.1, 9.5 - i) for i in range(12)]                  # always below the line
    assert tl.broken_at(falling, frame(under)) == 10
    assert tl.line_value(up, 20) == pytest.approx(120.0)


# ---- the real case: SNDK on 2026-12-18

def test_sndk_broken_uptrend_lines_are_gone():
    df = sndk()
    a = tl.analyze_trendlines(df)
    assert a["uptrends"] == []                                       # all three broke in October
    every = tl.detect_uptrend_lines(df, drop_broken=False)
    assert every and all(x["broken_idx"] is not None for x in every)
    assert all(tl.line_value(x, len(df) - 1) > 190 for x in every)  # the old $191 and $228 "targets"


def test_sndk_fresh_break_of_its_downtrend_line():
    df = sndk()
    (b,) = tl.analyze_trendlines(df)["recent_breaks"]
    assert b["trend_type"] == "downtrend" and b["touches"] == 3
    assert str(b["broken_time"])[:10] == "2026-12-17" and b["value_now"] == pytest.approx(90.29, abs=0.01)


def test_sndk_levels():
    df = sndk()
    levels = pp.project_price_zones(df, cp.detect_all_patterns(df), tl.analyze_trendlines(df))
    by_price = {lv["price"]: lv for lv in levels}
    assert 228.56 not in by_price and 191.68 not in by_price and 74.09 not in by_price
    assert by_price[90.29]["kind"] == "support" and "often turns into support" in by_price[90.29]["reason"]
    assert by_price[96.3]["kind"] == "resistance" and "would confirm it; target then $160.77" in by_price[96.3]["reason"]
    assert by_price[153.84]["kind"] == "resistance" and "possible resistance on a bounce" in by_price[153.84]["reason"]
    assert [lv["price"] for lv in levels] == sorted((lv["price"] for lv in levels), key=lambda p: abs(p - 92.32))
    assert all(46.16 <= lv["price"] <= 184.64 for lv in levels) and len(levels) <= pp.MAX_LEVELS
    assert all(lv["confidence"] is None and lv["estimated_days"] is None for lv in levels)
    assert not any(lv["kind"] == "target" for lv in levels)          # nothing confirmed, nothing to aim at


def test_sndk_wedge_waits_for_its_last_lower_high():
    df = sndk()
    wedge = next(p for p in cp.detect_all_patterns(df) if p["pattern_type"] == "falling_wedge")
    assert wedge["trigger_price"] == 96.3 and wedge["confirmed"] is False and wedge["target_price"] == 160.77
    up = df.copy()
    up.iloc[-1, up.columns.get_loc("close")] = 97.0                  # a close above $96.30
    wedge = next(p for p in cp.detect_all_patterns(up) if p["pattern_type"] == "falling_wedge")
    assert wedge["confirmed"] is True
    levels = pp.project_price_zones(up, [wedge], {"uptrends": [], "downtrends": [], "recent_breaks": []})
    target = next(lv for lv in levels if lv["kind"] == "target")
    assert target["price"] == 160.77 and "confirmed, it closed above $96.30" in target["reason"]


def test_the_route_summary_mentions_the_break():
    from src.api.routes import _compute_technical_analysis
    ta = _compute_technical_analysis(sndk())
    assert "Broke above a 3-touch downtrend line on Dec 17." in ta.trend_summary
    assert ta.projections and all(p.kind in ("target", "resistance", "support") and p.confidence is None
                                  for p in ta.projections)
    assert not any(t.trend_type == "uptrend" for t in ta.trendlines)
    wedge = next(p for p in ta.patterns if p.pattern_type == "falling_wedge")
    assert wedge.trigger_price == 96.3 and wedge.confirmed is False


# ---- patterns confirm before their targets count

@pytest.mark.parametrize("bias, trigger, close, expected", [
    ("bullish", 100.0, 100.01, True), ("bullish", 100.0, 100.0, False), ("bearish", 100.0, 99.99, True),
    ("bearish", 100.0, 100.0, False), ("neutral", 100.0, 120.0, None), ("bullish", None, 120.0, None), (None, 100.0, 1.0, None)])
def test_confirmed(bias, trigger, close, expected):
    assert cp.confirmed(bias, trigger, close) is expected


def _double_bottom(last_close):
    """Lows of 80 (bar 10) and 80.5 (bar 24) with a peak of 100 between (bar 17), then a climb to the last close."""
    closes = ([100.0] * 5 + list(np.linspace(98, 80, 6)) + list(np.linspace(83, 100, 7)) + list(np.linspace(97, 80.5, 7))
              + list(np.linspace(83, 93, 8)) + [93.5, 94, 94.5, 95, 95.5, 96, last_close])
    return frame(closes)


def test_a_double_bottom_target_needs_a_close_above_its_peak():
    below = [p for p in cp.detect_all_patterns(_double_bottom(95.0)) if p["pattern_type"] == "double_bottom"]
    above = [p for p in cp.detect_all_patterns(_double_bottom(102.0)) if p["pattern_type"] == "double_bottom"]
    assert below and above
    assert below[0]["confirmed"] is False and above[0]["confirmed"] is True
    assert below[0]["trigger_price"] == pytest.approx(101.0)          # the peak between (a high 1% above the close)
    empty = {"uptrends": [], "downtrends": [], "recent_breaks": []}
    lv = pp.project_price_zones(_double_bottom(95.0), below, empty)
    assert [(x["kind"], x["price"]) for x in lv if "Double Bottom" in x["label"]] == [("resistance", 101.0)]
    lv = pp.project_price_zones(_double_bottom(102.0), above, empty)
    assert any(x["kind"] == "target" and x["label"] == "Double Bottom target" for x in lv)


def test_every_pattern_with_a_target_has_a_trigger():
    from src.signals import chart_patterns
    src = Path(chart_patterns.__file__).read_text()
    # each dict that sets a target sets a trigger beside it
    for name in ("head_and_shoulders", "inverse_head_and_shoulders", "double_top", "double_bottom",
                 "cup_and_handle", "rising_wedge", "falling_wedge"):
        i = src.index(f'"pattern_type": "{name}"')
        assert '"trigger_price"' in src[i:i + 900], name
    assert '"trigger_price": round(breakout_level, 2) if breakout_level else None' in src     # triangles


# ---- Fibonacci levels say what they are

def _swing(prices):
    return frame(prices, highs=np.asarray(prices) + 1, lows=np.asarray(prices) - 1)


def test_after_a_fall_retracements_are_resistance_and_extensions_targets_down():
    fall = list(np.linspace(150, 200, 10)) + list(np.linspace(199, 100, 25)) + list(np.linspace(102, 120, 10))
    out = pp.fibonacci_levels(_swing(fall))
    res = [x for x in out if x["kind"] == "resistance"]
    assert res and all(x["price"] > 120 and "possible resistance on a bounce" in x["reason"] for x in res)
    assert all(x["projection_type"] == "bearish" and x["confidence"] is None for x in res)
    tgt = [x for x in out if x["kind"] == "target"]
    assert all(x["price"] < 120 and x["projection_type"] == "bearish" and "if the fall continues" in x["reason"] for x in tgt)


def test_after_a_rise_retracements_are_support_and_extensions_targets_up():
    # a pullback to 170, below the 23.6% level (about 177): that one is not support any more
    rise = list(np.linspace(150, 100, 10)) + list(np.linspace(101, 200, 25)) + list(np.linspace(198, 170, 10))
    out = pp.fibonacci_levels(_swing(rise))
    sup = [x for x in out if x["kind"] == "support"]
    assert [x["label"] for x in sup] == ["Fib 38.2%", "Fib 50.0%", "Fib 61.8%"]
    assert all(x["price"] < 170 and "possible support on a pullback" in x["reason"] for x in sup)
    assert all(x["projection_type"] == "bullish" for x in sup)
    tgt = [x for x in out if x["kind"] == "target"]
    assert tgt and all(x["price"] > 170 and x["projection_type"] == "bullish" for x in tgt)


# ---- how the list is put together

def test_order_dedup_and_limits(monkeypatch):
    df = frame([100.0] * 40)
    pats = [{"pattern_type": "double_bottom", "bias": "bullish", "trigger_price": 104.0, "target_price": 120.0,
             "confirmed": True}]
    tla = {"uptrends": [line("uptrend", 0, 80.0, 30, 95.0)], "downtrends": [line("downtrend", 0, 140.0, 30, 115.0)],
           "recent_breaks": [{"trend_type": "downtrend", "touches": 3, "broken_time": pd.Timestamp("2026-12-17"),
                              "value_now": 119.5}]}
    monkeypatch.setattr(pp, "fibonacci_levels", lambda d: [
        pp._level(250.0, "resistance", "Fib 23.6%", "far above"),          # more than double: left out
        pp._level(101.0, "resistance", "Fib 38.2%", "near")])
    levels = pp.project_price_zones(df, pats, tla)
    prices = [lv["price"] for lv in levels]
    assert prices == sorted(prices, key=lambda p: abs(p - 100.0))
    assert 250.0 not in prices
    # the confirmed target (120) is kept and the break at 119.5 (within 1%) is left out
    assert 120.0 in prices and 119.5 not in prices
    kinds = {lv["price"]: lv["kind"] for lv in levels}
    assert kinds[120.0] == "target"
    up_now, down_now = round(tl.line_value(tla["uptrends"][0], 39), 2), round(tl.line_value(tla["downtrends"][0], 39), 2)
    assert kinds[up_now] == "support" and kinds[down_now] == "resistance"
    monkeypatch.setattr(pp, "MAX_LEVELS", 2)
    assert len(pp.project_price_zones(df, pats, tla)) == 2


def test_the_model_takes_levels_without_odds():
    from src.data.models import ChartPattern, PriceProjection
    p = PriceProjection(price=1.0, kind="support", label="Fib 38.2%", reason="x", projection_type="bullish")
    assert p.confidence is None and p.estimated_days is None
    old = PriceProjection(price=1.0, confidence=0.5, reason="x", projection_type="bullish", estimated_days=3)
    assert old.kind == "target"
    assert ChartPattern(pattern_type="x", confidence=0.6).confirmed is None



def test_fresh_breaks_are_three_touch_lines_broken_lately(monkeypatch):
    df = frame([100.0] * 40)
    def mk(trend, touches, broken_idx, end=100.0):
        lv = line(trend, 0, 120.0 if trend == "downtrend" else 80.0, 20, end)
        return {**lv, "touches": touches, "broken_idx": broken_idx}
    downs = [mk("downtrend", 2, 35), mk("downtrend", 3, 25), mk("downtrend", 4, 33), mk("downtrend", 3, None)]
    ups = [mk("uptrend", 3, 38, end=110.0)]                                   # now 138.5, above the close of 100
    out = tl.recent_breaks(df, candidates=(downs, ups))
    # the 2-touch break and the one 14 bars back are left out; of the rest, the most touched each way
    assert [(b["trend_type"], b["touches"], b["broken_idx"]) for b in out] == [("downtrend", 4, 33), ("uptrend", 3, 38)]
    assert str(out[0]["broken_time"])[:10] == str(df.index[33])[:10]
    assert out[0]["value_now"] == round(tl.line_value(downs[2], 39), 2)
    assert tl.recent_breaks(df, within=1, candidates=(downs, ups)) == [
        {**ups[0], "broken_time": df.index[38], "value_now": round(tl.line_value(ups[0], 39), 2)}]
    ten_back = {**mk("downtrend", 3, 29)}                                     # exactly 10 bars back still counts
    assert [b["broken_idx"] for b in tl.recent_breaks(df, candidates=([ten_back], []))] == [29]
    eleven_back = {**mk("downtrend", 3, 28)}
    assert tl.recent_breaks(df, candidates=([eleven_back], [])) == []


def test_a_two_touch_line_is_not_enough_for_a_break(monkeypatch):
    df = frame([100.0] * 40)
    two = {**line("downtrend", 0, 120.0, 20, 100.0), "touches": 2, "broken_idx": 37}
    assert tl.recent_breaks(df, candidates=([two], [])) == []



def test_a_break_the_price_went_back_across_has_failed():
    df = frame([100.0] * 40)
    # broke above a downtrend line at bar 35, but the line is now 105, above the close of 100
    failed = {**line("downtrend", 0, 125.0, 20, 115.0), "touches": 3, "broken_idx": 35}
    assert tl.recent_breaks(df, candidates=([failed], [])) == []
    held = {**line("downtrend", 0, 120.0, 20, 100.0), "touches": 3, "broken_idx": 35}       # now 81
    assert len(tl.recent_breaks(df, candidates=([held], []))) == 1
    back_up = {**line("uptrend", 0, 80.0, 20, 90.0), "touches": 3, "broken_idx": 35}        # now 99.5, below the close
    assert tl.recent_breaks(df, candidates=([], [back_up])) == []


def test_a_break_counts_only_after_the_last_touch():
    up = {**line("uptrend", 0, 100.0, 10, 110.0), "last_touch_idx": 15}
    dipped_then_touched = frame([100 + i for i in range(12)] + [100.0] + [113 + i for i in range(8)])   # dip at bar 12
    assert tl.broken_at({**up, "last_touch_idx": 10}, dipped_then_touched) == 12
    assert tl.broken_at(up, dipped_then_touched) is None                    # touched again at bar 15


def test_fresh_breaks_are_found_beyond_the_three_kept_lines(monkeypatch):
    df = frame([100.0] * 40)
    # three intact downtrend lines with more touches (and slopes far apart, so none is a near duplicate),
    # then a fresh 3-touch break: fourth by touches, so the three kept for the chart do not include it
    intact = [{**line("downtrend", 0, start, 20, end), "touches": 5, "broken_idx": None, "last_touch_idx": 20}
              for start, end in ((300.0, 260.0), (200.0, 180.0), (400.0, 240.0))]
    fresh = {**line("downtrend", 0, 120.0, 20, 100.0), "touches": 3, "broken_idx": 37, "last_touch_idx": 20}
    monkeypatch.setattr(tl, "_candidates", lambda d, trend, *a: (intact + [fresh]) if trend == "downtrend" else [])
    a = tl.analyze_trendlines(df)
    assert len(a["downtrends"]) == 3 and fresh not in a["downtrends"]
    assert [b["broken_idx"] for b in a["recent_breaks"]] == [37]


def test_lines_being_tested_take_the_side_of_the_close():
    df = frame([100.0] * 40)
    above = line("uptrend", 0, 90.0, 30, 99.0)                             # 101.7 at bar 39, just above the close
    below = line("downtrend", 0, 110.0, 30, 101.0)                         # 98.3 at bar 39, just below
    levels = pp.project_price_zones(df, [], {"uptrends": [above], "downtrends": [below], "recent_breaks": []})
    got = {lv["label"]: (lv["kind"], lv["price"]) for lv in levels if "line" in lv["label"]}
    assert got["Uptrend line (tested)"][0] == "resistance" and got["Uptrend line (tested)"][1] > 100
    assert got["Downtrend line (tested)"][0] == "support" and got["Downtrend line (tested)"][1] < 100
    assert all((lv["kind"] != "support" or lv["price"] <= 100) and (lv["kind"] != "resistance" or lv["price"] >= 100)
               for lv in levels)


@pytest.mark.parametrize("bias, close, target, reached", [
    ("bullish", 130.0, 120.0, True), ("bullish", 120.0, 120.0, True), ("bullish", 110.0, 120.0, False),
    ("bearish", 80.0, 90.0, True), ("bearish", 95.0, 90.0, False)])
def test_a_target_the_price_already_passed_is_spent(bias, close, target, reached):
    trigger = 105.0 if bias == "bullish" else 100.0
    p = {"pattern_type": "double_bottom" if bias == "bullish" else "double_top", "bias": bias,
         "trigger_price": trigger, "target_price": target, "confidence": 0.7}
    df = frame([close] * 40)
    p["confirmed"] = cp.confirmed(bias, trigger, close)
    p["target_reached"] = bool(p["confirmed"] and (close >= target if bias == "bullish" else close <= target))
    assert p["target_reached"] is reached
    levels = pp.project_price_zones(df, [p], {"uptrends": [], "downtrends": [], "recent_breaks": []})
    assert any(lv["kind"] == "target" and lv["label"].startswith("Double") for lv in levels) is (not reached)


def test_detect_all_patterns_marks_reached_targets(monkeypatch):
    p = {"pattern_type": "head_and_shoulders", "bias": "bearish", "trigger_price": 172.74, "target_price": 137.14,
         "confidence": 0.7}
    monkeypatch.setattr(cp, "detect_head_and_shoulders", lambda d: [dict(p)])
    for name in ("detect_inverse_head_and_shoulders", "detect_double_top", "detect_double_bottom", "detect_triangle",
                 "detect_cup_and_handle", "detect_wedge"):
        monkeypatch.setattr(cp, name, lambda d: [])
    (got,) = cp.detect_all_patterns(frame([93.67] * 40))                  # COIN, 2026-12-18
    assert got["confirmed"] is True and got["target_reached"] is True
    (got,) = cp.detect_all_patterns(frame([150.0] * 40))
    assert got["confirmed"] is True and got["target_reached"] is False


def _cup(last_close):
    """60 bars: a left rim of 100, a bottom of 80, a right rim of 99 before the handle, a dip to 96, then the last close."""
    window = [97.0, 98.0, 100.0] + list(np.linspace(99, 81, 21)) + [80.0] + list(np.linspace(82, 99, 10)) \
        + list(np.linspace(98, 96, 8)) + list(np.linspace(96.5, 98, 6)) + [last_close]
    assert len(window) == 50
    return frame([95.0] * 10 + window)


def test_a_cup_and_handle_confirms_on_a_close_above_its_rim():
    before = [p for p in cp.detect_all_patterns(_cup(98.5)) if p["pattern_type"] == "cup_and_handle"]
    after = [p for p in cp.detect_all_patterns(_cup(101.0)) if p["pattern_type"] == "cup_and_handle"]
    assert before and after
    assert before[0]["trigger_price"] == 99.0 and before[0]["confirmed"] is False
    assert after[0]["trigger_price"] == 99.0 and after[0]["confirmed"] is True      # the rim, not today's close



def test_a_line_remembers_its_latest_touch():
    df = sndk()
    lines = tl._candidates(df, "downtrend") + tl._candidates(df, "uptrend")
    assert lines and all(x["last_touch_idx"] >= x["end_idx"] for x in lines)
    assert any(x["last_touch_idx"] > x["end_idx"] for x in lines)          # a third touch after the two anchors
    assert all(x["broken_idx"] is None or x["broken_idx"] > x["last_touch_idx"] for x in lines)


def test_a_bullish_target_hit_exactly_is_reached(monkeypatch):
    p = {"pattern_type": "double_bottom", "bias": "bullish", "trigger_price": 105.0, "target_price": 120.0, "confidence": 0.7}
    monkeypatch.setattr(cp, "detect_double_bottom", lambda d: [dict(p)])
    for name in ("detect_head_and_shoulders", "detect_inverse_head_and_shoulders", "detect_double_top",
                 "detect_triangle", "detect_cup_and_handle", "detect_wedge"):
        monkeypatch.setattr(cp, name, lambda d: [])
    assert cp.detect_all_patterns(frame([120.0] * 40))[0]["target_reached"] is True
    assert cp.detect_all_patterns(frame([119.99] * 40))[0]["target_reached"] is False
