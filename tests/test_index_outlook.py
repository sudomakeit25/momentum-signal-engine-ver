"""Index outlook (src/scanner/index_outlook.py and GET /market/outlook):
the long averages and when the close last crossed them, the chart pattern
in play, RSI against price, and the nearest levels. No network.

The real case is kept as a fixture: SPY and QQQ daily bars to 2026-12-24
(tests/fixtures), the day the S&P closed back above its 200-day average
and above the middle high of a double bottom."""

import json
import math
import pathlib
import re
import time
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest

from src.api import routes
from src.scanner import index_outlook as io
from src.scanner import recent_performance as rp
from src.signals.support_resistance import find_pivot_highs, find_pivot_lows

DATA = pathlib.Path(__file__).resolve().parent / "fixtures"
AFTER_THE_CLOSE = datetime(2026, 12, 25, 12, tzinfo=rp.ET)       # the day after the fixtures' last bar
DURING_THE_SESSION = datetime(2026, 12, 24, 11, tzinfo=rp.ET)    # their last bar's own session


# ---------------------------------------------------------------- frames

def weekdays(n, end=date(2026, 11, 10)):
    """The last n weekdays ending at `end`, oldest first."""
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return out[::-1]


def sessions(calendar_days, start=date(2026, 6, 1)):
    """The weekdays among `calendar_days` days counted from a Monday."""
    assert start.weekday() == 0
    return [d for d in (start + timedelta(days=i) for i in range(calendar_days)) if d.weekday() < 5]


def stamps(days, tz=True):
    if tz:
        return pd.DatetimeIndex([datetime(d.year, d.month, d.day, 5, tzinfo=timezone.utc) for d in days])
    return pd.DatetimeIndex([datetime(d.year, d.month, d.day) for d in days])


def frame(closes, end=date(2026, 11, 10), tz=True, days=None):
    """Daily bars with a high half a point above each close and a low half a point below."""
    closes = [float(c) for c in closes]
    days = days or weekdays(len(closes), end)
    return pd.DataFrame({
        "open": closes, "high": [c + 0.5 for c in closes], "low": [c - 0.5 for c in closes],
        "close": closes, "volume": [1_000_000] * len(closes),
    }, index=stamps(days, tz))


def path(start, *legs):
    """Closes moving in straight legs: path(100, (8, 80), (7, 92)) falls to
    80 over 8 sessions, then rises to 92 over 7. Every leg ends on its price."""
    closes, at = [float(start)], float(start)
    for sessions, price in legs:
        for i in range(1, sessions + 1):
            closes.append(at + (price - at) * i / sessions)
        at = float(price)
    return closes


def real(symbol):
    df = pd.read_csv(DATA / f"{symbol.lower()}_daily_to_2026-12-24.csv", parse_dates=["timestamp"]).set_index("timestamp")
    assert len(df) == 420 and str(df.index[-1].date()) == "2026-12-24"
    return df


def chart_analysis(df):
    """The chart page's analysis of the bars it showed by default on 2026-12-25 (200 calendar days)."""
    shown = df[df.index >= pd.Timestamp("2026-06-08", tz="UTC")]
    assert len(shown) == 140
    return routes._compute_technical_analysis(shown).model_dump()


def real_card(symbol, now=AFTER_THE_CLOSE):
    df = real(symbol)
    return io.outlook(symbol, dict(io.INDEXES)[symbol], df, chart_analysis(df), now=now)


def avgs(df, now=AFTER_THE_CLOSE):
    """The averages as read at a given time (the tests' frames end long before it: no session is open)."""
    return io.averages(df, now)


def day_of(df, position):
    return str(df.index[position].date())


# ---------------------------------------------------------------- the real case

class TestTheRealCaseOf24December:
    def test_the_s_and_p_closed_back_above_its_200_day_average_the_day_before(self):
        card = real_card("SPY")
        assert (card["ok"], card["price"], card["day"], card["sessions"]) == (True, 740.23, "2026-12-24", 420)
        assert card["averages"] == [
            {"name": "200-day", "unit": "session", "value": 732.85, "above": True, "distance_pct": 1.01,
             "since": "2026-12-23", "periods": 2, "whole_history": False, "under_way": False},
            {"name": "55-day", "unit": "session", "value": 739.78, "above": True, "distance_pct": 0.06,
             "since": "2026-12-24", "periods": 1, "whole_history": False, "under_way": False},
            {"name": "20-week", "unit": "week", "value": 748.07, "above": False, "distance_pct": -1.05,
             "since": "2026-10-30", "periods": 9, "whole_history": False, "under_way": False},
        ]

    def test_the_averages_are_the_plain_ones_of_the_closes(self):
        close = real("SPY")["close"]
        by_name = {a["name"]: a for a in real_card("SPY")["averages"]}
        assert by_name["200-day"]["value"] == round(float(close.iloc[-200:].mean()), 2)
        assert by_name["55-day"]["value"] == round(float(close.iloc[-55:].mean()), 2)
        # the day before the cross the close was under the 200-day average, the day of it above
        assert close.iloc[-3] < close.iloc[-202:-2].mean() and close.iloc[-2] > close.iloc[-201:-1].mean()

    def test_its_double_bottom_is_confirmed_with_the_measured_target(self):
        first = real_card("SPY")["patterns"][0]
        assert first == {
            "type": "double_bottom", "name": "Double Bottom", "bias": "bullish",
            "level": 738.91, "confirmed": True, "so_far": False, "target": 792.79, "to_target_pct": 7.1,
        }
        # the target is the middle high plus the depth below it; its two lows are $684.52 and $685.53
        assert first["target"] == round(738.91 + (738.91 - (684.52 + 685.53) / 2), 2)

    def test_the_double_top_whose_target_was_already_met_is_left_out(self):
        df = real("SPY")
        raw = chart_analysis(df)["patterns"]
        top = next(p for p in raw if p["pattern_type"] == "double_top")
        # the chart still has it as open: confirmed, target 719.74 "not reached" (the last close is above it)
        assert (top["target_price"], top["confirmed"], top["target_reached"]) == (719.74, True, False)
        assert float(df["low"].loc["2026-11-20":].min()) < 719.74          # yet the price traded far below it since
        shown = [p["type"] for p in real_card("SPY")["patterns"]]
        assert shown == ["double_bottom", "falling_wedge"] and "double_top" not in shown

    def test_rsi_made_a_higher_low_on_an_equal_price_low(self):
        assert real_card("SPY")["rsi"] == {"value": 57.5, "divergence": {
            "kind": "bullish", "price": "equal",
            "first": {"day": "2026-11-20", "price": 684.52, "rsi": 24.9, "rsi_day": "2026-11-20"},
            "second": {"day": "2026-12-16", "price": 685.53, "rsi": 31.3, "rsi_day": "2026-12-15"},
        }}

    def test_each_rsi_reading_is_dated_on_the_session_it_was_read_on(self):
        """RSI's low came the session before the price's: "31 on Dec 16" was
        said of a day when RSI was 36."""
        from src.signals.indicators import rsi
        series = rsi(real("SPY")["close"])
        on = lambda day: round(float(series.loc[day].iloc[0]), 1)                               # noqa: E731
        assert (on("2026-12-15"), on("2026-12-16")) == (31.3, 36.1)
        card = real_card("SPY")
        second = card["rsi"]["divergence"]["second"]
        assert (second["day"], second["rsi_day"], second["rsi"]) == ("2026-12-16", "2026-12-15", 31.3)
        said = card["reading"][2]
        assert "31.3 on Dec 15" in said and "$685.53 on Dec 16" in said and "31.3 on Dec 16" not in said

    def test_the_nearest_levels(self):
        levels = real_card("SPY")["levels"]
        assert [(x["price"], x["label"], x["distance_pct"]) for x in levels["above"]] == [
            (742.96, "Fib 61.8%", 0.37), (748.07, "20-week average", 1.06),
            (752.69, "Resistance level (6 touches)", 1.68)]
        assert round(684.52 + 0.618 * (779.08 - 684.52), 2) == 742.96
        assert [(x["price"], x["label"], x["distance_pct"]) for x in levels["below"]] == [
            (739.78, "55-day average", -0.06), (732.85, "200-day average", -1.0),
            (732.36, "Support level (4 touches)", -1.06)]
        # each is how far the close would have to move, an average's too: $740.23 to $748.07 is 1.06%
        assert round((748.07 - 740.23) / 740.23 * 100, 2) == 1.06
        assert round((752.69 - 740.23) / 740.23 * 100, 2) == 1.68
        # an average's own row is the same gap as a share of the average: the close is 1.05% under $748.07
        own = {a["name"]: a["distance_pct"] for a in real_card("SPY")["averages"]}
        assert (own["20-week"], own["55-day"], own["200-day"]) == (-1.05, 0.06, 1.01)

    def test_a_line_the_price_was_past_for_weeks_is_no_level(self):
        """The card had a "Downtrend line at $740.75" as the nearest level:
        29 of the 78 closes since August stood above it, by up to 2.1% (the
        S&P moved 1.7% a day). The Nasdaq 100's two had 41 of 116 and 34 of
        68, by up to 8%."""
        from src.signals import trendlines as tl
        for symbol, now, past, bars, most in (("SPY", 740.75, 29, 78, 2.1), ("QQQ", 672.63, 41, 116, 7.9),
                                              ("QQQ", 663.58, 34, 68, 7.8)):
            df = real(symbol).loc["2026-06-08":]
            (x,) = [x for x in tl._candidates(df, "downtrend") if round(tl.line_value(x, len(df) - 1), 2) == now]
            over = [df["close"].iloc[i] / tl.line_value(x, i) - 1 for i in range(x["start_idx"], x["last_touch_idx"] + 1)]
            assert (sum(o > 0 for o in over), len(over), round(max(over) * 100, 1)) == (past, bars, most)
            assert x["crossed"]
            card = real_card(symbol)["levels"]
            assert now not in [level["price"] for level in card["above"] + card["below"]]

    def test_what_the_card_says(self):
        assert real_card("SPY")["reading"] == [
            "Closed at $740.23 on Dec 24: above its 200-day average ($732.85) since Dec 23, above its 55-day "
            "average ($739.78) since Dec 24, below its 20-week average ($748.07) since the week ending Oct 30.",
            "Double Bottom: confirmed by a close above $738.91. Its measured target is $792.79, 7.1% above the close.",
            "RSI is 57.5. It made a higher low (24.9 on Nov 20, then 31.3 on Dec 15) while the price made an equal "
            "low ($684.52 on Nov 20, then $685.53 on Dec 16): a bullish divergence.",
            "Nearest level above: Fib 61.8% at $742.96 (0.37% away). Nearest below: 55-day average at $739.78 "
            "(0.06% away).",
        ]

    def test_the_nasdaq_was_above_its_55_day_and_still_under_its_200_day(self):
        card = real_card("QQQ")
        assert [(a["name"], a["value"], a["above"], a["since"], a["periods"]) for a in card["averages"]] == [
            ("200-day", 686.63, False, "2026-11-13", 29), ("55-day", 678.17, True, "2026-12-24", 1),
            ("20-week", 694.39, False, "2026-10-16", 11)]
        assert card["rsi"] == {"value": 56.9, "divergence": None}
        assert [(p["type"], p["confirmed"], p["level"], p["target"]) for p in card["patterns"]] == [
            ("falling_wedge", True, 656.28, 722.26), ("inverse_head_and_shoulders", False, 684.33, 763.48)]
        assert card["reading"][2] == "RSI is 56.9."

    def test_during_the_session_nothing_is_called_a_close(self):
        """Read at 11:00 on Dec 24 the card said "confirmed by a close above
        $738.91" and "above its 55-day average since Dec 24" of a session that
        had not closed: the close before it, $734.44, was under both."""
        card = real_card("SPY", now=DURING_THE_SESSION)
        assert card["in_progress"] is True
        assert real("SPY")["close"].iloc[-2] == 734.44
        assert card["reading"][:3] == [
            "At $740.23 so far on Dec 24 (its close is not final yet): above its 200-day average ($732.85) since "
            "Dec 23, above its 55-day average ($739.78) so far today, below its 20-week average ($748.07) since the "
            "week ending Oct 30.",
            f"Everything here uses that price, which can be up to about {io.price_age()} minutes old, and can change "
            "by the close.",
            "Double Bottom: above $738.91 so far today. A close above it would confirm the pattern; its measured "
            "target is $792.79, 7.1% above the price so far.",
        ]
        assert [(p["type"], p["confirmed"], p["so_far"]) for p in card["patterns"]] == [
            ("double_bottom", True, True), ("falling_wedge", True, True)]
        assert [a["under_way"] for a in card["averages"]] == [False, True, False]
        said = " ".join(card["reading"])
        for wrong in ("Closed at", "confirmed by a close", "above the close", "since Dec 24"):
            assert wrong not in said, wrong

    def test_after_the_close_nothing_is_called_so_far(self):
        closed = real_card("SPY")
        assert closed["in_progress"] is False and closed["reading"][0].startswith("Closed at $740.23 on Dec 24: ")
        assert not any(word in line for line in closed["reading"] for word in ("so far", "not final", "minutes old"))
        assert not any(p["so_far"] for p in closed["patterns"]) and not any(a["under_way"] for a in closed["averages"])

    def test_a_pattern_whose_target_was_met_is_not_told_as_a_level_to_watch_either(self):
        """One more session, closing at $750: back above the double top's
        level, so the chart lists "Double Top (unconfirmed)" at $747.92 as the
        level to watch. Its target, $719.74, was met in November: the card
        dropped the pattern and still told its level as the nearest below."""
        df = real("SPY")
        more = df.iloc[[-1]].copy()
        more.index = pd.DatetimeIndex(["2026-12-28T05:00:00Z"])
        more[["open", "high", "low", "close"]] = [741.0, 751.0, 740.0, 750.0]
        df = pd.concat([df, more])
        analysis = routes._compute_technical_analysis(df[df.index >= pd.Timestamp("2026-06-08", tz="UTC")]).model_dump()
        top = next(p for p in analysis["patterns"] if p["pattern_type"] == "double_top")
        assert (top["trigger_price"], top["confirmed"], top["target_reached"]) == (747.92, False, False)
        assert ("support", 747.92, "Double Top (unconfirmed)") in [
            (x["kind"], x["price"], x["label"]) for x in analysis["projections"]]
        card = io.outlook("SPY", "S&P 500", df, analysis, now=datetime(2026, 12, 29, 12, tzinfo=rp.ET))
        assert "double_top" not in [p["type"] for p in card["patterns"]]
        below = [(x["price"], x["label"]) for x in card["levels"]["below"]]
        assert below[0] == (746.97, "20-week average") and 747.92 not in [price for price, _ in below]
        assert not any("Double Top" in x["label"] for side in card["levels"].values() for x in side)
        assert "Double Top" not in " ".join(card["reading"])

    def test_the_bars_in_any_order_give_the_same_card(self):
        df = real("SPY")
        analysis = chart_analysis(df)
        straight = io.outlook("SPY", "S&P 500", df, analysis, now=AFTER_THE_CLOSE)
        assert io.outlook("SPY", "S&P 500", df.iloc[::-1], analysis, now=AFTER_THE_CLOSE) == straight
        assert io.outlook("SPY", "S&P 500", df.sample(frac=1, random_state=7), analysis, now=AFTER_THE_CLOSE) == straight


# ---------------------------------------------------------------- the bars

class TestBarsThatCanAndCannotBeRead:
    @pytest.mark.parametrize("bars", [
        None, [], "SPY", 5, pd.DataFrame(), pd.DataFrame({"close": [1.0, 2.0]}),
        frame([100]),                                              # one bar: nothing to compare
        frame([100, 101]).reset_index(drop=True),                  # not indexed by time
        frame([100, 101]).drop(columns=["low"]),
    ])
    def test_nothing_to_read(self, bars):
        assert io.clean(bars) is None
        assert io.outlook("SPY", "S&P 500", bars, None) == {
            "symbol": "SPY", "name": "S&P 500", "ok": False, "note": "Its daily bars could not be read."}

    def test_two_bars_are_enough_for_a_card_without_averages(self):
        card = io.outlook("SPY", "S&P 500", frame([100, 101]), None, now=AFTER_THE_CLOSE)
        assert card["ok"] is True and card["price"] == 101.0 and card["averages"] == []
        assert card["rsi"] == {"value": None, "divergence": None}
        assert card["reading"][0] == "Closed at $101.00 on Nov 10. Too little history for the averages."

    def test_oldest_first_whatever_order_they_come_in(self):
        df = frame(range(100, 110))
        for shuffled in (df.iloc[::-1], df.sample(frac=1, random_state=3)):
            assert io.clean(shuffled).equals(df)

    def test_a_session_given_twice_counts_once_with_its_later_copy(self):
        df = frame([100, 101, 102])
        again = df.iloc[[1]].copy()
        again["close"] = 150.0
        cleaned = io.clean(pd.concat([df, again]))
        assert list(cleaned["close"]) == [100.0, 150.0, 102.0]

    @pytest.mark.parametrize("bad", [float("nan"), 0.0, -5.0, float("inf"), None, "n/a"])
    def test_a_bar_without_a_usable_price_is_left_out(self, bad):
        for column in ("open", "high", "low", "close"):
            df = frame([100, 101, 102, 103]).astype(object)
            df.iloc[1, df.columns.get_loc(column)] = bad
            cleaned = io.clean(df)
            assert list(cleaned["close"]) == [100.0, 102.0, 103.0], column
            assert all(math.isfinite(v) for v in cleaned[["open", "high", "low", "close"]].to_numpy().ravel())

    def test_prices_sent_as_text_are_read_as_numbers(self):
        df = frame([100, 101, 102]).astype({"close": str, "high": str})
        assert list(io.clean(df)["close"]) == [100.0, 101.0, 102.0]

    def test_a_bar_with_no_date_is_left_out(self):
        df = frame([100, 101, 102])
        df.index = pd.DatetimeIndex([df.index[0], pd.NaT, df.index[2]])
        assert list(io.clean(df)["close"]) == [100.0, 102.0]

    def test_bars_without_a_time_zone_read_the_same(self):
        closes = [100.0] * 230 + [90.0] * 10 + [110.0] * 3
        assert (io.outlook("X", "X", frame(closes, tz=False), None, now=AFTER_THE_CLOSE)
                == io.outlook("X", "X", frame(closes, tz=True), None, now=AFTER_THE_CLOSE))


# ---------------------------------------------------------------- the averages

class TestWhichSideOfAnAverage:
    def test_the_day_it_crossed_above_and_how_far_above_it_is(self):
        closes = [100.0] * 230 + [90.0] * 10 + [110.0] * 3
        df = frame(closes)
        by_name = {a["name"]: a for a in avgs(df)}
        average = (187 * 100 + 10 * 90 + 3 * 110) / 200
        assert by_name["200-day"] == {
            "name": "200-day", "unit": "session", "value": round(average, 2), "above": True,
            "distance_pct": round((110 - average) / average * 100, 2),
            "since": str(df.index[-3].date()), "periods": 3, "whole_history": False, "under_way": False}

    def test_the_day_it_crossed_below(self):
        df = frame([100.0] * 230 + [110.0] * 10 + [90.0] * 4)
        a = avgs(df)[0]
        assert (a["above"], a["periods"], a["since"]) == (False, 4, str(df.index[-4].date()))
        assert a["distance_pct"] < 0

    def test_a_close_equal_to_the_average_is_not_above_it(self):
        a = avgs(frame([100.0] * 250))[0]
        assert (a["value"], a["above"], a["distance_pct"]) == (100.0, False, 0.0)

    def test_a_run_as_long_as_the_history_says_so_and_names_no_start(self):
        df = frame([100.0 + i for i in range(260)])            # always rising: above every average throughout
        a = avgs(df)[0]
        assert (a["above"], a["periods"], a["whole_history"]) == (True, 61, True)     # 260 sessions give 61 values
        card = io.outlook("X", "X", df, None, now=AFTER_THE_CLOSE)
        assert "above its 200-day average ($259.50)," in card["reading"][0]
        assert "since" not in card["reading"][0].split("55-day")[0]

    def test_a_run_one_value_shorter_than_the_history_has_a_start(self):
        whole = avgs(frame([100.0 + i for i in range(201)]))[0]            # two values, above at both
        assert (whole["periods"], whole["whole_history"]) == (2, True)
        df = frame([100.0] * 200 + [120.0])                                       # level with it, then above it
        started = avgs(df)[0]
        assert (started["periods"], started["whole_history"], started["since"]) == (1, False, str(df.index[-1].date()))

    def test_one_session_short_of_an_average_leaves_it_out(self):
        names = lambda n: [a["name"] for a in avgs(frame([100.0 + i for i in range(n)]))]   # noqa: E731
        assert names(54) == []
        assert names(55) == ["55-day"]
        assert "200-day" not in names(199)
        assert names(200)[:2] == ["200-day", "55-day"]

    def test_the_weekly_average_reads_each_weeks_last_close(self):
        # 24 whole weeks: Monday to Thursday close at 50, Fridays at 100 and the last two at 120
        days = sessions(24 * 7)
        fridays = [d for d in days if d.weekday() == 4]
        closes = [(120.0 if d in fridays[-2:] else 100.0) if d.weekday() == 4 else 50.0 for d in days]
        week = avgs(frame(closes, days=days))[-1]
        assert week == {"name": "20-week", "unit": "week", "value": 102.0, "above": True,
                        "distance_pct": round((120 - 102) / 102 * 100, 2),
                        "since": fridays[-2].isoformat(), "periods": 2, "whole_history": False, "under_way": False}

    def test_the_week_under_way_counts_with_its_latest_close(self):
        days = sessions(24 * 7 + 2)
        closes = [100.0 if d.weekday() == 4 else 50.0 for d in days]
        closes[-1] = 130.0                                        # Tuesday of the 25th week
        assert days[-1] == date(2026, 11, 17) and days[-1].weekday() == 1
        week = avgs(frame(closes, days=days), datetime(2026, 11, 17, 20, tzinfo=rp.ET))[-1]      # read that evening
        assert (week["value"], week["above"], week["periods"], week["since"], week["under_way"]) == (
            round((19 * 100 + 130) / 20, 2), True, 1, days[-1].isoformat(), True)
        assert io.since_text(week) == "this week"

    def test_this_week_is_said_only_in_the_week_itself(self):
        """A side taken in the last week read was told as "this week" whenever
        it was read: on the Monday after, or after a week with no bars."""
        days = sessions(24 * 7)                                   # 24 whole weeks: the last bar is a Friday
        closes = [100.0 if d.weekday() == 4 else 50.0 for d in days]
        closes[-1] = 130.0                                        # the last week closed above the average
        df, friday = frame(closes, days=days), days[-1]
        assert friday == date(2026, 11, 13) and friday.weekday() == 4

        def said(after_days, hour):
            d = friday + timedelta(days=after_days)
            week = avgs(df, datetime(d.year, d.month, d.day, hour, tzinfo=rp.ET))[-1]
            assert (week["above"], week["periods"], week["since"]) == (True, 1, "2026-11-13")
            return week["under_way"], io.since_text(week)

        assert said(0, 20) == (True, "this week")                               # that Friday evening
        assert said(-1, 20) == (True, "this week")                              # a clock a day behind the bars: the same week
        assert said(1, 10) == (False, "since the week ending Nov 13")           # Saturday: the week is over
        assert said(3, 8) == (False, "since the week ending Nov 13")            # Monday, before any bar of the new week
        assert said(12, 8) == (False, "since the week ending Nov 13")           # after a week with no bars at all

    def test_a_side_taken_in_a_session_still_open_is_so_far_today(self):
        during, after = datetime(2026, 11, 10, 11, tzinfo=rp.ET), datetime(2026, 11, 10, 20, tzinfo=rp.ET)
        df = frame([100.0] * 230 + [90.0] * 10 + [110.0])         # above its 200-day on the last bar only
        still_open = avgs(df, during)[0]
        assert (still_open["above"], still_open["periods"], still_open["under_way"]) == (True, 1, True)
        assert io.since_text(still_open) == "so far today"
        closed = avgs(df, after)[0]
        assert (closed["periods"], closed["under_way"]) == (1, False) and io.since_text(closed) == "since Nov 10"
        # a run that began before today is dated, though today's session is open
        earlier = avgs(frame([100.0] * 230 + [90.0] * 10 + [110.0] * 2), during)[0]
        assert (earlier["periods"], earlier["under_way"]) == (2, False) and io.since_text(earlier) == "since Nov 9"
        # and the week's average on the same open session: the week under way, a run of one
        days = sessions(24 * 7 + 2)
        closes = [100.0 if d.weekday() == 4 else 50.0 for d in days]
        closes[-1] = 130.0
        week = avgs(frame(closes, days=days), datetime(2026, 11, 17, 11, tzinfo=rp.ET))[-1]
        assert (week["periods"], week["under_way"]) == (1, True)

    def test_a_week_that_ends_on_a_thursday_is_dated_that_thursday(self):
        days = sessions(24 * 7)
        fridays = [d for d in days if d.weekday() == 4]
        closed = fridays[-2]                                      # the market shut that Friday
        days = [d for d in days if d != closed]
        thursday = closed - timedelta(days=1)
        closes = [120.0 if d in (thursday, fridays[-1]) else (100.0 if d.weekday() == 4 else 50.0) for d in days]
        week = avgs(frame(closes, days=days))[-1]
        assert (week["above"], week["periods"], week["since"]) == (True, 2, thursday.isoformat())

    def test_nineteen_weeks_are_one_short(self):
        def weeks(n):
            days = sessions(n * 7)
            return [a["name"] for a in avgs(frame([100.0] * len(days), days=days))]
        assert "20-week" not in weeks(19)
        assert "20-week" in weeks(20)

    def test_how_the_start_of_a_run_is_worded(self):
        run = {"unit": "session", "periods": 3, "since": "2026-12-23", "whole_history": False, "under_way": False}
        said = lambda **a: io.since_text({**run, **a})                                           # noqa: E731
        assert said() == "since Dec 23"
        assert said(unit="week", since="2026-10-30", periods=9) == "since the week ending Oct 30"
        assert said(unit="week", periods=1) == "since the week ending Dec 23"     # one week, and it is over
        assert said(unit="week", periods=1, under_way=True) == "this week"
        assert said(periods=1) == "since Dec 23"                  # one session, and it is over: dated
        assert said(periods=1, under_way=True) == "so far today"
        assert said(whole_history=True) == "" and said(unit="week", whole_history=True) == ""
        assert said(whole_history=True, under_way=True) == ""
        assert said(since="2026-01-05") == "since Jan 5"          # no leading zero
        del run["under_way"]                                      # not said to be under way: dated
        assert said() == "since Dec 23" and said(unit="week", periods=1) == "since the week ending Dec 23"


# ---------------------------------------------------------------- RSI against price

def two_lows(second=80.4, apart=14, after=8, lead=30):
    """A fall to 80, a rally, a fall to `second`, then `after` rising
    sessions. The lows are `apart` sessions apart. Returns the frame and the
    two lows' positions."""
    up = apart // 2
    closes = path(95, (lead - 1, 100), (8, 80), (up, 92), (apart - up, second), (after, second + after))
    df = frame(closes)
    first, last = lead + 7, lead + 7 + apart
    lows = [p["index"] for p in find_pivot_lows(df, 5)]
    assert lows == [first, last], lows                           # the shape is the one meant
    return df, first, last


def two_highs(second=119.6, apart=14, after=8, lead=30):
    up = apart // 2
    closes = path(105, (lead - 1, 100), (8, 120), (up, 108), (apart - up, second), (after, second - after))
    df = frame(closes)
    first, last = lead + 7, lead + 7 + apart
    highs = [p["index"] for p in find_pivot_highs(df, 5)]
    assert highs == [first, last], highs
    return df, first, last


def rsi_with(df, readings, base=50.0):
    out = pd.Series(base, index=df.index)
    for position, value in readings.items():
        out.iloc[position] = value
    return out


class TestRsiAgainstPrice:
    def test_a_higher_rsi_low_on_an_equal_price_low_is_bullish(self):
        df, first, last = two_lows(second=80.4)
        found = io.divergence(df, rsi_with(df, {first: 25.0, last: 31.5}))
        assert found == {
            "kind": "bullish", "price": "equal",
            "first": {"day": day_of(df, first), "price": 79.5, "rsi": 25.0, "rsi_day": day_of(df, first)},
            "second": {"day": day_of(df, last), "price": 79.9, "rsi": 31.5, "rsi_day": day_of(df, last)},
        }

    def test_a_lower_price_low_is_called_lower(self):
        df, first, last = two_lows(second=77.0)
        assert io.divergence(df, rsi_with(df, {first: 25.0, last: 31.5}))["price"] == "lower"

    def test_one_percent_is_where_equal_ends(self):
        # the first low trades at 79.5: 80.29 is the highest second low still within 1% of it
        inside, first, last = two_lows(second=80.79)
        assert inside["low"].iloc[last] == pytest.approx(80.29) and 80.29 <= 79.5 * 1.01
        assert io.divergence(inside, rsi_with(inside, {first: 25.0, last: 31.5}))["price"] == "equal"
        outside, first, last = two_lows(second=80.81)
        assert outside["low"].iloc[last] > 79.5 * 1.01
        assert io.divergence(outside, rsi_with(outside, {first: 25.0, last: 31.5})) is None      # a higher low

    def test_a_second_low_exactly_one_percent_above_the_first_is_still_equal(self):
        df, first, last = two_lows(second=81.0)
        df[["open", "high", "low", "close"]] += 20.5                 # the lows now trade at exactly 100 and 101
        assert (float(df["low"].iloc[first]), float(df["low"].iloc[last])) == (100.0, 101.0)
        assert io.divergence(df, rsi_with(df, {first: 25.0, last: 31.5}))["price"] == "equal"
        a_cent_more = with_bar(df, last, low=101.01)
        assert io.divergence(a_cent_more, rsi_with(df, {first: 25.0, last: 31.5})) is None
        # and at the highs: 100 then exactly 99
        highs, first, last = two_highs(second=119.0)
        highs[["open", "high", "low", "close"]] -= 20.5
        assert (float(highs["high"].iloc[first]), float(highs["high"].iloc[last])) == (100.0, 99.0)
        assert io.divergence(highs, rsi_with(highs, {first: 75.0, last: 68.5}))["price"] == "equal"
        a_cent_less = with_bar(highs, last, high=98.99)
        assert io.divergence(a_cent_less, rsi_with(highs, {first: 75.0, last: 68.5})) is None

    def test_rsi_must_be_three_points_higher(self):
        df, first, last = two_lows()
        assert io.divergence(df, rsi_with(df, {first: 25.0, last: 28.0}))["kind"] == "bullish"
        assert io.divergence(df, rsi_with(df, {first: 25.0, last: 27.9})) is None
        assert io.divergence(df, rsi_with(df, {first: 31.5, last: 25.0})) is None                # RSI lower: no divergence

    def test_rsi_is_read_within_two_sessions_of_the_low(self):
        df, first, last = two_lows()
        near = io.divergence(df, rsi_with(df, {first - 2: 25.0, last + 2: 31.5}))
        assert (near["first"]["rsi"], near["second"]["rsi"]) == (25.0, 31.5)
        # each reading carries the session it was read on; the low keeps its own
        assert (near["first"]["day"], near["first"]["rsi_day"]) == (day_of(df, first), day_of(df, first - 2))
        assert (near["second"]["day"], near["second"]["rsi_day"]) == (day_of(df, last), day_of(df, last + 2))
        assert io.divergence(df, rsi_with(df, {first + 2: 25.0, last - 2: 31.5}))["second"]["rsi"] == 31.5
        assert io.divergence(df, rsi_with(df, {first - 3: 25.0, last: 31.5})) is None            # too far: reads 50
        assert io.divergence(df, rsi_with(df, {first + 3: 25.0, last: 31.5})) is None
        for too_far in (last + 3, last - 3):                                                     # the low reads the 50 around it
            assert io.divergence(df, rsi_with(df, {first: 25.0, too_far: 31.5}))["second"]["rsi"] == 50.0

    def test_near_the_first_or_last_session_the_readings_there_are_are_read(self):
        """Two sessions before the first bar is not "two from the end": the
        window stops at the bars there are."""
        rsi = pd.Series([30.0, 20.0, 40.0, 50.0, 60.0, 45.0, 10.0], index=stamps(weekdays(7)))
        assert io._rsi_near(rsi, 0, True) == (20.0, rsi.index[1])
        assert io._rsi_near(rsi, 1, True) == (20.0, rsi.index[1])
        assert io._rsi_near(rsi, 1, False) == (50.0, rsi.index[3])
        assert io._rsi_near(rsi, 6, True) == (10.0, rsi.index[6])
        assert io._rsi_near(rsi, 6, False) == (60.0, rsi.index[4])
        assert io._rsi_near(pd.Series(float("nan"), index=rsi.index), 3, True) is None

    def test_a_close_under_the_second_low_ends_it(self):
        base, first, last = two_lows(after=6)
        rsi = lambda df: rsi_with(df, {first: 25.0, last: 31.5})                                 # noqa: E731
        low = float(base["low"].iloc[last])

        def then(close, bar_low=None):
            df = frame(list(base["close"]) + [close, close + 1])
            if bar_low is not None:
                df.iloc[-2, df.columns.get_loc("low")] = bar_low
            assert [p["index"] for p in find_pivot_lows(df, 5)] == [first, last]                 # still the last low
            return io.divergence(df, rsi(df))

        assert then(low - 0.1) is None                              # closed under it
        assert then(low)["kind"] == "bullish"                       # closed exactly on it: it stands
        assert then(low + 3, bar_low=low - 5)["kind"] == "bullish"  # traded under it and closed above: it stands

    def test_lows_fewer_than_ten_sessions_apart_are_one_low(self):
        df, first, last = two_lows(apart=10)
        assert io.divergence(df, rsi_with(df, {first: 25.0, last: 31.5}))["kind"] == "bullish"
        df, first, last = two_lows(apart=9)
        assert io.divergence(df, rsi_with(df, {first: 25.0, last: 31.5})) is None

    def test_a_higher_low_just_before_the_last_one_belongs_to_the_same_fall(self):
        closes = path(95, (29, 100), (8, 80), (6, 92), (6, 82), (4, 88), (4, 80.4), (8, 88.4))
        df = frame(closes)
        assert [p["index"] for p in find_pivot_lows(df, 5)] == [37, 49, 57]
        assert [float(df["low"].iloc[i]) for i in (37, 49, 57)] == [79.5, 81.5, 79.9]      # the middle one is higher
        found = io.divergence(df, rsi_with(df, {37: 25.0, 49: 45.0, 57: 31.5}))
        assert found["first"] == {"day": day_of(df, 37), "price": 79.5, "rsi": 25.0, "rsi_day": day_of(df, 37)}
        assert (found["second"]["day"], found["second"]["price"], found["price"]) == (day_of(df, 57), 79.9, "equal")

    def test_a_low_a_few_sessions_after_a_lower_one_is_its_retest_not_a_new_low(self):
        """SPY, April 2025: lows of $537.31 (Mar 13), $472.38 (Apr 7) and
        $498.51 (Apr 21, nine sessions later). The retest was read against
        March's low and told as "a lower low" with RSI higher: a bullish
        divergence at a low 5% above the real one. The low of the move is the
        one compared."""
        df = frame(path(100, (29, 105), (8, 90), (6, 97), (7, 70), (4, 82), (4, 78), (8, 86)))
        assert [p["index"] for p in find_pivot_lows(df, 5)] == [37, 50, 58]
        assert [float(df["low"].iloc[i]) for i in (37, 50, 58)] == [89.5, 69.5, 77.5]
        # RSI at the retest is far above the first low's; at the real low it is below it: nothing to tell
        assert io.divergence(df, rsi_with(df, {37: 30.0, 50: 20.0, 58: 40.0})) is None
        # when RSI at the real low is the higher one, that low is the one told, on its own day
        found = io.divergence(df, rsi_with(df, {37: 20.0, 50: 30.0, 58: 50.0}))
        assert (found["kind"], found["price"]) == ("bullish", "lower")
        assert found["second"] == {"day": day_of(df, 50), "price": 69.5, "rsi": 30.0, "rsi_day": day_of(df, 50)}
        assert found["first"]["price"] == 89.5

    def test_a_staircase_of_retests_goes_back_to_the_low_they_all_follow(self):
        df = frame(path(100, (14, 104), (6, 92), (5, 99), (12, 70), (3, 80), (4, 74), (3, 84), (4, 78), (8, 90)))
        assert [p["index"] for p in find_pivot_lows(df, 5)] == [20, 37, 44, 51]            # the last three 7 apart, each higher
        assert [float(df["low"].iloc[i]) for i in (20, 37, 44, 51)] == [91.5, 69.5, 73.5, 77.5]
        found = io.divergence(df, rsi_with(df, {20: 30.0, 37: 36.0, 44: 50.0, 51: 60.0}))
        assert (found["first"]["day"], found["second"]["day"]) == (day_of(df, 20), day_of(df, 37))
        assert (found["second"]["price"], found["second"]["rsi"], found["price"]) == (69.5, 36.0, "lower")
        # read at the last step instead, RSI would be 30 points higher: at the low itself it is not 3 higher
        assert io.divergence(df, rsi_with(df, {20: 30.0, 37: 32.0, 44: 50.0, 51: 60.0})) is None

    def test_the_earlier_low_is_the_low_of_its_own_move_too(self):
        df = frame(path(100, (14, 104), (6, 70), (3, 80), (4, 74), (8, 92), (10, 70.6), (8, 84)))
        assert [p["index"] for p in find_pivot_lows(df, 5)] == [20, 27, 45]
        assert [float(df["low"].iloc[i]) for i in (20, 27, 45)] == [69.5, 73.5, pytest.approx(70.1)]
        # against the retest at 73.5 the last low would be "lower"; against the low itself it is an equal low
        found = io.divergence(df, rsi_with(df, {20: 25.0, 27: 40.0, 45: 31.0}))
        assert (found["first"]["day"], found["first"]["price"], found["first"]["rsi"]) == (day_of(df, 20), 69.5, 25.0)
        assert found["price"] == "equal"
        assert io.divergence(df, rsi_with(df, {20: 29.0, 27: 20.0, 45: 31.0})) is None     # 2 above the low's own reading

    def test_of_two_equal_lows_a_few_sessions_apart_the_later_is_the_low(self):
        df = frame(path(100, (14, 104), (6, 90), (5, 97), (12, 70), (3, 80), (4, 70), (8, 84)))
        assert [p["index"] for p in find_pivot_lows(df, 5)] == [20, 37, 44]
        assert float(df["low"].iloc[37]) == float(df["low"].iloc[44]) == 69.5
        found = io.divergence(df, rsi_with(df, {20: 30.0, 37: 20.0, 44: 36.0}))
        assert (found["second"]["day"], found["second"]["rsi"]) == (day_of(df, 44), 36.0)

    def test_the_low_of_a_move_on_lows_written_out(self):
        def lows(*pairs):
            return [{"index": at, "price": price} for at, price in pairs]

        # two equal lower lows before it, both under 10 sessions back: the later of them
        assert io._trough(lows((0, 10.0), (3, 10.0), (9, 12.0)), 2, True) == 1
        # the lowest of those near, not the nearest; then on from there
        assert io._trough(lows((0, 9.0), (2, 10.0), (5, 11.0), (9, 12.0)), 3, True) == 0
        assert io._trough(lows((0, 13.0), (2, 10.0), (5, 11.0), (9, 12.0)), 3, True) == 1
        # ten sessions back is another move; a higher or equal low before it is not stepped back to
        assert io._trough(lows((0, 9.0), (10, 12.0)), 1, True) == 1
        assert io._trough(lows((1, 9.0), (10, 12.0)), 1, True) == 0
        assert io._trough(lows((1, 12.0), (10, 12.0)), 1, True) == 1
        assert io._trough(lows((1, 13.0), (10, 12.0)), 1, True) == 1
        assert io._trough(lows((4, 12.0)), 0, True) == 0
        # at the highs the mirror: the highest near, of equal ones the later
        assert io._trough(lows((0, 20.0), (2, 25.0), (4, 25.0), (9, 22.0)), 3, False) == 2
        assert io._trough(lows((0, 26.0), (2, 25.0), (5, 24.0), (9, 22.0)), 3, False) == 0
        assert io._trough(lows((1, 22.0), (10, 22.0)), 1, False) == 1
        assert io._trough(lows((1, 21.0), (10, 22.0)), 1, False) == 1
        assert io._trough(lows((0, 30.0), (10, 22.0)), 1, False) == 1

    def test_a_high_a_few_sessions_after_a_higher_one_is_its_retest_too(self):
        df = frame(path(100, (29, 95), (8, 110), (6, 103), (7, 130), (4, 118), (4, 122), (8, 114)))
        assert [p["index"] for p in find_pivot_highs(df, 5)] == [37, 50, 58]
        assert [float(df["high"].iloc[i]) for i in (37, 50, 58)] == [110.5, 130.5, 122.5]
        assert io.divergence(df, rsi_with(df, {37: 70.0, 50: 80.0, 58: 60.0})) is None      # RSI higher at the real high
        found = io.divergence(df, rsi_with(df, {37: 80.0, 50: 70.0, 58: 50.0}))
        assert (found["kind"], found["price"]) == ("bearish", "higher")
        assert found["second"] == {"day": day_of(df, 50), "price": 130.5, "rsi": 70.0, "rsi_day": day_of(df, 50)}
        # a lower high just before the last one belongs to the same rise
        rise = frame(path(105, (29, 100), (8, 120), (6, 108), (6, 118), (4, 112), (4, 119.6), (8, 111.6)))
        assert [p["index"] for p in find_pivot_highs(rise, 5)] == [37, 49, 57]
        found = io.divergence(rise, rsi_with(rise, {37: 75.0, 49: 55.0, 57: 70.0}))
        assert (found["first"]["day"], found["second"]["day"], found["price"]) == (day_of(rise, 37), day_of(rise, 57), "equal")

    def test_the_nearer_of_two_earlier_lows_is_the_one_compared(self):
        closes = path(95, (29, 100), (6, 80), (6, 92), (6, 81), (6, 92), (6, 80.4), (8, 88.4))
        df = frame(closes)
        assert [p["index"] for p in find_pivot_lows(df, 5)] == [35, 47, 59]       # each 12 sessions after the last
        # against the low before it RSI is 2 higher: nothing. Against the first it would be 11.5 higher.
        assert io.divergence(df, rsi_with(df, {35: 20.0, 47: 29.5, 59: 31.5})) is None
        found = io.divergence(df, rsi_with(df, {35: 40.0, 47: 25.0, 59: 31.5}))
        assert found["first"] == {"day": day_of(df, 47), "price": 80.5, "rsi": 25.0, "rsi_day": day_of(df, 47)}

    def test_a_low_is_known_five_sessions_after_it(self):
        def with_sessions_after(n):
            df = frame(path(95, (29, 100), (8, 80), (7, 92), (7, 80.4), (n, 80.4 + n)))
            return io.divergence(df, rsi_with(df, {37: 25.0, 51: 31.5}))

        assert with_sessions_after(4) is None                       # not a low yet: it may still be undercut
        assert with_sessions_after(5)["second"]["price"] == 79.9

    def test_the_second_low_must_be_within_thirty_sessions(self):
        df, first, last = two_lows(after=29)
        assert last == len(df) - 30
        assert io.divergence(df, rsi_with(df, {first: 25.0, last: 31.5}))["kind"] == "bullish"
        df, first, last = two_lows(after=30)
        assert io.divergence(df, rsi_with(df, {first: 25.0, last: 31.5})) is None

    def test_the_first_low_must_be_within_sixty_sessions(self):
        df, first, last = two_lows(apart=51, after=8)
        assert first == len(df) - 60
        assert io.divergence(df, rsi_with(df, {first: 25.0, last: 31.5}))["kind"] == "bullish"
        df, first, last = two_lows(apart=52, after=8)
        assert io.divergence(df, rsi_with(df, {first: 25.0, last: 31.5})) is None

    def test_a_lower_rsi_high_on_an_equal_price_high_is_bearish(self):
        df, first, last = two_highs(second=119.6)
        found = io.divergence(df, rsi_with(df, {first: 75.0, last: 70.0}))
        assert found == {
            "kind": "bearish", "price": "equal",
            "first": {"day": day_of(df, first), "price": 120.5, "rsi": 75.0, "rsi_day": day_of(df, first)},
            "second": {"day": day_of(df, last), "price": 120.1, "rsi": 70.0, "rsi_day": day_of(df, last)},
        }

    def test_the_bearish_rules_mirror_the_bullish_ones(self):
        df, first, last = two_highs(second=124.0)
        assert io.divergence(df, rsi_with(df, {first: 75.0, last: 70.0}))["price"] == "higher"
        assert io.divergence(df, rsi_with(df, {first: 75.0, last: 72.0}))["kind"] == "bearish"
        assert io.divergence(df, rsi_with(df, {first: 75.0, last: 72.1})) is None
        assert io.divergence(df, rsi_with(df, {first: 70.0, last: 75.0})) is None                # RSI higher too
        lower, first, last = two_highs(second=118.0)                                             # a clearly lower high
        assert lower["high"].iloc[last] < 120.5 * 0.99
        assert io.divergence(lower, rsi_with(lower, {first: 75.0, last: 70.0})) is None
        base, first, last = two_highs(after=6)
        high = float(base["high"].iloc[last])
        over = frame(list(base["close"]) + [high + 0.1, high - 1])
        assert io.divergence(over, rsi_with(over, {first: 75.0, last: 70.0})) is None            # closed over it
        on_it = frame(list(base["close"]) + [high, high - 1])
        assert io.divergence(on_it, rsi_with(on_it, {first: 75.0, last: 70.0}))["kind"] == "bearish"

    def test_with_both_the_later_one_is_the_one_told(self):
        lows_then_highs = frame(path(95, (29, 100), (8, 80), (7, 92), (7, 80.4), (7, 92.3), (8, 88)))
        assert [p["index"] for p in find_pivot_lows(lows_then_highs, 5)] == [37, 51]
        assert [p["index"] for p in find_pivot_highs(lows_then_highs, 5)][-2:] == [44, 58]
        rsi = rsi_with(lows_then_highs, {37: 25.0, 51: 31.5, 44: 75.0, 58: 70.0})
        assert io.divergence(lows_then_highs, rsi)["kind"] == "bearish"

        highs_then_lows = frame(path(105, (29, 100), (8, 120), (7, 108), (7, 119.6), (7, 107.7), (8, 112)))
        assert [p["index"] for p in find_pivot_highs(highs_then_lows, 5)] == [37, 51]
        assert [p["index"] for p in find_pivot_lows(highs_then_lows, 5)][-2:] == [44, 58]
        rsi = rsi_with(highs_then_lows, {37: 75.0, 51: 70.0, 44: 25.0, 58: 31.5})
        assert io.divergence(highs_then_lows, rsi)["kind"] == "bullish"

    def test_nothing_to_tell_at_the_lows_does_not_hide_the_highs(self):
        """Highs at 37 and 51 with RSI lower the second time; lows at 44 and
        58, the later pair. Whatever rules the lows out, the highs are told."""
        closes = path(105, (29, 100), (8, 120), (7, 108), (7, 119.6), (7, 107.7), (8, 112))
        df = frame(closes)
        assert [p["index"] for p in find_pivot_highs(df, 5)] == [37, 51]
        assert [p["index"] for p in find_pivot_lows(df, 5)][-2:] == [44, 58]
        highs = {37: 75.0, 51: 70.0}
        told = lambda bars, readings: (io.divergence(bars, rsi_with(bars, {**highs, **readings})) or {}).get("kind")   # noqa: E731
        assert told(df, {44: 25.0, 58: 31.5}) == "bullish"         # the lows qualify and are the later: they are told
        assert told(df, {44: 25.0, 58: 27.0}) == "bearish"         # RSI not three points higher at the lows
        assert told(df, {44: 31.5, 58: 25.0}) == "bearish"         # RSI lower at the second low
        for gone in (range(42, 47), range(56, 61)):                # no RSI near one of the lows
            rsi = rsi_with(df, {**highs, 44: 25.0, 58: 31.5})
            rsi.iloc[list(gone)] = float("nan")
            assert io.divergence(df, rsi)["kind"] == "bearish"
        # a close under the second low since: the lows no longer stand, the highs do
        under = frame(closes + [107.0, 113.0])
        assert float(under["close"].iloc[-2]) < float(under["low"].iloc[58])
        assert [p["index"] for p in find_pivot_highs(under, 5)] == [37, 51]
        assert [p["index"] for p in find_pivot_lows(under, 5)][-2:] == [44, 58]
        assert told(under, {44: 25.0, 58: 31.5}) == "bearish"
        # a second low clearly higher than the first
        higher = frame(path(105, (29, 100), (8, 120), (7, 108), (7, 119.6), (7, 113), (8, 117)))
        assert [p["index"] for p in find_pivot_highs(higher, 5)] == [37, 51]
        assert [p["index"] for p in find_pivot_lows(higher, 5)][-2:] == [44, 58]
        assert told(higher, {44: 25.0, 58: 31.5}) == "bearish"
        # and the mirror: nothing to tell at the highs does not hide the lows
        assert told(df, {37: 70.0, 51: 75.0, 44: 25.0, 58: 31.5}) == "bullish"
        assert (io.divergence(df, rsi_with(df, {37: 70.0, 51: 75.0, 44: 25.0, 58: 27.0})) is None)

    def test_a_low_or_high_is_told_to_the_cent(self):
        df, first, last = two_lows(second=80.4567)
        df.iloc[first, df.columns.get_loc("low")] = 79.4567
        found = io.divergence(df, rsi_with(df, {first: 25.04, last: 31.56}))
        assert (found["first"]["price"], found["second"]["price"]) == (79.46, 79.96)
        assert (found["first"]["rsi"], found["second"]["rsi"]) == (25.0, 31.6)

    def test_the_lows_and_the_readings_are_dated_by_new_yorks_day(self):
        df, first, last = two_lows()
        readings = {first - 2: 25.0, last + 2: 31.5}
        expected = io.divergence(df, rsi_with(df, readings))
        late = df.copy()
        late.index = late.index + pd.Timedelta(hours=21)            # 02:00 UTC the next day: the same evening in New York
        assert str(late.index[first].date()) != expected["first"]["day"]
        assert io.divergence(late, rsi_with(late, readings)) == expected

    def test_nothing_to_compare_is_no_divergence(self):
        df, first, last = two_lows()
        assert io.divergence(df, pd.Series(float("nan"), index=df.index)) is None                # no RSI at all
        assert io.divergence(frame([100.0] * 80), pd.Series(50.0, index=frame([100.0] * 80).index)) is None   # flat
        rising = frame([100.0 + i for i in range(80)])
        assert io.divergence(rising, pd.Series(50.0, index=rising.index)) is None                # no lows or highs
        short = frame([100.0, 99.0, 101.0])
        assert io.divergence(short, pd.Series(50.0, index=short.index)) is None

    def test_the_card_works_rsi_out_from_the_closes(self):
        df, first, last = two_lows()
        card = io.outlook("X", "X", df, None, now=AFTER_THE_CLOSE)
        from src.signals.indicators import rsi
        assert card["rsi"]["value"] == round(float(rsi(df["close"]).iloc[-1]), 1)
        # a steep fall to the first low and the same price again after a rally: RSI is higher the second time
        assert card["rsi"]["divergence"]["kind"] == "bullish"
        assert card["rsi"]["divergence"]["second"]["rsi"] - card["rsi"]["divergence"]["first"]["rsi"] >= 3


# ---------------------------------------------------------------- patterns still in play

def pattern(df, **changes):
    p = {"pattern_type": "double_bottom", "bias": "bullish", "trigger_price": 105.0, "target_price": 120.0,
         "confidence": 0.7, "confirmed": True, "target_reached": False,
         "boundary_points": [{"time": df.index[10].isoformat(), "price": 95.0},
                             {"time": df.index[15].isoformat(), "price": 105.0},
                             {"time": df.index[20].isoformat(), "price": 95.5}]}
    p.update(changes)
    return p


def with_bar(df, position, **prices):
    out = df.copy()
    for column, value in prices.items():
        out.iloc[position, out.columns.get_loc(column)] = value
    return out


class TestPatternsStillInPlay:
    def test_one_pattern_as_the_card_shows_it(self):
        df = frame([100.0] * 30)
        assert io.live_patterns(df, [pattern(df)]) == [{
            "type": "double_bottom", "name": "Double Bottom", "bias": "bullish", "level": 105.0,
            "confirmed": True, "so_far": False, "target": 120.0, "to_target_pct": 20.0,
        }]

    @pytest.mark.parametrize("changes", [
        {"bias": "neutral"}, {"bias": None}, {"bias": "sideways"},
        {"target_price": None}, {"target_price": 0}, {"target_price": float("nan")}, {"target_price": "soon"},
        {"trigger_price": None}, {"trigger_price": float("inf")}, {"trigger_price": -1},
        {"target_reached": True},
    ])
    def test_a_pattern_without_a_direction_a_level_or_an_open_target_is_left_out(self, changes):
        df = frame([100.0] * 30)
        assert io.live_patterns(df, [pattern(df, **changes)]) == []
        assert len(io.live_patterns(df, [pattern(df)])) == 1       # the same pattern untouched is shown

    def test_a_bullish_target_traded_at_since_the_pattern_is_met(self):
        df = frame([100.0] * 30)
        live = lambda bars: len(io.live_patterns(bars, [pattern(bars)]))                         # noqa: E731
        assert live(with_bar(df, 25, high=119.99)) == 1
        assert live(with_bar(df, 25, high=120.0)) == 0             # touched it: met
        assert live(with_bar(df, 21, high=130.0)) == 0             # the session after its last point
        assert live(with_bar(df, 20, high=130.0)) == 1             # on its last point's own day: before it was a pattern
        assert live(with_bar(df, 5, high=130.0)) == 1              # long before
        assert live(with_bar(df, 25, low=1.0)) == 1                # the other way does not count

    def test_a_bearish_target_traded_at_since_the_pattern_is_met(self):
        df = frame([100.0] * 30)
        bear = lambda bars: len(io.live_patterns(bars, [pattern(                                   # noqa: E731
            bars, pattern_type="double_top", bias="bearish", trigger_price=95.0, target_price=80.0)]))
        assert bear(with_bar(df, 25, low=80.01)) == 1
        assert bear(with_bar(df, 25, low=80.0)) == 0
        assert bear(with_bar(df, 20, low=70.0)) == 1
        assert bear(with_bar(df, 25, high=500.0)) == 1

    def test_a_bearish_target_is_a_distance_below_the_close(self):
        df = frame([100.0] * 30)
        shown = io.live_patterns(df, [pattern(df, bias="bearish", trigger_price=95.0, target_price=80.0)])
        assert shown[0]["to_target_pct"] == -20.0

    def test_a_level_and_a_target_are_told_to_the_cent(self):
        df = frame([100.0] * 30)
        shown = io.live_patterns(df, [pattern(df, trigger_price=105.123456, target_price=120.987654)])
        assert (shown[0]["level"], shown[0]["target"], shown[0]["to_target_pct"]) == (105.12, 120.99, 21.0)

    def test_times_with_and_without_a_zone_are_read_alike(self):
        for tz in (True, False):
            df = with_bar(frame([100.0] * 30, tz=tz), 25, high=125.0)
            for naive in (True, False):
                points = [{"time": (t.tz_localize(None) if (naive and t.tzinfo) else t).isoformat(), "price": 95.0}
                          for t in (df.index[10], df.index[20])]
                assert io.live_patterns(df, [pattern(df, boundary_points=points)]) == [], (tz, naive)
                early = with_bar(frame([100.0] * 30, tz=tz), 20, high=125.0)
                assert len(io.live_patterns(early, [pattern(early, boundary_points=points)])) == 1, (tz, naive)

    def test_a_pattern_with_no_points_cannot_be_called_met(self):
        df = with_bar(frame([100.0] * 30), 25, high=500.0)
        for points in ([], None, [{"price": 95.0}], [{"time": None, "price": 95.0}]):
            assert len(io.live_patterns(df, [pattern(df, boundary_points=points)])) == 1

    def test_the_last_of_its_points_is_the_one_that_counts_whatever_their_order(self):
        points = [{"time": None, "price": 1.0}, {"price": 2.0}]
        for at in (20, 10, 15, 12):                                # the last point is the 20th bar, given first
            points.append({"time": frame([100.0] * 30).index[at].isoformat(), "price": 95.0})
        between = with_bar(frame([100.0] * 30), 18, high=125.0)   # at the target between its points: before it was a pattern
        after = with_bar(frame([100.0] * 30), 21, high=125.0)     # at the target the session after its last point
        for given in (points, points[::-1]):
            assert len(io.live_patterns(between, [pattern(between, boundary_points=given)])) == 1
            assert io.live_patterns(after, [pattern(after, boundary_points=given)]) == []

    def test_a_pattern_whose_last_point_is_the_last_bar_has_had_no_session_to_be_met_in(self):
        df = with_bar(frame([100.0] * 30), 29, high=500.0)
        points = [{"time": df.index[10].isoformat(), "price": 95.0}, {"time": df.index[29].isoformat(), "price": 95.5}]
        assert len(io.live_patterns(df, [pattern(df, boundary_points=points)])) == 1

    def test_a_level_crossed_only_by_a_session_still_open_is_so_far_not_a_close(self):
        def shown(last_two, in_progress, **changes):
            df = frame([100.0] * 28 + last_two)
            return io.live_patterns(df, [pattern(df, **changes)], in_progress)[0]

        crossed_today = shown([100.0, 106.0], True)                # the level is 105: under it at yesterday's close
        assert (crossed_today["confirmed"], crossed_today["so_far"]) == (True, True)
        assert shown([100.0, 106.0], False)["so_far"] is False     # the session is over: a close confirmed it
        assert shown([106.0, 107.0], True)["so_far"] is False      # yesterday's close had already confirmed it
        assert shown([105.0, 106.0], True)["so_far"] is True       # a close on the level is not beyond it
        waiting = shown([100.0, 104.0], True, confirmed=False)     # not beyond it at all
        assert (waiting["confirmed"], waiting["so_far"]) == (False, False)
        bear = dict(pattern_type="double_top", bias="bearish", trigger_price=95.0, target_price=80.0)
        assert shown([100.0, 94.0], True, **bear)["so_far"] is True
        assert shown([94.0, 93.0], True, **bear)["so_far"] is False
        assert shown([95.0, 94.0], True, **bear)["so_far"] is True
        df = frame([100.0] * 28 + [100.0, 106.0])
        assert io.live_patterns(df, [pattern(df)])[0]["so_far"] is False       # not said to be open: a close

    def test_confirmed_ones_first_then_the_surer_and_three_at_most(self):
        df = frame([100.0] * 30)
        given = [pattern(df, pattern_type="a", confirmed=False, confidence=0.9),
                 pattern(df, pattern_type="b", confirmed=True, confidence=0.5),
                 pattern(df, pattern_type="c", confirmed=None, confidence=0.95),
                 pattern(df, pattern_type="d", confirmed=True, confidence=0.8),
                 pattern(df, pattern_type="e", confirmed=False, confidence=0.1)]
        shown = io.live_patterns(df, given)
        assert [(p["type"], p["confirmed"]) for p in shown] == [("d", True), ("b", True), ("c", False)]
        assert io.live_patterns(df, given[::-1]) == shown          # whatever order they come in

    def test_no_patterns(self):
        df = frame([100.0] * 30)
        assert io.live_patterns(df, []) == [] and io.live_patterns(df, None) == []


# ---------------------------------------------------------------- the nearest levels

class TestTheNearestLevels:
    AVERAGES = [{"name": "200-day", "value": 98.0}, {"name": "55-day", "value": 101.5}]

    def test_the_three_nearest_each_side_nearest_first(self):
        analysis = {
            "projections": [
                {"price": 103.0, "kind": "resistance", "label": "Downtrend line", "reason": "5 touches"},
                {"price": 100.5, "kind": "target", "label": "Double Bottom target", "reason": "measured"},
                {"price": 99.5, "kind": "target", "label": "Double Top target", "reason": "measured"},
                {"price": 97.0, "kind": "support", "label": "", "reason": ""},
                {"price": 80.0, "kind": "support", "label": "Uptrend line", "reason": ""},
            ],
            "support_levels": [{"price": 99.0, "touches": 4}, {"price": 60.0, "touches": 2}],
            "resistance_levels": [{"price": 102.0, "touches": 6}, {"price": 110.0}, {"price": 140.0, "touches": 3}],
        }
        found = io.levels(100.0, analysis, self.AVERAGES)
        assert [(x["price"], x["label"]) for x in found["above"]] == [
            (101.5, "55-day average"), (102.0, "Resistance level (6 touches)"), (103.0, "Downtrend line")]
        assert [(x["price"], x["label"]) for x in found["below"]] == [
            (99.0, "Support level (4 touches)"), (98.0, "200-day average"), (97.0, "Support")]
        assert [x["distance_pct"] for x in found["above"]] == [1.5, 2.0, 3.0]
        assert [x["distance_pct"] for x in found["below"]] == [-1.0, -2.0, -3.0]
        assert found["above"][2]["reason"] == "5 touches"
        # the two targets are nearer than any of these, and are not levels
        assert not {100.5, 99.5} & {x["price"] for side in found.values() for x in side}

    def test_a_level_at_the_close_counts_as_below(self):
        found = io.levels(100.0, {"support_levels": [{"price": 100.0, "touches": 2}]}, [])
        assert found == {"above": [], "below": [{"price": 100.0, "label": "Support level (2 touches)",
                                                 "reason": "", "distance_pct": 0.0}]}

    def test_a_level_a_hair_under_the_close_is_zero_away_not_minus_zero(self):
        """A distance that rounds to nothing is 0.0: "-0.0" would go out in the answer as it stands."""
        found = io.levels(100.0, {"support_levels": [{"price": 99.999, "touches": 2}]},
                          [{"name": "55-day", "value": 99.998, "distance_pct": 0.0}])
        assert [(x["label"], x["price"], str(x["distance_pct"])) for x in found["below"]] == [
            ("Support level (2 touches)", 100.0, "0.0")]              # the average at the same cent is the same level
        assert "-0.0" not in json.dumps(found)
        alone = io.levels(100.0, {}, [{"name": "55-day", "value": 99.998, "distance_pct": 0.004}])
        assert [(x["label"], str(x["distance_pct"])) for x in alone["below"]] == [("55-day average", "0.0")]
        assert "-0.0" not in json.dumps(alone)

    def test_the_same_price_twice_is_shown_once_as_the_line(self):
        analysis = {"projections": [{"price": 103.004, "kind": "resistance", "label": "Downtrend line", "reason": "r"}],
                    "resistance_levels": [{"price": 103.0, "touches": 3}]}
        assert [(x["price"], x["label"]) for x in io.levels(100.0, analysis, [])["above"]] == [(103.0, "Downtrend line")]

    def test_how_many_times_a_level_was_touched(self):
        analysis = {"resistance_levels": [{"price": 101.0, "touches": 1}, {"price": 102.0, "touches": 2}, {"price": 103.0}],
                    "support_levels": [{"price": 99.0, "touches": None}, {"price": 98.0, "touches": 0},
                                       {"price": 97.0, "touches": "many"}]}
        found = io.levels(100.0, analysis, [])
        assert [x["label"] for x in found["above"]] == [
            "Resistance level (1 touch)", "Resistance level (2 touches)", "Resistance level"]
        assert [x["label"] for x in found["below"]] == ["Support level", "Support level", "Support level"]

    def test_an_average_among_the_levels_is_measured_from_the_close_like_any_level(self):
        """An average's own row says how far the close is from it, as a share
        of the average; among the levels it is how far the close has to move,
        as a share of the close, like every level there. Near the average
        the two differ in the second decimal (+1.01% and -1.00% here)."""
        rows = [{"name": "200-day", "value": 732.85, "distance_pct": 1.01},
                {"name": "20-week", "value": 748.07, "distance_pct": -1.05},
                {"name": "55-day", "value": 740.23, "distance_pct": 0.0}]
        found = io.levels(740.23, {"resistance_levels": [{"price": 752.69, "touches": 6}]}, rows)
        assert [(x["label"], x["distance_pct"]) for x in found["above"]] == [
            ("20-week average", 1.06), ("Resistance level (6 touches)", 1.68)]
        assert [(x["label"], x["distance_pct"]) for x in found["below"]] == [
            ("55-day average", 0.0), ("200-day average", -1.0)]
        assert json.dumps(found["below"][0]["distance_pct"]) == "0.0"           # not "-0.0"
        # the row's own figure is not read at all: left out, or anything else, the level says the same
        for own in (None, 55.5, "x"):
            again = io.levels(740.23, {}, [{"name": "200-day", "value": 732.85, "distance_pct": own}])
            assert [(x["label"], x["distance_pct"]) for x in again["below"]] == [("200-day average", -1.0)]
        assert io.levels(740.23, {}, [{"name": "200-day", "value": 732.85}])["below"][0]["distance_pct"] == -1.0

    def test_a_level_further_away_never_shows_a_smaller_distance(self):
        """Far from an average the two bases part. SPY on 2025-04-08 closed at
        $486.77 under a 200-day average of $559.48: on the average's base the
        list read +13.39%, +13.00%, +15.32% going up."""
        analysis = {"projections": [{"price": 551.97, "kind": "resistance", "label": "Fib 23.6%", "reason": ""}],
                    "resistance_levels": [{"price": 561.33, "touches": 10}]}
        above = io.levels(486.77, analysis, [{"name": "200-day", "value": 559.48, "distance_pct": -13.0}])["above"]
        assert [(x["label"], x["price"], x["distance_pct"]) for x in above] == [
            ("Fib 23.6%", 551.97, 13.39), ("200-day average", 559.48, 14.94),
            ("Resistance level (10 touches)", 561.33, 15.32)]
        assert round((486.77 - 559.48) / 559.48 * 100, 2) == -13.0             # the average's own row, rightly
        # and the other way up: a close far above its average
        analysis = {"support_levels": [{"price": 505.0, "touches": 2}, {"price": 495.0, "touches": 3}]}
        below = io.levels(600.0, analysis, [{"name": "55-day", "value": 500.0, "distance_pct": 20.0}])["below"]
        assert [(x["label"], x["distance_pct"]) for x in below] == [
            ("Support level (2 touches)", -15.83), ("55-day average", -16.67), ("Support level (3 touches)", -17.5)]

    def test_on_each_side_the_distances_grow_with_the_levels_whatever_the_card(self):
        import random
        rng = random.Random(20261226)
        averages_seen = 0
        for _ in range(400):
            last = rng.uniform(3, 900)
            rows = [{"name": name, "value": last * rng.uniform(0.55, 1.7), "distance_pct": rng.uniform(-45, 45)}
                    for name in ("200-day", "55-day", "20-week")]
            analysis = {"support_levels": [{"price": last * rng.uniform(0.55, 1.0), "touches": 2} for _ in range(3)],
                        "resistance_levels": [{"price": last * rng.uniform(1.0, 1.7), "touches": 2} for _ in range(3)]}
            found = io.levels(last, analysis, rows)
            up, down = ([x["distance_pct"] for x in found[side]] for side in ("above", "below"))
            assert up == sorted(up) and all(d >= 0 for d in up), (last, found["above"])
            assert down == sorted(down, reverse=True) and all(d <= 0 for d in down), (last, found["below"])
            for x in found["above"] + found["below"]:
                # to a hundredth of a percent, from a price shown to the cent
                assert abs(x["distance_pct"] - (x["price"] - last) / last * 100) < 0.0051 + 0.51 / last, (last, x)
                averages_seen += x["label"].endswith(" average")
        assert averages_seen > 300

    def test_on_the_real_cards_every_level_is_as_far_as_the_close_has_to_move(self):
        rows = []
        for symbol in ("SPY", "QQQ"):
            card = real_card(symbol)
            for x in card["levels"]["above"] + card["levels"]["below"]:
                assert abs(x["distance_pct"] - (x["price"] - card["price"]) / card["price"] * 100) < 0.011, (symbol, x)
                rows.append(x["label"])
        assert sum(label.endswith(" average") for label in rows) >= 3

    def test_a_watch_level_of_a_pattern_whose_target_was_met_is_left_out(self):
        analysis = {"projections": [
            {"price": 99.0, "kind": "support", "label": "Double Top (unconfirmed)", "reason": "r"},
            {"price": 98.0, "kind": "support", "label": "Double Top (unconfirmed)", "reason": "another one, still open"},
            {"price": 103.0, "kind": "resistance", "label": "Double Bottom (unconfirmed)", "reason": "r"}],
            "support_levels": [{"price": 99.0, "touches": 3}]}
        shown = lambda spent: [(x["price"], x["label"]) for side in ("above", "below")                # noqa: E731
                               for x in io.levels(100.0, analysis, [], spent)[side]]
        assert shown(()) == [(103.0, "Double Bottom (unconfirmed)"), (99.0, "Double Top (unconfirmed)"),
                             (98.0, "Double Top (unconfirmed)")]
        # the level itself stays, as the support it is in its own right; the same name at another price stays
        assert shown({("Double Top (unconfirmed)", 99.0)}) == [
            (103.0, "Double Bottom (unconfirmed)"), (99.0, "Support level (3 touches)"), (98.0, "Double Top (unconfirmed)")]
        assert shown({("Double Bottom (unconfirmed)", 103.0), ("Double Top (unconfirmed)", 98.0)}) == [
            (99.0, "Double Top (unconfirmed)")]
        assert shown({("Double Top", 99.0), ("Double Top (unconfirmed)", 99.01)}) == shown(())

    def test_which_watch_levels_belong_to_patterns_whose_target_was_met(self):
        df = with_bar(frame([100.0] * 30), 25, low=79.0)          # traded at $80 after the 20th bar
        top = dict(pattern_type="double_top", bias="bearish", trigger_price=95.0, target_price=80.0, confirmed=False)
        watch = lambda *patterns: io.spent_watch_levels(df, list(patterns))                      # noqa: E731
        assert watch(pattern(df, **top)) == {("Double Top (unconfirmed)", 95.0)}
        assert watch(pattern(df, **{**top, "target_price": 70.0})) == set()                      # its target not met
        assert watch(pattern(df, **{**top, "target_price": 70.0, "target_reached": True})) == {
            ("Double Top (unconfirmed)", 95.0)}                                                  # met by the chart's own count
        assert watch(pattern(df, **{**top, "trigger_price": 95.004})) == {("Double Top (unconfirmed)", 95.0)}
        assert watch(pattern(df, **{**top, "trigger_price": None})) == set()
        assert watch(pattern(df, pattern_type="inverse_head_and_shoulders", target_reached=True, trigger_price=105.0)) == {
            ("Inverse Head And Shoulders (unconfirmed)", 105.0)}
        # a live pattern of the same name at the same level keeps the level
        assert watch(pattern(df, **top), pattern(df, **{**top, "target_price": 70.0})) == set()
        assert watch(pattern(df, **top), pattern(df, **{**top, "target_price": 70.0, "trigger_price": 94.0})) == {
            ("Double Top (unconfirmed)", 95.0)}
        assert io.spent_watch_levels(df, None) == set() and io.spent_watch_levels(df, []) == set()

    @pytest.mark.parametrize("bad", [None, 0, -3.0, float("nan"), float("inf"), "high"])
    def test_a_level_without_a_usable_price_is_left_out(self, bad):
        analysis = {"projections": [{"price": bad, "kind": "resistance", "label": "x", "reason": ""}],
                    "support_levels": [{"price": bad}], "resistance_levels": [{"price": bad}]}
        assert io.levels(100.0, analysis, []) == {"above": [], "below": []}

    def test_no_analysis_leaves_the_averages(self):
        for analysis in ({}, {"projections": None, "support_levels": None, "resistance_levels": None}):
            found = io.levels(100.0, analysis, self.AVERAGES)
            assert [x["label"] for x in found["above"]] == ["55-day average"]
            assert [x["label"] for x in found["below"]] == ["200-day average"]
        assert io.levels(100.0, {}, []) == {"above": [], "below": []}


# ---------------------------------------------------------------- the sentences

def entry(**changes):
    e = {"price": 100.0, "day": "2026-12-24", "in_progress": False, "analysis": True, "averages": [],
         "patterns": [], "rsi": {"value": None, "divergence": None}, "levels": {"above": [], "below": []}}
    e.update(changes)
    return e


def shown_pattern(**changes):
    p = {"type": "double_top", "name": "Double Top", "bias": "bearish", "level": 95.0, "confirmed": False,
         "so_far": False, "target": 80.0, "to_target_pct": -20.0}
    p.update(changes)
    return p


class TestWhatTheCardSays:
    def test_a_pattern_waiting_for_its_close(self):
        said = io.reading(entry(patterns=[shown_pattern()]))
        assert said[1] == "Double Top: not confirmed. A close below $95.00 would confirm it; the target would then be $80.00."

    def test_a_confirmed_bearish_pattern(self):
        said = io.reading(entry(patterns=[shown_pattern(confirmed=True)]))
        assert said[1] == ("Double Top: confirmed by a close below $95.00. Its measured target is $80.00, "
                           "20.0% below the close.")

    def test_a_pattern_the_other_way_is_named_too(self):
        bull = shown_pattern(name="Double Bottom", bias="bullish", level=105.0, target=120.0, to_target_pct=20.0, confirmed=True)
        said = io.reading(entry(patterns=[bull, shown_pattern(name="Falling Wedge", bias="bullish"), shown_pattern()]))
        assert said[1].startswith("Double Bottom: confirmed by a close above $105.00.")
        assert said[2] == "Against it: Double Top (bearish, not confirmed), target $80.00."
        agreeing = io.reading(entry(patterns=[bull, shown_pattern(name="Falling Wedge", bias="bullish")]))
        assert not any(line.startswith("Against it") for line in agreeing)

    def test_no_pattern_and_no_analysis_are_not_the_same_thing(self):
        assert io.reading(entry())[1] == "No chart pattern with an open target."
        missing = io.reading(entry(analysis=False))
        assert missing[1] == "Patterns and lines could not be worked out for it."
        assert "No chart pattern with an open target." not in missing

    def test_a_session_still_open_is_never_called_a_close(self):
        bull = shown_pattern(name="Double Bottom", bias="bullish", level=105.0, target=120.0, to_target_pct=20.0, confirmed=True)
        said = io.reading(entry(in_progress=True, patterns=[bull]), age=40)
        assert said == [
            "At $100.00 so far on Dec 24 (its close is not final yet). Too little history for the averages.",
            "Everything here uses that price, which can be up to about 40 minutes old, and can change by the close.",
            # an earlier close had confirmed it: only the distance is from the price so far
            "Double Bottom: confirmed by a close above $105.00. Its measured target is $120.00, 20.0% above the price so far.",
        ]
        so_far = io.reading(entry(in_progress=True, patterns=[{**bull, "so_far": True}]), age=40)
        assert so_far[2] == ("Double Bottom: above $105.00 so far today. A close above it would confirm the pattern; "
                             "its measured target is $120.00, 20.0% above the price so far.")
        bear = io.reading(entry(in_progress=True, patterns=[shown_pattern(confirmed=True, so_far=True)]))
        assert bear[1] == "Everything here uses that price and can change by the close."        # no age given: none said
        assert bear[2] == ("Double Top: below $95.00 so far today. A close below it would confirm the pattern; "
                           "its measured target is $80.00, 20.0% below the price so far.")
        against = io.reading(entry(in_progress=True, patterns=[bull, shown_pattern(confirmed=True, so_far=True)]), age=40)
        assert against[3] == "Against it: Double Top (bearish, beyond its level so far today), target $80.00."
        waiting = io.reading(entry(in_progress=True, patterns=[shown_pattern()]), age=40)
        assert waiting[2] == "Double Top: not confirmed. A close below $95.00 would confirm it; the target would then be $80.00."
        # with the session over, the same card says none of it
        over = io.reading(entry(patterns=[bull]), age=40)
        assert over == ["Closed at $100.00 on Dec 24. Too little history for the averages.",
                        "Double Bottom: confirmed by a close above $105.00. Its measured target is $120.00, 20.0% above the close."]

    def test_a_bearish_divergence(self):
        d = {"kind": "bearish", "price": "higher",
             "first": {"day": "2026-11-03", "price": 120.5, "rsi": 74.6, "rsi_day": "2026-11-02"},
             "second": {"day": "2026-12-01", "price": 124.5, "rsi": 66.4, "rsi_day": "2026-12-03"}}
        said = io.reading(entry(rsi={"value": 61.4, "divergence": d}))
        assert said[-1] == ("RSI is 61.4. It made a lower high (74.6 on Nov 2, then 66.4 on Dec 3) while the price made "
                            "a higher high ($120.50 on Nov 3, then $124.50 on Dec 1): a bearish divergence.")
        d["price"] = "equal"
        assert ("while the price made an equal high ($120.50 on Nov 3, then $124.50 on Dec 1): a bearish divergence."
                in io.reading(entry(rsi={"value": 61.4, "divergence": d}))[-1])

    def test_a_bullish_divergence_on_a_lower_low(self):
        d = {"kind": "bullish", "price": "lower",
             "first": {"day": "2026-11-03", "price": 80.0, "rsi": 24.4, "rsi_day": "2026-11-03"},
             "second": {"day": "2026-12-01", "price": 77.0, "rsi": 30.6, "rsi_day": "2026-12-01"}}
        assert io.reading(entry(rsi={"value": 44.0, "divergence": d}))[-1] == (
            "RSI is 44.0. It made a higher low (24.4 on Nov 3, then 30.6 on Dec 1) while the price made a lower low "
            "($80.00 on Nov 3, then $77.00 on Dec 1): a bullish divergence.")

    def test_rsi_is_said_as_the_card_shows_it(self):
        """The sentence rounded the rounded figure: 57.49 was shown as 57.5 and said as 58."""
        assert io.reading(entry(rsi={"value": 57.5, "divergence": None}))[-1] == "RSI is 57.5."
        assert io.reading(entry(rsi={"value": 30.0, "divergence": None}))[-1] == "RSI is 30.0."

    def test_no_rsi_says_nothing_about_it(self):
        assert not any("RSI" in line for line in io.reading(entry()))

    def test_levels_on_one_side_only(self):
        up = {"price": 103.0, "label": "Downtrend line", "reason": "", "distance_pct": 3.0}
        down = {"price": 98.0, "label": "200-day average", "reason": "", "distance_pct": -2.0}
        assert io.reading(entry(levels={"above": [up], "below": []}))[-1] == "Nearest level above: Downtrend line at $103.00 (3.00% away)."
        assert io.reading(entry(levels={"above": [], "below": [down]}))[-1] == "Nearest below: 200-day average at $98.00 (2.00% away)."
        up, down = {**up, "distance_pct": 3.15}, {**down, "distance_pct": -3.16}       # the lists' figures, not rounded again
        assert "(3.15% away). Nearest below" in io.reading(entry(levels={"above": [up], "below": [down]}))[-1]
        assert io.reading(entry(levels={"above": [up], "below": [down]}))[-1].endswith("(3.16% away).")
        up, down = {**up, "distance_pct": 3.0}, {**down, "distance_pct": -2.0}
        both = io.reading(entry(levels={"above": [up], "below": [down]}))[-1]
        assert both == ("Nearest level above: Downtrend line at $103.00 (3.00% away). "
                        "Nearest below: 200-day average at $98.00 (2.00% away).")
        assert len(io.reading(entry())) == 2                       # no levels: no sentence


# ---------------------------------------------------------------- a session that is not over

class TestASessionThatIsNotOver:
    def at(self, hour, minute=0, day=date(2026, 11, 10)):
        return datetime(day.year, day.month, day.day, hour, minute, tzinfo=rp.ET)

    def test_todays_bar_counts_as_unfinished_until_its_close_is_final(self):
        df = frame([100.0, 101.0, 102.0], end=date(2026, 11, 10))
        final = rp.close_is_final_at(date(2026, 11, 10))
        assert final > self.at(16)                                  # some minutes after the bell, by the card's own rule
        assert io.still_open(df, self.at(11)) is True
        assert io.still_open(df, final - timedelta(seconds=1)) is True
        assert io.still_open(df, final) is False
        assert io.still_open(df, self.at(20)) is False

    def test_yesterdays_bar_is_finished_whatever_the_time(self):
        df = frame([100.0, 101.0, 102.0], end=date(2026, 11, 9))
        assert io.still_open(df, self.at(11)) is False
        assert io.still_open(df, self.at(3)) is False

    def test_a_bar_dated_after_the_clock_is_not_todays_session(self):
        """Only today's own bar can be the session still open: a bar dated
        tomorrow (a clock that is behind, a bar under the wrong day) is not."""
        df = frame([100.0, 101.0, 102.0], end=date(2026, 11, 11))
        assert io.still_open(df, self.at(11)) is False
        assert io.still_open(df, self.at(20)) is False

    def test_the_bars_day_is_new_yorks(self):
        # a bar stamped 04:00 UTC in summer is midnight in New York: that day's session, not the day before's
        summer = pd.DataFrame({"open": [1.0, 2.0], "high": [1.0, 2.0], "low": [1.0, 2.0], "close": [1.0, 2.0]},
                              index=pd.DatetimeIndex(["2026-07-06T04:00:00Z", "2026-07-07T04:00:00Z"]))
        assert io.still_open(summer, datetime(2026, 7, 7, 11, tzinfo=rp.ET)) is True
        assert io.still_open(summer, datetime(2026, 7, 8, 11, tzinfo=rp.ET)) is False
        naive = frame([1.0, 2.0], end=date(2026, 7, 7), tz=False)
        assert io.still_open(naive, datetime(2026, 7, 7, 11, tzinfo=rp.ET)) is True
        # stamped 02:00 UTC on the 8th: the evening of the 7th in New York, so it is the 7th's bar
        late = summer.set_axis(pd.DatetimeIndex(["2026-07-07T02:00:00Z", "2026-07-08T02:00:00Z"]))
        assert io.still_open(late, datetime(2026, 7, 7, 11, tzinfo=rp.ET)) is True
        assert io.still_open(late, datetime(2026, 7, 8, 11, tzinfo=rp.ET)) is False
        assert io.outlook("X", "X", late, None, now=AFTER_THE_CLOSE)["day"] == "2026-07-07"

    def test_a_week_is_new_yorks_week(self):
        # the same sessions stamped two hours into the next day by UTC: Friday's bar is still that week's last
        days = sessions(24 * 7)
        fridays = [d for d in days if d.weekday() == 4]
        closes = [(120.0 if d in fridays[-2:] else 100.0) if d.weekday() == 4 else 50.0 for d in days]
        df = frame(closes, days=days)
        expected = avgs(df)[-1]
        assert (expected["above"], expected["periods"], expected["since"]) == (True, 2, fridays[-2].isoformat())
        df.index = df.index + pd.Timedelta(hours=21)                # 02:00 UTC the next day: 22:00 in New York that day
        assert str(df.index[-1].date()) == (fridays[-1] + timedelta(days=1)).isoformat()
        assert avgs(df)[-1] == expected

    def test_the_card_carries_it(self):
        df = frame([100.0 + i for i in range(60)], end=date(2026, 11, 10))
        assert io.outlook("X", "X", df, None, now=self.at(11))["in_progress"] is True
        assert io.outlook("X", "X", df, None, now=self.at(20))["in_progress"] is False

    def test_a_time_given_in_another_zone_is_the_same_moment(self):
        df = frame([100.0, 101.0, 102.0], end=date(2026, 11, 10))
        final = rp.close_is_final_at(date(2026, 11, 10))
        for zone in (timezone.utc, timezone(timedelta(hours=9)), timezone(timedelta(hours=-10))):
            assert io.still_open(df, (final - timedelta(seconds=1)).astimezone(zone)) is True
            assert io.still_open(df, final.astimezone(zone)) is False

    def test_how_old_the_price_so_far_can_be(self, monkeypatch):
        """The feed's delay, the time a fetched frame of bars is kept, and the time the answer is kept."""
        monkeypatch.setattr(io.settings, "cache_ttl_minutes", 15)
        assert rp.FEED_DELAY_MINUTES == 15
        assert (io.price_age(), io.price_age(10)) == (30, 40)
        monkeypatch.setattr(io.settings, "cache_ttl_minutes", 5)
        assert io.price_age(10) == 30
        monkeypatch.setattr(rp, "FEED_DELAY_MINUTES", 0)
        assert (io.price_age(10), io.price_age(1.4)) == (15, 6)
        assert isinstance(io.price_age(1.4), int)

    def test_the_card_says_how_old_its_price_so_far_can_be(self, monkeypatch):
        monkeypatch.setattr(io.settings, "cache_ttl_minutes", 15)
        df = frame([100.0 + i for i in range(60)], end=date(2026, 11, 10))
        line = lambda **kept: io.outlook("X", "X", df, None, now=self.at(11), **kept)["reading"][1]   # noqa: E731
        assert line() == "Everything here uses that price, which can be up to about 30 minutes old, and can change by the close."
        assert line(kept_minutes=10) == ("Everything here uses that price, which can be up to about 40 minutes old, "
                                         "and can change by the close.")
        assert not any("minutes old" in said for said in io.outlook("X", "X", df, None, now=self.at(20), kept_minutes=10)["reading"])


# ---------------------------------------------------------------- every index

def no_analysis(bars):
    return None


def warnings(logs):
    """The warnings logged, each once (the log fixture can hear a record twice)."""
    return [r.getMessage() for r in {id(r): r for r in logs.records}.values() if r.levelname == "WARNING"]


class TestEveryIndex:
    BARS = {"SPY": frame([100.0 + i for i in range(260)]), "QQQ": frame([300.0 - i * 0.5 for i in range(260)]),
            "IWM": frame([50.0 + (i % 7) for i in range(260)])}

    def test_a_card_for_each_in_order(self):
        out = io.build(self.BARS.get, no_analysis, now=AFTER_THE_CLOSE)
        assert [(c["symbol"], c["name"], c["ok"]) for c in out["indexes"]] == [
            ("SPY", "S&P 500", True), ("QQQ", "Nasdaq 100", True), ("IWM", "Russell 2000", True)]
        assert out["ok"] is True
        json.dumps(out, allow_nan=False)                           # what the route sends: no NaN anywhere

    def test_the_price_is_told_to_the_cent(self):
        card = io.outlook("SPY", "S&P 500", frame([100.0 + i * 0.123456 for i in range(60)]), None, now=AFTER_THE_CLOSE)
        assert card["price"] == 107.28 and card["reading"][0].startswith("Closed at $107.28 on ")

    def test_what_is_not_shown_and_what_the_figures_are_is_said_in_full(self):
        """Each of these sentences keeps the page from claiming more than it knows."""
        out = io.build(self.BARS.get, no_analysis, now=AFTER_THE_CLOSE)
        assert out["missing"] == [
            "The index's average path over many years: the app has monthly seasonality per ticker, not a daily path.",
        ]
        assert out["note"] == (
            "Worked out from the daily bars of the ETF that tracks each index, so levels are the ETF's, not the "
            "index's. The averages are simple ones (the chart page draws exponential averages, so its lines sit a "
            "little elsewhere). Patterns, lines and levels are the chart page's own analysis. A low or high is known "
            "5 sessions after it, so a pattern or divergence appears that much later. A low fewer than 10 sessions "
            "after a lower one, or a high after a higher one, counts as the same low or high. A reading of the chart, "
            "not a forecast.")
        assert (io.PIVOT_WINDOW, io.MIN_APART) == (5, 10)          # the two figures the note gives
        nothing = io.build(lambda symbol: None, no_analysis)       # said just the same when nothing could be read
        assert (nothing["missing"], nothing["note"]) == (out["missing"], out["note"])

    def test_the_sessions_counted_are_the_ones_that_could_be_read(self):
        df = frame([100.0 + i for i in range(60)])
        twice = df.iloc[[5]].copy()                                # a session sent twice
        unpriced = df.iloc[[7]].copy()                             # and one more with no close
        unpriced.index = unpriced.index + pd.Timedelta(days=400)
        unpriced["close"] = float("nan")
        messy = pd.concat([df, twice, unpriced])
        assert len(messy) == 62
        out = io.build({"SPY": messy}.get, no_analysis, indexes=(("SPY", "S&P 500"),), now=AFTER_THE_CLOSE)
        assert (out["indexes"][0]["sessions"], out["indexes"][0]["day"]) == (60, "2026-11-10")
        assert io.outlook("SPY", "S&P 500", messy, None, now=AFTER_THE_CLOSE)["sessions"] == 60

    def test_the_time_the_answer_is_kept_counts_towards_the_age_of_the_price_so_far(self):
        bars = {"SPY": real("SPY")}
        line = lambda **kept: io.build(bars.get, no_analysis, indexes=(("SPY", "S&P 500"),),          # noqa: E731
                                       now=DURING_THE_SESSION, **kept)["indexes"][0]["reading"][1]
        said = "Everything here uses that price, which can be up to about {} minutes old, and can change by the close."
        assert line() == said.format(io.price_age())
        assert line(kept_minutes=10) == said.format(io.price_age() + 10)

    def test_the_time_given_decides_whether_the_session_is_over(self):
        bars = {"SPY": real("SPY")}
        during = io.build(bars.get, no_analysis, indexes=(("SPY", "S&P 500"),), now=DURING_THE_SESSION)
        after = io.build(bars.get, no_analysis, indexes=(("SPY", "S&P 500"),), now=AFTER_THE_CLOSE)
        assert during["indexes"][0]["in_progress"] is True and after["indexes"][0]["in_progress"] is False

    def test_the_analysis_is_handed_the_cleaned_bars_and_its_answer_is_used(self):
        seen = {}

        def analyse(bars):
            seen[len(seen)] = bars
            return {"patterns": [pattern(bars, trigger_price=300.0, target_price=1000.0)],   # a target not yet met
                    "projections": [], "support_levels": [], "resistance_levels": []}

        messy = self.BARS["SPY"].iloc[::-1]
        out = io.build({"SPY": messy}.get, analyse, indexes=(("SPY", "S&P 500"),), now=AFTER_THE_CLOSE)
        assert seen[0].index.is_monotonic_increasing and len(seen[0]) == 260
        card = out["indexes"][0]
        assert card["analysis"] is True and [p["type"] for p in card["patterns"]] == ["double_bottom"]

    def test_one_index_that_cannot_be_read_does_not_lose_the_others(self, mse_logs):
        def read(symbol):
            if symbol == "QQQ":
                raise ConnectionError("feed is down, token=abc")
            return self.BARS[symbol]

        out = io.build(read, no_analysis, now=AFTER_THE_CLOSE)
        assert [c["ok"] for c in out["indexes"]] == [True, False, True] and out["ok"] is True
        assert out["indexes"][1] == {"symbol": "QQQ", "name": "Nasdaq 100", "ok": False,
                                     "note": "Its outlook could not be worked out."}
        warned = warnings(mse_logs)
        assert warned == ["Index outlook: QQQ failed (ConnectionError): feed is down, token=abc"]
        assert "token" not in json.dumps(out)                      # the reason stays in the log

    @pytest.mark.parametrize("nothing", [None, pd.DataFrame(), frame([100.0])])
    def test_no_bars_is_a_card_that_says_so_and_the_analysis_is_not_asked(self, nothing):
        asked = []
        out = io.build({"SPY": nothing, "QQQ": self.BARS["QQQ"]}.get, lambda bars: asked.append(1),
                       indexes=(("SPY", "S&P 500"), ("QQQ", "Nasdaq 100")), now=AFTER_THE_CLOSE)
        assert out["indexes"][0] == {"symbol": "SPY", "name": "S&P 500", "ok": False,
                                     "note": "Its daily bars could not be read."}
        assert asked == [1] and out["ok"] is True

    def test_nothing_readable_at_all_is_not_ok(self):
        out = io.build(lambda symbol: None, no_analysis)
        assert out["ok"] is False and [c["ok"] for c in out["indexes"]] == [False, False, False]

    def test_an_analysis_that_fails_leaves_the_averages_and_says_so(self, mse_logs):
        def analyse(bars):
            raise ZeroDivisionError("division by zero")

        out = io.build(self.BARS.get, analyse, indexes=(("SPY", "S&P 500"),), now=AFTER_THE_CLOSE)
        card = out["indexes"][0]
        assert card["ok"] is True and card["analysis"] is False and card["patterns"] == []
        assert [a["name"] for a in card["averages"]] == ["200-day", "55-day", "20-week"]
        assert card["reading"][1] == "Patterns and lines could not be worked out for it."
        warned = warnings(mse_logs)
        assert warned == ["Index outlook: SPY chart analysis failed (ZeroDivisionError): division by zero"]

    def test_an_analysis_with_nothing_in_it_is_not_a_failed_one(self):
        out = io.build(self.BARS.get, lambda bars: {}, indexes=(("SPY", "S&P 500"),), now=AFTER_THE_CLOSE)
        card = out["indexes"][0]
        assert card["analysis"] is True and card["reading"][1] == "No chart pattern with an open target."

    def test_a_long_reason_is_cut_in_the_log(self, mse_logs):
        def read(symbol):
            raise RuntimeError("x" * 500)

        io.build(read, no_analysis, indexes=(("SPY", "S&P 500"),))
        warned = warnings(mse_logs)
        assert warned == ["Index outlook: SPY failed (RuntimeError): " + "x" * 120]

    def test_a_long_reason_for_a_failed_analysis_is_cut_too(self, mse_logs):
        def analyse(bars):
            raise ValueError("y" * 500)

        out = io.build(self.BARS.get, analyse, indexes=(("SPY", "S&P 500"),), now=AFTER_THE_CLOSE)
        assert out["indexes"][0]["analysis"] is False
        assert warnings(mse_logs) == ["Index outlook: SPY chart analysis failed (ValueError): " + "y" * 120]


# ---------------------------------------------------------------- the route

def brought_forward(df, today=None):
    """The same sessions a whole number of weeks later, so the newest is 1 to
    7 days old whenever the test is run (the route looks at the clock): never
    today's, so no card is of a session still open unless a test says so.

    Moved by New York's days and stamped as the feed stamps a day (midnight
    in New York): adding weeks to the UTC stamps put summer's 04:00 bars at
    23:00 the evening before in winter, a New York day early."""
    today = pd.Timestamp(today or pd.Timestamp.now(tz=rp.ET).date())
    days = df.index.tz_convert(rp.ET).tz_localize(None).normalize()
    weeks = ((today - days[-1]).days - 1) // 7
    out = df.copy()
    out.index = (days + pd.Timedelta(weeks=weeks)).tz_localize(rp.ET).tz_convert("UTC")
    return out


def scaled(df, by):
    """The same bars at `by` times the price: another index's bars, not a copy of one already there."""
    out = df.copy()
    for column in ("open", "high", "low", "close"):
        out[column] = (df[column] * by).round(2)
    return out


class TestBarsBroughtForward:
    def test_the_newest_is_one_to_seven_days_old_whatever_the_day(self):
        df = real("SPY")
        for offset in range(-3, 400):                              # every weekday, both sides of both clock changes
            today = date(2026, 12, 23) + timedelta(days=offset)
            moved = brought_forward(df, today)
            newest = moved.index[-1].tz_convert(rp.ET)
            assert 1 <= (today - newest.date()).days <= 7, today
            assert newest.weekday() == 3                           # still the Thursday it was

    def test_every_session_keeps_its_new_york_weekday_and_its_week(self):
        df = real("SPY")
        was = df.index.tz_convert(rp.ET)
        for today in (date(2026, 12, 25), date(2027, 3, 20), date(2027, 7, 4), date(2027, 11, 10)):
            now = brought_forward(df, today).index.tz_convert(rp.ET)
            assert list(now.weekday) == list(was.weekday)
            assert {(t.hour, t.minute) for t in now} == {(0, 0)}   # midnight in New York, summer and winter
            assert len(set(now - was)) <= 3                        # one shift, give or take the clock changes' hour
            weeks = lambda stamps: stamps.tz_localize(None).to_period("W-FRI")                    # noqa: E731
            assert list(weeks(now).value_counts(sort=False)) == list(weeks(was).value_counts(sort=False))
        # brought forward, the card's days and weeks are the fixture's own, a whole number of weeks on
        moved = brought_forward(df, date(2027, 7, 4))
        card = io.outlook("SPY", "S&P 500", moved, None, now=datetime(2027, 7, 4, 12, tzinfo=rp.ET))
        there = io.outlook("SPY", "S&P 500", df, None, now=AFTER_THE_CLOSE)
        assert [(a["name"], a["value"], a["above"], a["periods"]) for a in card["averages"]] == [
            (a["name"], a["value"], a["above"], a["periods"]) for a in there["averages"]]
        gap = date.fromisoformat(card["day"]) - date.fromisoformat(there["day"])
        assert gap.days % 7 == 0 and gap.days > 0
        assert [(date.fromisoformat(a["since"]) - date.fromisoformat(b["since"])).days
                for a, b in zip(card["averages"], there["averages"])] == [gap.days] * 3


@pytest.fixture
def market(monkeypatch):
    """The API with market data stood in for: `market.bars[symbol]` is what
    is handed back (a frame, or an exception to raise), `market.asked` what
    was asked for."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    class Market:
        bars = {"SPY": brought_forward(real("SPY")), "QQQ": brought_forward(real("QQQ")),
                "IWM": brought_forward(scaled(real("QQQ"), 0.4))}
        asked = []

    def get_bars(symbol, *args, days=200, **kwargs):
        Market.asked.append((symbol, days))
        found = Market.bars.get(symbol)
        if isinstance(found, Exception):
            raise found
        return found.copy() if found is not None else pd.DataFrame()

    Market.bars, Market.asked = dict(Market.bars), []
    monkeypatch.setattr(routes.client, "get_bars", get_bars)
    monkeypatch.setattr(routes, "_scan_cache", {})
    app = FastAPI()
    app.include_router(routes.router)
    Market.get = TestClient(app).get
    return Market


_CLOCK = time.time


def later(monkeypatch, seconds):
    """Set the routes' clock `seconds` ahead of the real one (not ahead of an earlier call's)."""
    monkeypatch.setattr(routes.time, "time", lambda: _CLOCK() + seconds)


class TestTheRoute:
    def test_three_cards_from_seven_hundred_days_of_bars_each(self, market):
        r = market.get("/market/outlook")
        assert r.status_code == 200
        body = r.json()
        assert [(c["symbol"], c["name"], c["ok"]) for c in body["indexes"]] == [
            ("SPY", "S&P 500", True), ("QQQ", "Nasdaq 100", True), ("IWM", "Russell 2000", True)]
        assert market.asked == [("SPY", 700), ("QQQ", 700), ("IWM", 700)]
        assert body["ok"] is True and len(body["missing"]) == 1 and body["note"]
        spy = body["indexes"][0]
        assert [c["price"] for c in body["indexes"]] == [740.23, 680.84, 272.34]      # each its own bars
        assert spy["analysis"] is True and spy["in_progress"] is False
        assert [(a["name"], a["value"], a["above"], a["periods"]) for a in spy["averages"]] == [
            ("200-day", 732.85, True, 2), ("55-day", 739.78, True, 1), ("20-week", 748.07, False, 9)]
        assert spy["rsi"]["divergence"]["kind"] == "bullish"

    def test_it_says_what_the_chart_page_says(self, market):
        """Same patterns and levels as the chart page's default view of the same symbol."""
        outlook = market.get("/market/outlook").json()["indexes"]
        told = 0
        for card in outlook[:2]:
            chart = market.get(f"/chart/{card['symbol']}").json()["technical_analysis"]
            on_chart = {(p["pattern_type"], p["trigger_price"], p["target_price"], bool(p["confirmed"]))
                        for p in chart["patterns"]}
            for p in card["patterns"]:
                assert (p["type"], p["level"], p["target"], p["confirmed"]) in on_chart, p
                told += 1
            prices = ({round(x["price"], 2) for x in chart["projections"]}
                      | {round(x["price"], 2) for x in chart["support_levels"] + chart["resistance_levels"]})
            for side in ("above", "below"):
                for level in card["levels"][side]:
                    assert level["label"].endswith(" average") or level["price"] in prices, level
        assert told >= 3                                             # there were patterns to compare
        assert ("double_bottom", 738.91, 792.79, True) in {
            (p["type"], p["level"], p["target"], p["confirmed"]) for p in outlook[0]["patterns"]}

    def test_a_whole_answer_is_kept_ten_minutes(self, market, monkeypatch):
        first = market.get("/market/outlook").json()
        assert market.get("/market/outlook").json() == first and len(market.asked) == 3
        later(monkeypatch, 590)
        market.get("/market/outlook")
        assert len(market.asked) == 3
        later(monkeypatch, 610)
        market.get("/market/outlook")
        assert len(market.asked) == 6
        assert routes._OUTLOOK_TTL == 600

    def test_an_answer_with_an_index_missing_is_asked_for_again_soon(self, market, monkeypatch):
        market.bars["IWM"] = ConnectionError("down")
        r = market.get("/market/outlook")
        assert r.status_code == 200
        body = r.json()
        assert [c["ok"] for c in body["indexes"]] == [True, True, False] and body["ok"] is True
        assert body["indexes"][2]["note"] == "Its outlook could not be worked out."
        later(monkeypatch, routes._FAILED_HOLD_SECONDS - 20)
        market.get("/market/outlook")
        assert len(market.asked) == 3                                # held a short while: a down feed is not hammered
        market.bars["IWM"] = market.bars["QQQ"]
        later(monkeypatch, routes._FAILED_HOLD_SECONDS + 10)        # long before a whole answer's ten minutes
        again = market.get("/market/outlook").json()
        assert len(market.asked) == 6 and [c["ok"] for c in again["indexes"]] == [True, True, True]
        later(monkeypatch, routes._FAILED_HOLD_SECONDS + 300)       # the whole answer that replaced it is kept in full
        market.get("/market/outlook")
        assert len(market.asked) == 6

    def test_a_session_still_open_is_told_with_the_age_its_price_can_have(self, market, monkeypatch):
        """On a feed fifteen minutes late the bars are kept fifteen minutes and
        the answer ten, and the page shows it ten more before it asks again:
        a price on the reader's screen can be that old."""
        newest = market.bars["SPY"].index[-1].tz_convert(rp.ET)
        during = datetime(newest.year, newest.month, newest.day, 11, tzinfo=rp.ET)
        monkeypatch.setattr(io, "_new_york", lambda now=None: during)
        spy = market.get("/market/outlook").json()["indexes"][0]
        assert spy["in_progress"] is True and spy["reading"][0].startswith("At $740.23 so far on ")
        kept = (routes._OUTLOOK_TTL + routes._OUTLOOK_PAGE_HOLDS) / 60
        assert spy["reading"][1] == (f"Everything here uses that price, which can be up to about {io.price_age(kept)} "
                                     "minutes old, and can change by the close.")
        assert io.price_age(kept) == io.price_age() + 20
        assert (routes._OUTLOOK_TTL, routes._OUTLOOK_PAGE_HOLDS) == (600, 600)
        if (rp.FEED_DELAY_MINUTES, io.settings.cache_ttl_minutes) == (15, 15):
            assert "up to about 50 minutes old" in spy["reading"][1]
        assert [(p["type"], p["so_far"]) for p in spy["patterns"]][0] == ("double_bottom", True)

    @pytest.mark.parametrize("ahead", range(7))
    def test_the_answer_is_the_same_whatever_day_of_the_week_it_is_asked(self, market, monkeypatch, ahead):
        """The fixtures' newest bar is a Thursday, so how old it is when the
        tests run (1 to 7 days) goes by the day of the week. Here each of the
        seven is tried, with every clock the route reads set to that day."""
        today = date(2027, 3, 8) + timedelta(days=ahead)           # a Monday and the six days after it
        noon = datetime(today.year, today.month, today.day, 12, tzinfo=rp.ET)
        market.bars = {"SPY": brought_forward(real("SPY"), today), "QQQ": brought_forward(real("QQQ"), today),
                       "IWM": brought_forward(scaled(real("QQQ"), 0.4), today)}
        monkeypatch.setattr(io, "_new_york", lambda now=None: noon)
        cut = pd.Timestamp(noon).tz_convert("UTC")
        monkeypatch.setattr(routes, "_since", lambda df, days: df[df.index >= cut - pd.Timedelta(days=days)])
        cards = market.get("/market/outlook").json()["indexes"]
        spy = cards[0]
        assert (today - date.fromisoformat(spy["day"])).days == [4, 5, 6, 7, 1, 2, 3][ahead]
        assert [c["in_progress"] for c in cards] == [False, False, False]
        assert [(a["name"], a["value"], a["above"], a["periods"], a["under_way"]) for a in spy["averages"]] == [
            ("200-day", 732.85, True, 2, False), ("55-day", 739.78, True, 1, False), ("20-week", 748.07, False, 9, False)]
        assert [(p["type"], p["level"], p["target"], p["confirmed"], p["so_far"]) for p in spy["patterns"]] == [
            ("double_bottom", 738.91, 792.79, True, False), ("falling_wedge", 738.91, 790.72, True, False)]
        assert (spy["rsi"]["value"], spy["rsi"]["divergence"]["kind"]) == (57.5, "bullish")
        assert [x["price"] for x in spy["levels"]["above"]][:2] == [742.96, 748.07]
        assert [(p["type"], p["confirmed"]) for p in cards[1]["patterns"]] == [
            ("falling_wedge", True), ("inverse_head_and_shoulders", False)]

    def test_market_data_down_altogether_is_an_answer_not_an_error(self, market):
        market.bars = {s: RuntimeError("no keys") for s in ("SPY", "QQQ", "IWM")}
        r = market.get("/market/outlook")
        assert r.status_code == 200
        assert r.json()["ok"] is False and [c["ok"] for c in r.json()["indexes"]] == [False, False, False]

    def test_no_bars_for_a_symbol_is_a_card_that_says_so(self, market):
        market.bars["QQQ"] = None                                    # the stand-in hands back an empty frame
        cards = market.get("/market/outlook").json()["indexes"]
        assert cards[1] == {"symbol": "QQQ", "name": "Nasdaq 100", "ok": False,
                            "note": "Its daily bars could not be read."}
        assert cards[0]["ok"] is True and cards[2]["ok"] is True

    def test_the_fewest_bars_the_chart_analyses_are_analysed_here_too(self, market):
        market.bars["SPY"] = market.bars["SPY"].tail(routes.ANALYSIS_MIN_BARS)
        spy = market.get("/market/outlook").json()["indexes"][0]
        assert spy["sessions"] == routes.ANALYSIS_MIN_BARS == 60 and spy["analysis"] is True
        chart = market.get("/chart/SPY").json()
        assert chart["technical_analysis"] is not None

    def test_too_few_bars_for_the_analysis_still_gives_the_price_and_says_so(self, market):
        market.bars["SPY"] = market.bars["SPY"].tail(routes.ANALYSIS_MIN_BARS - 1)
        spy = market.get("/market/outlook").json()["indexes"][0]
        assert spy["ok"] is True and spy["price"] == 740.23 and spy["sessions"] == routes.ANALYSIS_MIN_BARS - 1
        assert spy["analysis"] is False and spy["patterns"] == []
        assert [a["name"] for a in spy["averages"]] == ["55-day"]
        assert "Patterns and lines could not be worked out for it." in spy["reading"]

    def test_the_analysis_breaking_leaves_the_rest_of_the_card(self, market, monkeypatch):
        def broken(*a, **k):
            raise ValueError("bad frame")

        monkeypatch.setattr(routes, "_compute_technical_analysis", broken)
        r = market.get("/market/outlook")
        assert r.status_code == 200
        spy = r.json()["indexes"][0]
        assert spy["ok"] is True and spy["analysis"] is False and len(spy["averages"]) == 3

    def test_only_the_bars_the_chart_shows_by_default_are_analysed(self, market, monkeypatch):
        seen = []
        real_analysis = routes._compute_technical_analysis
        monkeypatch.setattr(routes, "_compute_technical_analysis",
                            lambda bars, *a, **k: seen.append(bars) or real_analysis(bars, *a, **k))
        market.get("/market/outlook")
        cut = pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=io.ANALYSIS_DAYS)
        assert len(seen) == 3 and io.ANALYSIS_DAYS == 200
        for bars in seen:
            assert bars.index[0] >= cut - pd.Timedelta(minutes=1) and 130 <= len(bars) <= 145
            assert bars.index[-1] == market.bars["SPY"].index[-1]


# ---------------------------------------------------------------- the page is reachable

def code(text):
    """Source text without its comments: a link that is commented out is not a link."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"(?m)(^|(?<=[\s;,{}()\[\]]))//.*$", "", text)


def test_the_page_exists_and_is_linked_from_the_menu_and_the_search():
    """Read without comments: both links commented out passed before. (The
    node check reads the same two files as parsed code, where node is.)"""
    frontend = pathlib.Path(__file__).resolve().parent.parent / "frontend" / "src"
    assert (frontend / "app" / "index-outlook" / "page.tsx").is_file()
    in_menu = '{ href: "/index-outlook", label: "Index Outlook", icon: Telescope }'
    in_search = '{ href: "/index-outlook", label: "Index Outlook" }'
    sidebar = (frontend / "components" / "layout" / "sidebar.tsx").read_text()
    assert in_menu in code(sidebar)
    assert code(sidebar).count("Telescope") == 2                     # imported and used
    palette = (frontend / "components" / "layout" / "command-palette.tsx").read_text()
    assert in_search in code(palette)
    hook = (frontend / "hooks" / "use-index-outlook.ts").read_text()
    assert 'apiFetch<IndexOutlook>("/market/outlook")' in code(hook)
    # the reading itself: each way of commenting a link out leaves no link
    for off in (sidebar.replace(in_menu, "// " + in_menu), sidebar.replace(in_menu, "/* " + in_menu + " */"),
                sidebar.replace(in_menu, "{/* " + in_menu + " */}")):
        assert off != sidebar and in_menu not in code(off)
    assert code('const a = "https://x.test/a"; // gone\nb(); /* gone\n too */ c();') == 'const a = "https://x.test/a"; \nb();  c();'
