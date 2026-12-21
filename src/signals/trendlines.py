"""Trendline detection and projection using swing point analysis."""

from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from src.signals.support_resistance import find_pivot_highs, find_pivot_lows

BREAK_TOLERANCE = 0.03        # a close this far through a line after its last touch breaks it
RECENT_BREAK_BARS = 10        # a break this many bars back or fewer is still news


def _candidates(df: pd.DataFrame, trend: str, min_touches: int = 2, tolerance: float = 0.015) -> list[dict]:
    """Every line through two pivots (rising lows for an uptrend, falling
    highs for a downtrend) that touches at least `min_touches` pivots, with
    "last_touch_idx" (the latest pivot on the line) and "broken_idx"."""
    up = trend == "uptrend"
    pivots = find_pivot_lows(df, window=5) if up else find_pivot_highs(df, window=5)
    if len(pivots) < 2:
        return []
    lines = []
    n = len(pivots)
    for i in range(n - 1):
        for j in range(i + 1, min(i + 8, n)):  # limit combos for performance
            p1, p2 = pivots[i], pivots[j]
            # rising lows for an uptrend, falling highs for a downtrend
            if (p2["price"] <= p1["price"]) if up else (p2["price"] >= p1["price"]):
                continue
            dx = p2["index"] - p1["index"]
            if dx == 0:
                continue
            slope = (p2["price"] - p1["price"]) / dx
            intercept = p1["price"] - slope * p1["index"]
            touches, last_touch = 0, p2["index"]
            for pivot in pivots:
                expected = slope * pivot["index"] + intercept
                if expected > 0 and abs(pivot["price"] - expected) / expected <= tolerance:
                    touches += 1
                    last_touch = max(last_touch, pivot["index"])
            if touches >= min_touches:
                line = {
                    "start_idx": p1["index"], "end_idx": p2["index"],
                    "start_price": p1["price"], "end_price": p2["price"],
                    "start_time": p1["timestamp"], "end_time": p2["timestamp"],
                    "slope": slope, "intercept": intercept, "touches": touches,
                    "trend_type": trend, "last_touch_idx": last_touch,
                }
                line["broken_idx"] = broken_at(line, df)
                lines.append(line)
    return lines


def detect_uptrend_lines(
    df: pd.DataFrame, min_touches: int = 2, tolerance: float = 0.015, drop_broken: bool = True
) -> list[dict]:
    """Detect uptrend lines connecting higher lows.

    Returns list of trendline dicts with start/end points, slope, touch count
    and "broken_idx" (the first bar that closed BREAK_TOLERANCE through the
    line after its last touch, or None). Broken lines are left out unless
    `drop_broken` is False: SNDK fell through its July to September uptrend
    lines in October 2026 and they were still drawn, 50% to 60% above the price.
    """
    return _keep(_candidates(df, "uptrend", min_touches, tolerance), drop_broken)


def detect_downtrend_lines(
    df: pd.DataFrame, min_touches: int = 2, tolerance: float = 0.015, drop_broken: bool = True
) -> list[dict]:
    """Detect downtrend lines connecting lower highs. Like detect_uptrend_lines,
    broken lines (a close BREAK_TOLERANCE above the line) are left out unless
    `drop_broken` is False."""
    return _keep(_candidates(df, "downtrend", min_touches, tolerance), drop_broken)


def _deduplicate_lines(lines: list[dict], slope_tol: float = 0.3) -> list[dict]:
    """Remove similar trendlines, keeping ones with most touches."""
    if not lines:
        return []
    kept = [lines[0]]
    for line in lines[1:]:
        is_dup = False
        for existing in kept:
            if existing["slope"] == 0:
                continue
            slope_ratio = abs(line["slope"] / existing["slope"]) if existing["slope"] != 0 else 999
            if abs(1 - slope_ratio) < slope_tol:
                # Check if intercepts are close too
                price_diff = abs(line["intercept"] - existing["intercept"])
                avg_price = abs(existing["intercept"]) or 1
                if price_diff / avg_price < 0.05:
                    is_dup = True
                    break
        if not is_dup:
            kept.append(line)
    return kept


def broken_at(line: dict, df: pd.DataFrame, tolerance: float | None = None) -> int | None:
    """The first bar after the line's last touch (the latest pivot on it,
    "last_touch_idx", else its second anchor) that closed more than
    `tolerance` through it (below an uptrend line, above a downtrend line);
    None while it holds. A dip that the line was touched again after does
    not count. A downtrend line that falls to zero or below is broken there
    by any positive close."""
    tolerance = BREAK_TOLERANCE if tolerance is None else tolerance
    closes = df["close"].to_numpy(dtype=float)
    up = line["trend_type"] == "uptrend"
    for i in range(int(line.get("last_touch_idx", line["end_idx"])) + 1, len(closes)):
        value = line["slope"] * i + line["intercept"]
        if (closes[i] < value * (1 - tolerance)) if up else (closes[i] > value * (1 + tolerance)):
            return i
    return None


def line_value(line: dict, idx: int) -> float:
    return float(line["slope"] * idx + line["intercept"])


def _keep(lines: list[dict], drop_broken: bool) -> list[dict]:
    """Without the broken ones (unless asked), the most-touched three, near
    duplicates removed."""
    if drop_broken:
        lines = [line for line in lines if line["broken_idx"] is None]
    lines.sort(key=lambda x: x["touches"], reverse=True)
    return _deduplicate_lines(lines)[:3]


def recent_breaks(df: pd.DataFrame, within: int | None = None, candidates: tuple | None = None) -> list[dict]:
    """Lines (3 touches or more) the price broke through in the last `within`
    bars and is still beyond: at most one each way, the most touched, from
    every candidate line (not only the three kept for the chart). A downtrend
    line broken upward often turns into support, an uptrend line broken
    downward into resistance; a break the price has gone back across failed
    and is left out. `candidates` is (downtrend lines, uptrend lines) when
    the caller has them."""
    within = RECENT_BREAK_BARS if within is None else within
    last = len(df) - 1
    close = float(df["close"].iloc[-1])
    if candidates is None:
        candidates = (_candidates(df, "downtrend"), _candidates(df, "uptrend"))
    out = []
    for lines in candidates:
        fresh = [line for line in lines if line["broken_idx"] is not None and line["touches"] >= 3
                 and last - line["broken_idx"] <= within and line_value(line, last) > 0
                 # still beyond the line: above a broken downtrend line, below a broken uptrend line
                 and ((close > line_value(line, last)) if line["trend_type"] == "downtrend"
                      else (close < line_value(line, last)))]
        if fresh:
            best = max(fresh, key=lambda x: (x["touches"], x["broken_idx"]))
            out.append({**best, "broken_time": df.index[best["broken_idx"]], "value_now": round(line_value(best, last), 2)})
    return out


def project_trendline(
    line: dict, df: pd.DataFrame, periods_ahead: int = 10
) -> list[dict]:
    """Project a trendline forward N periods.

    Returns list of {time, price} points for the projection.
    """
    last_idx = len(df) - 1
    slope = line["slope"]
    intercept = line["intercept"]

    # Estimate time step from the last few bars
    if hasattr(df.index[-1], "to_pydatetime"):
        last_time = df.index[-1].to_pydatetime()
    else:
        last_time = pd.Timestamp(df.index[-1]).to_pydatetime()

    if len(df) > 1:
        if hasattr(df.index[-2], "to_pydatetime"):
            prev_time = df.index[-2].to_pydatetime()
        else:
            prev_time = pd.Timestamp(df.index[-2]).to_pydatetime()
        time_step = last_time - prev_time
    else:
        time_step = timedelta(days=1)

    projection = []
    for step in range(1, periods_ahead + 1):
        idx = last_idx + step
        price = slope * idx + intercept
        if price <= 0:
            break
        proj_time = last_time + time_step * step
        projection.append({
            "time": proj_time.isoformat(),
            "price": round(float(price), 2),
        })

    return projection


def analyze_trendlines(df: pd.DataFrame) -> dict:
    """Main function: detect all trendlines and determine dominant trend.

    Returns dict with uptrends, downtrends, and dominant_trend.
    """
    if len(df) < 30:
        return {"uptrends": [], "downtrends": [], "dominant_trend": "neutral"}

    up_all, down_all = _candidates(df, "uptrend"), _candidates(df, "downtrend")
    uptrends = _keep(list(up_all), drop_broken=True)
    downtrends = _keep(list(down_all), drop_broken=True)

    # Add projections
    for line in uptrends:
        line["projection"] = project_trendline(line, df, 10)
    for line in downtrends:
        line["projection"] = project_trendline(line, df, 10)

    # Determine dominant trend based on recent price action
    # Check which trendlines extend through the most recent bars
    last_idx = len(df) - 1
    recent_up_touches = sum(
        1 for line in uptrends if line["end_idx"] > last_idx - 20
    )
    recent_down_touches = sum(
        1 for line in downtrends if line["end_idx"] > last_idx - 20
    )

    if recent_up_touches > recent_down_touches:
        dominant = "bullish"
    elif recent_down_touches > recent_up_touches:
        dominant = "bearish"
    else:
        dominant = "neutral"

    return {
        "uptrends": uptrends,
        "downtrends": downtrends,
        "dominant_trend": dominant,
        "recent_breaks": recent_breaks(df, candidates=(down_all, up_all)),
    }
