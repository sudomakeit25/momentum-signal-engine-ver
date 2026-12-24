"""Risk/reward ratio calculator."""

import math


def has_levels(entry, stop, target, is_buy: bool) -> bool:
    """Whether a signal has a stop and a target on the right sides of its
    entry, so "which was touched first" can be asked.

    SELL signals carry 0 for both: they say "get out", they are not short
    plans. Graded as if 0 were a stop, "the high reached the stop" was true
    on the first bar looked at, and every SELL was booked a loss at an exit
    price of 0 (in the Leaderboard and in the signal backtest)."""
    try:
        e, s, tg = float(entry), float(stop), float(target)
    except (TypeError, ValueError):
        return False
    if not all(math.isfinite(x) for x in (e, s, tg)):
        return False
    return 0 < s < e < tg if is_buy else 0 < tg < e < s


def calculate_rr(entry: float, stop_loss: float, target: float) -> float:
    """Calculate risk/reward ratio.

    Args:
        entry: Entry price.
        stop_loss: Stop-loss price.
        target: Target price.

    Returns:
        R:R ratio (e.g. 2.0 means 2:1).
    """
    risk = abs(entry - stop_loss)
    reward = abs(target - entry)
    if risk <= 0:
        return 0.0
    return round(reward / risk, 2)


def rate_setup(rr_ratio: float) -> str:
    """Rate a setup based on its R:R ratio.

    Returns:
        Rating string: "poor", "decent", "good", or "excellent".
    """
    if rr_ratio < 1.5:
        return "poor"
    if rr_ratio < 2.0:
        return "decent"
    if rr_ratio < 3.0:
        return "good"
    return "excellent"


def find_target_for_rr(
    entry: float, stop_loss: float, desired_rr: float = 2.0
) -> float:
    """Calculate the target price needed to achieve a desired R:R.

    Args:
        entry: Entry price.
        stop_loss: Stop-loss price.
        desired_rr: Desired risk/reward ratio.

    Returns:
        Target price.
    """
    risk = abs(entry - stop_loss)
    # below the entry for a short (a stop above the entry)
    return round(entry - risk * desired_rr if stop_loss > entry else entry + risk * desired_rr, 2)
