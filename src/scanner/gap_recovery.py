"""Gap-down recovery: a stock that fell hard before the open and is winning
it back during the session.

The window detectors in intraday_patterns.py judge only regular-session bars
in a 90-minute window, so a V whose drop happened overnight or pre-market
looks like a breakout once the market opens. CLSK on 2026-12-03 is the
motivating example: prior close 5.81, pre-market low 5.10 (-12.2%) at 08:05,
open 5.38, back above 5.81 by 11:00 and 5.88 by noon. The window detectors
called it a breakout at 10:30 and never a V.

The rule, on 5-minute bars, with the prior regular-session close as the
reference:
  1. It is a gap-down day: the pre-market low, or the open, is at least
     MIN_GAP_PCT below the prior close. (A stock that opens flat and drops
     during the session is a V, for detect_v_reversal.)
  2. Today's low (pre-market from 04:00, or the session so far) is a real
     low. Pre-market tape is thin, and about a quarter of its 5-minute bars
     hold a single trade (open = high = low = close, seen on 2026-12-09), so
     the pre-market low is the lowest price that two bars within
     NEIGHBOUR_MINUTES of each other both traded down to, on MIN_LOW_VOLUME
     shares between them. A lone print is measured from where its neighbour
     traded: UEC on 2026-12-04 printed 400 shares at 6.09 (-5.4%) at 04:55
     while every other bar stayed at 6.15 (-4.5%) or above; that is not a gap.
  3. The price has won back at least MIN_RECOVERY_FRAC of the loss from the
     prior close to that low.
  4. The session did the recovering. When the low came before the open, at
     most MAX_OPEN_RECOVERY of the gap had been won back at the open, so the
     half-way line was crossed after the bell. In a 5-day replay (2026-12-02
     to 12-09) a third of the fires were stocks that had healed the gap before
     the open (SOXL opened above its prior close and still fired). A low made
     after the open was recovered in the session already.
  5. At least MIN_SESSION_BARS regular-session bars have closed, and the
     newest closed bar starts no later than LAST_BAR_START (10:55, so it is
     judged on the first 90 minutes). A bar whose five minutes are not over
     is left out (_drop_forming_bar); on the delayed feed the newest bar
     served is already complete. In the replay, recoveries first seen by
     11:00 closed above the trigger 13 times in 20; those seen later, 3 in 18
     (12-04, a broad down day, gave 14 of the late ones).
  6. "Volume confirmed" means the price is at or above the session's VWAP:
     today's volume-weighted buyers are in profit. (Counting up bars against
     down bars was decided by the colour of the opening-auction bar alone.)
     It rarely blocks a fire, but it did block SOUN on 2026-12-04, which
     closed 8.6% down. Like the window detectors, only confirmed patterns are
     returned.

It fires a BUY. move_pct is the gap (negative, low vs prior close);
recovery_pct is the share of the gap won back, in percent (56.0 = 56%).
The scan returns at most one gap recovery per symbol and runs next to the
window detectors, so a symbol can carry both kinds in one cycle. As for any
two scanners, alert_rules.claim holds back a BUY and a SELL on the same stock
in one batch, and a SELL within the hour after this BUY. The dispatcher's
dedup (symbol:pattern_type) keeps it to one alert a day.
"""

from __future__ import annotations

import logging
import time as _time
from datetime import datetime, time as dtime, timedelta, timezone

import pandas as pd

from src.data import client
from src.scanner.intraday_movers import ET, session_bars
from src.scanner.intraday_patterns import IntradayPattern, _real_low

logger = logging.getLogger("mse.gap_recovery")

MIN_GAP_PCT = 5.0            # down at least 5% from the prior close
MIN_RECOVERY_FRAC = 0.5      # won back at least half of it
MAX_OPEN_RECOVERY = 0.4      # pre-market low: at most 40% of the gap won back at the open
MIN_SESSION_BARS = 3         # 15 minutes of the regular session
NEIGHBOUR_MINUTES = 10       # two bars this close in time must both reach a pre-market low
MIN_LOW_VOLUME = 1_000       # shares those two bars carried between them
MISSING_RETRY_SECONDS = 1800  # ask again for a prior close the data did not have
TIMEFRAME_MINUTES = 5
PREMARKET_OPEN = dtime(4, 0)
SESSION_OPEN = dtime(9, 30)
LAST_BAR_START = dtime(10, 55)   # judged on the first 90 minutes of the session only
# No fetch after this: the 10:55 bar has arrived well before it even on the ~15-minute delayed feed.
SCAN_UNTIL = dtime(11, 30)

# Prior closes do not change during the day: {date: {symbol: (close or None, fetched at)}}.
_prev_close_cache: dict = {}


def _et_index(df: pd.DataFrame) -> pd.DataFrame:
    idx = pd.to_datetime(df.index)
    if idx.tz is None:
        idx = idx.tz_localize("UTC")
    out = df.copy()
    out.index = idx.tz_convert(ET)
    return out.sort_index()


def premarket_bars(df: pd.DataFrame, now: datetime | None = None) -> pd.DataFrame:
    """Today's pre-market bars (04:00-09:30 New York), sorted, ET index."""
    if df is None or df.empty:
        return pd.DataFrame()
    out = _et_index(df)
    today = (now or datetime.now(tz=ET)).astimezone(ET).date()
    mask = (out.index.date == today) & (out.index.time >= PREMARKET_OPEN) & (out.index.time < SESSION_OPEN)
    return out[mask]


def _premarket_low(premarket: pd.DataFrame, session: pd.DataFrame, prev_close: float) -> float | None:
    """The lowest price that two bars within NEIGHBOUR_MINUTES of each other
    both traded down to, at least one of them pre-market, on MIN_LOW_VOLUME
    shares between them. For a pre-market bar and its neighbour that level is
    the higher of their two lows, so a lone print counts only as low as its
    neighbour went. The first session bars can be the neighbour of a late
    pre-market low. None when no such level is below the prior close."""
    if premarket is None or premarket.empty:
        return None
    nearby = premarket if session is None or session.empty else pd.concat([premarket, session])
    best = None
    for ts, row in premarket.iterrows():
        window = nearby[(nearby.index >= ts - timedelta(minutes=NEIGHBOUR_MINUTES))
                        & (nearby.index <= ts + timedelta(minutes=NEIGHBOUR_MINUTES))
                        & (nearby.index != ts)]
        if window.empty:
            continue
        j = window["low"].idxmin()
        level = max(float(row["low"]), float(window.loc[j, "low"]))
        if float(row["volume"]) + float(window.loc[j, "volume"]) < MIN_LOW_VOLUME:
            continue
        if level < prev_close and (best is None or level < best):
            best = level
    return best


def _session_low(session: pd.DataFrame, prev_close: float) -> float | None:
    """The lowest session low that passes intraday_patterns._real_low."""
    if session is None or session.empty:
        return None
    for i in session["low"].values.argsort():
        i = int(i)
        low = float(session.iloc[i]["low"])
        move = prev_close - low
        if move <= 0:
            return None
        if _real_low(session, i, move):
            return low
    return None


def session_vwap(session: pd.DataFrame) -> float | None:
    """Volume-weighted average of each bar's typical price, (high+low+close)/3."""
    volume = float(session["volume"].sum())
    if volume <= 0:
        return None
    typical = (session["high"] + session["low"] + session["close"]) / 3
    return float((typical * session["volume"]).sum()) / volume


def detect_gap_recovery(
    premarket: pd.DataFrame,
    session: pd.DataFrame,
    prev_close: float | None,
    symbol: str,
    *,
    min_gap_pct: float = MIN_GAP_PCT,
    min_recovery_frac: float = MIN_RECOVERY_FRAC,
    max_open_recovery: float = MAX_OPEN_RECOVERY,
    min_session_bars: int = MIN_SESSION_BARS,
) -> IntradayPattern | None:
    """A gap-down recovery on today's closed bars, or None. `premarket` and
    `session` are today's pre-market and regular-session 5-minute bars."""
    if prev_close is None or not prev_close > 0:
        return None
    if session is None or len(session) < min_session_bars:
        return None
    if pd.Timestamp(session.index[-1]).time() > LAST_BAR_START:
        return None              # past the first 90 minutes
    gap_line = prev_close * (1 - min_gap_pct / 100)
    pre_low = _premarket_low(premarket, session, prev_close)
    session_low = _session_low(session, prev_close)
    session_open = float(session.iloc[0]["open"])
    if not ((pre_low is not None and pre_low <= gap_line) or session_open <= gap_line):
        return None              # not a gap-down day
    lows = [low for low in (pre_low, session_low) if low is not None]
    if not lows:
        return None
    gap_low = min(lows)
    gap_amount = prev_close - gap_low
    if gap_low > gap_line or gap_amount <= 0:
        return None
    last_close = float(session.iloc[-1]["close"])
    recovery_frac = (last_close - gap_low) / gap_amount
    if recovery_frac < min_recovery_frac:
        return None
    low_in_session = session_low is not None and session_low <= gap_low
    if not low_in_session and (session_open - gap_low) / gap_amount > max_open_recovery:
        return None              # the gap had mostly healed before the open
    vwap = session_vwap(session)
    return IntradayPattern(
        symbol=symbol,
        pattern_type="gap_recovery",
        action="BUY",
        trigger_price=last_close,
        extreme_price=gap_low,
        move_pct=-gap_amount / prev_close * 100,
        recovery_pct=recovery_frac * 100,
        volume_confirmed=vwap is not None and last_close >= vwap,
        detected_at=datetime.now(timezone.utc),
    )


def prev_closes(symbols: list[str], now: datetime | None = None) -> dict[str, float]:
    """The last regular-session close before today for each symbol, cached for
    the day. A symbol whose daily bars could not be read is asked for again
    after MISSING_RETRY_SECONDS."""
    today = (now or datetime.now(tz=ET)).astimezone(ET).date()
    for day in [d for d in _prev_close_cache if d != today]:
        _prev_close_cache.pop(day, None)
    known = _prev_close_cache.setdefault(today, {})
    t = _time.time()
    missing = [s for s in symbols
               if s not in known or (known[s][0] is None and t - known[s][1] >= MISSING_RETRY_SECONDS)]
    if missing:
        from alpaca.data.timeframe import TimeFrame
        daily = client.get_multi_bars(missing, timeframe=TimeFrame.Day, days=10)
        for sym in missing:
            df = daily.get(sym)
            prior = None if df is None or df.empty else df[pd.to_datetime(df.index).date < today]
            known[sym] = (None if prior is None or prior.empty else float(prior["close"].iloc[-1]), t)
    return {s: known[s][0] for s in symbols if s in known and known[s][0] is not None}


def _drop_forming_bar(bars_map: dict[str, pd.DataFrame], now: datetime) -> dict[str, pd.DataFrame]:
    """Leave out a bar that is still forming: one whose five minutes have not
    ended by `now`.

    On the delayed feed the newest bar served started at least 15 minutes
    ago, so it is complete and nothing is left out (measured live: the 15:10
    bar read at 15:27 was unchanged at 15:32). This used to drop every
    symbol's bar at the newest timestamp of the fetch whatever its age: each
    recovery was judged five minutes later than the data allowed, and a
    fetch of one symbol (Buy now?) always lost that stock's newest bar. On a
    live feed the bar in progress is still left out."""
    cutoff = pd.Timestamp(now).tz_convert("UTC") - pd.Timedelta(minutes=TIMEFRAME_MINUTES)
    out = {}
    for s, df in bars_map.items():
        if df is None:
            continue
        idx = pd.to_datetime(df.index, utc=True) if len(df) else df.index
        out[s] = df[idx <= cutoff] if len(df) else df
    return out


def scan_gap_recoveries(symbols: list[str], now: datetime | None = None) -> list[IntradayPattern]:
    """Volume-confirmed gap recoveries among `symbols`, judged on today's
    pre-market and regular-session 5-minute bars."""
    if not symbols:
        return []
    now_et = (now or datetime.now(tz=ET)).astimezone(ET)
    if now_et.time() < SESSION_OPEN or now_et.time() > SCAN_UNTIL:
        return []
    closes = prev_closes(symbols, now=now_et)
    if not closes:
        return []
    start = datetime.combine(now_et.date(), PREMARKET_OPEN, tzinfo=ET)
    minutes_back = int((now_et - start) / timedelta(minutes=1)) + TIMEFRAME_MINUTES
    bars_map = _drop_forming_bar(client.get_intraday_multi_bars(
        list(closes), minutes_back=minutes_back, timeframe_minutes=TIMEFRAME_MINUTES,
    ), now_et)
    found: list[IntradayPattern] = []
    for symbol, prev_close in closes.items():
        df = bars_map.get(symbol)
        if df is None or df.empty:
            continue
        try:
            pattern = detect_gap_recovery(premarket_bars(df, now=now_et), session_bars(df, now=now_et),
                                          prev_close, symbol)
        except Exception as e:
            logger.debug("Gap recovery check failed for %s: %s", symbol, e)
            continue
        if pattern is not None and pattern.volume_confirmed:
            found.append(pattern)
    return found
