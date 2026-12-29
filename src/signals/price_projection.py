"""Price levels for the chart: where the price may meet resistance or find
support, and pattern targets once a pattern is confirmed.

Each level says what it is ("kind": target, resistance or support) and why.
There are no odds or day counts: the old ones were fixed numbers (65% for a
Fibonacci level, 30% plus 10% a touch for a trendline, "10 days" for ten bars
ahead) that nothing had ever measured.

- Fibonacci retracements of the latest big swing: after a fall, possible
  resistance on a bounce; after a rise, possible support on a pullback.
  Extensions beyond the swing are targets if the move continues.
- Trendlines still holding (src/signals/trendlines.py drops broken ones):
  an uptrend line is support where it is now, a downtrend line resistance.
  A line is not a target: SNDK's broken uptrend lines were shown as $191 and
  $228 targets with the price at $92 (2026-12-18).
- A line broken in the last few bars: a downtrend line broken upward often
  turns into support, an uptrend line broken downward into resistance.
- Chart patterns (src/signals/chart_patterns.py): a target only once the
  price has closed beyond the pattern's breakout level; before that the
  breakout level itself, as the level to watch.
"""

import numpy as np
import pandas as pd

from src.signals.support_resistance import find_pivot_highs, find_pivot_lows

MAX_LEVELS = 8                 # the nearest levels to the price
MAX_RATIO = 2.0                # only levels between half and double the price: SNDK's 127.2% extension
                               # of a 77% fall was $5.20, another 94% down
DEDUP_TOLERANCE = 0.01         # levels within 1% of one already kept are left out
FIB_RETRACEMENTS = ((0.236, "23.6%"), (0.382, "38.2%"), (0.500, "50.0%"), (0.618, "61.8%"))
FIB_EXTENSIONS = ((1.272, "127.2%"), (1.618, "161.8%"))


def _level(price: float, kind: str, label: str, reason: str, bullish: bool | None = None) -> dict:
    """kind: "target" (bullish says which way), "resistance" or "support"."""
    up = (kind == "support") if kind != "target" else bool(bullish)
    return {"price": round(float(price), 2), "kind": kind, "label": label, "reason": reason,
            "projection_type": "bullish" if up else "bearish",
            "confidence": None, "estimated_days": None}


def fibonacci_levels(df: pd.DataFrame) -> list[dict]:
    """Fibonacci retracement and extension levels of the biggest swing in
    the data (the highest pivot high and the lowest pivot low)."""
    if len(df) < 30:
        return []
    pivots_high = find_pivot_highs(df, window=5)
    pivots_low = find_pivot_lows(df, window=5)
    if not pivots_high or not pivots_low:
        return []
    high = max(pivots_high, key=lambda p: p["price"])
    low = min(pivots_low, key=lambda p: p["price"])
    swing = high["price"] - low["price"]
    if swing <= 0:
        return []
    last_close = float(df["close"].iloc[-1])
    hi, lo = high["price"], low["price"]
    out = []
    if high["index"] > low["index"]:
        # a rise: retracements below the price are possible support on a pullback
        for ratio, pct in FIB_RETRACEMENTS:
            price = hi - swing * ratio
            if price < last_close:
                out.append(_level(price, "support", f"Fib {pct}",
                                  f"Fib {pct} retracement of the ${lo:.2f} to ${hi:.2f} rise: possible support on a pullback"))
        for ratio, pct in FIB_EXTENSIONS:
            price = lo + swing * ratio
            if price > last_close:
                out.append(_level(price, "target", f"Fib {pct} ext.",
                                  f"Fib {pct} extension of the ${lo:.2f} to ${hi:.2f} rise: a target if the rise continues",
                                  bullish=True))
    else:
        # a fall: retracements above the price are possible resistance on a bounce
        for ratio, pct in FIB_RETRACEMENTS:
            price = lo + swing * ratio
            if price > last_close:
                out.append(_level(price, "resistance", f"Fib {pct}",
                                  f"Fib {pct} retracement of the ${hi:.2f} to ${lo:.2f} fall: possible resistance on a bounce"))
        for ratio, pct in FIB_EXTENSIONS:
            price = hi - swing * ratio
            if 0 < price < last_close:
                out.append(_level(price, "target", f"Fib {pct} ext.",
                                  f"Fib {pct} extension of the ${hi:.2f} to ${lo:.2f} fall: a target if the fall continues",
                                  bullish=False))
    return out


def project_price_zones(
    df: pd.DataFrame,
    patterns: list[dict],
    trendline_analysis: dict,
) -> list[dict]:
    """All levels, nearest the price first, at most MAX_LEVELS. Each is
    {price, kind, label, reason, projection_type, confidence: None,
    estimated_days: None}."""
    from src.signals.trendlines import allowance, line_value
    last_close = float(df["close"].iloc[-1])
    last_idx = len(df) - 1
    confirmed_targets, breaks, watch, lines = [], [], [], []

    # 1. Chart patterns: a target once confirmed, else the level that would confirm it
    for p in patterns:
        name = p["pattern_type"].replace("_", " ").title()
        bull = p.get("bias") == "bullish"
        trigger, target = p.get("trigger_price"), p.get("target_price")
        if p.get("confirmed") and target and not p.get("target_reached"):
            confirmed_targets.append(_level(
                target, "target", f"{name} target",
                f"{name} target: confirmed, it closed {'above' if bull else 'below'} ${trigger:.2f}", bullish=bull))
        elif p.get("confirmed") is False and trigger:
            then = f"; target then ${target:.2f}" if target else ""
            watch.append(_level(
                trigger, "resistance" if bull else "support", f"{name} (unconfirmed)",
                f"{name}, not confirmed: a close {'above' if bull else 'below'} ${trigger:.2f} would confirm it{then}"))

    # 2. Lines broken in the last few bars: the other side of the line now
    for b in trendline_analysis.get("recent_breaks", []):
        when = pd.Timestamp(b["broken_time"]).strftime("%b %-d")
        if b["trend_type"] == "downtrend":
            breaks.append(_level(b["value_now"], "support", "Broken downtrend line",
                                 f"Broke above a {b['touches']}-touch downtrend line on {when}; "
                                 f"the line, now ${b['value_now']:.2f}, often turns into support"))
        else:
            breaks.append(_level(b["value_now"], "resistance", "Broken uptrend line",
                                 f"Broke below a {b['touches']}-touch uptrend line on {when}; "
                                 f"the line, now ${b['value_now']:.2f}, often turns into resistance"))

    # 3. Trendlines still holding, where they are now (not a target). A line
    # counts as broken only some way through (see `allowance`), so one can sit
    # just on the other side of the close: it is being tested, and its kind
    # follows the side it is on.
    far = f"{allowance(df) * 100:.1f}".removesuffix(".0") + "%"
    for line in trendline_analysis.get("uptrends", []):
        value = line_value(line, last_idx)
        if value <= 0:
            continue
        if value <= last_close:
            lines.append(_level(value, "support", "Uptrend line",
                                f"Uptrend line ({line['touches']} touches), now ${value:.2f}: support while it holds"))
        else:
            lines.append(_level(value, "resistance", "Uptrend line (tested)",
                                f"Uptrend line ({line['touches']} touches), now ${value:.2f}, being tested: the close is "
                                f"just below it, and a close {far} below it breaks it"))
    for line in trendline_analysis.get("downtrends", []):
        value = line_value(line, last_idx)
        if value <= 0:
            continue
        if value >= last_close:
            lines.append(_level(value, "resistance", "Downtrend line",
                                f"Downtrend line ({line['touches']} touches), now ${value:.2f}: resistance while it holds"))
        else:
            lines.append(_level(value, "support", "Downtrend line (tested)",
                                f"Downtrend line ({line['touches']} touches), now ${value:.2f}, being tested: the close is "
                                f"just above it, and a close {far} above it breaks it"))

    # 4. Fibonacci levels
    fibs = fibonacci_levels(df)

    # In this order a level near one already kept is left out, then nearest the price first
    kept = _deduplicate_projections(confirmed_targets + breaks + watch + lines + fibs)
    kept = [p for p in kept if last_close / MAX_RATIO <= p["price"] <= last_close * MAX_RATIO]
    kept.sort(key=lambda p: abs(p["price"] - last_close))
    return kept[:MAX_LEVELS]


def _deduplicate_projections(
    projections: list[dict], tolerance: float = DEDUP_TOLERANCE
) -> list[dict]:
    """Leave out levels within `tolerance` of one kept earlier in the list."""
    kept: list[dict] = []
    for proj in projections:
        if proj["price"] <= 0:
            continue
        if any(abs(proj["price"] - k["price"]) / k["price"] < tolerance for k in kept):
            continue
        kept.append(proj)
    return kept
