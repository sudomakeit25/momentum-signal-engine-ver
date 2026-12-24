"""Gap-down recovery detector (src/scanner/gap_recovery.py).

The motivating day is replayed from real bars: CLSK on 2026-12-03 fell from
a 5.81 prior close to 5.10 before the open and won it all back by 11:00,
which the 90-minute window detectors called a breakout. The fixtures are
Alpaca 5-minute bars (04:00-16:00 New York) and daily bars for that week.
"""

import inspect
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

from src.scanner import gap_recovery as gr
from src.scanner import intraday_patterns as ip

FIXTURES = Path(__file__).parent / "fixtures"
ET = gr.ET
DAY = datetime(2026, 12, 3, tzinfo=ET).date()


def _load(name: str) -> pd.DataFrame:
    df = pd.read_csv(FIXTURES / name, index_col=0)
    df.index = pd.to_datetime(df.index, utc=True)
    return df


def _et(hhmm: str, day=DAY) -> datetime:
    h, m = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=ET)


@pytest.fixture(autouse=True)
def _fresh_cache():
    gr._prev_close_cache.clear()
    yield
    gr._prev_close_cache.clear()


def _replay(monkeypatch, intraday: dict, daily: dict, requests: list | None = None):
    """Point the scanner's data client at fixed bars. As live, the fetch also
    returns the bar still forming (the one that starts at the scan time)."""
    state = {"now": None}

    def intraday_bars(symbols, minutes_back=0, timeframe_minutes=5):
        if requests is not None:
            requests.append(minutes_back)
        cut = state["now"].astimezone(timezone.utc)
        return {s: df[df.index <= cut] for s, df in intraday.items() if s in symbols}

    monkeypatch.setattr(gr.client, "get_intraday_multi_bars", intraday_bars)
    monkeypatch.setattr(gr.client, "get_multi_bars",
                        lambda symbols, **kw: {s: d for s, d in daily.items() if s in symbols})

    def scan_at(hhmm: str, symbols=None):
        state["now"] = _et(hhmm)
        return gr.scan_gap_recoveries(symbols or list(intraday), now=state["now"])
    return scan_at


def _first_fire(scan_at):
    t = _et("09:30")
    while t <= _et("16:00"):
        out = scan_at(t.strftime("%H:%M"))
        if out:
            return t.strftime("%H:%M"), out[0]
        t += timedelta(minutes=5)
    return None, None


# --- the real day -----------------------------------------------------------

def test_clsk_2026_12_03_fires_when_half_the_gap_is_won_back(monkeypatch):
    requests = []
    scan_at = _replay(monkeypatch, {"CLSK": _load("clsk_2026_12_03_5min.csv")},
                      {"CLSK": _load("clsk_2026_12_03_daily.csv")}, requests)
    first_time, p = _first_fire(scan_at)
    assert p is not None, "never fired on the day that motivated the detector"
    # the 09:50 bar closed at 5.465 (51% of the 5.81 -> 5.10 gap); the 09:55 bar
    # is still forming at 09:55 and is left out, so 09:50 data is judged at 09:55
    assert first_time == "09:55"
    assert p.pattern_type == "gap_recovery" and p.action == "BUY"
    assert p.extreme_price == pytest.approx(5.10, abs=0.005)
    assert p.trigger_price == pytest.approx(5.465, abs=0.005)
    assert p.move_pct == pytest.approx(-12.2, abs=0.1)
    assert 50 <= p.recovery_pct < 52
    assert p.volume_confirmed
    # the fetch reaches back to 04:00 New York, where the pre-market low is
    assert all(m >= (9 * 60 + 30) - (4 * 60) for m in requests)


def test_clsk_with_a_red_opening_auction_bar_still_fires(monkeypatch):
    """Volume confirmation used to hinge on the colour of the 09:30 bar: make
    that bar a red one (5.36 down to 5.30, 1.6M shares) and it still fires."""
    df = _load("clsk_2026_12_03_5min.csv")
    i = df.index.get_loc(_et("09:30").astimezone(timezone.utc))
    df.iloc[i, [df.columns.get_loc(c) for c in ("open", "high", "low", "close")]] = [5.36, 5.40, 5.27, 5.30]
    scan_at = _replay(monkeypatch, {"CLSK": df}, {"CLSK": _load("clsk_2026_12_03_daily.csv")})
    first_time, p = _first_fire(scan_at)
    assert p is not None and p.volume_confirmed
    assert first_time == "09:55"


def test_clsk_2026_12_03_window_detectors_never_call_it_a_v(monkeypatch):
    """Why the detector exists: the live window scan, on the regular session
    alone, never reports this day as a V."""
    df = _load("clsk_2026_12_03_5min.csv")
    state = {}
    monkeypatch.setattr(ip.client, "get_intraday_multi_bars",
                        lambda symbols, **kw: {"CLSK": df[df.index <= state["cut"]]})
    kinds = set()
    t = _et("09:45")
    while t <= _et("16:00"):
        state["cut"] = t.astimezone(timezone.utc) - timedelta(minutes=5)
        kinds.update(p.pattern_type for p in ip.scan_intraday_patterns(["CLSK"], now=t))
        t += timedelta(minutes=5)
    assert "v_reversal" not in kinds
    assert "breakout" in kinds     # what it was called instead


def test_nothing_before_the_open(monkeypatch):
    scan_at = _replay(monkeypatch, {"CLSK": _load("clsk_2026_12_03_5min.csv")},
                      {"CLSK": _load("clsk_2026_12_03_daily.csv")})
    assert scan_at("09:25") == []


def test_prior_close_skips_todays_partial_daily_bar(monkeypatch):
    daily = _load("clsk_2026_12_03_daily.csv")      # its last row is 2026-12-03 itself
    calls = []
    monkeypatch.setattr(gr.client, "get_multi_bars",
                        lambda symbols, **kw: calls.append(list(symbols)) or {"CLSK": daily})
    assert gr.prev_closes(["CLSK", "NODATA"], now=_et("10:00")) == {"CLSK": pytest.approx(5.81, abs=0.005)}
    gr.prev_closes(["CLSK", "NODATA"], now=_et("10:05"))
    assert calls == [["CLSK", "NODATA"]], "prior closes, and recent misses, are cached"
    # a miss is asked for again after a while; a found close is not
    monkeypatch.setattr(gr._time, "time", lambda: 1e12)
    gr.prev_closes(["CLSK", "NODATA"], now=_et("10:40"))
    assert calls[-1] == ["NODATA"]
    gr.prev_closes(["CLSK"], now=_et("10:00", day=DAY + timedelta(days=1)))
    assert calls[-1] == ["CLSK"], "a new day asks again"


# --- the rule, on synthetic bars ------------------------------------------------

def _frame(start: str, closes: list[float], volumes: list[int] | None = None, opens: list[float] | None = None,
           day=DAY):
    """5-minute bars from `start` (New York): high/low 0.1% around the body."""
    volumes = volumes or [100_000] * len(closes)
    rows, idx = [], []
    for i, c in enumerate(closes):
        c = float(c)
        o = float(opens[i] if opens else (closes[i - 1] if i else c))
        rows.append({"open": o, "high": max(o, c) * 1.001, "low": min(o, c) * 0.999, "close": c,
                     "volume": float(volumes[i])})
        idx.append(_et(start, day) + timedelta(minutes=5 * i))
    return pd.DataFrame(rows, index=pd.DatetimeIndex(idx))


def _pre(closes, day=DAY):
    return _frame("08:00", closes, volumes=[2_000] * len(closes), day=day)


def _bar(o, h, low, c, v):
    return [o, h, low, c, v]


def test_fires_on_a_clean_gap_and_recovery():
    pre = _pre([96, 93, 91, 90, 90.5])
    sess = _frame("09:30", [92, 93, 94, 95.5], opens=[91.5, 92, 93, 94])
    p = gr.detect_gap_recovery(pre, sess, 100.0, "X")
    assert p is not None and p.volume_confirmed
    assert p.extreme_price == pytest.approx(90 * 0.999, rel=1e-6)
    assert p.recovery_pct >= 50 and p.move_pct <= -5


def test_gap_too_small():
    pre = _pre([98, 97, 96, 96.2])             # -4% at worst
    sess = _frame("09:30", [97, 98, 99, 99.5])
    assert gr.detect_gap_recovery(pre, sess, 100.0, "X") is None


def test_gap_boundary_exactly_five_percent():
    sess = _frame("09:30", [97, 98, 99], opens=[96, 97, 98])
    pre = _pre([96, 96, 96])
    pre.iloc[1] = _bar(95.5, 95.6, 95.00, 95.2, 3_000)
    pre.iloc[2] = _bar(95.2, 95.4, 95.00, 95.3, 3_000)
    assert gr.detect_gap_recovery(pre, sess, 100.0, "X") is not None      # exactly -5.00%
    pre.iloc[1] = _bar(95.5, 95.6, 95.01, 95.2, 3_000)
    pre.iloc[2] = _bar(95.2, 95.4, 95.01, 95.3, 3_000)
    assert gr.detect_gap_recovery(pre, sess, 100.0, "X") is None          # -4.99%


def test_recovery_boundary_exactly_half():
    pre = _pre([92, 92, 92])
    pre.iloc[1] = _bar(91, 91, 90, 90.5, 3_000)
    pre.iloc[2] = _bar(90.5, 91, 90.0, 90.8, 3_000)
    sess = _frame("09:30", [92, 94, 95], opens=[91, 92, 94])            # (95 - 90) / 10 = 0.5
    assert gr.detect_gap_recovery(pre, sess, 100.0, "X") is not None
    sess = _frame("09:30", [92, 94, 94.99], opens=[91, 92, 94])
    assert gr.detect_gap_recovery(pre, sess, 100.0, "X") is None


def test_not_enough_won_back():
    pre = _pre([95, 92, 90, 90.2])             # -10%
    sess = _frame("09:30", [91, 92, 93.5], opens=[90.5, 91, 92])   # 35% of the gap
    assert gr.detect_gap_recovery(pre, sess, 100.0, "X") is None


def test_bounce_before_the_open_that_fades_after_it():
    pre = _pre([95, 90, 92, 95, 97])           # recovered pre-market
    sess = _frame("09:30", [97, 96.5, 96, 95.8], opens=[97.5, 97, 96.5, 96])   # falling since the open
    assert gr.detect_gap_recovery(pre, sess, 100.0, "X") is None


def test_bounce_before_the_open_then_flat_does_not_count():
    """A pre-market recovery that only drifts after the open: 75% of the gap
    was back at the open, so the session did not do the recovering."""
    pre = _pre([95, 90, 90.5, 94, 97.5])
    sess = _frame("09:30", [97.50, 97.51, 97.51], opens=[97.50, 97.50, 97.51])
    assert gr.detect_gap_recovery(pre, sess, 100.0, "X") is None


def test_dip_before_the_open_then_opening_above_the_prior_close():
    """SOXL 2026-12-03: a real pre-market low 6% down, then an open 1.7% up."""
    pre = _pre([97, 94, 94.2, 98])
    sess = _frame("09:30", [102, 103, 104], opens=[101.7, 102, 103])
    assert gr.detect_gap_recovery(pre, sess, 100.0, "X") is None


def test_open_recovery_boundary():
    """At most 40% of the gap may be back at the open."""
    pre = _pre([92, 92, 92])
    pre.iloc[1] = _bar(91, 91, 90.0, 90.5, 3_000)
    pre.iloc[2] = _bar(90.5, 91, 90.0, 90.8, 3_000)
    assert gr.detect_gap_recovery(pre, _frame("09:30", [95, 96, 97], opens=[94.0, 95, 96]), 100.0, "X") is not None
    assert gr.detect_gap_recovery(pre, _frame("09:30", [95, 96, 97], opens=[94.1, 95, 96]), 100.0, "X") is None


def test_reversed_order_rally_then_collapse():
    pre = _pre([100.5, 101, 101.2])            # no gap before the open
    sess = _frame("09:30", [102, 99, 95, 93, 92], opens=[101.5, 102, 99, 95, 93])
    assert gr.detect_gap_recovery(pre, sess, 100.0, "X") is None


def test_gap_up_day():
    pre = _pre([103, 104, 105])
    sess = _frame("09:30", [106, 107, 108])
    assert gr.detect_gap_recovery(pre, sess, 100.0, "X") is None


def test_intraday_v_on_a_day_without_a_gap_is_left_to_v_reversal():
    """Opened 8% up, fell to 6% below the prior close, bounced: a V, not a gap."""
    pre = _pre([104, 106, 108])
    sess = _frame("09:30", [104, 99, 94, 96, 99], opens=[108, 104, 99, 94, 96])
    assert gr.detect_gap_recovery(pre, sess, 100.0, "X") is None


def test_opened_with_a_gap_and_made_the_low_after_the_open():
    """Opened 6% down, sank to 10% down, won back more than half: the recovery
    happened in the session, so it fires although the price is under the open."""
    pre = _pre([97, 96.5, 96.8])
    sess = _frame("09:30", [93, 91, 90, 91.5, 93, 95.5], opens=[94, 93, 91, 90, 91.5, 93])
    p = gr.detect_gap_recovery(pre, sess, 100.0, "X")
    assert p is not None and p.trigger_price == 95.5
    assert p.extreme_price == pytest.approx(90 * 0.999, rel=1e-6)


def test_one_stray_premarket_print_is_not_a_gap():
    pre = _pre([99.0, 98.8, 98.9, 98.7, 98.8])
    pre.iloc[2, pre.columns.get_loc("low")] = 80.0   # one print 20% down; the bar closed at 98.9
    sess = _frame("09:30", [99, 99.5, 100], opens=[98.8, 99, 99.5])
    assert gr.detect_gap_recovery(pre, sess, 100.0, "X") is None


def test_one_single_trade_premarket_bar_is_not_a_gap():
    """A bar holding one trade has open = high = low = close, so the close test
    alone would accept it; nothing near it in time went near its price."""
    pre = _pre([99.0, 98.8, 98.9, 98.7, 98.8])
    pre.iloc[2] = _bar(92.0, 92.0, 92.0, 92.0, 100)
    sess = _frame("09:30", [99, 99.5, 100], opens=[98.8, 99, 99.5])
    assert gr.detect_gap_recovery(pre, sess, 100.0, "X") is None


def test_two_prints_an_hour_apart_are_not_a_low():
    """Two single prints at the same odd price, an hour apart: neither is met
    within ten minutes, however many shares they carried."""
    pre = _frame("08:00", [99.0] * 13, volumes=[2_000] * 13)
    pre.iloc[0] = _bar(92.0, 92.0, 92.0, 92.0, 5_000)
    pre.iloc[12] = _bar(92.0, 92.0, 92.0, 92.0, 5_000)
    sess = _frame("09:30", [99, 99.5, 100], opens=[98.8, 99, 99.5])
    assert gr.detect_gap_recovery(pre, sess, 100.0, "X") is None


def test_two_odd_lots_next_to_each_other_are_not_a_low():
    """Two adjacent prints of 100 shares: corroborated in time, but too thin."""
    pre = _pre([99.0, 98.8, 98.9, 98.7, 98.8])
    pre.iloc[2] = _bar(92.0, 92.0, 92.0, 92.0, 100)
    pre.iloc[3] = _bar(92.1, 92.1, 92.1, 92.1, 100)
    sess = _frame("09:30", [99, 99.5, 100], opens=[98.8, 99, 99.5])
    assert gr.detect_gap_recovery(pre, sess, 100.0, "X") is None


def test_a_stray_print_after_the_open_is_not_the_low():
    """Opened 6% down; one session bar holds a print at 80 but closed at 96."""
    sess = _frame("09:30", [95, 96, 97], opens=[94, 95, 96])
    sess.iloc[1, sess.columns.get_loc("low")] = 80.0
    p = gr.detect_gap_recovery(pd.DataFrame(), sess, 100.0, "X")
    assert p is not None and p.extreme_price == pytest.approx(94 * 0.999, rel=1e-6)


def test_a_real_low_traded_in_two_bars_counts_from_the_higher_of_the_two():
    pre = _pre([99.0, 98.8, 98.9, 98.7, 98.8])
    pre.iloc[2] = _bar(92.0, 92.0, 92.0, 92.0, 5_000)
    pre.iloc[3] = _bar(92.3, 92.6, 92.2, 92.5, 6_000)
    sess = _frame("09:30", [97, 98, 99], opens=[94, 97, 98])
    p = gr.detect_gap_recovery(pre, sess, 100.0, "X")
    assert p is not None and p.extreme_price == 92.2


def test_uec_2026_12_04_lone_print_is_measured_from_its_neighbour():
    """400 shares at 6.09 (-5.4%) at 04:55; the 05:05 bar's low was 6.15
    (-4.5%) and no bar traded lower: no gap. The old rule fired at 09:45."""
    pre = _frame("04:45", [6.20, 6.21, 6.09, 6.20, 6.17, 6.18], volumes=[3_000] * 6)
    pre.iloc[2] = _bar(6.09, 6.09, 6.09, 6.09, 400)
    pre.iloc[1] = _bar(6.21, 6.22, 6.18, 6.21, 2_000)
    pre.iloc[3] = _bar(6.20, 6.22, 6.18, 6.20, 2_000)
    pre.iloc[4] = _bar(6.17, 6.19, 6.15, 6.17, 4_004)
    sess = _frame("09:30", [6.24, 6.27, 6.30], opens=[6.20, 6.24, 6.27])
    assert gr.detect_gap_recovery(pre, sess, 6.44, "UEC") is None


def test_neighbour_time_boundary():
    """Two bars 10 minutes apart corroborate each other; 15 minutes apart do not."""
    sess = _frame("09:30", [96, 97, 98], opens=[95.1, 96, 97])      # the open alone is no gap
    for gap_minutes, fires in ((10, True), (15, False)):
        idx = pd.DatetimeIndex([_et("08:00"), _et("08:00") + timedelta(minutes=gap_minutes)])
        pre = pd.DataFrame([_bar(92.0, 92.0, 92.0, 92.0, 3_000), _bar(92.0, 92.0, 92.0, 92.0, 3_000)],
                           columns=["open", "high", "low", "close", "volume"], index=idx)
        assert (gr.detect_gap_recovery(pre, sess, 100.0, "X") is not None) is fires, gap_minutes


def test_low_volume_boundary():
    sess = _frame("09:30", [96, 97, 98], opens=[95.1, 96, 97])      # the open alone is no gap
    for shares, fires in ((1_000, True), (999, False)):
        pre = _pre([99.0, 98.8, 98.9, 98.7, 98.8])
        pre.iloc[2] = _bar(92.0, 92.0, 92.0, 92.0, 500)
        pre.iloc[3] = _bar(92.0, 92.0, 92.0, 92.0, shares - 500)
        assert (gr.detect_gap_recovery(pre, sess, 100.0, "X") is not None) is fires, shares


def _one_col(*times):
    return pd.DataFrame({"close": [1.0] * len(times)},
                        index=pd.DatetimeIndex([_et(x).astimezone(timezone.utc) for x in times]))


def test_only_a_bar_whose_five_minutes_are_not_over_is_left_out():
    """A live feed at 09:57: the 09:55 bar is in progress, 09:50 is complete."""
    out = gr._drop_forming_bar({"SPY": _one_col("09:45", "09:50", "09:55"), "QUIET": _one_col("09:45")}, _et("09:57"))
    assert [ts.astimezone(ET).strftime("%H:%M") for ts in out["SPY"].index] == ["09:45", "09:50"]
    assert len(out["QUIET"]) == 1


def test_on_the_delayed_feed_nothing_is_left_out():
    """The newest bar served started 15 minutes ago and is complete. Every
    symbol's bar at the newest timestamp of the fetch used to be dropped
    whatever its age: each recovery was judged five minutes late."""
    out = gr._drop_forming_bar({"SPY": _one_col("09:45", "09:50", "09:55")}, _et("10:11"))
    assert len(out["SPY"]) == 3


def test_a_fetch_of_one_stock_keeps_its_newest_bar():
    """Buy now? asks for one symbol: its own newest bar was always "the
    newest of the fetch" and was always dropped."""
    out = gr._drop_forming_bar({"QUIET": _one_col("09:35", "09:40")}, _et("10:30"))
    assert len(out["QUIET"]) == 2


def test_the_boundary_and_the_odd_inputs():
    bars = _one_col("09:50", "09:55")
    assert len(gr._drop_forming_bar({"X": bars}, _et("09:59"))["X"]) == 1      # 09:55 ends at 10:00
    assert len(gr._drop_forming_bar({"X": bars}, _et("10:00"))["X"]) == 2      # over: complete
    assert len(gr._drop_forming_bar({"X": bars}, _et("09:54"))["X"]) == 0      # both still forming
    out = gr._drop_forming_bar({"NONE": None, "EMPTY": bars.iloc[:0], "X": bars}, _et("10:00"))
    assert "NONE" not in out and len(out["EMPTY"]) == 0 and len(out["X"]) == 2
    assert gr._drop_forming_bar({}, _et("10:00")) == {}
    # the time is taken in any zone
    assert len(gr._drop_forming_bar({"X": bars}, _et("10:00").astimezone(timezone.utc))["X"]) == 2


def test_the_real_day_on_the_delayed_feed_is_judged_one_bar_sooner(monkeypatch):
    """CLSK 2026-12-03 as the delayed feed serves it: at 10:05 the newest bar
    is 09:50, the one that crossed half-way. It fires then; with the old
    drop it waited for the 09:55 bar to arrive, at 10:10."""
    intraday = {"CLSK": _load("clsk_2026_12_03_5min.csv")}
    state = {}

    def delayed(symbols, minutes_back=0, timeframe_minutes=5):
        cut = (state["now"] - timedelta(minutes=15)).astimezone(timezone.utc)
        return {s: df[df.index <= cut] for s, df in intraday.items() if s in symbols}

    monkeypatch.setattr(gr.client, "get_intraday_multi_bars", delayed)
    monkeypatch.setattr(gr.client, "get_multi_bars",
                        lambda symbols, **kw: {"CLSK": _load("clsk_2026_12_03_daily.csv")})
    fired = None
    t = _et("09:30")
    while t <= _et("11:30") and fired is None:
        state["now"] = t
        if gr.scan_gap_recoveries(["CLSK"], now=t):
            fired = t.strftime("%H:%M")
        t += timedelta(minutes=5)
    assert fired == "10:05"


def test_a_stray_below_a_real_low_is_skipped_for_the_real_one():
    pre = _pre([96, 95, 94, 93, 93.5])
    pre.iloc[0] = _bar(80.0, 80.0, 80.0, 80.0, 100)                    # lone print, 20% down
    pre.iloc[3] = _bar(93.5, 93.6, 92.0, 92.2, 4_000)
    pre.iloc[4] = _bar(92.2, 93.0, 92.1, 92.8, 4_000)
    sess = _frame("09:30", [96, 97, 98], opens=[95, 96, 97])
    p = gr.detect_gap_recovery(pre, sess, 100.0, "X")
    assert p is not None and p.extreme_price == 92.1


def test_a_low_at_0925_can_be_met_at_the_open():
    pre = _frame("09:05", [96, 95, 94, 93, 92], volumes=[3_000] * 5)
    sess = _frame("09:30", [92.5, 95, 97], opens=[92.1, 92.5, 95], volumes=[200_000] * 3)
    sess.iloc[0] = _bar(92.1, 92.6, 91.95, 92.5, 200_000)
    p = gr.detect_gap_recovery(pre, sess, 100.0, "X")
    assert p is not None


def test_yesterdays_bars_are_not_todays_premarket():
    yesterday = DAY - timedelta(days=1)
    old = _pre([90, 89.5, 90], day=yesterday)                         # yesterday's 08:00 low
    today = _pre([99, 98.8, 98.9])
    bars = pd.concat([old, today])
    assert gr.premarket_bars(bars, now=_et("10:00")).index.min() >= _et("04:00")
    sess = _frame("09:30", [99, 99.5, 100], opens=[98.8, 99, 99.5])
    assert gr.detect_gap_recovery(gr.premarket_bars(bars, now=_et("10:00")), sess, 100.0, "X") is None


def test_full_recovery_above_the_prior_close_still_fires():
    pre = _pre([94, 90, 91])
    sess = _frame("09:30", [95, 99, 101], opens=[92, 95, 99])
    p = gr.detect_gap_recovery(pre, sess, 100.0, "X")
    assert p is not None and p.recovery_pct > 100


def test_needs_three_session_bars():
    pre = _pre([94, 90, 91])
    sess = _frame("09:30", [95, 97], opens=[92, 95])
    assert gr.detect_gap_recovery(pre, sess, 100.0, "X") is None


@pytest.mark.parametrize("prev_close", [None, 0.0, -1.0, float("nan")])
def test_no_prior_close(prev_close):
    pre = _pre([94, 90, 91])
    sess = _frame("09:30", [95, 97, 98], opens=[92, 95, 97])
    assert gr.detect_gap_recovery(pre, sess, prev_close, "X") is None


def test_empty_bars():
    assert gr.detect_gap_recovery(pd.DataFrame(), pd.DataFrame(), 100.0, "X") is None
    sess = _frame("09:30", [96, 97, 98], opens=[95.5, 96, 97])      # never 5% down
    assert gr.detect_gap_recovery(pd.DataFrame(), sess, 100.0, "X") is None


def test_no_premarket_bars_but_opened_with_a_gap():
    sess = _frame("09:30", [93, 95, 97], opens=[91, 93, 95])         # opened 9% down, now 97
    p = gr.detect_gap_recovery(pd.DataFrame(), sess, 100.0, "X")
    assert p is not None and p.extreme_price == pytest.approx(91 * 0.999, rel=1e-6)


def _faded_session():
    """Pre-market low 88; the session rallied, then sold off on the heaviest
    volume: 50% of the gap is back but the price is under the session VWAP."""
    pre = _pre([92, 89, 88, 88.5])
    sess = _frame("09:30", [95, 97, 93, 94], opens=[91, 95, 97, 93],
                  volumes=[100_000, 300_000, 400_000, 50_000])
    return pre, sess


def test_under_the_session_vwap_is_not_volume_confirmed():
    pre, sess = _faded_session()
    p = gr.detect_gap_recovery(pre, sess, 100.0, "X")
    assert p is not None and p.recovery_pct >= 50
    assert p.trigger_price < gr.session_vwap(sess)
    assert not p.volume_confirmed


def test_at_the_session_vwap_is_volume_confirmed():
    pre = _pre([92, 89, 88, 88.5])
    # every bar's typical price is 94, so the session VWAP is exactly 94 = the last close
    sess = pd.DataFrame([[92.0, 96.0, 92.0, 94.0, 1_000.0]] + [[94.0, 94.0, 94.0, 94.0, 1_000.0]] * 2,
                        columns=["open", "high", "low", "close", "volume"],
                        index=pd.DatetimeIndex([_et("09:30") + timedelta(minutes=5 * i) for i in range(3)]))
    assert gr.session_vwap(sess) == pytest.approx(94.0)
    p = gr.detect_gap_recovery(pre, sess, 100.0, "X")
    assert p is not None and p.volume_confirmed


def test_the_scan_drops_unconfirmed_and_the_forming_bar(monkeypatch):
    pre, sess = _faded_session()
    forming = _frame("09:50", [99.0], opens=[94.0], volumes=[5_000_000])   # would lift it over VWAP
    bars = pd.concat([pre, sess, forming])
    bars.index = bars.index.tz_convert("UTC")
    daily = pd.DataFrame({"close": [100.0]}, index=pd.to_datetime([_et("00:00") - timedelta(days=1)]))
    scan_at = _replay(monkeypatch, {"X": bars}, {"X": daily})
    assert scan_at("09:50") == []


def test_dispatcher_glyph_and_line():
    from src.notifications import dispatcher
    p = ip.IntradayPattern(symbol="CLSK", pattern_type="gap_recovery", action="BUY", trigger_price=5.46,
                           extreme_price=5.10, move_pct=-12.2, recovery_pct=50.7, volume_confirmed=True,
                           detected_at=datetime(2026, 12, 3, 14, 55, tzinfo=timezone.utc))
    assert dispatcher._intraday_arrow("gap_recovery") == "G↑"
    assert "G↑ CLSK BUY $5.46 (gap -12.2%, won back 51%)" in dispatcher._format_intraday_body([p])
    assert ip.pattern_direction("gap_recovery") == "up"


def test_the_intraday_loop_runs_it_guarded():
    """Wired into the 5-minute loop through the memory guard, with a failure
    contained so the cycle keeps its other patterns."""
    from src import main
    src = inspect.getsource(main._intraday_scan_loop)
    call = 'heavy.run("gap recoveries", scan_gap_recoveries, pattern_symbols)'
    assert call in src
    before = src[:src.index(call)]
    assert before.rstrip().endswith("patterns = patterns +") or "try:" in before[before.rindex("patterns = heavy.run"):]
    assert src.index(call) < src.index("save_intraday_latest(")


def test_only_the_first_ninety_minutes_count():
    """A recovery first seen on the 10:55 bar fires; one first seen on the
    11:00 bar does not."""
    pre = _pre([92, 92, 92])
    pre.iloc[1] = _bar(91, 91, 90.0, 90.5, 3_000)
    pre.iloc[2] = _bar(90.5, 91, 90.0, 90.8, 3_000)
    flat = [93.0] * 17                                         # 09:30 .. 10:50, under half way
    for last_start, fires in (("10:55", True), ("11:00", False)):
        n = len(flat) + (1 if last_start == "10:55" else 2)
        closes = flat + [93.0] * (n - len(flat) - 1) + [96.0]
        sess = _frame("09:30", closes, opens=[93.0] * n)
        sess.iloc[0, sess.columns.get_loc("open")] = 92.0
        assert sess.index[-1] == _et(last_start)
        assert (gr.detect_gap_recovery(pre, sess, 100.0, "X") is not None) is fires, last_start


def test_no_fetch_outside_the_window(monkeypatch):
    """Nothing is fetched before the open or after 11:30; the 10:55 bar is
    judged by then even on the ~15-minute delayed feed."""
    requests = []
    scan_at = _replay(monkeypatch, {"CLSK": _load("clsk_2026_12_03_5min.csv")},
                      {"CLSK": _load("clsk_2026_12_03_daily.csv")}, requests)
    for hhmm in ("09:25", "11:35", "15:00"):
        assert scan_at(hhmm) == []
    assert requests == []
    scan_at("11:30")
    assert len(requests) == 1
