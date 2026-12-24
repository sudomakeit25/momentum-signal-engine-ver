"""Two findings of the second web review.

* Multi-Timeframe said "All timeframes aligned bullish. High-confidence long
  setups favored." when two of three were, with the third bearish, and gave
  "Mixed signals ... use tight stops" advice for a symbol with no data at all
  (src/scanner/multi_timeframe.py).
* Preset screeners listed a stock the momentum scan had dropped with "Change
  +0.0%, Score 0, RS 0.00", and the oversold preset tested the day's fall
  against that 0 (src/scanner/preset_screener.py).
No network.
"""

import numpy as np
import pandas as pd
import pytest

from src.data.models import ScanResult
from src.scanner import multi_timeframe as mtf
from src.scanner import preset_screener


def frame(n, drift, start=50.0):
    idx = pd.bdate_range(end="2026-12-23", periods=n, tz="UTC") + pd.Timedelta(hours=5)
    close = start * (1 + drift) ** np.arange(n)
    return pd.DataFrame({"open": close, "high": close * 1.01, "low": close * 0.99, "close": close,
                         "volume": 1_000_000}, index=idx)


class TestMultiTimeframe:
    @pytest.fixture
    def feed(self, monkeypatch):
        by_tf = {}

        def get_bars(symbol, timeframe=None, days=200, **kw):
            return by_tf.get(str(timeframe))

        monkeypatch.setattr(mtf.alpaca_client, "get_bars", get_bars)

        def set_trends(weekly, daily, hourly):
            for cfg, drift in zip(mtf.TIMEFRAMES.values(), (weekly, daily, hourly)):
                by_tf[str(cfg["timeframe"])] = None if drift is None else frame(120, drift)

        return set_trends

    def test_three_of_three_is_all_aligned(self, feed):
        feed(0.004, 0.004, 0.004)
        got = mtf.analyze_multi_timeframe("AAA")
        assert got["alignment"] == "bullish" and got["alignment_strength"] == 1.0
        assert got["recommendation"].startswith("All timeframes aligned bullish")

    def test_two_of_three_is_not_called_all(self, feed):
        feed(0.004, 0.004, -0.004)
        got = mtf.analyze_multi_timeframe("AAA")
        assert got["alignment"] == "bullish"
        assert got["recommendation"].startswith("2 of 3 timeframes bullish")
        assert "All timeframes" not in got["recommendation"] and "High-confidence" not in got["recommendation"]

    def test_the_bearish_side_reads_the_same_way(self, feed):
        feed(-0.004, -0.004, -0.004)
        assert mtf.analyze_multi_timeframe("AAA")["recommendation"].startswith("All timeframes aligned bearish")
        feed(-0.004, 0.004, -0.004)
        assert mtf.analyze_multi_timeframe("AAA")["recommendation"].startswith("2 of 3 timeframes bearish")

    def test_a_symbol_with_no_data_gets_no_advice(self, feed):
        feed(None, None, None)
        got = mtf.analyze_multi_timeframe("ZZZZ")
        assert got["alignment"] == "unknown" and got["alignment_strength"] == 0
        assert "No price data" in got["recommendation"] and "tight stops" not in got["recommendation"]

    def test_an_outage_is_not_called_no_data_for_the_symbol(self, monkeypatch):
        def down(symbol, timeframe=None, days=200, **kw):
            raise ConnectionError("alpaca down")

        monkeypatch.setattr(mtf.alpaca_client, "get_bars", down)
        got = mtf.analyze_multi_timeframe("AAPL")
        assert got["alignment"] == "unknown"
        assert "could not be fetched" in got["recommendation"] and "No price data for this symbol" not in got["recommendation"]

    def test_a_missing_timeframe_is_named(self, feed):
        feed(None, 0.004, 0.004)
        got = mtf.analyze_multi_timeframe("AAA")
        assert got["alignment"] == "bullish" and "No data for: Weekly." in got["recommendation"]
        assert got["recommendation"].startswith("2 of 3 timeframes bullish")

    def test_the_old_call_shape_still_works(self):
        assert mtf._recommend("bullish", {"a": {}, "b": {}, "c": {}}).startswith("All timeframes aligned bullish")
        assert mtf._recommend("mixed", {"a": {}}) == "Mixed signals across timeframes. Be selective and use tight stops."


class TestPresetRows:
    @pytest.fixture
    def world(self, monkeypatch):
        """KEPT is scored by the scan; DROPPED scored under 20, so the scan returns its bars but no row."""
        falling = frame(261, -0.004)                         # a steady slide: oversold
        falling.iloc[-1, falling.columns.get_loc("close")] = float(falling["close"].iloc[-2]) * 0.97   # -3% today
        bars = {"KEPT": frame(261, 0.003), "DROPPED": falling}
        spy = frame(261, 0.001)

        def scan_universe(symbols, top_n=20, min_price=0, max_price=0, min_volume=0, return_bars=False):
            rows = [ScanResult(symbol="KEPT", price=100.0, change_pct=1.5, volume=1, avg_volume=1,
                               relative_strength=1.25, score=80.0, signals=[], setup_types=[])]
            return (rows, {k: v.tail(138) for k, v in bars.items()}) if return_bars else rows

        from src.data import client
        monkeypatch.setattr(preset_screener, "scan_universe", scan_universe)
        monkeypatch.setattr(client, "get_multi_bars", lambda symbols, days=200, **kw: dict(bars))
        monkeypatch.setattr(client, "get_bars", lambda symbol, days=200, **kw: spy)
        monkeypatch.setattr(preset_screener, "_passes", lambda strategy, df, score, rs, change_pct: (True, f"chg={change_pct:.2f}"))
        return bars

    def test_a_stock_the_scan_dropped_has_its_real_change_and_strength(self, world):
        rows = {m["symbol"]: m for m in preset_screener.run_preset("oversold_bounce", symbols=["KEPT", "DROPPED"])["matches"]}
        dropped = rows["DROPPED"]
        assert dropped["change_pct"] == -3.0                  # it read +0.0%
        assert dropped["relative_strength"] != 0.0 and dropped["relative_strength"] < 1.0   # it read 0.00
        assert dropped["score"] is None                       # the scan did not score it: not "0"
        assert dropped["note"] == "chg=-3.00"                 # and the strategy is tested on the real change

    def test_a_stock_the_scan_kept_shows_the_scans_figures(self, world):
        rows = {m["symbol"]: m for m in preset_screener.run_preset("momentum", symbols=["KEPT", "DROPPED"])["matches"]}
        assert (rows["KEPT"]["score"], rows["KEPT"]["relative_strength"], rows["KEPT"]["change_pct"]) == (80.0, 1.25, 1.5)

    def test_scored_stocks_come_first(self, world):
        got = preset_screener.run_preset("momentum", symbols=["KEPT", "DROPPED"])["matches"]
        assert [m["symbol"] for m in got] == ["KEPT", "DROPPED"]

    def test_from_bars_copes_with_too_little(self):
        assert preset_screener._from_bars(None, None) == (0.0, 0.0)
        assert preset_screener._from_bars(frame(1, 0.0), None) == (0.0, 0.0)
        rs, change = preset_screener._from_bars(frame(10, 0.01), None)
        assert rs == 0.0 and round(change, 2) == 1.0
