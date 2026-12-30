"""Pages that need a year of daily bars ask for one (YEAR_OF_BARS_DAYS).

They asked for 200 to 260 calendar days, which is 138 to 179 sessions, and
then looked for a 200-day average, a 52-week high or a one-year return in
them: Market Breadth read "Above 200 SMA 0%" every day, the analyzer's
"EMA 200" was the EMA 50 (so its long-term trend points could never be
scored), the Trend Follow preset could never match, and Compare called an
8-month range the 52-week one. No network.
"""

import numpy as np
import pandas as pd
import pytest

from src.data.sessions import YEAR_OF_BARS_DAYS
from src.scanner import analyzer, buy_check_shadow, comparison, market_breadth, preset_screener

END = pd.Timestamp("2026-12-23")


def sessions_in(days: int) -> int:
    """Daily bars a fetch of `days` calendar days returns, about (weekdays less a year's holidays)."""
    return len(pd.bdate_range(END - pd.Timedelta(days=days), END)) - 10


def frame(n: int, drift: float = 0.002, start: float = 50.0, volume: int = 2_000_000) -> pd.DataFrame:
    idx = pd.bdate_range(end=END, periods=n, tz="UTC") + pd.Timedelta(hours=5)
    close = start * (1 + drift) ** np.arange(n)
    return pd.DataFrame({"open": close, "high": close * 1.005, "low": close * 0.995, "close": close,
                         "volume": volume}, index=idx)


@pytest.fixture
def feed(monkeypatch):
    """A data client that returns as many bars as the calendar days asked for hold."""
    asked = {"single": [], "multi": []}
    drift = {"default": 0.002}

    def get_bars(symbol, days=200, **kw):
        asked["single"].append((symbol, days))
        return frame(sessions_in(days), drift.get(symbol, drift["default"]))

    def get_multi_bars(symbols, days=200, **kw):
        asked["multi"].append((tuple(symbols), days))
        return {s: frame(sessions_in(days), drift.get(s, drift["default"])) for s in symbols}

    from src.data import client
    monkeypatch.setattr(client, "get_bars", get_bars)
    monkeypatch.setattr(client, "get_multi_bars", get_multi_bars)
    asked["drift"] = drift
    return asked


def test_the_window_holds_a_year_of_sessions():
    assert sessions_in(YEAR_OF_BARS_DAYS) >= 252
    assert sessions_in(260) < 200 and sessions_in(250) < 200 and sessions_in(200) < 200      # what was asked before


class TestMarketBreadth:
    @pytest.fixture
    def breadth(self, feed, monkeypatch):
        class NoCache:
            def get(self, k):
                return None

            def set(self, k, v):
                pass

        monkeypatch.setattr(market_breadth, "_cache", NoCache())
        monkeypatch.setattr(market_breadth, "get_default_universe", lambda: ["UP1", "UP2", "DOWN"])
        feed["drift"]["DOWN"] = -0.002
        return feed

    def test_stocks_above_their_200_day_average_are_counted(self, breadth):
        """It read 0 of every universe, every day."""
        got = market_breadth.compute_market_breadth()
        assert got["total_stocks"] == 3
        counted = [v for k, v in got.items() if "200" in k]
        assert counted, got
        assert any(v not in (0, 0.0) for v in counted), got

    def test_a_year_is_asked_for(self, breadth):
        market_breadth.compute_market_breadth()
        assert breadth["multi"] == [(("UP1", "UP2", "DOWN"), YEAR_OF_BARS_DAYS)] and not breadth["single"]

    def test_the_whole_list_takes_a_few_requests(self, breadth, monkeypatch):
        """It was one for each stock, in a row: 72 seconds for the page on 2026-12-29."""
        names = [f"S{i:03d}" for i in range(150)]
        monkeypatch.setattr(market_breadth, "get_default_universe", lambda: ["SPY", "BTC/USD", *names, "XLK"])
        assert market_breadth.compute_market_breadth()["total_stocks"] == 150
        assert [s for symbols, _ in breadth["multi"] for s in symbols] == names and not breadth["single"]
        assert [len(symbols) for symbols, _ in breadth["multi"]] == [50, 50, 50]

    @pytest.mark.parametrize("failing", [0, 1, 2])
    def test_a_part_of_the_list_is_not_its_breadth(self, breadth, monkeypatch, failing):
        from src.data import client
        monkeypatch.setattr(market_breadth, "get_default_universe", lambda: [f"S{i:03d}" for i in range(101)])
        kept, asked, whole = [], [], client.get_multi_bars
        monkeypatch.setattr(market_breadth._cache, "set", lambda key, value: kept.append(value), raising=False)

        def one_fails(symbols, **kw):
            asked.append(symbols)
            if len(asked) == failing + 1:
                raise TimeoutError()
            return whole(symbols, **kw)
        monkeypatch.setattr(client, "get_multi_bars", one_fails)
        assert market_breadth.compute_market_breadth() == {"error": "No data"} and kept == []
        assert market_breadth.compute_market_breadth()["total_stocks"] == 101 and len(kept) == 1      # the next try has all

    def test_the_figures(self, breadth, monkeypatch):
        """Counted by hand, and the same in whatever order the stocks come. A stock without bars, or with too few, is left out."""
        from src.data import client

        def closes(*parts):
            values = [v for value, n in parts for v in [value] * n]
            f = frame(len(values))
            return f.assign(close=values)
        stocks = {
            "HIGH": closes((10.0, 250), (20.0, 10)),                    # over all three averages, unchanged, at its high
            "FELL": closes((10.0, 250), (20.0, 9), (9.0, 1)),           # under all three, down, at its low
            "BACK": closes((30.0, 160), (10.0, 90), (12.0, 9), (13.0, 1)),     # over the 20 and 50, under the 200, up
            "YOUNG": closes((10.0, 59), (11.0, 1)),                     # 60 sessions: no 200-day average, up, at its high
            "SHORT": closes((10.0, 49)), "EMPTY": frame(0),
        }
        names = [*stocks, "GONE"]
        monkeypatch.setattr(client, "get_multi_bars", lambda symbols, **kw: {s: stocks[s] for s in symbols if s in stocks})
        wanted = {"total_stocks": 4, "advancing": 2, "declining": 1, "unchanged": 1, "ad_ratio": 2.0, "above_20sma_pct": 75.0, "above_50sma_pct": 75.0,
                  "above_200sma_pct": 25.0, "new_52w_highs": 2, "new_52w_lows": 1, "breadth_signal": "bullish"}
        for order in (names, names[::-1], sorted(names)):
            monkeypatch.setattr(market_breadth, "get_default_universe", lambda order=order: list(order))
            assert market_breadth.compute_market_breadth() == wanted, order
        monkeypatch.setattr(market_breadth, "get_default_universe", lambda: ["SHORT", "EMPTY", "GONE"])
        assert market_breadth.compute_market_breadth() == {"error": "No data"}


class TestCompare:
    def test_the_52_week_range_is_a_years(self, feed):
        got = comparison.compare_stocks(["UP1"])
        row = (got.get("stocks") or got.get("results") or got.get("comparison"))[0]
        bars = frame(sessions_in(YEAR_OF_BARS_DAYS))
        assert {d for _, d in feed["single"]} == {YEAR_OF_BARS_DAYS}
        assert row["low_52w"] == round(float(bars["close"].iloc[-252:].min()), 2)
        assert row["high_52w"] == round(float(bars["close"].iloc[-252:].max()), 2)
        assert row["low_52w"] != round(float(bars["close"].min()), 2)      # the last 252 sessions, not every bar fetched


class TestAnalyzer:
    def test_the_200_day_average_is_not_the_50(self, feed):
        got = analyzer.analyze_symbol("UP1")
        assert "error" not in got, got
        emas = got.get("ema") or got.get("emas") or got.get("indicators") or got
        assert emas["ema200"] != emas["ema50"]
        assert emas["ema200"] < emas["ema50"]                       # a steady rise: the longer average trails

    def test_a_long_uptrend_is_called_fully_stacked(self, feed):
        """EMA 50 over EMA 200 could never be true, so this strength was never listed."""
        got = analyzer.analyze_symbol("UP1")
        assert "EMAs fully stacked bullishly" in got["strengths"]

    def test_a_long_downtrend_gets_the_long_term_weakness(self, feed):
        feed["drift"]["DOWN"] = -0.002
        got = analyzer.analyze_symbol("DOWN")
        assert any("50 EMA below 200 EMA" in w for w in got["weaknesses"])

    def test_it_asks_for_a_year_and_the_record_asks_for_the_same(self, feed):
        analyzer.analyze_symbol("UP1")
        assert ("UP1", YEAR_OF_BARS_DAYS) in feed["single"]
        assert analyzer.ANALYZER_DAYS == YEAR_OF_BARS_DAYS == buy_check_shadow.DAILY_DAYS


class TestPresets:
    @pytest.fixture
    def scan(self, feed, monkeypatch):
        """The scan hands back its own 200-day bars, as it does for real."""
        from src.data.models import ScanResult

        def scan_universe(symbols, top_n=20, min_price=0, max_price=0, min_volume=0, return_bars=False):
            rows = [ScanResult(symbol=s, price=60.0, change_pct=1.0, volume=1, avg_volume=1,
                               relative_strength=1.2, score=70.0, signals=[], setup_types=[]) for s in symbols]
            bars = {s: frame(sessions_in(200), feed["drift"].get(s, 0.002)) for s in symbols}
            return (rows, bars) if return_bars else rows

        monkeypatch.setattr(preset_screener, "scan_universe", scan_universe)
        return feed

    def test_trend_follow_can_match(self, scan):
        """It needs 252 bars and was given about 138: it never matched anything."""
        scan["drift"]["DOWN"] = -0.002
        got = preset_screener.run_preset("trend_follow", symbols=["UP1", "DOWN"])
        assert [m["symbol"] for m in got["matches"]] == ["UP1"]
        assert "ret_1y=" in got["matches"][0]["note"] and "ret_1y=0.0%" not in got["matches"][0]["note"]

    def test_the_checks_get_a_year_of_bars(self, scan):
        preset_screener.run_preset("trend_follow", symbols=["UP1"])
        assert (("UP1",), YEAR_OF_BARS_DAYS) in scan["multi"]

    def test_when_the_year_cannot_be_fetched_the_scans_bars_are_used(self, scan, monkeypatch):
        from src.data import client

        def broken(symbols, days=200, **kw):
            raise ConnectionError("alpaca down")

        monkeypatch.setattr(client, "get_multi_bars", broken)
        got = preset_screener.run_preset("momentum", symbols=["UP1"])
        assert "error" not in got and got["universe_size"] == 1


class TestEmaCrosses:
    def test_the_scan_asks_for_the_same_year_as_market_breadth(self, feed, monkeypatch):
        """Its 200-day average ran on about 172 bars, and with breadth on the
        new window the two pages swept the same list twice."""
        from src.scanner import advanced_signals

        class NoCache:
            def get(self, k):
                return None

            def set(self, k, v):
                pass

        monkeypatch.setattr(advanced_signals, "_cache", NoCache())
        monkeypatch.setattr(advanced_signals, "get_default_universe", lambda: ["UP1", "UP2"])
        advanced_signals.scan_ema_crosses()
        assert feed["single"] == [("UP1", YEAR_OF_BARS_DAYS), ("UP2", YEAR_OF_BARS_DAYS)]
