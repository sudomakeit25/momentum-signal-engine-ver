"""How often a stock opens above or below the prior close, and what follows.

From daily bars (split- and dividend-adjusted, so an ex-dividend drop is not
counted as a gap), over the last 20, 60 and 250 completed sessions:

- how many sessions opened above the prior close (a gap up), below it (a gap
  down) or level, and the average size of each;
- what a gap did that day:
    held:   closed beyond its open, the gap kept going (above the open
            after a gap up, below it after a gap down);
    kept:   closed beyond the prior close, part of the gap still there;
    filled: traded back to the prior close during the day.
  "Held" days are also "kept"; "filled" can happen on any of them.

Today's gap, once today's bar has an open, is set against the last 250
sessions: how many of that direction's gaps were smaller. Today is never in
the counts. Past frequencies, not a forecast.
"""

from __future__ import annotations

import logging
import math
import re
import threading
import time
from datetime import datetime

import pandas as pd

logger = logging.getLogger("mse.gap_stats")

WINDOWS = (20, 60, 250)
FETCH_DAYS = 400               # calendar days: about 275 sessions, enough for 250 plus one
CACHE_SECONDS = 600
_TICKER = re.compile(r"[A-Z]{1,5}(\.[A-Z])?")

_lock = threading.Lock()
_cache: dict[str, tuple[float, dict]] = {}


def _et():
    from src.scanner.intraday_movers import ET
    return ET


def _pct(a: float, b: float) -> float:
    return (a / b - 1) * 100


def _side(rows: pd.DataFrame, up: bool) -> dict:
    """Counts and outcomes for the gap ups (up=True) or gap downs in `rows`."""
    g = rows[rows["gap"] > 0] if up else rows[rows["gap"] < 0]
    n = len(g)
    if not n:
        return {"n": 0, "avg_gap": None, "held": 0, "kept": 0, "filled": 0}
    if up:
        held = (g["close"] > g["open"]).sum()
        kept = (g["close"] > g["prev_close"]).sum()
        filled = (g["low"] <= g["prev_close"]).sum()
    else:
        held = (g["close"] < g["open"]).sum()
        kept = (g["close"] < g["prev_close"]).sum()
        filled = (g["high"] >= g["prev_close"]).sum()
    return {"n": int(n), "avg_gap": round(float(g["gap"].mean()), 2),
            "held": int(held), "kept": int(kept), "filled": int(filled)}


def summarize(bars: pd.DataFrame, today) -> dict:
    """The statistics from daily bars indexed by date. Pure."""
    df = bars[["open", "high", "low", "close"]].astype(float).dropna().sort_index()
    dates = [pd.Timestamp(i).date() for i in df.index]
    df = df.assign(_date=dates)
    df["prev_close"] = df["close"].shift(1)
    df = df[df["prev_close"] > 0]
    df["gap"] = [_pct(o, p) for o, p in zip(df["open"], df["prev_close"])]
    history = df[df["_date"] < today]
    windows = []
    for n in WINDOWS:
        rows = history.tail(n)
        if not len(rows) or (windows and len(rows) == windows[-1]["sessions"]):
            continue          # too little history: a longer window would repeat the shorter one
        windows.append({
            "sessions": int(len(rows)),
            "from": str(rows["_date"].iloc[0]),
            "to": str(rows["_date"].iloc[-1]),
            "up": _side(rows, True),
            "down": _side(rows, False),
            "level": int((rows["gap"] == 0).sum()),
        })
    out = {"windows": windows, "today": None,
           "first": str(history["_date"].iloc[0]) if len(history) else None,
           "last": str(history["_date"].iloc[-1]) if len(history) else None}
    now_rows = df[df["_date"] == today]
    if len(now_rows):
        row = now_rows.iloc[-1]
        gap = float(row["gap"])
        same = history.tail(WINDOWS[-1])
        same = same[same["gap"] > 0] if gap > 0 else same[same["gap"] < 0] if gap < 0 else same.iloc[0:0]
        out["today"] = {
            "date": str(today), "open": round(float(row["open"]), 4),
            "prev_close": round(float(row["prev_close"]), 4), "gap": round(gap, 2),
            # of the last 250 sessions' gaps in the same direction, how many were smaller
            "smaller_than": int((same["gap"].abs() < abs(gap)).sum()) if len(same) else None,
            "of": int(len(same)),
        }
    return out


def gap_stats(symbol: str, now: datetime | None = None, use_cache: bool = True) -> dict:
    """The statistics for `symbol`. Never raises."""
    symbol = (symbol or "").upper().strip()
    if not _TICKER.fullmatch(symbol):
        return {"symbol": symbol[:12], "ok": False, "retry": False, "note": "Not a stock ticker"}
    if use_cache and now is None:
        with _lock:
            hit = _cache.get(symbol)
            if hit and time.time() - hit[0] < CACHE_SECONDS:
                return hit[1]
    today = (now or datetime.now(tz=_et())).astimezone(_et()).date()
    try:
        from src.data import client
        bars = client.get_bars(symbol, days=FETCH_DAYS)
    except Exception as e:
        logger.warning("Gap stats: bars failed for %s: %s", symbol, str(e)[:120])
        return {"symbol": symbol, "ok": False, "retry": True, "note": "Price history could not be loaded right now"}
    if bars is None or len(bars) < 3:
        return {"symbol": symbol, "ok": False, "retry": False, "note": "Not enough price history"}
    try:
        out = {"symbol": symbol, "ok": True, **summarize(bars, today),
               "note": ("Daily bars adjusted for splits and dividends. Today's open is about 15 "
                        "minutes behind on this data plan. Past frequencies, not a forecast.")}
    except Exception as e:
        logger.warning("Gap stats: failed for %s: %s", symbol, str(e)[:120])
        return {"symbol": symbol, "ok": False, "retry": True, "note": "The statistics could not be worked out"}
    if not out["windows"]:
        return {"symbol": symbol, "ok": False, "retry": False, "note": "Not enough price history"}
    if now is None:
        t = time.time()
        with _lock:
            for k in [k for k, (at, _) in _cache.items() if t - at >= CACHE_SECONDS]:
                del _cache[k]
            _cache[symbol] = (t, out)
    return out


# --- The overnight screen: which stocks keep opening higher ----------------------
#
# Over the last N completed sessions, for every stock in the universe (the
# fixed scan list, the high-beta extras, the watchlist and today's most traded):
# how often it opened above the prior close, the move overnight (prior close to
# open) against the move during the day (open to close), and how often it rose
# overnight and then fell from the open to the close (NET on 2026-12-10 and
# 12-11: +1.8% and +3.2% overnight, -7.1% and -9.4% in the day). Also how many
# nights it gained at least UP_STEP_PCT (a move worth catching from the close
# to the open), the average up night and down night, and SPY's own figures as
# the yardstick: the market as a whole drifts up overnight more often than not.
# Nights up 0.5% or more alone mostly measure volatility (a 3x ETF gains 0.5%
# on half of all nights and loses it on as many), so nights down 0.5% or more
# are counted too, and "half_net" ranks by the difference.
#
# The same rows also count big days for the 5% Movers view: sessions that closed
# BIG_MOVE_PCT or more above or below the prior close, and sessions whose
# high-to-low swing was that much of the prior close.

SCREEN_SESSIONS = (10, 20, 60, 100)
SCREEN_SORTS = ("opened_higher", "overnight_avg", "half_net", "up_half", "night_minus_day", "up_night_down_day",
                "big_days", "big_up", "big_down")
BIG_MOVE_PCT = 5.0             # the 5% Movers view: days that closed this far from the prior close
UP_STEP_PCT = 0.5
TRIM_FRAC = 0.05               # the typical night drops this share of the biggest and of the smallest nights
BASELINE = "SPY"
SCREEN_MIN_PRICE = 3.0
SCREEN_CACHE_SECONDS = 1800
_screen_cache: dict = {}         # {"all": (fetched at, {sessions: rows...}, the day)}
_fetch_lock = threading.Lock()


def _universe() -> list[str]:
    from src.scanner.screener import get_default_universe
    from src.scanner.intraday_movers import HIGH_BETA_EXTRAS
    syms = list(get_default_universe()) + list(HIGH_BETA_EXTRAS)
    try:
        from src.data.redis_store import get_watchlist
        syms += list(get_watchlist() or [])
    except Exception:
        pass
    try:
        from src.data.most_actives import MAX_TOP, most_active
        syms += most_active(top=MAX_TOP)
    except Exception:
        pass
    return [s for s in dict.fromkeys(s.upper() for s in syms) if _TICKER.fullmatch(s)]


def night_moves(bars: pd.DataFrame, today, sessions: int) -> pd.Series | None:
    """The last `sessions` completed nights' moves (prior close to open, in
    percent) by date, or None without enough of them. Pure."""
    df = bars[["open", "close"]].astype(float).dropna().sort_index()
    df = df.assign(_date=[pd.Timestamp(i).date() for i in df.index])
    df = df[df["_date"] < today]
    df = df.assign(prev_close=df["close"].shift(1))
    df = df[df["prev_close"] > 0].tail(sessions)
    if len(df) < sessions:
        return None
    return pd.Series(((df["open"] / df["prev_close"] - 1) * 100).round(6).values, index=df["_date"].values)


def trimmed_mean(values: pd.Series, frac: float = TRIM_FRAC) -> float:
    """The mean without the `frac` biggest and `frac` smallest values (5 of
    each in 100, 1 in 20): one or two earnings nights cannot carry it."""
    s = values.sort_values()
    k = int(len(s) * frac + 0.5) if len(s) * frac >= 1 else 0
    return float(s.iloc[k:len(s) - k].mean())


def screen_row(symbol: str, bars: pd.DataFrame, today, sessions: int,
               spy_moves: pd.Series | None = None) -> dict | None:
    """One stock's overnight-versus-day figures over its last `sessions`
    completed sessions, or None without enough of them. `spy_moves` (SPY's
    night_moves) gives the paired test against SPY on the same nights. Pure."""
    cols = [c for c in ("open", "high", "low", "close") if c in bars.columns]
    df = bars[cols].astype(float).dropna().sort_index()
    df = df.assign(_date=[pd.Timestamp(i).date() for i in df.index])
    df = df[df["_date"] < today]
    df = df.assign(prev_close=df["close"].shift(1))
    df = df[df["prev_close"] > 0].tail(sessions)
    if len(df) < sessions or float(df["close"].iloc[-1]) < SCREEN_MIN_PRICE:
        return None
    night = df["open"] / df["prev_close"]
    day = df["close"] / df["open"]
    up = night > 1
    moves = ((night - 1) * 100).round(6)     # rounded: an exact 0.5% is not 0.4999999...
    step = moves >= UP_STEP_PCT
    drop = moves <= -UP_STEP_PCT
    night_total = (float(night.prod()) - 1) * 100
    day_total = (float(day.prod()) - 1) * 100
    change = ((df["close"] / df["prev_close"] - 1) * 100).round(6)     # an exact 5% counts
    big_up, big_down = int((change >= BIG_MOVE_PCT).sum()), int((change <= -BIG_MOVE_PCT).sum())
    swing = (((df["high"] - df["low"]) / df["prev_close"] * 100).round(6)
             if {"high", "low"} <= set(df.columns) else None)
    return {
        "symbol": symbol,
        "sessions": int(len(df)),
        "opened_higher": int(up.sum()),
        "opened_higher_pct": round(float(up.mean()) * 100, 1),
        "up_half": int(step.sum()),
        "up_half_pct": round(float(step.mean()) * 100, 1),
        "down_half": int(drop.sum()),
        "half_net": int(step.sum()) - int(drop.sum()),
        "avg_up_night": round(float(moves[up].mean()), 2) if up.any() else None,
        "avg_down_night": round(float(moves[night < 1].mean()), 2) if (night < 1).any() else None,
        "median_night": round(float(moves.median()), 2),
        # how much the nights swing: the average night's uncertainty is this over the root of the count
        "overnight_sd": round(float(moves.std(ddof=1)), 3) if len(moves) > 1 else None,
        # the typical night: the average without the biggest and smallest 5% of nights
        "overnight_trimmed": round(trimmed_mean(moves), 3),
        "paired_t": _paired_t(pd.Series(moves.values, index=df["_date"].values), spy_moves),
        "up_night_down_day": int((up & (day < 1)).sum()),
        "overnight_avg": round((float(night.mean()) - 1) * 100, 2),
        "day_avg": round((float(day.mean()) - 1) * 100, 2),
        "overnight_total": round(night_total, 1),
        "day_total": round(day_total, 1),
        "night_minus_day": round(night_total - day_total, 1),
        "last_close": round(float(df["close"].iloc[-1]), 2),
        "big_up": big_up,
        "big_down": big_down,
        "big_days": big_up + big_down,
        "big_swing_days": int((swing >= BIG_MOVE_PCT).sum()) if swing is not None else None,
        "biggest_up": round(float(change.max()), 1),
        "biggest_down": round(float(change.min()), 1),
        "from": str(df["_date"].iloc[0]),
        "to": str(df["_date"].iloc[-1]),
    }


def _paired_t(moves: pd.Series, spy_moves: pd.Series | None) -> float | None:
    """How many standard errors the stock's average night beats SPY's on the
    same nights (the spread of the nightly differences, so SPY's own noise and
    the two moving together are both counted). None without SPY's nights."""
    if spy_moves is None:
        return None
    try:
        # one SPY row per date (a repeated date would make the pairing raise)
        spy = spy_moves[~spy_moves.index.duplicated(keep="last")]
        diff = (moves - spy.reindex(moves.index)).dropna()
        if len(diff) < 3:
            return None
        sd = float(diff.std(ddof=1))
        if not sd > 0:
            return None
        return round(float(diff.mean()) / (sd / math.sqrt(len(diff))), 2)
    except Exception:                                     # never cost the stock its row
        return None


def _sort_key(sort: str):
    if sort == "overnight_avg":
        return lambda r: (r["overnight_avg"], r.get("paired_t") or 0)
    if sort == "big_days":
        return lambda r: (r["big_days"], r["big_swing_days"] or 0)
    if sort == "big_up":
        return lambda r: (r["big_up"], r["big_days"])
    if sort == "big_down":
        return lambda r: (r["big_down"], r["big_days"])
    if sort == "half_net":
        return lambda r: (r["half_net"], r["overnight_total"])
    if sort == "up_half":
        return lambda r: (r["up_half_pct"], r["opened_higher_pct"])
    if sort == "night_minus_day":
        return lambda r: (r["night_minus_day"], r["opened_higher_pct"])
    if sort == "up_night_down_day":
        return lambda r: (r["up_night_down_day"], r["night_minus_day"])
    return lambda r: (r["opened_higher_pct"], r["overnight_total"])


def _build_all(today) -> dict[int, dict]:
    """One fetch of the universe's daily bars, long enough for the longest
    window, and the rows for every window from it."""
    from src.data import client
    symbols = _universe()
    if BASELINE not in symbols:
        symbols.append(BASELINE)
    bars = client.get_multi_bars(symbols, days=int(max(SCREEN_SESSIONS) * 1.6) + 15)
    built = datetime.now(tz=_et()).isoformat(timespec="minutes")
    out = {}
    for n in SCREEN_SESSIONS:
        rows = []
        spy_bars = bars.get(BASELINE)
        try:
            spy_moves = night_moves(spy_bars, today, n) if spy_bars is not None and not spy_bars.empty else None
        except Exception:
            spy_moves = None
        for sym in symbols:
            df = bars.get(sym)
            if df is None or df.empty:
                continue
            try:
                row = screen_row(sym, df, today, n, spy_moves=None if sym == BASELINE else spy_moves)
            except Exception:
                row = None
            if row:
                rows.append(row)
        out[n] = {"rows": rows, "scanned": len(symbols), "built": built,
                  "baseline": next((r for r in rows if r["symbol"] == BASELINE), None)}
    return out


USER_WAIT_SECONDS = 20          # how long a request waits for a background scan to finish


def _refresh_in_background(today) -> None:
    """Rebuild the cache without anyone waiting; skipped if a build is running."""
    if not _fetch_lock.acquire(blocking=False):
        return

    def work():
        try:
            from src import heavy
            every = heavy.run("overnight screen", _build_all, today)
            _screen_cache["all"] = (time.time(), every, today)
        except Exception as e:
            logger.warning("Overnight screen: background refresh failed: %s", str(e)[:120])
        finally:
            _fetch_lock.release()

    try:
        threading.Thread(target=work, name="overnight-refresh", daemon=True).start()
    except Exception as e:                 # e.g. "can't start new thread": do not keep the lock
        _fetch_lock.release()
        logger.warning("Overnight screen: background refresh not started: %s", str(e)[:120])


def _cached_or_build(today, patient: bool = False) -> dict:
    """Today's rows. A cached build from today is answered at once, and when it
    is older than SCREEN_CACHE_SECONDS it is rebuilt in the background. Only a
    request with nothing from today waits, for one build at a time, through the
    heavy-step guard (the fetch adds about 80 MB at its peak and must not stack
    on the daily scan's). Its waiting, for another request's build and for a
    scan holding that guard together, ends USER_WAIT_SECONDS after it arrived
    (heavy.Busy); the build itself, once started, runs to the end."""
    from src import heavy
    deadline = time.monotonic() + USER_WAIT_SECONDS
    hit = _screen_cache.get("all")
    if hit and hit[2] == today:
        if time.time() - hit[0] >= SCREEN_CACHE_SECONDS:
            _refresh_in_background(today)
        return hit[1]
    if not _fetch_lock.acquire(timeout=heavy.WAIT_LIMIT if patient else max(0.0, deadline - time.monotonic())):
        raise heavy.Busy("overnight screen")
    try:
        hit = _screen_cache.get("all")                 # built while we waited?
        if hit and hit[2] == today:
            return hit[1]
        if patient:                                    # a background job: wait its turn behind other scans
            every = heavy.run("overnight screen", _build_all, today)
        else:
            every = heavy.try_run("overnight screen", max(0.0, deadline - time.monotonic()), _build_all, today)
        _screen_cache["all"] = (time.time(), every, today)
        return every
    finally:
        _fetch_lock.release()


def overnight_screen(sessions: int = 20, sort: str = "opened_higher", limit: int = 50,
                     now: datetime | None = None, patient: bool = False) -> dict:
    """The ranked screen. Never raises. All windows come from one fetch
    (_cached_or_build): requests that arrive while it is being fetched wait for
    it instead of fetching again (the mobile Market tab asks for two windows at
    once), and a stale build from today is answered while it is refreshed."""
    sessions = sessions if sessions in SCREEN_SESSIONS else 20
    sort = sort if sort in SCREEN_SORTS else "opened_higher"
    limit = None if limit is None else max(1, min(200, int(limit)))     # None: every row (tonight's picks)
    today = (now or datetime.now(tz=_et())).astimezone(_et()).date()
    from src import heavy
    try:
        if now is not None:
            every = _build_all(today)
        else:
            every = _cached_or_build(today, patient=patient)
    except heavy.Busy:
        return {"ok": False, "retry": True, "rows": [],
                "note": "The server is busy with a scan; try again in a minute"}
    except Exception as e:
        logger.warning("Overnight screen: bars failed: %s", str(e)[:120])
        return {"ok": False, "retry": True, "note": "Price history could not be loaded right now", "rows": []}
    base = every[sessions]
    ranked = sorted(base["rows"], key=_sort_key(sort), reverse=True)[:limit]
    return {
        "ok": True, "sessions": sessions, "sort": sort, "scanned": base["scanned"],
        "with_data": len(base["rows"]), "built": base["built"], "rows": ranked,
        "baseline": base.get("baseline"), "up_step_pct": UP_STEP_PCT, "big_move_pct": BIG_MOVE_PCT,
        "note": ("Completed sessions only, from daily bars adjusted for splits and dividends. "
                 "Overnight is the prior close to the open, day is the open to the close. "
                 "Past behaviour, not a forecast."),
    }
