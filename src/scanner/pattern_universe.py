"""Which stocks the intraday pattern and gap-recovery scans look at.

The base list is the watchlist plus the top names by dollar volume from the
daily scan. FMP's market-wide screener is not on its free plan (HTTP 402), so
the daily scan runs on a fixed list of 159 large stocks, and only those
priced $5 or more with a momentum score of 20 or more come out of it: 82 on
2026-12-09, with an empty watchlist. A stock that drops hard on news rarely
qualifies, and CLSK is not on the fixed list at all, so the gap and reversal
scans could not see the setups they were built for.

This adds today's market lists from Alpaca's free screener
(src/data/most_actives.py): the 100 most traded stocks, by number of
trades, and the 50 biggest gainers and 50 biggest losers. A stock is added
only if it is a plain ticker, its prior close was MIN_PRICE or more, and it
traded MIN_DOLLAR_VOLUME a day on average over the last 20 sessions. Most of
the movers lists are sub-dollar stocks, warrants and thin small caps: on
2026-12-09 the movers that set off patterns traded $1M to $8M a day, the most
traded additions $230M and up (CLSK about $116M, OKTA about $809M).

A stock once added stays in for the rest of the day (up to MAX_ADDED), so it
is still scanned after it drops off a list: the 50th loser on 2026-12-09 was
down 22%, so a stock that gapped down 30% and won half of it back would have
left the losers list in the very cycle its recovery fired.

Only those two scans and their chop filter use the additions. The daily scan,
the movers screen behind the paper auto-trader, spike watch and the
probability-map record keep their own lists, so their alerts and records do
not change.
"""

from __future__ import annotations

import logging
import time as _time
from datetime import datetime

import pandas as pd

from src.data import client
from src.data.most_actives import MAX_TOP, market_movers, most_active
from src.scanner.intraday_movers import ET

logger = logging.getLogger("mse.pattern_universe")

MIN_PRICE = 3.0                  # FMP's liquid universe used $3; the daily scan's $5 would drop CLSK at $4-6
MIN_DOLLAR_VOLUME = 20_000_000   # average over the last AVG_SESSIONS sessions before today
AVG_SESSIONS = 20
MISSING_RETRY_SECONDS = 1800     # ask again for a symbol whose daily bars were not there
MAX_ADDED = 200                  # additions kept in one day; the lists churn as the day goes on

# {date: {symbol: (prior close or None, average dollar volume or None, fetched at)}}
_daily_cache: dict = {}
# {date: {symbol: "movers" or "most_traded"}}, in the order they were first added
_added: dict = {}


def _daily_stats(symbols: list[str], now: datetime) -> dict[str, tuple[float, float]]:
    """(prior close, average daily dollar volume) from the sessions before
    today, cached for the day; symbols without daily bars are left out and
    asked for again after MISSING_RETRY_SECONDS."""
    today = now.astimezone(ET).date()
    for day in [d for d in _daily_cache if d != today]:
        _daily_cache.pop(day, None)
    known = _daily_cache.setdefault(today, {})
    t = _time.time()
    missing = [s for s in symbols
               if s not in known or (known[s][0] is None and t - known[s][2] >= MISSING_RETRY_SECONDS)]
    if missing:
        from alpaca.data.timeframe import TimeFrame
        daily = client.get_multi_bars(missing, timeframe=TimeFrame.Day, days=AVG_SESSIONS + 15)
        for sym in missing:
            df = daily.get(sym)
            prior = None if df is None or df.empty else df[pd.to_datetime(df.index).date < today]
            if prior is None or prior.empty:
                known[sym] = (None, None, t)
                continue
            recent = prior.iloc[-AVG_SESSIONS:]
            known[sym] = (float(prior["close"].iloc[-1]),
                          float((recent["close"] * recent["volume"]).mean()), t)
    return {s: (known[s][0], known[s][1]) for s in symbols if s in known and known[s][0] is not None}


def pattern_universe(base: list[str], now: datetime | None = None) -> tuple[list[str], dict[str, int]]:
    """`base` followed by the stocks added from today's market lists so far
    (each once, in the order first added), and how many of those came from
    each list. Never raises: without the lists or the daily bars it returns
    `base` plus what was added earlier today."""
    now = now or datetime.now(tz=ET)
    today = now.astimezone(ET).date()
    for day in [d for d in _added if d != today]:
        _added.pop(day, None)
    added = _added.setdefault(today, {})
    base = list(dict.fromkeys(base))
    have = set(base) | set(added)
    try:
        movers = [s for s in dict.fromkeys(market_movers(min_price=MIN_PRICE)) if s not in have]
        taken = have | set(movers)
        # the full list, whatever size the movers screen is set to use
        active = [s for s in dict.fromkeys(most_active(top=MAX_TOP)) if s not in taken]
    except Exception as e:                       # neither raises; belt and braces
        logger.warning("Market lists skipped: %s", str(e)[:120])
        movers, active = [], []
    if movers or active:
        try:
            stats = _daily_stats(movers + active, now)
        except Exception as e:
            logger.warning("Market lists skipped: daily bars unavailable (%s)", str(e)[:120])
            stats = {}
        for source, symbols in (("movers", movers), ("most_traded", active)):
            for s in symbols:
                close, dollar_volume = stats.get(s, (0.0, 0.0))
                if close >= MIN_PRICE and dollar_volume >= MIN_DOLLAR_VOLUME and len(added) < MAX_ADDED:
                    added[s] = source
    in_base = set(base)
    extra = [s for s in added if s not in in_base]
    return base + extra, {"movers": sum(added[s] == "movers" for s in extra),
                          "most_traded": sum(added[s] == "most_traded" for s in extra)}
