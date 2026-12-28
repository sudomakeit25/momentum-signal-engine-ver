"""The opening trap, followed on paper. It does not work: over almost six years
it made nothing (LONG). It sends no alert and nothing trades on it.

The rule, for the COINS stocks on 5-minute bars, New York time:
- The first 15 minutes span at least LEAST of the stock's usual day (its true
  range, averaged over the DAYS sessions before).
- If they fell, the stock is only bought; if they rose, only sold short.
- The trap: price goes below their low (above their high, to sell short) and
  a bar closes back inside them, by 10:50. In at the next bar's open, once a
  stock and day.
- Out at the furthest price it had reached (the stop), at the other side of
  the first 15 minutes (the goal), or at 11:00.

Why it is here: of all the setups of one YouTube channel, tested on 2026-12-27,
it alone gave something, on the 60 sessions to 2026-12-24 (TESTED). But it did
nothing for other stocks, nothing in December, and little when the first
candle was 5, 10, 20 or 30 minutes long. That is what luck looks like, and the
1442 sessions before those agreed (LONG): nothing in any year, for any of the
stocks, bought or sold short, or with a first candle of another length.

The sessions from SINCE on were in neither test. Said before the first of them:
they are judged once, on the first NEEDED, and pass if their average is above
zero by more than twice its standard error, and above COSTS (verdict()). By
luck alone 28 of the 1383 stretches of 60 sessions in LONG pass that too. What
comes after is shown, but gives it no second try.

A session is worked out once, from its finished bars. When that is done makes
no difference to it, so sessions the server was not up for are caught up on.
Storage: one record a session, in a scorecard.Store of its own, since the
main one keeps about five weeks.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from datetime import date, datetime, time as dtime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

logger = logging.getLogger("mse.opening_trap")

ET = ZoneInfo("America/New_York")
KEY = "mse:opening_trap:v1"             # another rule gets another key
COINS = ("BTBT", "BTDR", "CIFR", "CLSK", "COIN", "CORZ", "GLXY", "HOOD", "HUT", "IREN", "MARA", "MSTR", "RIOT", "WULF")
SINCE = date(2026, 12, 28)              # the first session after the test's
NEEDED, MOST = 60, 250                  # sessions before it is judged, and the last one followed
COSTS = 0.2                             # % a trade, about: one cent between bid and ask at CLSK's price of December 2026
TIMES = [f"{m // 60}:{m % 60:02d}" for m in range(9 * 60 + 30, 11 * 60 + 1, 5)]         # each bar's start, and 11:00
BARS, BOX, LAST_IN = len(TIMES) - 1, 3, TIMES.index("10:50")
LEAST, LEAST_RISK, WILD, DAYS = 0.25, 0.0005, 0.4, 14
READY = dtime(11, 30)                   # the free feed is 15 minutes late
ENOUGH = len(COINS) // 2                # stocks with all their bars: with fewer the prices count as not there yet,
GIVE_UP = 3                             # until the session is this many days old
AT_ONCE = 5                             # sessions caught up on in one run
RETRY_EVERY = 30 * 60                   # seconds after a failed run
MIN_DAYS = 10                           # with trades, before the average gets its standard error
SHOWN = 20                              # trades on the page
TESTED = {"from": "2026-10-01", "to": "2026-12-24", "sessions": 60,            # trade() and stats() on Yahoo's bars of those sessions
          "all": {"n": 433, "won_pct": 48, "avg_pct": 0.44, "give_pct": 0.3, "goal": 86, "stop": 193, "time": 154},
          "clsk": {"n": 25, "won_pct": 60, "avg_pct": 1.13, "give_pct": 0.89, "goal": 9, "stop": 8, "time": 8}}
LONG = {"from": "2021-01-04", "to": "2026-09-30", "sessions": 1442,            # and on Alpaca's of all sessions before, each stock from its listing on
        "pass_pct": 2,                  # % of its stretches of NEEDED sessions that pass verdict()
        "all": {"n": 7966, "won_pct": 35, "avg_pct": 0.01, "give_pct": 0.06, "goal": 1267, "stop": 4419, "time": 2280},
        "clsk": {"n": 711, "won_pct": 34, "avg_pct": 0.02, "give_pct": 0.14, "goal": 117, "stop": 387, "time": 207}}

_lock = threading.Lock()                # one run at a time
_making = threading.Lock()              # and one store


def _start() -> dict:
    return {"done_for": None, "failed_at": None, "store": None}


_mem: dict = _start()


# ---------------------------------------------------------------- the rule

def trade(bars: list[tuple[float, float, float, float]], usual: float) -> dict | None:
    """What the rule did on a morning: `bars` are its (open, high, low, close)
    from 9:30 to 11:00, `usual` the stock's usual day's range. Pure."""
    if len(bars) != BARS or not usual > 0:
        return None
    first = bars[:BOX]
    top, bottom, went = max(b[1] for b in first), min(b[2] for b in first), first[-1][3] - first[0][0]
    if not went or top - bottom < LEAST * usual:
        return None
    up = went < 0
    way, edge, goal, stop = (1, bottom, top, None) if up else (-1, top, bottom, None)
    for k in range(BOX, LAST_IN):
        _, high, low, close = bars[k]
        furthest = low if up else high
        if way * (edge - furthest) > 0:
            stop = furthest if stop is None else min(stop, furthest) if up else max(stop, furthest)
        if stop is None or way * (close - edge) <= 0:
            continue
        price = bars[k + 1][0]
        if way * (price - stop) < LEAST_RISK * price or way * (goal - price) <= 0:
            return None                         # it opened at the stop, or past the goal: nothing to trade
        at, out, how = _way_out(bars, k + 1, way, stop, goal)
        return {"up": up, "in": TIMES[k + 1], "price": round(price, 4), "stop": round(stop, 4), "goal": round(goal, 4),
                "out": TIMES[at], "exit": round(out, 4), "how": how, "pct": round(100 * way * (out / price - 1), 3)}
    return None


def _way_out(bars: list, start: int, way: int, stop: float, goal: float) -> tuple[int, float, str]:
    """(the bar, the price, "stop" or "goal" or "time") of a trade opened at the start of that bar."""
    for k in range(start, BARS):
        opened, high, low, _ = bars[k]
        worst, best = (low, high) if way > 0 else (high, low)
        if way * (worst - stop) <= 0:           # both in one bar: the worse is taken
            return k, stop if way * (opened - stop) > 0 else opened, "stop"
        if way * (best - goal) >= 0:
            return k, goal, "goal"
    return BARS, bars[-1][3], "time"


def usual_day(daily: pd.DataFrame | None, day: date) -> tuple[float, float] | None:
    """The average true range of the DAYS sessions before `day`, and the last
    close before it; None with too few. `daily`: probability_map.clean_bars."""
    if daily is None or daily.empty:
        return None
    d = daily[[x < day for x in daily.index]].iloc[-DAYS - 1:]
    if len(d) <= DAYS:
        return None
    before = d["close"].shift(1)
    return float((np.fmax(d["high"], before) - np.fmin(d["low"], before)).iloc[1:].mean()), float(d["close"].iloc[-1])


# ---------------------------------------------------------------- prices

def _mornings(day: date) -> dict[str, list[tuple]]:
    """Each stock's bars of that morning; not the stocks that lack one (a halt)."""
    from alpaca.data.enums import Adjustment
    from alpaca.data.timeframe import TimeFrame, TimeFrameUnit
    from src.data import client
    from src.scanner import scorecard
    _, df = client._stock_bars(client._get_data_client(), list(COINS), timeframe=TimeFrame(5, TimeFrameUnit.Minute), adjustment=Adjustment.ALL,
                               start=datetime.combine(day, dtime(9, 30), ET), end=datetime.combine(day, dtime(10, 59), ET))
    out: dict[str, list[tuple]] = {}
    for sym, own in df.groupby(level=0) if len(df) else ():
        b = scorecard._to_et(own.droplevel(0))
        at = {f"{t.hour}:{t.minute:02d}": row for t, row in zip(b.index, b[["open", "high", "low", "close"]].astype(float).itertuples(index=False, name=None))}
        rows = [at.get(t, ()) for t in TIMES[:BARS]]
        if all(row and all(math.isfinite(x) and x > 0 for x in row) for row in rows):
            out[str(sym)] = rows
    return out


def work_out(day: date, mornings: dict[str, list[tuple]], daily: dict[str, pd.DataFrame]) -> dict:
    """That session's record. A stock that opened 40% or more from its last close is left out, as in the test. Pure."""
    trades, followed = [], 0
    for sym in sorted(mornings):
        usual = usual_day(daily.get(sym), day)
        if usual is None or abs(mornings[sym][0][0] / usual[1] - 1) > WILD:
            continue
        followed += 1
        got = trade(mornings[sym], usual[0])
        if got:
            trades.append({"symbol": sym, **got})
    return {"id": str(day), "date": str(day), "stocks": followed, "trades": trades}


# ---------------------------------------------------------------- the runs

def _store():
    from src.scanner import scorecard                   # not at the top: it brings the broker's library along
    with _making:                                       # two first requests at once would each make one, and one of them look unread
        _mem["store"] = _mem["store"] or scorecard.Store(KEY, MOST, 3650)
        return _mem["store"]


def _records() -> list[dict]:
    """The sessions on record, oldest first. Raises when they cannot be read."""
    from src.data.redis_store import _get_redis
    from src.scanner import scorecard
    got = scorecard._load(_store())
    if not _store().read_ok and _get_redis() is not None:
        raise RuntimeError("the record could not be read")
    return sorted(got, key=lambda r: r["date"])


def _sessions(now: datetime) -> list[date] | None:
    """The sessions to follow whose morning is over, oldest first. None while the exchange's calendar cannot be read."""
    from src.data import sessions
    last = now.date() if now.time() >= READY else now.date() - timedelta(days=1)
    if last < SINCE:
        return []
    for d in (SINCE, last):
        sessions.close_of(d)                            # reads the calendar that far
    if not (sessions.known(SINCE) and sessions.known(last)):
        return None
    days = (SINCE + timedelta(days=n) for n in range((last - SINCE).days + 1))
    return [d for d in days if sessions.close_of(d) is not None][:MOST]


def due(now: datetime | None = None) -> bool:
    """Whether a session has not been dealt with, and no run failed within RETRY_EVERY."""
    if _mem["failed_at"] is not None and time.monotonic() - _mem["failed_at"] < RETRY_EVERY:
        return False
    days = _sessions((now or datetime.now(ET)).astimezone(ET))
    return bool(days) and _mem["done_for"] != days[-1]


def run(now: datetime | None = None) -> str | None:
    """Work out the sessions that are not on record. Returns what was done, or
    None. Raises when the prices or the record cannot be read; due() then waits."""
    with _lock:
        try:
            return _run((now or datetime.now(ET)).astimezone(ET))
        except Exception:
            _mem["failed_at"] = time.monotonic()
            raise


def _run(now: datetime) -> str | None:
    from src.data import client
    from src.scanner import scorecard
    from src.scanner.probability_map import clean_bars
    days, records = _sessions(now) or [], _records()
    have = {r["id"] for r in records}
    todo = [d for d in days if str(d) not in have]
    new, late = [], None
    if todo:
        daily = {s: clean_bars(b) for s, b in client.get_multi_bars(list(COINS), days=(now.date() - todo[0]).days + 2 * DAYS + 10).items()}
        if sum(len(d) > DAYS for d in daily.values()) < ENOUGH:
            raise RuntimeError("the daily prices are not there")
        for day in todo[:AT_ONCE]:
            session = work_out(day, _mornings(day), daily)
            if session["stocks"] < ENOUGH and (now.date() - day).days < GIVE_UP:
                late = f"only {session['stocks']} stocks have their prices of {day}"
                break
            new.append(session)
    if new:
        scorecard._save(records + new, _store())
    if late:
        raise RuntimeError(late)
    _mem["failed_at"] = None
    if len(todo) <= AT_ONCE and days:
        _mem["done_for"] = days[-1]
    return f"{sum(len(s['trades']) for s in new)} trades on {', '.join(s['date'] for s in new)}" if new else None


# ---------------------------------------------------------------- the page

def stats(trades: list[dict]) -> dict | None:
    """How these trades did, before costs. "give": twice the standard error of
    their average, by day, since the stocks of a day move together."""
    if not trades:
        return None
    n, days = len(trades), {}
    avg = sum(t["pct"] for t in trades) / n
    for t in trades:
        days[t["day"]] = days.get(t["day"], 0.0) + t["pct"] - avg
    how = [t["how"] for t in trades]
    return {"n": n, "won_pct": round(100 * sum(t["pct"] > 0 for t in trades) / n), "avg_pct": round(avg, 2),
            "give_pct": round(2 * math.sqrt(sum(x * x for x in days.values())) / n, 2) if len(days) >= MIN_DAYS else None,
            **{k: how.count(k) for k in ("goal", "stop", "time")}}


def _trades(records: list[dict]) -> list[dict]:
    return [{"day": r["date"], **t} for r in records for t in r["trades"]]


def verdict(records: list[dict]) -> dict | None:
    """Whether its first NEEDED sessions pass, by the rule set before them (see the top); None until then."""
    if len(records) < NEEDED:
        return None
    s = stats(_trades(records[:NEEDED])) or {"avg_pct": None, "give_pct": None}
    avg, give = s["avg_pct"], s["give_pct"]
    return {"holds": give is not None and avg > max(give, COSTS), "avg_pct": avg, "give_pct": give}


def view(now: datetime | None = None) -> dict:
    """GET /scorecard/opening-trap. Never raises. "waiting": the sessions that
    are over and not on record, so that a failure is not taken for a quiet
    day; None while the calendar cannot be read, as a holiday would be one."""
    out = {"ok": True, "since": str(SINCE), "needed": NEEDED, "costs_pct": COSTS, "stocks": list(COINS), "tested": TESTED, "long": LONG,
           "sessions": 0, "latest": None, "waiting": [], "judged": None, "all": None, "clsk": None, "trades": []}
    try:
        records = _records()
        trades, have = _trades(records), {r["id"] for r in records}
        days = _sessions((now or datetime.now(ET)).astimezone(ET))
        return {**out, "sessions": len(records), "latest": records[-1]["date"] if records else None, "judged": verdict(records),
                "waiting": None if days is None else [str(d) for d in days if str(d) not in have],
                "all": stats(trades), "clsk": stats([t for t in trades if t["symbol"] == "CLSK"]),
                "trades": sorted(trades, key=lambda t: t["day"], reverse=True)[:SHOWN]}
    except Exception as e:
        logger.warning("Opening trap: not shown: %s: %s", type(e).__name__, str(e)[:160])
        return {**out, "ok": False}
