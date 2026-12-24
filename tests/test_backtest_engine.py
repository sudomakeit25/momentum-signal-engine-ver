"""The strategy backtest's fills and position size (src/backtest/engine.py).

A stop was always filled at the stop, even when the bar opened far below it:
a 30% gap down was booked as the planned loss of $2,000 where the open gave
$31,093. And the risk rule alone sized the position: with a tight stop it
bought $106,401 of stock on $100,000. No network.
"""

import numpy as np
import pandas as pd
import pytest

from src.backtest import engine
from src.data.models import SignalAction


def bar(open_, high, low, close):
    return pd.Series({"open": open_, "high": high, "low": low, "close": close, "volume": 1000})


POS = {"entry": 100.0, "stop_loss": 95.0, "target": 110.0, "shares": 10}


class TestCheckExit:
    def test_a_stop_touched_inside_the_bar_fills_at_the_stop(self):
        assert engine._check_exit(bar(99, 100, 94, 96), POS) == 95.0

    def test_a_gap_down_through_the_stop_fills_at_the_open(self):
        assert engine._check_exit(bar(70, 72, 68, 71), POS) == 70.0

    def test_a_target_touched_inside_the_bar_fills_at_the_target(self):
        assert engine._check_exit(bar(104, 111, 103, 109), POS) == 110.0

    def test_a_gap_up_through_the_target_fills_at_the_open(self):
        assert engine._check_exit(bar(118, 120, 116, 119), POS) == 118.0

    def test_neither_touched(self):
        assert engine._check_exit(bar(100, 104, 97, 102), POS) is None

    def test_both_touched_in_one_bar_counts_as_the_stop(self):
        """The order within a day is unknown: the worse one."""
        assert engine._check_exit(bar(100, 112, 94, 101), POS) == 95.0

    def test_an_open_over_the_target_that_later_trades_under_the_stop_sold_at_the_open(self):
        """The target order fills at the open; it was booked as a loss at the stop."""
        assert engine._check_exit(bar(112, 113, 94, 96), POS) == 112.0

    def test_an_open_under_the_stop_that_later_trades_over_the_target_sold_at_the_open(self):
        assert engine._check_exit(bar(93, 112, 92, 111), POS) == 93.0

    def test_an_open_exactly_at_the_target(self):
        assert engine._check_exit(bar(110, 111, 108, 109), POS) == 110.0

    def test_an_open_exactly_at_the_stop(self):
        assert engine._check_exit(bar(95, 96, 93, 94), POS) == 95.0

    @pytest.mark.parametrize("open_", [float("nan"), 0.0, None, "x"])
    def test_a_bar_without_a_usable_open_fills_at_the_level(self, open_):
        b = pd.Series({"open": open_, "high": 100, "low": 94, "close": 96}, dtype=object)
        assert engine._check_exit(b, POS) == 95.0

    def test_a_bar_with_no_open_column(self):
        assert engine._check_exit(pd.Series({"high": 100, "low": 94, "close": 96}), POS) == 95.0


class Sig:
    action = SignalAction.BUY
    confidence = 0.8

    def __init__(self, entry, stop, target):
        self.entry, self.stop_loss, self.target = entry, stop, target


def frame(rows):
    idx = pd.bdate_range(end="2026-12-23", periods=len(rows), tz="UTC")
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=idx).assign(volume=1_000_000)


def run(monkeypatch, rows, signal_at, sig, **kw):
    """A run with one BUY signal on bar `signal_at` and none elsewhere."""
    df = frame(rows)

    def signals(window, symbol):
        return [sig] if len(window) - 1 == signal_at else []

    monkeypatch.setattr(engine, "generate_signals", signals)
    return engine.run_backtest(df, "X", **kw)


FLAT = [(100.0, 100.5, 99.5, 100.0)] * 120


class TestARun:
    def test_the_reviewed_case_a_gap_through_the_stop_costs_what_the_open_gives(self, monkeypatch):
        """Risk 2% of 100,000 with a stop 2 away: 1,000 shares. The next bar opens at 70."""
        rows = list(FLAT)
        rows[61] = (70.0, 72.0, 68.0, 71.0)
        got = run(monkeypatch, rows, 60, Sig(100.0, 98.0, 110.0))
        (trade,) = got.trades
        assert trade["shares"] == 1000 and trade["exit_price"] == 70.0
        assert trade["pnl"] == -30000.0 and trade["return_pct"] == -30.0       # it was booked as -2,000
        assert got.total_return_pct == -30.0 and got.losing_trades == 1

    def test_an_ordinary_stop_is_still_the_planned_loss(self, monkeypatch):
        rows = list(FLAT)
        rows[61] = (99.5, 100.0, 97.0, 98.5)
        (trade,) = run(monkeypatch, rows, 60, Sig(100.0, 98.0, 110.0)).trades
        assert trade["exit_price"] == 98.0 and trade["pnl"] == -2000.0

    def test_a_gap_over_the_target_is_sold_at_the_open(self, monkeypatch):
        rows = list(FLAT)
        rows[61] = (115.0, 116.0, 114.0, 115.5)
        (trade,) = run(monkeypatch, rows, 60, Sig(100.0, 98.0, 110.0)).trades
        assert trade["exit_price"] == 115.0 and trade["pnl"] == 15000.0

    def test_no_more_shares_than_the_capital_buys(self, monkeypatch):
        """A stop 0.5 away: the risk rule asks for 4,000 shares, $400,000 of stock on $100,000."""
        rows = list(FLAT)
        rows[61] = (100.0, 100.4, 99.4, 99.8)                                # stopped inside the bar
        (trade,) = run(monkeypatch, rows, 60, Sig(100.0, 99.5, 110.0)).trades
        assert trade["shares"] == 1000 and trade["shares"] * trade["entry_price"] <= 100_000
        assert trade["pnl"] == -500.0

    def test_the_cap_follows_the_capital_left(self, monkeypatch):
        rows = list(FLAT)
        rows[61] = (100.0, 100.4, 99.4, 99.8)
        (trade,) = run(monkeypatch, rows, 60, Sig(100.0, 99.5, 110.0), initial_capital=25_000).trades
        assert trade["shares"] == 250

    def test_a_position_still_open_at_the_end_is_closed_at_the_last_close(self, monkeypatch):
        (trade,) = run(monkeypatch, FLAT, 100, Sig(100.0, 95.0, 110.0)).trades
        assert trade["exit_price"] == 100.0 and trade["pnl"] == 0.0

    def test_a_signal_with_no_risk_or_no_price_opens_nothing(self, monkeypatch):
        assert run(monkeypatch, FLAT, 60, Sig(100.0, 100.0, 110.0)).trades == []
        assert run(monkeypatch, FLAT, 60, Sig(0.0, -1.0, 110.0)).trades == []

    def test_too_little_history(self):
        assert engine.run_backtest(frame(FLAT[:50]), "X").total_trades == 0


class TestTooLittleHistory:
    """An unknown ticker, or a window under about 146 days, answered an
    all-zero result dated today with nothing to say why."""

    def test_no_bars_says_to_check_the_ticker(self):
        import pandas as pd
        from src.backtest import engine
        got = engine.run_backtest(pd.DataFrame(columns=["open", "high", "low", "close", "volume"]), "ZZZZ")
        assert got.total_trades == 0 and "No price history came back for ZZZZ" in got.note

    def test_too_few_bars_says_how_many_are_needed(self):
        import numpy as np
        import pandas as pd
        from src.backtest import engine
        idx = pd.bdate_range(end="2026-12-23", periods=60, tz="UTC")
        close = np.linspace(50, 60, 60)
        df = pd.DataFrame({"open": close, "high": close, "low": close, "close": close, "volume": 1_000}, index=idx)
        got = engine.run_backtest(df, "AAA")
        assert "60 daily bars" in got.note and str(engine.MIN_BARS) in got.note
        assert f"at least {engine.MIN_CALENDAR_DAYS} days" in got.note

    def test_the_days_named_always_hold_enough_sessions(self):
        '''146 calendar days can hold only 97 sessions; the number in the note must always be enough.'''
        import pandas as pd
        from src.backtest import engine
        holidays = pd.to_datetime([
            "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25", "2026-06-19", "2026-07-03", "2026-09-07",
            "2026-11-26", "2026-12-25", "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-06-18",
            "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24"])
        fewest = min(
            # the request asks from "now minus N days", so the start day's own bar is not in it
            len(pd.bdate_range(end - pd.Timedelta(days=engine.MIN_CALENDAR_DAYS - 1), end - pd.Timedelta(days=1)).difference(holidays))
            for end in pd.date_range("2026-07-01", "2027-12-31"))
        assert fewest >= engine.MIN_BARS

    def test_a_real_run_has_no_note(self):
        import numpy as np
        import pandas as pd
        from src.backtest import engine
        idx = pd.bdate_range(end="2026-12-23", periods=160, tz="UTC")
        close = 50 * 1.002 ** np.arange(160)
        df = pd.DataFrame({"open": close, "high": close * 1.01, "low": close * 0.99, "close": close, "volume": 1_000_000}, index=idx)
        assert engine.run_backtest(df, "AAA").note is None
