"""The ten prices in the strip at the top of every page of the web app.

The strip used to pick them out of a /scan of 100: while any page was open,
158 stocks were ranked again every two minutes for it, about 34 seconds of
the small server each time (2026-12-29). And a symbol the ranking left out
was missing from the strip: QQQ, MSFT, NVDA and both coins that evening. Now
their daily bars are asked for alone, once a minute at most.
"""

from __future__ import annotations

import logging
import math
import time

import pandas as pd

from src.data import client

logger = logging.getLogger("mse.price_strip")

STOCKS = ("SPY", "QQQ", "AAPL", "MSFT", "NVDA", "TSLA", "AMZN", "META")
COINS = ("BTC/USD", "ETH/USD")
DAYS = 10           # calendar days: two sessions, also after a long weekend
MAX_AGE = 55        # seconds: the pages ask once a minute
KEEP = 15 * 60      # seconds a row stands in for one that cannot be read
_last: dict[str, tuple[float, dict]] = {}       # symbol -> (when, its row)


def row(symbol: str, bars: pd.DataFrame | None) -> dict | None:
    """The last daily close, today's so far during a session, and its change
    from the one before, as the scan has them. None without two of them."""
    if bars is None or bars.empty:
        return None
    closes = [float(c) for c in bars.sort_index()["close"].tail(2)]
    if len(closes) < 2 or not all(math.isfinite(c) and c > 0 for c in closes):
        return None
    return {"symbol": symbol, "price": closes[1], "change_pct": round((closes[1] / closes[0] - 1) * 100, 2)}


def view() -> list[dict]:
    """[{symbol, price, change_pct}] in the strip's order. The stocks and the
    coins are two requests: when one fails the other is still shown, with the
    rows last read (KEEP) in place of those missing."""
    for symbols in (STOCKS, COINS):
        try:
            bars = client.get_multi_bars(list(symbols), days=DAYS, max_age=MAX_AGE)
            _last.update({s: (time.time(), r) for s in symbols if (r := row(s, bars.get(s)))})
        except Exception as e:
            logger.warning("Price strip: %s unavailable: %s", symbols[0], str(e)[:160])
    return [_last[s][1] for s in STOCKS + COINS if s in _last and time.time() - _last[s][0] < KEEP]
