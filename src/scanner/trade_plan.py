"""An entry, stop and target for every intraday pattern alert.

The alerts used to carry only a price, so the scorecard could only say
whether the stock moved the alert's way, not whether acting on it made
money. Each pattern now gets a plan:

- entry: the live price when the alert goes out (src/data/live_price.py),
  or the pattern's trigger price when there is none;
- stop: where the pattern is proven wrong, the far end of the move. For a
  BUY that is its low: the V's low, the gap's low, or the start of a
  breakout's run (extreme_price is the run's high, so the low is worked
  back from move_pct). For a SELL it is the high: the inverted V's top or
  the start of a breakdown;
- target: REWARD_R times the risk beyond the entry.

The scorecard then records, per alert, which of stop and target was
touched first and the result in multiples of the risk (R): +REWARD_R at
the target, -1 at the stop, otherwise the move at the close over the risk.

No plan is made when the entry is already past the stop or the risk is over
MAX_RISK_PCT of the price. The live price is still kept as the entry, so all
alerts of a kind are scored from the same kind of price. A pattern whose live
price is already past its stop broke before the alert went out: it is scored
but not sent (broken()).
"""

from __future__ import annotations

REWARD_R = 2.0
MAX_RISK_PCT = 15.0


def stop_level(p) -> float | None:
    """The price that proves the pattern wrong."""
    try:
        if p.pattern_type == "breakout":
            return p.extreme_price / (1 + p.move_pct / 100)       # the run's starting low
        if p.pattern_type in ("v_reversal", "v_reversal_wide", "gap_recovery", "inverted_v", "breakdown"):
            return float(p.extreme_price)
    except (TypeError, ZeroDivisionError):
        return None
    return None


def make_plan(p, live: float | None = None) -> dict | None:
    """{"entry", "stop", "target"} for a pattern, or None."""
    entry = live if isinstance(live, (int, float)) and live > 0 else p.trigger_price
    stop = stop_level(p)
    if not entry or not stop or entry <= 0 or stop <= 0:
        return None
    buy = p.action == "BUY"
    risk = entry - stop if buy else stop - entry
    if risk <= 0 or risk / entry * 100 > MAX_RISK_PCT:
        return None
    target = entry + REWARD_R * risk if buy else entry - REWARD_R * risk     # > 0: risk is capped at 15%
    return {"entry": round(entry, 4), "stop": round(stop, 4), "target": round(target, 4)}


def _live(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) and value > 0 else None


def attach(patterns: list, live: dict[str, float]) -> int:
    """Set entry_price (the live price whenever there is one) and, when a plan
    can be made, stop_price and target_price. Returns how many got a plan."""
    planned = 0
    for p in patterns:
        price = _live(live.get(p.symbol))
        if price is not None:
            p.entry_price = round(price, 4)
        plan = make_plan(p, price)
        if plan:
            p.entry_price, p.stop_price, p.target_price = plan["entry"], plan["stop"], plan["target"]
            planned += 1
    return planned


def broken(p) -> bool:
    """True when the live entry is already at or past the pattern's stop: a BUY
    under its low or a SELL over its high before the alert went out."""
    stop = stop_level(p)
    entry = p.entry_price
    if stop is None or entry is None:
        return False
    return entry <= stop if p.action == "BUY" else entry >= stop


def split_broken(patterns: list) -> tuple[list, list]:
    """(to send, broke before sending)."""
    keep, gone = [], []
    for p in patterns:
        (gone if broken(p) else keep).append(p)
    return keep, gone
