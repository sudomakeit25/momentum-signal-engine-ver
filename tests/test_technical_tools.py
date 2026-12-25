"""The Technical page's tools: pivots, gap fill, volume profile, and two scans' windows.

Pivots came from the session before the last completed one whenever today's
bar did not exist yet (before the open, at weekends). The highest close fell
in no row of the volume profile. A stock with no 1% gap answered without two
of the fields the page prints. The gap scan asked for 5 calendar days and the
volume scan for 30, which hold too few bars on many ordinary days. No network.
"""

from datetime import date, datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from src.scanner import advanced_signals as adv
from src.scanner import market_data

ET = ZoneInfo("America/New_York")


def daily(rows, last_day):
    """Daily bars ending on `last_day`, stamped the way Alpaca stamps them (05:00 UTC)."""
    idx = pd.bdate_range(end=pd.Timestamp(last_day), periods=len(rows)) + pd.Timedelta(hours=5)
    return pd.DataFrame(rows, columns=["open", "high", "low", "close", "volume"], index=idx.tz_localize("UTC"))


@pytest.fixture
def bars(monkeypatch):
    state = {"df": None, "asked": []}

    def get_bars(symbol, days=0, **kw):
        state["asked"].append((symbol, days))
        return state["df"]

    monkeypatch.setattr(adv.alpaca_client, "get_bars", get_bars)
    monkeypatch.setattr(market_data.alpaca_client, "get_bars", get_bars)
    return state


def at(y, m, d, hh, mm):
    return datetime(y, m, d, hh, mm, tzinfo=ET)


# Thursday 12-17 and Friday 12-18, 2026: two ordinary sessions.
THU = [100.0, 110.0, 90.0, 105.0, 1_000]       # pivot (110 + 90 + 105) / 3 = 101.67
FRI = [105.0, 130.0, 100.0, 120.0, 1_000]      # pivot (130 + 100 + 120) / 3 = 116.67
MON = [121.0, 122.0, 119.0, 121.5, 300]        # Monday 12-21, under way


class TestPivots:
    def test_before_the_open_they_come_from_the_last_full_session(self, bars):
        bars["df"] = daily([THU, FRI], "2026-12-18")
        out = adv.calculate_pivots("AAPL", now=at(2026, 12, 21, 8, 0))          # Monday morning
        assert out["based_on"] == "2026-12-18" and out["pivot"] == 116.67      # Friday's range, not Thursday's
        assert out["r1"] == round(2 * 116.6667 - 100, 2) and out["s1"] == round(2 * 116.6667 - 130, 2)

    def test_at_the_weekend_too(self, bars):
        bars["df"] = daily([THU, FRI], "2026-12-18")
        assert adv.calculate_pivots("AAPL", now=at(2026, 12, 19, 11, 0))["based_on"] == "2026-12-18"

    def test_during_the_session_they_come_from_the_session_before(self, bars):
        bars["df"] = daily([THU, FRI, MON], "2026-12-21")
        out = adv.calculate_pivots("AAPL", now=at(2026, 12, 21, 11, 0))
        assert out["based_on"] == "2026-12-18" and out["pivot"] == 116.67
        assert out["current_price"] == 121.5 and out["position"] == "above_pivot"

    def test_just_after_the_close_todays_bar_is_not_yet_taken_as_final(self, bars):
        bars["df"] = daily([THU, FRI, MON], "2026-12-21")
        assert adv.calculate_pivots("AAPL", now=at(2026, 12, 21, 16, 10))["based_on"] == "2026-12-18"

    def test_once_todays_close_is_final_the_levels_are_the_next_sessions(self, bars):
        bars["df"] = daily([THU, FRI, MON], "2026-12-21")
        out = adv.calculate_pivots("AAPL", now=at(2026, 12, 21, 17, 0))
        assert out["based_on"] == "2026-12-21" and out["pivot"] == round((122 + 119 + 121.5) / 3, 2)

    def test_one_full_session_is_enough_before_the_open(self, bars):
        bars["df"] = daily([FRI], "2026-12-18")
        assert adv.calculate_pivots("AAPL", now=at(2026, 12, 21, 8, 0))["pivot"] == 116.67

    def test_only_a_session_under_way_is_not_enough(self, bars):
        bars["df"] = daily([MON], "2026-12-21")
        assert adv.calculate_pivots("AAPL", now=at(2026, 12, 21, 11, 0)) == {"symbol": "AAPL", "error": "Insufficient data"}

    @pytest.mark.parametrize("frame", [None, pd.DataFrame(columns=["open", "high", "low", "close", "volume"])])
    def test_no_bars_is_an_error_not_a_crash(self, bars, frame):
        bars["df"] = frame
        assert adv.calculate_pivots("ZZZZ")["error"] == "Insufficient data"

    @pytest.mark.parametrize("symbol", ["BTC/USD", "EURUSD"])
    def test_what_does_not_trade_new_york_hours_keeps_the_bar_before_the_newest(self, bars, monkeypatch, symbol):
        """A currency's or a coin's newest bar can be a day still running at any New York hour."""
        monkeypatch.setattr(adv.alpaca_client, "_use_fmp_historical", lambda s: s == "EURUSD")
        bars["df"] = daily([THU, FRI], "2026-12-18")
        out = adv.calculate_pivots(symbol, now=at(2026, 12, 19, 11, 0))         # a Saturday in New York
        assert out["based_on"] == "2026-12-17" and out["pivot"] == 101.67

    def test_a_stock_with_a_dot_in_its_ticker_is_still_a_new_york_stock(self, bars):
        bars["df"] = daily([THU, FRI], "2026-12-18")
        assert adv.calculate_pivots("BRK.B", now=at(2026, 12, 19, 11, 0))["based_on"] == "2026-12-18"

    def test_bars_without_dates_use_the_newest_bar(self, bars):
        bars["df"] = pd.DataFrame([THU, FRI], columns=["open", "high", "low", "close", "volume"])
        out = adv.calculate_pivots("AAPL", now=at(2026, 12, 21, 11, 0))
        assert out["pivot"] == 116.67 and out["based_on"] is None


class TestGapFill:
    @staticmethod
    def flat(n=60):
        return [[100.0, 101.0, 99.0, 100.0, 1_000] for _ in range(n)]

    def test_no_gap_in_the_window_still_answers_every_field_the_page_prints(self, bars):
        bars["df"] = daily(self.flat(), "2026-12-18")
        out = adv.analyze_gap_fill("AAPL")
        assert out == {"symbol": "AAPL", "total_gaps": 0, "up_gaps": 0, "down_gaps": 0, "fill_rate": 0,
                       "up_gap_fill_rate": 0, "down_gap_fill_rate": 0, "avg_gap_size": 0}

    def test_only_up_gaps_says_there_were_no_down_gaps(self, bars):
        rows = self.flat()
        rows[30] = [103.0, 104.0, 102.5, 103.5, 1_000]            # opens 3% above the close before; never back to 100
        for i in range(31, 60):
            rows[i] = [103.5, 104.5, 102.5, 103.5, 1_000]
        bars["df"] = daily(rows, "2026-12-18")
        out = adv.analyze_gap_fill("AAPL")
        assert (out["total_gaps"], out["up_gaps"], out["down_gaps"]) == (1, 1, 0)
        assert out["up_gap_fill_rate"] == 0 and out["down_gap_fill_rate"] == 0 and out["avg_gap_size"] == 3.0

    def test_a_gap_that_fills_and_one_that_does_not(self, bars):
        rows = self.flat()
        rows[20] = [97.0, 100.5, 96.5, 100.0, 1_000]              # down 3%, back to the old close the same day: filled
        rows[40] = [103.0, 104.0, 102.5, 103.5, 1_000]            # up 3%, stays up
        for i in range(41, 60):
            rows[i] = [103.5, 104.5, 102.5, 103.5, 1_000]
        bars["df"] = daily(rows, "2026-12-18")
        out = adv.analyze_gap_fill("AAPL")
        assert (out["up_gaps"], out["down_gaps"]) == (1, 1)
        assert (out["down_gap_fill_rate"], out["up_gap_fill_rate"], out["fill_rate"]) == (100.0, 0, 50.0)

    def test_too_little_history_is_an_error(self, bars):
        bars["df"] = daily(self.flat(49), "2026-12-18")
        assert adv.analyze_gap_fill("AAPL")["error"] == "Insufficient data"

    @pytest.mark.parametrize("bars_after_the_gap, counted", [(0, 0), (1, 0), (3, 0), (4, 1), (10, 1)])
    def test_a_recent_gap_that_has_not_filled_is_not_counted_until_its_five_bars_are_up(self, bars, bars_after_the_gap, counted):
        """It was counted at once as a gap that never filled."""
        rows = self.flat(60)
        at_row = 59 - bars_after_the_gap
        for i in range(at_row, 60):
            rows[i] = [103.0, 104.0, 102.5, 103.5, 1_000]            # opens 3% up and stays up
        bars["df"] = daily(rows, "2026-12-18")
        out = adv.analyze_gap_fill("AAPL")
        assert out["total_gaps"] == counted and out["up_gaps"] == counted

    def test_a_recent_gap_that_already_filled_is_counted(self, bars):
        rows = self.flat(60)
        rows[58] = [97.0, 100.5, 96.5, 100.0, 1_000]                 # two bars from the end: down 3%, back the same day
        bars["df"] = daily(rows, "2026-12-18")
        out = adv.analyze_gap_fill("AAPL")
        assert (out["total_gaps"], out["down_gaps"], out["down_gap_fill_rate"]) == (1, 1, 100.0)


class TestVolumeProfile:
    @staticmethod
    def closes(values, volume=1_000):
        return [[v, v, v, v, volume] for v in values]

    def test_every_days_volume_is_in_some_row_the_highest_close_included(self, bars):
        values = list(np.linspace(10.0, 14.0, 40))
        bars["df"] = daily(self.closes(values), "2026-12-18")
        out = market_data.calculate_volume_profile("CLSK")
        assert sum(p["volume"] for p in out["profile"]) == 40 * 1_000
        assert out["profile"][-1]["volume"] >= 1_000                # the day of the highest close

    @pytest.mark.parametrize("values", [
        list(np.linspace(10.0, 14.0, 40)),
        list(np.linspace(14.0, 10.0, 40)),                          # the same closes, falling
        [12.0] * 15 + list(np.linspace(10.0, 14.0, 25)),
        list(np.linspace(0.48, 0.52, 40)),                          # under a dollar: rows a fifth of a cent apart
    ])
    def test_exactly_one_row_is_the_point_of_control_and_it_holds_the_most_volume(self, bars, values):
        bars["df"] = daily(self.closes(values), "2026-12-18")
        out = market_data.calculate_volume_profile("CLSK")
        row = out["profile"][out["poc_index"]]
        assert row["volume"] == max(p["volume"] for p in out["profile"])
        assert out["poc"] == row["price_mid"]
        assert sum(p["volume"] for p in out["profile"]) == 40 * 1_000

    def test_a_stock_that_closed_at_one_price_has_a_profile(self, bars):
        bars["df"] = daily(self.closes([25.0] * 30), "2026-12-18")
        out = market_data.calculate_volume_profile("FLAT")
        assert sum(p["volume"] for p in out["profile"]) == 30 * 1_000
        assert out["poc"] == 25.0 and out["profile"][out["poc_index"]]["volume"] == 30 * 1_000

    def test_too_little_history_is_an_error(self, bars):
        bars["df"] = daily(self.closes([25.0] * 19), "2026-12-18")
        assert market_data.calculate_volume_profile("NEW")["error"] == "Insufficient data"


# Exchange holidays, 2026-07 to 2027-12 (full closures).
HOLIDAYS = pd.to_datetime([
    "2026-07-03", "2026-09-07", "2026-11-26", "2026-12-25",
    "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-06-18", "2027-07-05",
    "2027-09-06", "2027-11-25", "2027-12-24",
])


def fewest_bars_before_the_open(calendar_days):
    """The fewest daily bars a request for `calendar_days` holds when made
    before the open: it asks from now minus that many days, so the day it
    starts on is left out, and today has no bar yet."""
    fewest = None
    for end in pd.date_range("2026-07-01", "2027-12-31"):
        if end.dayofweek >= 5 or end in HOLIDAYS:
            continue                                                # a morning the market opens
        days = pd.bdate_range(end - pd.Timedelta(days=calendar_days - 1), end - pd.Timedelta(days=1)).difference(HOLIDAYS)
        fewest = len(days) if fewest is None else min(fewest, len(days))
    return fewest


class TestScanWindows:
    def test_the_gap_scan_always_has_its_two_bars(self):
        assert fewest_bars_before_the_open(adv.GAP_SCAN_DAYS) >= 2
        assert fewest_bars_before_the_open(5) < 2                   # what it asked for before

    def test_the_volume_scan_always_has_its_twenty_bars(self):
        assert fewest_bars_before_the_open(adv.VOLUME_SCAN_DAYS) >= 20
        assert fewest_bars_before_the_open(30) < 20                 # what it asked for before

    def test_the_macd_scan_always_has_its_forty_bars(self):
        assert fewest_bars_before_the_open(adv.MACD_SCAN_DAYS) >= 40
        assert fewest_bars_before_the_open(60) < 40                 # what it asked for before

    def test_each_scan_asks_for_its_window(self, bars, monkeypatch):
        monkeypatch.setattr(adv, "get_default_universe", lambda: ["AAPL"])
        monkeypatch.setattr(adv, "_cache", type("NoCache", (), {"get": lambda s, k: None, "set": lambda s, k, v: None})())
        bars["df"] = daily([[100.0, 101.0, 99.0, 100.0, 1_000]] * 45, "2026-12-18")
        adv.scan_gaps()
        adv.scan_unusual_volume()
        adv.scan_macd_divergence()
        assert bars["asked"] == [("AAPL", adv.GAP_SCAN_DAYS), ("AAPL", adv.VOLUME_SCAN_DAYS), ("AAPL", adv.MACD_SCAN_DAYS)]
