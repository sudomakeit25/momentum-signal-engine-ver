"""Support and resistance (src/signals/support_resistance.py): nearest the
price first, and a side with no twice-touched level gets the nearest swing."""

import json
from pathlib import Path

import numpy as np
import pandas as pd

from src.signals import support_resistance as sr

FIXTURE = Path(__file__).parent / "fixtures" / "sndk_daily_2026-12-18.json"


def flat(close=100.0, n=60):
    idx = pd.bdate_range("2026-06-01", periods=n, tz="UTC")
    c = np.full(n, close)
    return pd.DataFrame({"open": c, "high": c * 1.001, "low": c * 0.999, "close": c, "volume": 1e6}, index=idx)


def pivots(prices):
    return [{"index": 10 + i, "price": p, "timestamp": None} for i, p in enumerate(prices)]


def with_pivots(monkeypatch, highs, lows):
    monkeypatch.setattr(sr, "find_pivot_highs", lambda df, window=5: pivots(highs))
    monkeypatch.setattr(sr, "find_pivot_lows", lambda df, window=5: pivots(lows))


def test_nearest_first_on_both_sides_not_strongest(monkeypatch):
    # the far levels have more touches (stronger), the near ones fewer
    with_pivots(monkeypatch, highs=[110.0, 110.4, 150.0, 150.2, 150.4, 150.6], lows=[90.0, 90.3, 70.0, 70.2, 70.4, 70.6])
    out = sr.detect_support_resistance(flat())
    assert [round(x["price"]) for x in out["support"]] == [90, 70]
    assert [round(x["price"]) for x in out["resistance"]] == [110, 150]
    assert out["resistance"][1]["touches"] > out["resistance"][0]["touches"]          # stronger, but further away
    assert all(x["level_type"] == "support" for x in out["support"])


def test_the_nearest_five(monkeypatch):
    highs = [p for k in range(7) for p in (110.0 + 10 * k, 110.2 + 10 * k)]           # 110, 120, ... 170: 7 levels
    with_pivots(monkeypatch, highs=highs, lows=[])
    out = sr.detect_support_resistance(flat())
    assert [round(x["price"]) for x in out["resistance"]] == [110, 120, 130, 140, 150]


def test_a_side_with_no_twice_touched_level_gets_the_nearest_swing(monkeypatch):
    with_pivots(monkeypatch, highs=[110.0, 110.3], lows=[80.0, 60.0, 120.0])
    out = sr.detect_support_resistance(flat())
    (s,) = out["support"]
    assert s["price"] == 80.0 and s["touches"] == 1 and s["level_type"] == "support"
    assert s["zone_bottom"] < 80.0 < s["zone_top"] and s["strength"] >= 0
    with_pivots(monkeypatch, highs=[130.0, 115.0, 90.0], lows=[90.0, 90.2])
    out = sr.detect_support_resistance(flat())
    assert [(x["price"], x["touches"]) for x in out["resistance"]] == [(115.0, 1)]


def test_no_fallback_when_a_real_level_exists_and_none_without_a_swing(monkeypatch):
    with_pivots(monkeypatch, highs=[110.0, 110.3, 105.0], lows=[90.0, 90.3, 95.0])
    out = sr.detect_support_resistance(flat())
    assert [x["touches"] for x in out["support"]] == [2] and [x["touches"] for x in out["resistance"]] == [2]
    with_pivots(monkeypatch, highs=[90.0], lows=[110.0])          # no swing on the right side of the price
    out = sr.detect_support_resistance(flat())
    assert out["support"] == [] and out["resistance"] == []


def test_sndk_key_levels():
    bars = json.loads(FIXTURE.read_text())
    df = pd.DataFrame([{k: b[k] for k in ("open", "high", "low", "close", "volume")} for b in bars],
                      index=pd.to_datetime([b["timestamp"] for b in bars]))
    out = sr.detect_support_resistance(df)
    assert [(x["price"], x["touches"]) for x in out["support"]] == [(67.02, 1)]             # the Nov 25 low
    assert [x["price"] for x in out["resistance"]] == [103.49, 179.44, 224.2]
    from src.api.routes import _compute_technical_analysis
    summary = _compute_technical_analysis(df).trend_summary
    assert "Key support at $67.02." in summary and "Key resistance at $103.49." in summary
