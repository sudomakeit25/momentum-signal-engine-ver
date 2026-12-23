"""Per-stock chop score: is the tape right now orderly or choppy?

Over the last WINDOW five-minute bars of the regular session (60 minutes):

- efficiency: net move across the window (from the close before it, or the
  session's open) to its last close, divided by the total path the closes
  travelled. 1 is a straight line,
  near 0 is back-and-forth going nowhere (Kaufman's efficiency ratio).
- vwap_crosses: how many times the close switched sides of the session VWAP.
- spike: the window's largest bar range against the window's median bar
  range; a vertical one-bar spike shows up as a large ratio.

`chop_frame` computes these for every bar of a session (so a replay and the
live check share one code path); `chop_now` returns the latest values plus
the score and the Choppy flag.

Score and flag, chosen with scripts/chop_replay.py on 13,332 breakouts of
the prior 60 minutes' high or low (166 stocks, 20 sessions to 2026-11-30):
only efficiency separated breakouts that failed within 30 minutes. The
least efficient tenth (efficiency 0.15 or less) failed 70.7% of the time
against 61.3% for the rest; the most efficient (0.7 or more) 56.6%. Nearly
all of that is from stocks over $10: under $10 there were only 305
breakouts and the 27 flagged ones failed less often (56% against 62%), too
few to judge, so the Scorecard's Choppy split is the check there. VWAP
crosses made no difference (60-63% whatever the count), and a large spike
bar went with fewer failures (47% against 62%), so neither is part of the
flag; both are still reported. The score is 100 x (1 - efficiency), and a
tape is Choppy at 85 or more (efficiency 0.15 or less).

Describes the tape; it does not forecast the next move.
"""

from __future__ import annotations

import math
from datetime import datetime, time as dtime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

ET = ZoneInfo("America/New_York")
WINDOW = 12              # five-minute bars: the last 60 minutes
MIN_BARS = 6             # at least 30 minutes of session before a score is given
SESSION_OPEN, SESSION_CLOSE = dtime(9, 30), dtime(16, 0)

CHOPPY_MAX_EFFICIENCY = 0.15   # see the module docstring for why


def session_frame(bars: pd.DataFrame | None, day=None) -> pd.DataFrame:
    """One day's regular-session bars, oldest first, duplicates and bad rows
    dropped. `day` defaults to the latest day present."""
    if bars is None or len(bars) == 0:
        return pd.DataFrame()
    need = {"open", "high", "low", "close"}
    if not need <= set(bars.columns):
        return pd.DataFrame()
    df = bars.copy()
    idx = pd.to_datetime(df.index)
    idx = idx.tz_localize("UTC") if idx.tz is None else idx
    df.index = idx.tz_convert(ET)
    df = df[~df.index.duplicated(keep="last")].sort_index()
    for col in ("open", "high", "low", "close"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    if "volume" not in df.columns:
        df["volume"] = 0.0
    df["volume"] = pd.to_numeric(df["volume"], errors="coerce").fillna(0.0).clip(lower=0)
    df = df.dropna(subset=["open", "high", "low", "close"])
    df = df[(df["close"] > 0) & (df["high"] >= df["low"])]
    if df.empty:
        return df
    t = df.index.time
    df = df[(t >= SESSION_OPEN) & (t < SESSION_CLOSE)]
    if df.empty:
        return df
    day = day or df.index[-1].date()
    df = df[df.index.date == day]
    from src.data import sessions
    close = sessions.close_of(day)
    if close is not None and close < SESSION_CLOSE:      # a half-day: nothing after its 13:00 close
        df = df[df.index.time < close]
    return df


def chop_frame(session: pd.DataFrame, window: int = WINDOW, min_bars: int = MIN_BARS) -> pd.DataFrame:
    """Efficiency, VWAP crosses and spike ratio for every bar of one
    session, each using only that bar and the ones before it."""
    n = len(session)
    out = pd.DataFrame(index=session.index, columns=["efficiency", "vwap_crosses", "spike"], dtype=float)
    if n == 0:
        return out
    o = session["open"].to_numpy(float)
    h = session["high"].to_numpy(float)
    lo = session["low"].to_numpy(float)
    c = session["close"].to_numpy(float)
    v = session["volume"].to_numpy(float)

    step = np.abs(np.diff(c, prepend=np.nan))
    step[0] = abs(c[0] - o[0])
    start = np.maximum(np.arange(n) - window + 1, 0)
    csum = np.cumsum(step)
    path = csum - np.where(start > 0, csum[start - 1], 0.0)
    # net move from the same point the path starts from: the first bar's open
    # for a window starting at the open, otherwise the close just before the
    # window (so efficiency can never exceed 1, even across gaps between bars)
    base = np.where(start > 0, c[np.maximum(start - 1, 0)], o[0])
    net = np.abs(c - base)
    with np.errstate(divide="ignore", invalid="ignore"):
        eff = np.where(path > 0, net / path, np.nan)

    tp = (h + lo + c) / 3
    cum_v = np.cumsum(v)
    with np.errstate(divide="ignore", invalid="ignore"):
        vwap = np.where(cum_v > 0, np.cumsum(tp * v) / cum_v, np.cumsum(c) / np.arange(1, n + 1))
    side = np.sign(c - vwap)
    flips = np.zeros(n)
    prev = 0.0
    for i in range(n):                          # sides of zero (at VWAP) do not count as a cross
        if side[i] != 0:
            if prev != 0 and side[i] != prev:
                flips[i] = 1
            prev = side[i]
    fsum = np.cumsum(flips)
    crosses = fsum - np.where(start > 0, fsum[start], 0.0)   # flips inside the window (first bar has none)

    rng = pd.Series(h - lo)
    roll_max = rng.rolling(window, min_periods=1).max().to_numpy()
    roll_med = rng.rolling(window, min_periods=1).median().to_numpy()
    with np.errstate(divide="ignore", invalid="ignore"):
        spike = np.where(roll_med > 0, roll_max / roll_med, np.where(roll_max > 0, np.inf, 1.0))

    enough = (np.arange(n) + 1) >= min_bars
    out["efficiency"] = np.where(enough, eff, np.nan)
    out["vwap_crosses"] = np.where(enough, crosses, np.nan)
    out["spike"] = np.where(enough, spike, np.nan)
    return out


def score(efficiency: float | None) -> int | None:
    """0 (a straight line) to 100 (all back-and-forth): 100 x (1 - efficiency)."""
    if efficiency is None or not math.isfinite(efficiency):
        return None
    return int(round(100 * (1 - min(max(efficiency, 0.0), 1.0))))


def is_choppy(efficiency: float | None) -> bool:
    if efficiency is None or not math.isfinite(efficiency):
        return False
    return efficiency <= CHOPPY_MAX_EFFICIENCY + 1e-12


def chop_now(bars: pd.DataFrame | None, now: datetime | None = None) -> dict | None:
    """The latest chop reading for one stock from its intraday bars, or None
    when there is less than MIN_BARS of today's session."""
    day = (now or datetime.now(ET)).astimezone(ET).date() if now else None
    ses = session_frame(bars, day)
    if len(ses) < MIN_BARS:
        return None
    f = chop_frame(ses).iloc[-1]
    eff = None if pd.isna(f["efficiency"]) else float(f["efficiency"])
    crosses = None if pd.isna(f["vwap_crosses"]) else int(f["vwap_crosses"])
    spike = None if pd.isna(f["spike"]) else float(f["spike"])
    if eff is None:                                 # a flat tape: nothing moved, nothing to call choppy
        return {"score": 0, "choppy": False, "efficiency": None, "vwap_crosses": crosses,
                "spike": None if spike is None or not math.isfinite(spike) else round(spike, 2),
                "as_of": ses.index[-1].isoformat(timespec="minutes"), "bars": int(min(len(ses), WINDOW))}
    return {"score": score(eff), "choppy": is_choppy(eff),
            "efficiency": round(eff, 3), "vwap_crosses": crosses,
            "spike": None if spike is None or not math.isfinite(spike) else round(spike, 2),
            "as_of": ses.index[-1].isoformat(timespec="minutes"), "bars": int(min(len(ses), WINDOW))}


def for_symbols(symbols: list[str], now: datetime | None = None, minutes_back: int = 400) -> dict[str, dict]:
    """Chop readings for many stocks from 5-minute intraday bars. Given the
    same symbols and minutes_back as an earlier fetch (the pattern scan uses
    120), it reuses that fetch from the 60-second cache. With less than the
    whole session, VWAP crosses cover only the bars fetched; efficiency, and
    so the Choppy flag, needs just the last hour. Stocks without enough of
    today's session are left out. Never raises."""
    if not symbols:
        return {}
    try:
        from src.data import client
        bars = client.get_intraday_multi_bars(list(symbols), minutes_back=minutes_back, timeframe_minutes=5)
    except Exception:
        return {}
    out = {}
    for s in symbols:
        try:
            c = chop_now(bars.get(s), now)
        except Exception:
            c = None
        if c:
            out[s] = c
    return out


# ---------------------------------------------------------------- skip log

SKIPS_KEY = "mse:chop:skips"
SKIPS_MAX = 500
_skips_mem: list[dict] = []


def log_skips(rows: list[dict], now: datetime | None = None) -> None:
    """Record alerts or paper trades skipped because the tape was Choppy:
    each row needs symbol, setup, where ("alert" or "auto-trader") and score.
    Kept in Redis (the newest SKIPS_MAX), in memory when Redis is absent.
    Never raises."""
    if not rows:
        return
    import json
    stamp = (now or datetime.now(ET)).astimezone(ET)
    new = [{"ts": stamp.isoformat(timespec="seconds"), "date": stamp.date().isoformat(),
            "symbol": r.get("symbol"), "setup": r.get("setup"), "where": r.get("where"),
            "direction": r.get("direction"), "score": r.get("score"),
            "efficiency": r.get("efficiency")} for r in rows]
    try:
        from src.data.redis_store import _get_redis
        redis = _get_redis()
        if redis is None:
            _skips_mem.extend(new)
            del _skips_mem[:-SKIPS_MAX]
            return
        raw = redis.get(SKIPS_KEY)
        current = json.loads(raw) if raw else []
        redis.set(SKIPS_KEY, json.dumps((current + new)[-SKIPS_MAX:]))
    except Exception:
        _skips_mem.extend(new)
        del _skips_mem[:-SKIPS_MAX]


def recent_skips(days: int = 7, now: datetime | None = None) -> list[dict]:
    """Skips from the last `days` days, newest first. Never raises."""
    import json
    from datetime import timedelta
    cutoff = ((now or datetime.now(ET)).astimezone(ET).date() - timedelta(days=days)).isoformat()
    rows = list(_skips_mem)
    try:
        from src.data.redis_store import _get_redis
        redis = _get_redis()
        if redis is not None:
            raw = redis.get(SKIPS_KEY)
            rows = json.loads(raw) if raw else []
    except Exception:
        pass
    return sorted((r for r in rows if r.get("date", "") >= cutoff), key=lambda r: r.get("ts", ""), reverse=True)
