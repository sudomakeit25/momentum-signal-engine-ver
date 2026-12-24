"""Signal Leaderboard - tracks real-time signal accuracy.

Records every generated signal with entry/target/stop, then checks
outcomes after a configurable window. Provides public stats on
signal accuracy by setup type, time period, and symbol.
"""

import logging
from datetime import datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd

from src.data import client as alpaca_client
from src.risk.rr_calculator import has_levels
from src.data.redis_store import (
    get_leaderboard_signals,
    record_signal,
    update_leaderboard_signals,
)

logger = logging.getLogger("mse.leaderboard")

ET = ZoneInfo("America/New_York")
RECENT = 20     # signals listed on the page, newest first
SESSION_OPEN = dtime(9, 30)
GRADED = ("win", "loss")        # the outcomes the win rates count; "expired" is neither


def bars_after(df: pd.DataFrame, recorded_dt: datetime) -> pd.DataFrame:
    """The daily bars of the sessions that came after the signal (New York).

    Every bar fetched used to be tested, and the fetch reaches back several
    days before the signal: a BUY at 110 with a stop at 106 that never traded
    under 109 afterwards was stored "loss at 106" from an earlier session's
    low.

    * A signal made before the open (the first scans of the day run from
      06:00): that day's whole session comes after it, so its bar counts.
    * A signal made during or after the session: its own day's bar is left
      out. Its range is the whole day, some or all of it from before the
      signal."""
    if recorded_dt.tzinfo is None:
        recorded_dt = recorded_dt.replace(tzinfo=timezone.utc)
    when = recorded_dt.astimezone(ET)
    days = pd.to_datetime(df.index).date
    # (a scan stamped at the bell still works from bars made before it)
    return df[days >= when.date()] if when.time() <= SESSION_OPEN else df[days > when.date()]


def track_signals(signals: list) -> int:
    """Record new signals for leaderboard tracking.

    Called from the background refresh loop after signal generation.
    Returns number of signals recorded.
    """
    count = 0
    now = datetime.now(timezone.utc).isoformat()

    for s in signals:
        data = {
            "symbol": s.symbol,
            "action": s.action.value,
            "setup_type": s.setup_type.value if hasattr(s.setup_type, 'value') else str(s.setup_type),
            "entry": s.entry,
            "target": s.target,
            "stop_loss": s.stop_loss,
            "confidence": s.confidence,
            "recorded_at": now,
            "outcome": None,  # pending
            "exit_price": None,
            "resolved_at": None,
        }
        if record_signal(data):
            count += 1

    return count


def check_outcomes(lookback_days: int = 10) -> int:
    """Check outcomes for pending signals.

    Fetches current prices and checks if target or stop was hit.
    Returns number of signals resolved.
    """
    signals = get_leaderboard_signals()
    if not signals:
        return 0

    pending = [s for s in signals if s.get("outcome") is None]
    if not pending:
        return 0

    resolved = 0
    now = datetime.now(timezone.utc)

    for s in pending:
        recorded = s.get("recorded_at", "")
        if not recorded:
            continue

        try:
            recorded_dt = datetime.fromisoformat(recorded.replace("Z", "+00:00"))
        except (ValueError, TypeError):
            continue

        days_elapsed = (now - recorded_dt).days
        if days_elapsed < 1:
            continue  # too early to check

        symbol = s.get("symbol", "")
        if not symbol:
            continue

        try:
            df = alpaca_client.get_bars(symbol, days=days_elapsed + 5)
            if df is None or df.empty:
                continue

            entry = s["entry"]
            target = s["target"]
            stop = s["stop_loss"]
            is_buy = s["action"] == "BUY"

            # Only the sessions that came after the signal (bars_after).
            after = bars_after(df, recorded_dt)
            if after.empty:
                if days_elapsed < lookback_days:
                    continue    # no session since: nothing to judge yet
                # Ten days on and still no session after it: the stock
                # stopped trading. It is closed as "expired" on the last price
                # there is, or it would stay pending (and be priced on every
                # view) for good. That bar is not after the signal, so it is
                # not tested against the stop and target, and it is neither a
                # win nor a loss.
                s["outcome"] = "expired"
                s["exit_price"] = float(df["close"].iloc[-1])
                s["resolved_at"] = now.isoformat()
                resolved += 1
                continue

            outcome = None
            exit_price = None

            # Target or stop, whichever a later bar reaches first: only for a
            # signal that has both (has_levels).
            if has_levels(entry, stop, target, is_buy):
                for _, bar in after.iterrows():
                    high = bar["high"]
                    low = bar["low"]

                    if is_buy:
                        if high >= target:
                            outcome = "win"
                            exit_price = target
                            break
                        if low <= stop:
                            outcome = "loss"
                            exit_price = stop
                            break
                    else:
                        if low <= target:
                            outcome = "win"
                            exit_price = target
                            break
                        if high >= stop:
                            outcome = "loss"
                            exit_price = stop
                            break

            if outcome is None and days_elapsed >= lookback_days:
                # Expired (or a signal with no levels): by where the price is now.
                last_close = after["close"].iloc[-1]
                if last_close == entry:
                    outcome = "expired"             # went nowhere: neither
                elif is_buy:
                    outcome = "win" if last_close > entry else "loss"
                else:
                    outcome = "win" if last_close < entry else "loss"
                exit_price = float(last_close)

            if outcome:
                s["outcome"] = outcome
                s["exit_price"] = exit_price
                s["resolved_at"] = now.isoformat()
                resolved += 1

        except Exception as e:
            logger.debug("Outcome check failed for %s: %s", symbol, e)
            continue

    if resolved > 0:
        update_leaderboard_signals(signals)
        logger.info("Leaderboard: resolved %d signal outcomes", resolved)

    return resolved


def _enrich_pending(pending: list[dict]) -> None:
    """Add current price and unrealized P&L to pending signals."""
    symbols = list({s.get("symbol", "") for s in pending if s.get("symbol")})
    prices = {}
    for sym in symbols:
        try:
            df = alpaca_client.get_bars(sym, days=5)
            if df is not None and not df.empty:
                prices[sym] = float(df["close"].iloc[-1])
        except Exception:
            pass

    for s in pending:
        sym = s.get("symbol", "")
        entry = s.get("entry", 0)
        current = prices.get(sym)
        if current and entry:
            s["current_price"] = round(current, 2)
            if s.get("action") == "BUY":
                s["unrealized_pnl_pct"] = round((current - entry) / entry * 100, 2)
            else:
                s["unrealized_pnl_pct"] = round((entry - current) / entry * 100, 2)
        else:
            s["current_price"] = None
            s["unrealized_pnl_pct"] = None


def compute_leaderboard() -> dict:
    """Compute leaderboard stats from tracked signals."""
    signals = get_leaderboard_signals()
    if not signals:
        return {"total_tracked": 0, "resolved": 0, "pending": 0, "stats": {}, "by_setup": {}, "recent": []}

    # Wins and losses. An "expired" signal (the stock stopped trading, or the
    # price ended where it began) is neither: it is counted apart.
    resolved = [s for s in signals if s.get("outcome") in GRADED]
    expired = [s for s in signals if s.get("outcome") is not None and s.get("outcome") not in GRADED]
    pending = [s for s in signals if s.get("outcome") is None]

    # The page lists the newest signals of either kind. It used to get only
    # resolved ones once any existed, so its Current, P&L and PENDING columns
    # never showed anything. Only the listed pending ones are priced: pricing
    # every pending signal was a bar request per symbol on each view.
    recent = list(reversed(signals[-RECENT:]))
    _enrich_pending([s for s in recent if s.get("outcome") is None])

    if not resolved:
        return {
            "total_tracked": len(signals),
            "resolved": 0,
            "pending": len(pending),
            "expired": len(expired),
            "stats": {},
            "by_setup": {},
            "recent": recent,
        }

    wins = [s for s in resolved if s["outcome"] == "win"]
    losses = [s for s in resolved if s["outcome"] == "loss"]

    win_rate = len(wins) / len(resolved) * 100 if resolved else 0

    # By setup type
    by_setup = {}
    for s in resolved:
        st = s.get("setup_type", "unknown")
        if st not in by_setup:
            by_setup[st] = {"total": 0, "wins": 0}
        by_setup[st]["total"] += 1
        if s["outcome"] == "win":
            by_setup[st]["wins"] += 1

    for st in by_setup:
        d = by_setup[st]
        d["win_rate"] = round(d["wins"] / d["total"] * 100, 1) if d["total"] else 0

    # By time period (last 7d, 30d, all)
    now = datetime.now(timezone.utc)
    periods = {}
    for label, days in [("7d", 7), ("30d", 30), ("all", 9999)]:
        cutoff = (now - timedelta(days=days)).isoformat() if days < 9999 else ""
        period_signals = [
            s for s in resolved
            if not cutoff or s.get("recorded_at", "") >= cutoff
        ]
        p_wins = [s for s in period_signals if s["outcome"] == "win"]
        periods[label] = {
            "total": len(period_signals),
            "wins": len(p_wins),
            "win_rate": round(len(p_wins) / len(period_signals) * 100, 1) if period_signals else 0,
        }

    # Weekly performance over time (for charting)
    weekly_performance = _compute_weekly_performance(resolved)

    return {
        "total_tracked": len(signals),
        "resolved": len(resolved),
        "pending": len(pending),
        "expired": len(expired),
        "stats": {
            "win_rate": round(win_rate, 1),
            "total_wins": len(wins),
            "total_losses": len(losses),
            "periods": periods,
        },
        "by_setup": by_setup,
        "weekly_performance": weekly_performance,
        "recent": recent,
    }


def _compute_weekly_performance(resolved: list[dict]) -> list[dict]:
    """Compute win rate by week for time-series charting."""
    if not resolved:
        return []

    # Group by week
    weeks: dict[str, dict] = {}
    for s in resolved:
        recorded = s.get("recorded_at", "")
        if not recorded:
            continue
        try:
            dt = datetime.fromisoformat(recorded.replace("Z", "+00:00"))
            week_key = dt.strftime("%Y-W%W")
            week_start = (dt - timedelta(days=dt.weekday())).strftime("%Y-%m-%d")
        except (ValueError, TypeError):
            continue

        if week_key not in weeks:
            weeks[week_key] = {"week": week_start, "total": 0, "wins": 0}
        weeks[week_key]["total"] += 1
        if s["outcome"] == "win":
            weeks[week_key]["wins"] += 1

    result = []
    for week_key in sorted(weeks.keys()):
        w = weeks[week_key]
        w["win_rate"] = round(w["wins"] / w["total"] * 100, 1) if w["total"] else 0
        result.append(w)

    return result
