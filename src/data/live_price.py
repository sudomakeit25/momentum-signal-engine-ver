"""The price a stock trades at right now, for alerts.

The bars the scanners read come from Alpaca's SIP feed, which the free plan
serves about 15 minutes late, so a pattern's trigger price is three 5-minute
bars old by the time its alert goes out. The IEX feed is real time on the
free plan. Its last trade is the price someone acting on the alert would
get, so alerts are planned and scored from it.

A last trade older than MAX_AGE_SECONDS (a quiet stock on IEX) is not used;
the caller falls back to the trigger price. Never raises.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

logger = logging.getLogger("mse.live_price")

MAX_AGE_SECONDS = 120


def last_trades(symbols: list[str], now: datetime | None = None) -> dict[str, float]:
    """{symbol: last IEX trade price} for the symbols that traded within
    MAX_AGE_SECONDS. Empty on any failure."""
    # Plain tickers only: a crypto pair or an odd symbol in the watchlist must
    # not make Alpaca refuse the whole request.
    from src.data.most_actives import _plain
    symbols = list(dict.fromkeys(s for s in symbols if _plain(s)))
    if not symbols:
        return {}
    try:
        from alpaca.data.enums import DataFeed
        from alpaca.data.requests import StockLatestTradeRequest

        from src.data.client import _get_data_client

        trades = _get_data_client().get_stock_latest_trade(
            StockLatestTradeRequest(symbol_or_symbols=symbols, feed=DataFeed.IEX))
    except Exception as e:
        logger.warning("Live prices unavailable (%s); alerts use the bar price", str(e)[:120])
        return {}
    now = now or datetime.now(timezone.utc)
    out = {}
    for sym in symbols:
        t = (trades or {}).get(sym)
        price = getattr(t, "price", None)
        stamp = getattr(t, "timestamp", None)
        if not isinstance(price, (int, float)) or price <= 0 or stamp is None:
            continue
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        if (now - stamp).total_seconds() <= MAX_AGE_SECONDS:
            out[sym] = float(price)
    return out
