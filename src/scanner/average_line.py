"""Is a stock under its 20-day average, and what came a month after it closed
under it before? The box under the tiles of the Next Green Day page.

A sign here is the first close under the average of the last AVERAGE closes
after at least OVER closes in a row over it (or on it). It is looked at LATER
sessions on, about a month: was the stock BIG or more lower, or higher?

What was measured (2026-12-28, daily closes of 14 coin stocks since 2019)
- In CLSK's three long slides without a +5% day (2022, 2025, 2026) this sign
  came on in the 7th, 12th and 7th session, with 17 to 34% of the fall behind
  it. The 50-day average came later each time, RSI under 30 later or never.
- It is wrong two times in three. CLSK, 43 signs: 14 times 20% or more lower
  a month later, 13 times 20% or more higher; on any day 24% and 26%. Of the
  29 false alarms 7 had been that much lower at some close within the month.
- Of 26 measures none held in every part of the data, and a model of them all
  did no better than guessing. So no forecast is made from this one: the page
  shows how often it was a false alarm.

The count starts on a fixed day (SINCE), not a number of years back: a window
that moves drops old cases without a word. CLSK counts from its first day on
Nasdaq, though it mines bitcoin only since December 2020: from then on it is
38 signs, 14 falls (37%; any day 26%) and 9 rises (24%; any day 21%).
"""

from __future__ import annotations

import logging
import math
from datetime import date, datetime
from zoneinfo import ZoneInfo

import numpy as np

from src.scanner import next_green as ng

logger = logging.getLogger("mse.average_line")

ET = ZoneInfo("America/New_York")
AVERAGE = 20                    # closes in the average, the last one among them
OVER = 5                        # closes in a row over it before one under it is a sign
LATER = 21                      # sessions, about a month
BIG = 0.20
SINCE = date(2020, 1, 1)        # CLSK came to Nasdaq that month
FIRST_DAY = {"MSTR": "2020-08-11", "BTBT": "2020-10-01", **ng.FIRST_DAY}        # these two turned to bitcoin then
FEWEST = AVERAGE + OVER         # closes needed: the last of them is the first that can be a sign


def read(close, days) -> dict | None:
    """Where the last close stands, and what came LATER sessions after each
    sign and after any day. `close`: closes, oldest first; `days`: their
    dates. None with fewer than FEWEST of them."""
    c, days = np.asarray(close, dtype=float), [str(d) for d in days]
    if len(c) < FEWEST:
        return None
    average = np.r_[np.full(AVERAGE - 1, np.nan), np.convolve(c, np.ones(AVERAGE), "valid") / AVERAGE]
    under = c < average * (1 - 1e-9)                    # on it is not under it, whatever the last digit of a sum says
    run = np.ones(len(c), dtype=int)                    # closes in a row on the same side, this one among them
    for i in range(AVERAGE, len(c)):
        if under[i] == under[i - 1]:
            run[i] = run[i - 1] + 1
    signs = [i for i in range(AVERAGE, len(c)) if under[i] and not under[i - 1] and run[i - 1] >= OVER]

    def after(at) -> dict:
        moves = np.array([c[i + LATER] / c[i] - 1 for i in at if i + LATER < len(c)])       # the latest have no month after them yet
        return {"n": len(moves), "fell": int((moves <= -BIG + 1e-9).sum()), "rose": int((moves >= BIG - 1e-9).sum())}

    began = len(c) - int(run[-1])                       # the first of the closes in a row that end with the last one
    turn = c[-(AVERAGE - 1):].mean()                    # a next close under this is under the average, itself among the 20
    parts = 100 if turn >= 1 else 10_000                # of a dollar: what a stock trades in
    return {
        "as_of": days[-1], "close": round(float(c[-1]), 4), "average": round(float(average[-1]), 4), "under": bool(under[-1]),
        "run": int(run[-1]), "since": days[began], "before": int(run[began - 1]) if began >= AVERAGE else None,
        "sign": bool(signs) and signs[-1] == began,
        "turn": math.ceil(turn * parts - 1e-6) / parts,                 # the lowest price that is not under it
        "from": days[FEWEST - 1], "last": days[signs[-1]] if signs else None,
        "after": after(signs), "any": after(range(FEWEST - 1, len(c)))}


def view(symbol: str = "CLSK", now: datetime | None = None) -> dict:
    """GET /average-line. Never raises."""
    from src.data import client
    from src.notifications.map_alerts import _fresh_enough
    from src.scanner import map_record
    from src.scanner.probability_map import clean_bars
    from src.scanner.vix_range import is_us_ticker
    now, sym = (now or datetime.now(ET)).astimezone(ET), (symbol or "").strip().upper()
    out: dict = {"ok": False, "symbol": sym, "note": None}
    if not is_us_ticker(sym):
        return {**out, "note": "That does not look like a US ticker."}
    try:
        as_of = map_record.sessions(now)[-1]            # the last session whose prices are final
        d = clean_bars(client.get_multi_bars([sym], days=(now.date() - SINCE).days, max_age=_fresh_enough(as_of, now)).get(sym))
        first = max(SINCE, date.fromisoformat(FIRST_DAY.get(sym, str(SINCE))))
        d = d[[first <= x <= as_of for x in d.index]] if len(d) else d
        if not len(d) or d.index[-1] != as_of:
            return {**out, "note": f"No daily prices for {sym} up to the last close."}
        got = read(d["close"], d.index)
        return {**out, "ok": True, **got} if got else {**out, "note": f"Too few closes of {sym} for it: {FEWEST} are needed."}
    except Exception as e:
        logger.warning("20-day average of %s not worked out: %s: %s", sym, type(e).__name__, str(e)[:160])
        return {**out, "note": "It could not be worked out just now."}
