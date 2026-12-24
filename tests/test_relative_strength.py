"""Strength against SPY is measured on the days both series have
(src/signals/indicators.relative_strength_vs_spy, on_shared_days).

SPY is fetched and cached apart from the stocks. Around a session's first
bar its frame is often one bar ahead of a stock's, or behind. The two used
to be divided by label, so the last label existed in only one of them and
every caller read "no strength": in the daily scan a score of 19.9 became
12.0, under the cut of 20, for every stock at once. No network.
"""

import numpy as np
import pandas as pd
import pytest

from src.scanner.momentum import compute_momentum_score, rs_ranking
from src.signals.indicators import on_shared_days, relative_strength_vs_spy


def closes(n=200, drift=0.002, end="2026-12-22", hour=5, start=100.0):
    idx = pd.bdate_range(end=end, periods=n, tz="UTC") + pd.Timedelta(hours=hour)
    return pd.Series(start * (1 + drift) ** np.arange(n), index=idx)


def frame(close: pd.Series) -> pd.DataFrame:
    return pd.DataFrame({"open": close, "high": close * 1.01, "low": close * 0.99, "close": close,
                         "volume": 1_000_000}, index=close.index)


STOCK = closes(drift=0.003)
SPY = closes(drift=0.0005)
LEVEL = float(relative_strength_vs_spy(STOCK, SPY, 63).iloc[-1])


class TestOneBarOff:
    def test_level_frames_give_the_plain_ratio(self):
        expected = (1.003 / 1.0005) ** 63
        assert LEVEL == pytest.approx(expected, rel=1e-9) and LEVEL > 1.1

    def test_spy_a_session_ahead(self):
        """The reviewed case: it read NaN, which every caller turned into 0."""
        ahead = closes(n=201, drift=0.0005, end="2026-12-23", start=100.0 / 1.0005 ** 0)
        ahead = ahead * (SPY.iloc[-1] / ahead.iloc[-2])                      # the same prices on the shared days
        rs = relative_strength_vs_spy(STOCK, ahead, 63)
        assert float(rs.iloc[-1]) == pytest.approx(LEVEL, rel=1e-9)
        assert rs.index[-1] == STOCK.index[-1]                               # as of the stock's own last day

    def test_spy_a_session_behind(self):
        rs = relative_strength_vs_spy(STOCK, SPY.iloc[:-1], 63)
        expected = float(relative_strength_vs_spy(STOCK.iloc[:-1], SPY.iloc[:-1], 63).iloc[-1])
        assert float(rs.iloc[-1]) == pytest.approx(expected, rel=1e-9)       # as of the last day both have
        assert rs.index[-1] == STOCK.index[-2]

    def test_a_stock_missing_a_day_in_the_middle_is_compared_day_for_day(self):
        """Halted one day: its return over 63 of ITS rows spans 64 sessions. SPY's is taken over the same days."""
        halted = STOCK.drop(STOCK.index[150])
        rs = float(relative_strength_vs_spy(halted, SPY, 63).iloc[-1])
        stock_move = halted.iloc[-1] / halted.iloc[-64]
        spy_move = SPY.loc[halted.index[-1]] / SPY.loc[halted.index[-64]]
        assert rs == pytest.approx(stock_move / spy_move, rel=1e-9)

    def test_the_series_carries_the_stocks_own_labels(self):
        """The chart assigns it into the stock's frame by label."""
        rs = relative_strength_vs_spy(STOCK, SPY, 20)
        assert rs.index.equals(STOCK.index) and rs.iloc[:20].isna().all() and rs.iloc[20:].notna().all()


class TestCrypto:
    def test_a_pair_stamped_at_midnight_meets_spy_stamped_at_five(self):
        """It never matched: strength was always 0 for crypto."""
        btc = closes(drift=0.004, hour=0)
        rs = relative_strength_vs_spy(btc, SPY, 63)
        assert float(rs.iloc[-1]) == pytest.approx((1.004 / 1.0005) ** 63, rel=1e-9)

    def test_weekend_days_spy_does_not_have_are_left_out(self):
        idx = pd.date_range(end="2026-12-22", periods=280, tz="UTC")         # every day, weekends too
        btc = pd.Series(100.0 * 1.001 ** np.arange(280), index=idx)
        stock, spy = on_shared_days(btc, SPY)
        assert len(stock) == len(spy) == 200 and (stock.index.dayofweek < 5).all()


class TestOtherIndexes:
    def test_a_plain_row_index_is_matched_by_label_as_before(self):
        a = pd.Series(np.linspace(100, 130, 100))
        b = pd.Series(np.linspace(100, 110, 100))
        rs = relative_strength_vs_spy(a, b, 20)
        assert float(rs.iloc[-1]) == pytest.approx((a.iloc[-1] / a.iloc[-21]) / (b.iloc[-1] / b.iloc[-21]))

    def test_intraday_bars_are_matched_by_exact_stamp(self):
        idx = pd.date_range("2026-12-22 14:30", periods=78, freq="5min", tz="UTC")
        a = pd.Series(np.linspace(100, 104, 78), index=idx)
        b = pd.Series(np.linspace(100, 101, 78), index=idx)
        rs = relative_strength_vs_spy(a, b, 12)
        assert float(rs.iloc[-1]) == pytest.approx((a.iloc[-1] / a.iloc[-13]) / (b.iloc[-1] / b.iloc[-13]))

    def test_intraday_bars_with_a_stamp_missing_are_still_matched_by_stamp(self):
        """Matched by day, every bar of the session would count as "the same day"."""
        idx = pd.date_range("2026-12-22 14:30", periods=78, freq="5min", tz="UTC")
        a = pd.Series(np.linspace(100, 104, 78), index=idx).drop(idx[40])       # the stock did not trade in one bar
        b = pd.Series(np.linspace(100, 101, 78), index=idx)
        rs = relative_strength_vs_spy(a, b, 12)
        assert len(rs) == 77 and rs.index.equals(a.index)
        shared = b.loc[a.index]
        assert float(rs.iloc[-1]) == pytest.approx((a.iloc[-1] / a.iloc[-13]) / (shared.iloc[-1] / shared.iloc[-13]))

    def test_no_day_in_common_is_no_strength_not_a_crash(self):
        other = closes(n=50, end="2024-01-31")
        rs = relative_strength_vs_spy(STOCK, other, 20)
        assert len(rs) == len(STOCK) and rs.isna().all()


class TestTheScanUsesIt:
    @pytest.mark.parametrize("which", ["ahead", "behind"])
    def test_the_score_no_longer_drops_when_spy_is_one_bar_off(self, which):
        """19.9 became 12.0, under the scan's cut of 20, for every stock at once."""
        if which == "ahead":
            spy = closes(n=201, drift=0.0005, end="2026-12-23")
            spy = spy * (SPY.iloc[-1] / spy.iloc[-2])
            stock = STOCK
        else:
            spy, stock = SPY.iloc[:-1], STOCK
        level = compute_momentum_score(frame(STOCK if which == "ahead" else STOCK.iloc[:-1]),
                                       frame(SPY if which == "ahead" else SPY.iloc[:-1]))
        skewed = compute_momentum_score(frame(stock), frame(spy))
        assert level >= 20
        assert abs(skewed - level) < 5                                       # the strength part is still there

    def test_rs_ranking_with_spy_ahead(self):
        spy = closes(n=201, drift=0.0005, end="2026-12-23")
        got = rs_ranking(STOCK, spy)
        assert all(v > 1.0 for v in got.values()) and set(got) == {"1m", "3m", "6m"}

    def test_rs_ranking_for_crypto(self):
        got = rs_ranking(closes(drift=0.004, hour=0), SPY)
        assert all(v > 1.0 for v in got.values())
