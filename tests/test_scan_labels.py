"""The scan's badges mean what they say (src/scanner/screener.py).

"Flat base" used to be given to any stock within 5% of the highest high in
the bars fetched, and "Gap Up" to any day on twice the usual volume: a stock
down 8% on three times its volume that opened at yesterday's close wore the
Gap Up badge on the Scanner page, and the custom screener's "gap_up" filter
listed it. Both labels now come from the detectors the chart and the alerts
use. No network.
"""

import numpy as np
import pandas as pd
import pytest

from src.data.models import SetupType
from src.scanner import screener


def frame(closes, opens=None, highs=None, lows=None, volumes=None):
    n = len(closes)
    idx = pd.bdate_range(end="2026-12-23", periods=n, tz="UTC") + pd.Timedelta(hours=5)
    closes = np.asarray(closes, dtype=float)
    opens = closes.copy() if opens is None else np.asarray(opens, dtype=float)
    highs = np.maximum(opens, closes) * 1.002 if highs is None else np.asarray(highs, dtype=float)
    lows = np.minimum(opens, closes) * 0.998 if lows is None else np.asarray(lows, dtype=float)
    volumes = [1_000_000] * n if volumes is None else volumes
    return pd.DataFrame({"open": opens, "high": highs, "low": lows, "close": closes, "volume": volumes}, index=idx)


def flat(n=120, price=50.0):
    return [price] * n


@pytest.fixture
def scan(monkeypatch):
    """Run the real scan on given frames; every stock stays in the results
    whatever its score (the score is not what is tested here)."""
    def run(frames):
        monkeypatch.setattr(screener.client, "get_bars", lambda sym, days=200, **kw: frame(flat()))
        monkeypatch.setattr(screener.client, "get_multi_bars", lambda syms, days=200, **kw: dict(frames))
        monkeypatch.setattr(screener, "compute_momentum_score", lambda df, spy: 50.0)
        rows = screener.scan_universe(list(frames), top_n=50, min_price=1, max_price=10_000, min_volume=1)
        return {r.symbol: set(r.setup_types) for r in rows}

    return run


class TestGapUp:
    def test_a_fall_on_heavy_volume_is_not_a_gap_up(self, scan):
        """The reviewed case: down 8% on three times the volume, opened at yesterday's close."""
        closes = flat()
        closes[-1] = 46.0
        opens = flat()                                           # opened where it closed the day before
        vols = [1_000_000] * 119 + [3_000_000]
        assert SetupType.GAP_UP not in scan({"DOWN": frame(closes, opens=opens, volumes=vols)})["DOWN"]

    def test_a_rise_on_heavy_volume_with_no_gap_is_not_a_gap_up(self, scan):
        closes = flat()
        closes[-1] = 54.0
        vols = [1_000_000] * 119 + [3_000_000]
        assert SetupType.GAP_UP not in scan({"RUN": frame(closes, opens=flat(), volumes=vols)})["RUN"]

    def test_an_open_well_above_the_last_close_on_heavy_volume_is(self, scan):
        closes, opens = flat(), flat()
        opens[-1], closes[-1] = 53.0, 54.0                       # opened 6% up
        vols = [1_000_000] * 119 + [3_000_000]
        assert SetupType.GAP_UP in scan({"GAP": frame(closes, opens=opens, volumes=vols)})["GAP"]

    def test_a_gap_on_ordinary_volume_is_not(self, scan):
        closes, opens = flat(), flat()
        opens[-1], closes[-1] = 53.0, 54.0
        assert SetupType.GAP_UP not in scan({"QUIET": frame(closes, opens=opens)})["QUIET"]


class TestFlatBase:
    def test_a_stock_near_its_high_after_a_run_is_not_a_flat_base(self, scan):
        """Up 20% in its last 20 sessions: at its high, and nothing flat about it."""
        closes = flat(100) + list(np.linspace(58, 70, 20))
        assert SetupType.FLAT_BASE not in scan({"RUN": frame(closes)})["RUN"]

    def test_a_tight_range_near_the_high_is(self, scan):
        closes = list(np.linspace(40, 50, 100)) + [50.0, 50.5, 49.8, 50.2, 50.4] * 4
        assert SetupType.FLAT_BASE in scan({"BASE": frame(closes)})["BASE"]

    def test_a_tight_range_far_under_an_old_high_is_one_too(self, scan):
        """The detector looks at the last 20 sessions: an old high does not matter."""
        closes = [80.0] * 20 + list(np.linspace(80, 50, 80)) + [50.0, 50.5, 49.8, 50.2, 50.4] * 4
        assert SetupType.FLAT_BASE in scan({"BASE": frame(closes)})["BASE"]


class TestTheOtherLabelsAreAsTheyWere:
    def test_labels_come_back_as_setup_types(self, scan):
        got = scan({"FLAT": frame(flat())})
        assert got["FLAT"] <= set(SetupType)

    def test_renamed_and_delisted_companies_in_the_default_list(self):
        """SQ became XYZ, MMC became MRSH, HES was bought and delisted: the
        old tickers returned no bars on every scan."""
        names = screener.get_default_universe()
        assert "XYZ" in names and "MRSH" in names
        assert not {"SQ", "MMC", "HES"} & set(names)
        assert len(names) == len(set(names))
