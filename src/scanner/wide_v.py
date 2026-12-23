"""V-reversals across the whole liquid market.

The 5-minute pattern scan (src/scanner/intraday_patterns.py) looks at about
300 stocks a day: the watchlist, the top 100 by dollar volume and the day's
most active and biggest movers. V-reversals have been its best buy alert
(2026-11-27 to 12-21: right 56% by the close, +0.93 against the market,
64% beating it). This runs the same V test on every other liquid stock
(the weekly whole-market scan's list, src/scanner/whole_market.py: $5+,
$20M+ a day, no funds) every EVERY_SECONDS in market hours.

A replay of 2026-12-21 found 107 Vs across 1,991 liquid stocks, nearly all
between 10:00 and noon on a market-wide dip and bounce (63 up by the close,
+0.32% on average). So every V found is scored, but only the strongest new
ones are sent: drops of MIN_SEND_DROP% or more, at most MAX_SEND a pass and
MAX_SEND_DAY a day, the biggest drops first.

They have their own pattern type, WIDE_KIND: their own scorecard row, their
own seen key, and no say in the core V alert's auto-mute (alert_mute judges
SENT_KINDS only), which a flood of them could otherwise switch off. A sent
one marks the stock's core V seen, and a stock whose core V was seen is not
sent here (a restart can drop it from the core list), so the same V is not
sent twice. What was sent today is counted from the loop's seen keys
(SENT_MARK), which are kept in Redis for the day, so restarts do not reset
the daily cap.
Stocks with under about 100 sessions of history (recent listings) are not
in the weekly build's liquid list, so not scanned here.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime

from src.data import client
from src.scanner.intraday_patterns import (
    DEFAULT_TIMEFRAME_MINUTES,
    DEFAULT_WINDOW_MINUTES,
    IntradayPattern,
    detect_v_reversal,
    session_window,
)

logger = logging.getLogger(__name__)

EVERY_SECONDS = 900          # a pass every 15 minutes
CHUNK = 200                  # symbols a bars request (the URL-length limit src/data/client.py keeps)
MIN_SEND_DROP = 5.0          # % drop into the low for a wide V to be sent; smaller ones are only scored
MAX_SEND = 5                 # wide Vs sent a pass, the biggest drops first
MAX_SEND_DAY = 8             # and a day (2026-12-21 had 21 with drops of 5% or more)
WIDE_KIND = "v_reversal_wide"
SENT_MARK = "WS:"            # seen key prefix for a wide V that went to dispatch (src/main.py _mark_wide_sent)

_state = {"last": 0.0}


def _uncache(chunk: list[str]) -> None:
    """Drop a chunk's bars from client.get_intraday_multi_bars' cache: kept
    there until a later fetch, ten chunks of them would hold about 2,000
    stocks' bars in memory between passes. The key is the one that function
    builds (it leaves out names the data API cannot take)."""
    key = client.intraday_cache_key(chunk, DEFAULT_WINDOW_MINUTES + 30, DEFAULT_TIMEFRAME_MINUTES)
    client._intraday_cache.pop(key, None)


def universe(core: list[str]) -> list[str]:
    """The liquid stocks the core scan does not cover: the weekly build's
    liquid list, or its stored rows before a build has the list."""
    from src.scanner import whole_market
    stored = whole_market.load() or {}
    names = stored.get("liquid_symbols") or [r.get("symbol") for r in stored.get("rows") or []]
    have = set(core)
    return [s for s in dict.fromkeys(n for n in names if n) if s not in have]


def due(now: float | None = None) -> bool:
    return (now if now is not None else time.time()) - _state["last"] >= EVERY_SECONDS


def sent_today(seen: frozenset | set) -> int:
    """Wide Vs sent today, from the loop's seen keys (cleared each day)."""
    return sum(1 for k in seen if k.startswith(SENT_MARK))


def _new(p: IntradayPattern, seen: frozenset | set) -> bool:
    """Not seen as a wide V, and its core V not seen either."""
    return f"{p.symbol}:{WIDE_KIND}" not in seen and f"{p.symbol}:v_reversal" not in seen


def choose(found: list[IntradayPattern], seen: frozenset | set = frozenset()) -> list[IntradayPattern]:
    """Mark them WIDE_KIND and which to send: new ones (_new) with drops of
    MIN_SEND_DROP% or more, the biggest first, at most MAX_SEND and what is
    left of MAX_SEND_DAY. All are returned (the rest are scored)."""
    for p in found:
        p.pattern_type, p.universe = WIDE_KIND, "wide"
    room = max(0, min(MAX_SEND, MAX_SEND_DAY - sent_today(seen)))
    ranked = sorted((p for p in found if abs(p.move_pct) >= MIN_SEND_DROP and _new(p, seen)),
                    key=lambda p: abs(p.move_pct), reverse=True)
    picked = {id(p) for p in ranked[:room]}
    for p in found:
        p.send = id(p) in picked
    return found


def scan(core: list[str], seen: frozenset | set = frozenset(), now: datetime | None = None) -> list[IntradayPattern]:
    """One pass: every V-reversal (volume confirmed) among the stocks the
    core scan does not cover, marked by choose() against the loop's seen
    keys. A chunk whose bars cannot be read is skipped."""
    _state["last"] = time.time()
    symbols = universe(core)
    found: list[IntradayPattern] = []
    for i in range(0, len(symbols), CHUNK):
        chunk = symbols[i:i + CHUNK]
        try:
            bars = client.get_intraday_multi_bars(chunk, minutes_back=DEFAULT_WINDOW_MINUTES + 30,
                                                  timeframe_minutes=DEFAULT_TIMEFRAME_MINUTES)
        except Exception as e:
            logger.warning("Wide V scan: bars for %s... unavailable: %s", chunk[0], str(e)[:120])
            continue
        for sym in chunk:
            df = bars.get(sym)
            if df is None or df.empty:
                continue
            df = session_window(df, DEFAULT_WINDOW_MINUTES, DEFAULT_TIMEFRAME_MINUTES, now=now)
            if len(df) < 6:
                continue
            try:
                p = detect_v_reversal(df, sym)
            except Exception as e:
                logger.debug("Wide V scan: %s failed: %s", sym, e)
                continue
            if p is not None and p.volume_confirmed:
                found.append(p)
        del bars
        _uncache(chunk)
    choose(found, seen)
    if found:
        logger.info("Wide V scan: %d Vs among %d stocks, %d to send", len(found), len(symbols),
                    sum(p.send for p in found))
    return found
