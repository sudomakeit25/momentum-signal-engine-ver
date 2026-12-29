"""The chart's price levels: broken trendlines dropped, lines and patterns
the price has crossed dropped, patterns confirmed before their targets count,
Fibonacci levels labelled for what they are (src/signals/trendlines.py,
chart_patterns.py, price_projection.py)."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.api import routes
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


def sndk_ten_days_on():
    """The 137 bars the chart page showed on 2026-12-28."""
    later = pd.DataFrame(
        [(91.82, 92.36, 87.69, 91.85, 96975140), (85.25, 86.62, 83.67, 86.34, 84053722),
         (84.89, 87.91, 84.16, 87.31, 67491339), (86.46, 91.51, 86.44, 87.46, 50833566),
         (83.40, 88.28, 82.79, 87.70, 71803909)],
        columns=["open", "high", "low", "close", "volume"],
        index=pd.to_datetime([f"2026-12-{day}T05:00:00Z" for day in (21, 22, 23, 24, 28)]))
    return pd.concat([sndk(), later]).iloc[-137:]


def swings(*points):
    """Prices that go straight from one (bar, price) to the next; each bar's
    high, low and close are the same price."""
    bars, prices = zip(*points)
    closes = np.interp(range(bars[-1] + 1), bars, prices)
    return frame(closes, highs=closes, lows=closes)


def line(trend, start_idx, start, end_idx, end):
    slope = (end - start) / (end_idx - start_idx)
    return {"trend_type": trend, "start_idx": start_idx, "end_idx": end_idx, "slope": slope,
            "intercept": start - slope * start_idx, "touches": 3, "on_line": 3, "crossed": False}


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


# ---- lines the price has crossed

def _kept_to(trend, at=None, day=0.04):
    """70 bars, 8% inside a line that three swings touch (bars 10, 30 and 50).
    `at` puts the close of a bar at a multiple of the line; `day` is the
    distance from a day's low to its high."""
    value = 125 - 0.5 * np.arange(70) if trend == "downtrend" else 95 + 0.5 * np.arange(70)
    closes = value * (0.92 if trend == "downtrend" else 1.08)
    for bar, times in (at or {}).items():
        closes[bar] = value[bar] * times
    highs, lows = closes * (1 + day / 2), closes * (1 - day / 2)
    touch = [10, 30, 50]
    if trend == "downtrend":
        highs[touch] = value[touch]
    else:
        lows[touch] = value[touch]
    return frame(closes, highs=highs, lows=lows)


@pytest.mark.parametrize("trend, beyond, side, distances", [("downtrend", 1.005, "above", ("3%", "1.4%", "1.1%")),
                                                            ("uptrend", 0.995, "below", ("3%", "1.3%", "1%"))])
def test_the_page_says_how_far_a_close_must_go(trend, beyond, side, distances):
    """It said 3% on every chart, and the S&P's lines are broken by 1.7%."""
    for day, far in zip((0.04, 0.008, 0.002), distances):
        df = _kept_to(trend, {69: beyond}, day=day)
        assert float(far[:-1]) == round(min(3, _average_range(df) * 100), 1)
        levels = pp.project_price_zones(df, [], tl.analyze_trendlines(df))
        (tested,) = [x for x in levels if x["label"] == f"{trend.title()} line (tested)" and "3 touches" in x["reason"]]
        assert tested["reason"].endswith(f"a close {far} {side} it breaks it")
        # and that is what breaks it
        value, by = tested["price"], float(far[:-1]) / 100
        for more, stays in ((by - 0.001, True), (by + 0.001, False)):
            after = _kept_to(trend, {69: 1 + more if side == "above" else 1 - more}, day=day)
            assert any(x["start_idx"] == 10 for x in _shown(after)) is stays, (day, more, value)


def _average_range(df):
    """How far a day goes from low to high on average, its gap counted, one
    by one, over the last 50 days."""
    ranges, before = [], None
    for high, low, close in zip(df["high"], df["low"], df["close"]):
        ranges.append((max(high, before or high) - min(low, before or low)) / close)
        before = close
    return sum(ranges[-50:]) / len(ranges[-50:])


def _shown(df):
    a = tl.analyze_trendlines(df)
    return a["uptrends"] + a["downtrends"]


def test_a_close_is_through_a_line_when_far_enough_on_the_wrong_side():
    closes = [103.0, 103.01, 97.0, 96.99, 100.0]
    assert list(tl.through(closes, 0.0, 100.0, False, 0, 4, 0.03)) == [False, True, False, False, False]    # a ceiling
    assert list(tl.through(closes, 0.0, 100.0, True, 0, 4, 0.03)) == [False, False, False, True, False]     # a floor
    assert list(tl.through(closes, 0.0, 100.0, False, 0, 4, 0.01)) == [True, True, False, False, False]
    assert list(tl.through(closes, 0.0, 100.0, False, 1, 1, 0.03)) == [True]                                # both ends count
    assert list(tl.through([100.0] * 3, 10.0, 90.0, True, 1, 2, 0.03)) == [False, True]                     # 100, then 110


def test_far_enough_is_3_percent_or_an_average_days_range():
    def far(closes, highs, lows):
        return tl.allowance(frame(closes, highs=highs, lows=lows))
    assert far([100.0] * 4, [100.5] * 4, [99.5] * 4) == pytest.approx(0.01)
    assert far([100.0] * 4, [103.0] * 4, [97.0] * 4) == 0.03                                 # 6% a day
    assert far([100.0] * 2, [100.0, 102.0], [100.0, 98.0]) == pytest.approx(0.02)            # 0% and 4%
    # a gap counts: from the close of 100 to the high of 102, though that day's own low is 101
    assert far([100.0, 102.0], [100.0, 102.0], [100.0, 101.0]) == pytest.approx(2 / 102 / 2)
    assert far([102.0, 100.0], [102.0, 101.0], [102.0, 100.0]) == pytest.approx(2 / 100 / 2)
    assert far([100.0] * 4, [100.0] * 4, [100.0] * 4) == 0
    assert far([np.nan] * 4, [np.nan] * 4, [np.nan] * 4) == 0.03
    from tests.test_index_outlook import real
    assert tl.allowance(real("SPY").iloc[-137:]) == pytest.approx(0.0171, abs=0.0001)
    assert tl.allowance(sndk()) == 0.03


def test_the_average_day_is_that_of_the_last_50():
    """Quiet since a jump 50 days ago, which counts, and wild before."""
    closes, half = np.repeat([100.0, 110.0], [201, 50]), np.repeat([0.02, 0.005], [200, 51])
    df = frame(closes, highs=closes * (1 + half), lows=closes * (1 - half))
    for bars in (routes.ANALYSIS_MIN_BARS, 137, 251):
        assert tl.allowance(df.iloc[-bars:]) == pytest.approx((49 * 0.01 + (110 * 1.005 - 100) / 110) / 50)


def test_a_line_is_judged_alike_in_every_view_of_the_chart():
    """With the average over all the bars shown, a line could go when the
    view was changed (AAPL on 2026-12-15: 2.4% in the 200 day view, 2.3% in
    the 365 day view)."""
    from tests.test_index_outlook import real

    def judged(df):
        return {(trend, df.index[x["start_idx"]], df.index[x["end_idx"]]): (x["crossed"], x["broken_idx"] is None)
                for trend in ("uptrend", "downtrend") for x in tl._candidates(df, trend)}
    compared = 0
    for symbol in ("SPY", "QQQ"):
        bars = real(symbol)
        for last in range(len(bars) - 150, len(bars) + 1, 5):
            short, usual, long = (judged(bars.iloc[last - n:last]) for n in (62, 137, 251))
            for one, other in ((short, usual), (usual, long)):
                both = one.keys() & other.keys()
                assert {x: one[x] for x in both} == {x: other[x] for x in both}, (symbol, last)
                compared += len(both)
    assert compared > 1000


@pytest.mark.parametrize("trend, beyond", [("downtrend", 1.02), ("uptrend", 0.98)])
def test_a_quiet_stock_is_held_to_a_smaller_distance(trend, beyond):
    """2% is a small part of a day for SNDK and two days for the S&P 500."""
    for bars, change in (((19, 20, 21), "crossed"), ((61,), "broken_idx")):
        got = []
        for day in (0.04, 0.002):
            df = _kept_to(trend, dict.fromkeys(bars, beyond), day=day)
            (x,) = [x for x in tl._candidates(df, trend) if (x["start_idx"], x["end_idx"]) == (10, 50)]
            got.append(x[change])
        assert got == ([False, True] if change == "crossed" else [None, 61])


@pytest.mark.parametrize("trend, beyond", [("downtrend", 1.04), ("uptrend", 0.96)])
@pytest.mark.parametrize("bars, crossed", [
    ((), False),
    ((19, 20), False),                         # a dip of two closes, as before
    ((19, 20, 21), True),
    ((19, 24, 40), True),                      # three closes, wherever they are
    ((1, 2, 3, 4), False),                     # before the line starts
    ((61, 62, 63, 64), False),                 # after its last touch: broken, not crossed
])
def test_a_line_with_three_closes_through_it_is_crossed(trend, beyond, bars, crossed):
    df = _kept_to(trend, dict.fromkeys(bars, beyond))
    (x,) = [x for x in tl._candidates(df, trend) if (x["start_idx"], x["end_idx"]) == (10, 50)]
    assert x["crossed"] is crossed
    assert x["broken_idx"] == (61 if 61 in bars else None)
    first = {(x["start_idx"], x["end_idx"]) for x in _shown(df)} & {(10, 30), (10, 50)}
    assert bool(first) is not (crossed or 61 in bars)


@pytest.mark.parametrize("trend, near", [("downtrend", 1.029), ("uptrend", 0.971)])
def test_closes_within_3_percent_do_not_cross_a_lively_stocks_line(trend, near):
    df = _kept_to(trend, dict.fromkeys(range(18, 24), near))
    assert not any(x["crossed"] for x in tl._candidates(df, trend))


def test_a_crossed_line_gives_way_to_one_the_price_has_kept_to():
    df = _kept_to("downtrend", dict.fromkeys((19, 20, 21), 1.04))
    assert (30, 50, 2) in [(x["start_idx"], x["end_idx"], x["touches"]) for x in _shown(df)]
    with_broken = tl.detect_downtrend_lines(df, drop_broken=False)
    assert any(x["broken_idx"] for x in with_broken) and not any(x["crossed"] for x in with_broken)


@pytest.mark.parametrize("trend, inside, beyond", [("downtrend", 90.0, 110.0), ("uptrend", 110.0, 90.0)])
def test_a_break_counts_from_the_bar_after_the_last_touch(trend, inside, beyond):
    level = {**line(trend, 0, 100.0, 4, 100.0), "last_touch_idx": 10}
    def broken(*bars):
        return tl.broken_at(level, frame([beyond if i in bars else inside for i in range(20)]))
    assert broken() is None and broken(3, 9, 10) is None
    assert broken(10, 11) == 11 and broken(12, 15) == 12 and broken(19) == 19


@pytest.mark.parametrize("trend, beyond", [("downtrend", 1.05), ("uptrend", 0.95)])
def test_a_break_is_news_only_of_a_line_the_price_had_kept_to(trend, beyond):
    broke = dict.fromkeys(range(65, 70), beyond)
    (b,) = tl.analyze_trendlines(_kept_to(trend, broke))["recent_breaks"]
    assert (b["trend_type"], b["touches"], b["broken_idx"]) == (trend, 3, 65)
    crossed_before = {**broke, **dict.fromkeys((19, 20, 21), beyond)}
    assert tl.analyze_trendlines(_kept_to(trend, crossed_before))["recent_breaks"] == []


def test_touches_count_from_where_a_line_starts():
    lines = {(x["start_idx"], x["end_idx"]): x for x in tl._candidates(_kept_to("downtrend"), "downtrend")}
    assert (lines[10, 50]["touches"], lines[10, 50]["on_line"]) == (3, 3)
    assert (lines[30, 50]["touches"], lines[30, 50]["on_line"]) == (2, 3)       # bar 10 is on it, before its start


def test_the_trend_label_reads_the_lines_as_it_always_did(monkeypatch):
    def label(*downs, df=frame([100.0] * 60)):
        monkeypatch.setattr(tl, "_candidates", lambda d, trend, *a: [dict(x) for x in downs] if trend == "downtrend" else [])
        a = tl.analyze_trendlines(df)
        return a["dominant_trend"], len(a["downtrends"])
    fresh = line("downtrend", 20, 180.0, 50, 150.0)
    assert label({**fresh, "broken_idx": None}) == ("bearish", 1)
    assert label({**fresh, "broken_idx": None, "crossed": True}) == ("bearish", 0)      # not shown, still a lower high
    # not shown once a close is through it, but no longer a lower high only when that is by over 3% (it stands at $141 by bar 59)
    assert label({**fresh, "broken_idx": 55}, df=frame([100.0] * 55 + [145.0] * 5, highs=[150] * 60)) == ("bearish", 0)
    assert label({**fresh, "broken_idx": 55}, df=frame([100.0] * 55 + [145.5] * 5, highs=[150] * 60)) == ("neutral", 0)
    # three older lines with more swings on them, some from before their start, still come first for the label
    older = [{**line("downtrend", 0, a, 20, b), "touches": 2, "on_line": 5, "broken_idx": None}
             for a, b in ((300.0, 260.0), (200.0, 190.0), (400.0, 340.0))]
    assert label(*older, {**fresh, "broken_idx": None}) == ("neutral", 3)
    at_the_edge = {**fresh, "broken_idx": None, "end_idx": 40}
    assert label(at_the_edge) == ("bearish", 1) and label({**at_the_edge, "end_idx": 39}) == ("neutral", 1)


def _walk(seed, move, n=137):
    rng = np.random.default_rng(seed)
    closes = 60 * np.exp(np.cumsum(rng.normal(0, move, n)))
    return frame(closes, highs=closes * (1 + rng.uniform(0, move, n)), lows=closes * (1 - rng.uniform(0, move, n)))


def _out(df, a, b, floor, start, stop):
    """Closes of bars start to stop - 1 through the line from a to b, counted one by one."""
    far, count = min(0.03, _average_range(df)), 0
    for bar in range(start, stop):
        value = a[1] + (b[1] - a[1]) * (bar - a[0]) / (b[0] - a[0])
        close = df["close"].iloc[bar]
        count += close < value * (1 - far) if floor else close > value * (1 + far)
    return count


@pytest.mark.parametrize("move", [0.03, 0.007])                      # a day of SNDK, a day of the S&P 500
def test_whatever_the_prices_nothing_shown_has_been_crossed(move):
    lines = sides = left_out = 0
    for seed in range(40):
        df = _walk(seed, move)
        assert (tl.allowance(df) == 0.03) is (move == 0.03)
        left_out += sum(x["crossed"] for trend in ("uptrend", "downtrend") for x in tl._candidates(df, trend))
        for x in _shown(df):
            a, b = (x["start_idx"], x["start_price"]), (x["end_idx"], x["end_price"])
            floor = x["trend_type"] == "uptrend"
            assert _out(df, a, b, floor, a[0], x["last_touch_idx"] + 1) <= 2
            assert _out(df, a, b, floor, x["last_touch_idx"] + 1, len(df)) == 0
            lines += 1
        for p in cp.detect_wedge(df) + cp.detect_triangle(df):
            points = [(df.index.get_loc(pd.Timestamp(q["time"])), q["price"]) for q in p["boundary_points"]]
            highs = [q for q in points if q[1] == df["high"].iloc[q[0]]]
            lows = [q for q in points if q[1] == df["low"].iloc[q[0]]]
            for ends, floor in (((min(highs), max(highs)), False), ((min(lows), max(lows)), True)):
                flat = p["pattern_type"] == ("descending_triangle" if floor else "ascending_triangle")
                way_out = p["bias"] == ("bearish" if floor else "bullish")
                if not flat:
                    assert _out(df, *ends, floor, ends[0][0], ends[1][0] + 1) <= 2, (seed, p)
                    assert way_out or _out(df, *ends, floor, ends[1][0] + 1, len(df)) == 0, (seed, p)
                    sides += 1
    assert lines > 50 and sides > 25 and left_out > 100              # it had something to look at


# ---- wedges and triangles the price has crossed

def _rising_wedge(middle_high=147, middle_low=122, end=((74, 155),)):
    """Lows of 110, 122, 135 and 146, highs of 140, 147 and 154."""
    return swings((0, 125), (28, 110), (34, 140), (41, middle_low), (48, middle_high), (55, 135), (62, 154), (68, 146), *end)


def _ascending(middle_low=107, end=122, highs=(129, 131, 131, 129)):
    return swings((0, 115), (28, highs[0]), (34, 100), (41, highs[1]), (48, middle_low), (55, highs[2]), (62, 114),
                  (68, highs[3]), (74, end))


def _descending(middle_high=123, end=108, lows=(101, 99, 99, 101)):
    return swings((0, 115), (28, lows[0]), (34, 130), (41, lows[1]), (48, middle_high), (55, lows[2]), (62, 116),
                  (68, lows[3]), (74, end))


def _symmetrical(end=115):
    return swings((0, 115), (28, 135), (34, 95), (41, 131), (48, 100), (55, 127), (62, 105), (68, 123), (74, end))


@pytest.mark.parametrize("name, df, shown", [
    # closes through a side between its first swing and its last: two are a dip, three have crossed it
    ("falling_wedge", lambda: _falling_wedge(), True),
    ("falling_wedge", lambda: _falling_wedge(middle_low=96), True),
    ("falling_wedge", lambda: _falling_wedge(middle_low=95), False),
    ("falling_wedge", lambda: _falling_wedge(middle_low=96, middle_high=136), True),
    ("falling_wedge", lambda: _falling_wedge(middle_low=96, middle_high=138), False),
    ("rising_wedge", lambda: _rising_wedge(), True),
    ("rising_wedge", lambda: _rising_wedge(middle_high=155), True),
    ("rising_wedge", lambda: _rising_wedge(middle_high=156), False),
    ("rising_wedge", lambda: _rising_wedge(middle_high=155, middle_low=114), True),
    ("rising_wedge", lambda: _rising_wedge(middle_high=155, middle_low=112), False),
    ("ascending_triangle", lambda: _ascending(), True),
    ("ascending_triangle", lambda: _ascending(middle_low=99), True),
    ("ascending_triangle", lambda: _ascending(middle_low=98), False),
    ("descending_triangle", lambda: _descending(), True),
    ("descending_triangle", lambda: _descending(middle_high=131), True),
    ("descending_triangle", lambda: _descending(middle_high=132), False),
    # one close since, 3% through the side it should not leave by (90, 160, 120, 110; 109.3 and 121.2)
    ("falling_wedge", lambda: _falling_wedge(end=((74, 87.4),)), True),
    ("falling_wedge", lambda: _falling_wedge(end=((74, 87.2),)), False),
    ("rising_wedge", lambda: _rising_wedge(end=((74, 164.7),)), True),
    ("rising_wedge", lambda: _rising_wedge(end=((74, 164.9),)), False),
    ("ascending_triangle", lambda: _ascending(end=116.5), True),
    ("ascending_triangle", lambda: _ascending(end=116.3), False),
    ("descending_triangle", lambda: _descending(end=113.2), True),
    ("descending_triangle", lambda: _descending(end=113.4), False),
    ("symmetrical_triangle", lambda: _symmetrical(end=106.3), True),
    ("symmetrical_triangle", lambda: _symmetrical(end=105.7), False),
    ("symmetrical_triangle", lambda: _symmetrical(end=124.5), True),
    ("symmetrical_triangle", lambda: _symmetrical(end=125.2), False),
    # out by the side it is waited to leave by, however far
    ("falling_wedge", lambda: _falling_wedge(end=((71, 97), (74, 112))), True),
    ("rising_wedge", lambda: _rising_wedge(end=((71, 153), (74, 135))), True),
    ("ascending_triangle", lambda: _ascending(end=140), True),
    ("descending_triangle", lambda: _descending(end=90), True),
    # the flat side is the furthest swing, not a line between two of them
    ("ascending_triangle", lambda: _ascending(highs=(125, 133, 133, 125)), True),
    ("descending_triangle", lambda: _descending(lows=(105, 97, 97, 105)), True),
])
def test_a_wedge_or_triangle_needs_its_sides(name, df, shown, monkeypatch):
    monkeypatch.setattr(cp, "allowance", lambda df: 0.03)
    df = df()
    assert (name in [p["pattern_type"] for p in cp.detect_all_patterns(df)]) is shown


def test_a_shorter_stretch_the_price_kept_to_is_still_found():
    """The price went over the long wedge's ceiling (from 140), not over the one from the next high on."""
    wedge = next(p for p in cp.detect_wedge(_falling_wedge(middle_high=138)) if p["pattern_type"] == "falling_wedge")
    assert wedge["boundary_points"][0]["price"] != 140


# ---- the real case: SNDK on 2026-12-18

def test_sndk_broken_uptrend_lines_are_gone():
    df = sndk()
    a = tl.analyze_trendlines(df)
    assert a["uptrends"] == []                                       # all three broke in October
    every = tl.detect_uptrend_lines(df, drop_broken=False)
    assert every and all(x["broken_idx"] is not None for x in every)
    assert all(tl.line_value(x, len(df) - 1) > 190 for x in every)  # the old $191 and $228 "targets"


def test_sndk_broke_no_line_that_it_had_kept_to():
    """The page said "Broke above a 3-touch downtrend line on Dec 17": a line
    from June 22 that it had closed above 32 times before."""
    df = sndk()
    a = tl.analyze_trendlines(df)
    assert a["recent_breaks"] == []
    said = [x for x in tl._candidates(df, "downtrend") if x["touches"] >= 3 and x["broken_idx"] == len(df) - 2]
    assert said and all(x["crossed"] for x in said)
    assert str(min(x["start_time"] for x in said))[:10] == "2026-06-22"
    assert a["dominant_trend"] == "bearish"                          # its lower highs are still lower highs


def test_sndk_levels():
    df = sndk()
    levels = pp.project_price_zones(df, cp.detect_all_patterns(df), tl.analyze_trendlines(df))
    by_price = {lv["price"]: lv for lv in levels}
    assert 228.56 not in by_price and 191.68 not in by_price and 74.09 not in by_price
    assert 90.29 not in by_price and 96.3 not in by_price            # of a line and a wedge the price had crossed
    assert by_price[153.84]["kind"] == "resistance" and "possible resistance on a bounce" in by_price[153.84]["reason"]
    assert [lv["price"] for lv in levels] == sorted((lv["price"] for lv in levels), key=lambda p: abs(p - 92.32))
    assert all(46.16 <= lv["price"] <= 184.64 for lv in levels) and len(levels) <= pp.MAX_LEVELS
    assert all(lv["confidence"] is None and lv["estimated_days"] is None for lv in levels)
    assert not any(lv["kind"] == "target" for lv in levels)          # nothing confirmed, nothing to aim at


def test_sndk_after_ten_more_days():
    """2026-12-28, what the owner saw: a falling wedge with a target of
    $129.85 though five November closes were under its floor, one of them 19%
    under; a symmetrical triangle with the price under its rising side; two
    downtrend lines with the price above them for weeks in between."""
    from src.api.routes import _compute_technical_analysis
    ta = _compute_technical_analysis(sndk_ten_days_on())
    assert ta.patterns == []
    assert [(t.start_price, t.end_price, t.touches) for t in ta.trendlines] == [(294.3, 238.69, 2), (106.48, 98.44, 2)]
    assert ta.trend_summary == ("Trend: Bearish. No major chart patterns detected. "
                                "Key support at $82.11. Key resistance at $101.81.")
    assert [(p.price, p.label) for p in ta.projections] == [
        (93.08, "Downtrend line"), (120.66, "Fib 23.6%"), (153.84, "Fib 38.2%")]


def _falling_wedge(middle_low=103, middle_high=128, end=((74, 95),)):
    """Highs of 140, 128, 115 and 104, lows of 110, 103 and 96."""
    return swings((0, 125), (28, 140), (34, 110), (41, middle_high), (48, middle_low), (55, 115), (62, 96), (68, 104), *end)


def test_a_wedge_waits_for_its_last_lower_high():
    """Not for the best-fit line, which runs through the swings and not along
    them: SNDK's stood at $75 with its last lower high at $96."""
    wedge = next(p for p in cp.detect_all_patterns(_falling_wedge()) if p["pattern_type"] == "falling_wedge")
    assert wedge["trigger_price"] == 104.0 and wedge["confirmed"] is False
    up = _falling_wedge(end=((71, 97), (74, 104.5)))                 # a close above $104
    wedge = next(p for p in cp.detect_all_patterns(up) if p["pattern_type"] == "falling_wedge")
    assert wedge["trigger_price"] == 104.0 and wedge["confirmed"] is True
    levels = pp.project_price_zones(up, [wedge], {"uptrends": [], "downtrends": [], "recent_breaks": []})
    target = next(lv for lv in levels if lv["kind"] == "target")
    assert target["price"] == wedge["target_price"] > 104 and "confirmed, it closed above $104.00" in target["reason"]


def test_the_route_summary_mentions_the_break():
    from src.api.routes import _compute_technical_analysis
    ta = _compute_technical_analysis(_kept_to("downtrend", dict.fromkeys(range(65, 70), 1.05)))
    assert "Broke above a 3-touch downtrend line on Aug 31." in ta.trend_summary
    assert ta.projections and all(p.kind in ("target", "resistance", "support") and p.confidence is None
                                  for p in ta.projections)
    assert not any(t.trend_type == "downtrend" for t in ta.trendlines)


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
