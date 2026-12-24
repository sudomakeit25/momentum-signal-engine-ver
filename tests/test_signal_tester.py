"""The signal backtest's grading (src/backtest/signal_tester.py).

SELL signals carry 0 for stop and target. Tested as levels, "the high
reached the stop" was true on the first bar: every SELL was a loss at an
exit price of 0 with a result of +100%. In one run 118 of 207 signals were
such SELLs: the average result showed 57.8% where the BUYs alone made 1.9%,
and the win rate 4.8% where theirs was 11.2%. No network.
"""

import pandas as pd
import pytest

from src.backtest import signal_tester as st


class Sig:
    def __init__(self, action="BUY", entry=100.0, stop=95.0, target=110.0, setup="breakout"):
        self.entry, self.stop_loss, self.target, self.confidence = entry, stop, target, 0.7
        self.action = type("A", (), {"value": action})()
        self.setup_type = type("S", (), {"value": setup})()


def future(rows):
    """Bars after the signal: [(high, low, close)]."""
    return pd.DataFrame([{"high": h, "low": lo, "close": c} for h, lo, c in rows])


class TestASellSignalHasNoLevels:
    def test_the_reviewed_case_it_is_not_a_loss_at_zero(self):
        got = st._evaluate_signal(Sig("SELL", stop=0.0, target=0.0), future([(101, 97, 98), (99, 93, 94)]))
        assert got["exit_price"] == 94 and got["pnl_pct"] == 6.0             # it fell 6% after the signal
        assert got["outcome"] == "win" and got["bars_to_exit"] == 2 and got["r_multiple"] == 0

    def test_a_sell_before_a_rise_is_a_loss_by_the_move(self):
        got = st._evaluate_signal(Sig("SELL", stop=0.0, target=0.0), future([(104, 99, 103), (109, 102, 108)]))
        assert (got["outcome"], got["exit_price"], got["pnl_pct"]) == ("loss", 108, -8.0)

    def test_an_unchanged_price_is_not_a_win(self):
        assert st._evaluate_signal(Sig("SELL", stop=0.0, target=0.0), future([(101, 99, 100)]))["outcome"] == "loss"

    def test_no_bars_after_it(self):
        got = st._evaluate_signal(Sig("SELL", stop=0.0, target=0.0), future([]))
        assert (got["outcome"], got["pnl_pct"], got["bars_to_exit"]) == ("loss", 0.0, 0)

    @pytest.mark.parametrize("stop, target", [(0.0, 110.0), (95.0, 0.0), (105.0, 110.0), (95.0, 99.0), (None, None)])
    def test_a_buy_with_unusable_levels_is_graded_the_same_way(self, stop, target):
        got = st._evaluate_signal(Sig("BUY", stop=stop, target=target), future([(120, 80, 104)]))
        assert (got["outcome"], got["pnl_pct"]) == ("win", 4.0)                # by the close, not by a touch


class TestSignalsWithLevelsAreUnchanged:
    def test_a_buy_that_reaches_its_target(self):
        got = st._evaluate_signal(Sig(), future([(104, 99, 103), (111, 102, 110)]))
        assert got == {"outcome": "win", "exit_price": 110.0, "bars_to_exit": 2, "pnl_pct": 10.0, "r_multiple": 2.0}

    def test_a_buy_that_reaches_its_stop(self):
        got = st._evaluate_signal(Sig(), future([(101, 94, 96)]))
        assert got == {"outcome": "loss", "exit_price": 95.0, "bars_to_exit": 1, "pnl_pct": -5.0, "r_multiple": -1.0}

    def test_a_buy_that_reaches_neither_expires_at_the_last_close(self):
        got = st._evaluate_signal(Sig(), future([(104, 97, 103), (105, 98, 102)]))
        assert (got["outcome"], got["exit_price"], got["pnl_pct"], got["r_multiple"]) == ("expired", 102, 2.0, 0)

    def test_a_short_with_real_levels(self):
        win = st._evaluate_signal(Sig("SELL", stop=105.0, target=90.0), future([(101, 89, 91)]))
        assert (win["outcome"], win["exit_price"], win["pnl_pct"], win["r_multiple"]) == ("win", 90.0, 10.0, 2.0)
        loss = st._evaluate_signal(Sig("SELL", stop=105.0, target=90.0), future([(106, 99, 104)]))
        assert (loss["outcome"], loss["exit_price"], loss["pnl_pct"]) == ("loss", 105.0, -5.0)


class TestTheSummary:
    def test_the_reviewed_run_sells_no_longer_swamp_the_figures(self):
        """Ten BUYs (two wins of +10%, eight stops of -5%) and ten SELLs
        before a 3% fall. Before: every SELL a loss at +100%, so 10% wins
        and an average of +48.5%."""
        results = []
        for n in range(10):
            bars = future([(111, 99, 110)]) if n < 2 else future([(101, 94, 96)])
            results.append({"setup_type": "breakout", **st._evaluate_signal(Sig(), bars)})
        for _ in range(10):
            results.append({"setup_type": "trend_exit", **st._evaluate_signal(Sig("SELL", stop=0.0, target=0.0),
                                                                             future([(101, 96, 97)]))})
        stats = st._compute_signal_stats(results)
        assert stats["total_signals"] == 20 and stats["wins"] == 12 and stats["losses"] == 8
        assert stats["win_rate"] == 60.0 and stats["avg_pnl_pct"] == 0.5        # (2*10 - 8*5 + 10*3) / 20
        assert stats["by_setup"]["trend_exit"] == {"total": 10, "wins": 10, "win_rate": 100.0, "avg_pnl": 3.0}
        assert stats["by_setup"]["breakout"]["win_rate"] == 20.0

    def test_no_results(self):
        assert st._compute_signal_stats([]) == {}


class TestTheWholeRun:
    def test_sell_signals_in_a_real_run_have_real_exit_prices(self, monkeypatch):
        """Through backtest_signals with the real generator on a rise and fall."""
        import numpy as np
        idx = pd.bdate_range(end="2026-12-23", periods=260, tz="UTC")
        up = np.linspace(50, 120, 150)
        down = np.linspace(120, 70, 110)
        close = np.concatenate([up, down])
        df = pd.DataFrame({"open": close, "high": close * 1.01, "low": close * 0.99, "close": close,
                           "volume": 1_000_000}, index=idx)
        monkeypatch.setattr(st.client, "get_bars", lambda symbol, days=200, **kw: df)
        got = st.backtest_signals("X", days=365, lookforward=10)
        sells = [s for s in got["signals"] if s["action"] == "SELL"]
        assert sells, "the falling half should produce SELL signals"
        assert all(s["exit_price"] > 0 and abs(s["pnl_pct"]) < 50 for s in sells)
        assert all(s["outcome"] in ("win", "loss") and s["stop_loss"] == 0 for s in sells)

    def test_too_little_history(self, monkeypatch):
        monkeypatch.setattr(st.client, "get_bars", lambda symbol, days=200, **kw: None)
        assert st.backtest_signals("X")["error"] == "Insufficient data"
