"""The breadth thrust, Martin Zweig's signal of 1986: within two weeks
the market goes from most stocks falling to most stocks rising.

Each day the share of the New York Stock Exchange's issues that rose, among
those that rose or fell, and the average of it over about ten sessions (an
exponential one). It fires when that average goes from under LOW to over HIGH
within WITHIN sessions. It speaks of the S&P 500 in the months after, not of
the next day and not of a single stock.

What was measured (the exchange's own counts from 1965-03 to 2020-02, days
that were no sessions left out, the S&P's closes without dividends; RECORD)
- The average fell under 40% 164 times, falls within ten sessions of each
  other taken as one. It went on to fire 11 times.
- With the three reported since, 14: the S&P was higher a year later each
  time, by 24.5% on average, against 8.8% from any day.
- 14 are few, and part of their record is where exactly the lines are drawn.
  Eight more times it came within a point of firing (MARGIN) and no further:
  a year later the S&P was up 4.4% on average, and down 40.8% after February
  2008. So what stops a little short is no signal.
- How often it fires from where it is: CHANCE, of all stretches of sessions.
  Held against what followed on the 2,619 sessions on which the page would
  have said that it can fire: where it says under 5% (2% on average) it came
  after 3%, for 5 to 9% after 6%, for 10 to 19% after 11%, for 20% and more
  (28% on average, only 31 sessions) after 42%. After a fall under 40% the
  market moves more than on other days, so it rather says too little.

How the app counts
- The exchange's count is not free for a program to read. So, once after each
  close: every issue Alpaca lists on that exchange (shares, preferreds, funds
  and units, as the exchange counts them) against its own last close before.
- Tried on the closes of 2,837 issues, 2026-09-25 to 12-24: the average was
  0.3 to 0.9 points from each of the four published figures. Near a line the
  exchange's count can therefore say otherwise (MARGIN), and both the page and
  the message say so.
- One message goes out when it fires, and one when it is too close to call.
"""

from __future__ import annotations

import logging
import statistics
import threading
import time
from collections import Counter
from datetime import date, datetime, time as dtime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

logger = logging.getLogger("mse.breadth_thrust")

ET = ZoneInfo("America/New_York")
EXCHANGE = "NYSE"
LOW, HIGH, WITHIN = 0.40, 0.615, 10
SPAN = 10                               # of the exponential average, in sessions
MARGIN = 0.01                           # how far the app's average can be from the exchange's
SETTLE, SHOWN = 30, 40                  # sessions until the average has forgotten where it began (nothing is read from it before), and on the page
FIRST = SETTLE + SHOWN                  # sessions counted at the start
LEAST = 1500                            # issues that rose or fell; with fewer it is no count of the exchange
ENOUGH = 0.8                            # of the usual number of them; with fewer the prices of a day are not all there
WAIT = 3                                # days that a session is waited for whose prices are not all there
LOOK_BACK = 12                          # calendar days read before the first of them: some issues do not trade every day
READY = timedelta(minutes=25)           # after the close; the free feed is 15 minutes behind
FEED_BEHIND = timedelta(minutes=16)
CHUNK, PAUSE = 200, 0.6                 # issues a request, and seconds between two (as in whole_market.py)
KEY, MOST = "mse:breadth_thrust", 750   # where the counts are kept, and how many sessions; a run counts no more than FIRST: 500 at once took 235 MB
RETRY_EVERY = 10 * 60                   # seconds after a failed run: the server is only up for half an hour after the close
TELL_WITHIN = 3                         # sessions; what is older is no news
MOST_SENDS = 4                          # by one process: a message Telegram did not take may have come through, with only its answer lost
SAID_FOR = 21                           # sessions a signal stays on the page as the state of things

# after the signal: the S&P 500 in % one, three, six and twelve months (21, 63, 126 and 252 sessions) later
RECORD = {
    "from": "1965-03-01", "to": "2020-02-10", "dips": 164, "fired": 11,         # by the exchange's counts; falls within WITHIN sessions of each other are one
    "signals": [
        {"day": "1971-12-03", "after": [5.2, 11.2, 13.1, 20.9]}, {"day": "1974-10-10", "after": [7.3, 4.0, 20.6, 26.6]},
        {"day": "1975-01-03", "after": [10.1, 14.4, 33.4, 28.6]}, {"day": "1982-08-20", "after": [10.5, 22.4, 30.5, 44.7]},
        {"day": "1984-08-03", "after": [1.6, 3.2, 10.0, 17.9]}, {"day": "2004-05-25", "after": [1.9, -0.7, 5.7, 6.9]},
        {"day": "2009-03-18", "after": [9.5, 14.6, 34.5, 46.8]}, {"day": "2011-10-14", "after": [2.2, 5.6, 13.6, 17.6]},
        {"day": "2013-10-18", "after": [2.7, 5.7, 7.7, 9.1]}, {"day": "2015-10-08", "after": [4.3, -4.5, 1.4, 7.0]},
        {"day": "2019-01-07", "after": [7.1, 13.6, 16.9, 27.0]}, {"day": "2023-03-31", "after": [0.2, 8.4, 4.4, 26.8]},
        {"day": "2023-11-03", "after": [4.8, 13.7, 19.0, 32.7]}, {"day": "2025-04-24", "after": [5.8, 16.5, 22.9, 30.8]}],
    "average": [5.2, 9.1, 16.7, 24.5], "any_day": [0.7, 2.1, 4.3, 8.8], "any_day_up_pct": [61, 65, 69, 75],
    # over the same years: how often it came within MARGIN of firing and no further, the averages after that, and the worst after twelve months
    "nearly": {"times": 8, "average": [-1.8, -0.5, 3.0, 4.4], "worst": {"day": "2008-02-01", "pct": -40.8}},
}

# In % of all the stretches of one to ten sessions (a row each) from 2000-01 to 2020-02: how often they took an average that stood at
# STOOD over HIGH on one of them, by the exchange's counts. Before 2000 it was about half as often.
STOOD = (36, 40, 44, 48, 50, 52, 54, 56, 57, 58, 59, 60, 61, 61.5)
CHANCE = (
    (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.9, 2.7, 6.1, 11.8, 18.2, 25.5, 30.5),
    (0.0, 0.0, 0.0, 0.0, 0.1, 0.5, 1.6, 4.2, 7.4, 11.7, 17.7, 24.9, 32.6, 37.4),
    (0.0, 0.0, 0.0, 0.3, 0.6, 1.6, 3.6, 7.0, 10.4, 14.7, 21.0, 28.3, 35.9, 40.9),
    (0.0, 0.0, 0.2, 0.9, 1.5, 2.9, 5.3, 9.2, 12.5, 16.8, 23.2, 30.5, 38.2, 43.0),
    (0.0, 0.2, 0.6, 1.6, 2.4, 4.1, 6.8, 10.7, 14.2, 18.7, 25.0, 32.1, 39.7, 44.3),
    (0.1, 0.5, 1.0, 2.3, 3.1, 5.2, 8.2, 12.2, 15.6, 20.1, 26.4, 33.4, 40.8, 45.4),
    (0.3, 1.0, 1.5, 3.0, 4.1, 6.3, 9.3, 13.3, 16.9, 21.3, 27.6, 34.6, 41.8, 46.5),
    (0.6, 1.3, 2.1, 3.7, 4.9, 7.1, 10.4, 14.5, 18.1, 22.4, 28.6, 35.6, 42.7, 47.3),
    (0.9, 1.8, 2.7, 4.5, 5.7, 8.1, 11.3, 15.6, 19.1, 23.4, 29.5, 36.3, 43.4, 48.1),
    (1.4, 2.3, 3.5, 5.3, 6.5, 9.1, 12.3, 16.6, 20.1, 24.3, 30.4, 37.1, 44.0, 48.5),
)

_lock = threading.Lock()                # one run at a time
_making = threading.Lock()              # and one store


def _start() -> dict:
    return {"done_for": None, "failed_at": None, "sends": Counter(), "store": None}         # sends: tries of each message


_mem: dict = _start()


# ---------------------------------------------------------------- the rule

def averages(days: list[dict]) -> list[float]:
    """The average after each session, oldest first. `days`: {"up", "down"} of each."""
    out: list[float] = []
    for d in days:
        share = d["up"] / (d["up"] + d["down"])
        out.append(share if not out else out[-1] + 2 / (SPAN + 1) * (share - out[-1]))
    return out


def fires(avg: list[float], ease: float = 0.0) -> tuple[list[tuple[int, int]], int | None]:
    """([(the last session under LOW, the one it fired on), ...], the last one
    under LOW that no rise over HIGH came after). `ease`: both lines that much
    easier. Nothing in the first SETTLE sessions."""
    found, low = [], None
    for i, a in enumerate(avg[SETTLE:], SETTLE):
        if a < LOW + ease:
            low = i
        elif a > HIGH - ease:
            if low is not None and i - low <= WITHIN:
                found.append((low, i))
            low = None
    return found, low


def needed(avg: float, left: int) -> float | None:
    """The share that has to rise on each of `left` sessions to bring the
    average to HIGH on the last of them, never under HIGH itself; None when all of them would not do."""
    kept = (1 - 2 / (SPAN + 1)) ** left
    share = (HIGH - kept * avg) / (1 - kept)
    return share if share < 1 else None


def chance(avg: float, left: int) -> int:
    """How often so many sessions in a row were strong enough to take it over HIGH from there, in %."""
    return round(float(np.interp(100 * avg, STOOD, CHANCE[left - 1])))


def events(avg: list[float]) -> tuple[tuple[int, int] | None, tuple[int, int] | None]:
    """The latest signal, and the latest time it was too close to call; no
    longer that once it has fired. A low that is under LOW itself is the one named, where there is one."""
    sure, near = fires(avg)[0], fires(avg, MARGIN)[0]
    fired = sure[-1] if sure else None
    if not near or (fired and fired[1] >= near[-1][1]):
        return fired, None
    low, at = near[-1]
    since = max(SETTLE, at - WITHIN, fired[1] + 1 if fired else 0)
    return fired, (max((i for i in range(since, at) if avg[i] < LOW), default=low), at)


def clear(avg: list[float], event: tuple[int, int]) -> bool:
    """Whether a signal also fired with both lines a point (MARGIN) harder, so
    that the exchange's count cannot say otherwise. It can have gone on rising."""
    return any(low <= event[0] and at >= event[1] for low, at in fires(avg, -MARGIN)[0])


def _pct(share: float) -> float:
    return round(100 * share, 1)


def _average(avg: float) -> float:
    """In %, with a second decimal where one alone would put it on a line."""
    return round(100 * avg, 2) if _pct(avg) in (_pct(LOW), _pct(HIGH)) else _pct(avg)


def reading(days: list[dict]) -> dict | None:
    """Where it stands after the last of these sessions (oldest first): "fired"
    for SAID_FOR sessions, "armed" while it still can, "close" for SAID_FOR
    sessions when it was too close to call, else "waiting". "low": the last
    session under LOW, "best": the highest average within reach of it. None
    while the average has not settled."""
    if len(days) <= SETTLE:
        return None
    avg, last = averages(days), len(days) - 1
    (fired, close), low = events(avg), fires(avg)[1]

    def at(i: int) -> dict:
        return {"day": days[i]["date"], "average_pct": _average(avg[i])}

    def told(event: tuple[int, int] | None) -> dict | None:
        return {**at(event[1]), "low": at(event[0]), "sessions": event[1] - event[0]} if event else None

    def lately(event: tuple[int, int] | None) -> bool:
        return event is not None and last - event[1] < SAID_FOR

    def highest(low: int) -> int:
        return max(range(low + 1, min(low + WITHIN, last) + 1), key=lambda i: avg[i])

    if close:
        close = close[0], highest(close[0])
    left = 0 if low is None else max(0, WITHIN - (last - low))
    needs, alone = (needed(avg[last], n) if left else None for n in (left, 1))
    under = max((i for i in range(SETTLE, last + 1) if avg[i] < LOW), default=None)
    now = days[last]
    return {**at(last), "up": now["up"], "down": now["down"], "share_pct": _pct(now["up"] / (now["up"] + now["down"])),
            "state": "fired" if lately(fired) else "armed" if needs is not None else "close" if lately(close) else "waiting",
            "fired": told(fired) and {**told(fired), "clear": clear(avg, fired)}, "close": told(close) if lately(close) else None,
            "low": None if under is None else at(under), "best": None if under in (None, last) else at(highest(under)), "left": left,
            "needs_pct": None if needs is None else _pct(needs), "chance_pct": None if needs is None else chance(avg[last], left),
            "next_pct": None if alone is None else _pct(alone), "next_chance_pct": None if alone is None else chance(avg[last], 1)}


# ---------------------------------------------------------------- the count

def moves(bars: pd.DataFrame, days: list[date]) -> dict[date, tuple[int, int]]:
    """How many issues closed above, and below, their own last close before, on
    each of `days`. `bars`: a "close" by (symbol, time). What did not trade that day, or not before, is not counted."""
    closes = bars["close"].astype(float).unstack(level=0).sort_index()
    closes.index = [t.tz_convert(ET).date() for t in closes.index]
    closes = closes.where(closes > 0)
    went = closes - closes.ffill().shift(1)
    return {d: (int((went.loc[d] > 1e-6).sum()), int((went.loc[d] < -1e-6).sum())) if d in went.index else (0, 0) for d in days}


def _issues() -> list[str]:
    from src.data import client
    from src.scanner import whole_market
    return sorted({a["symbol"] for a in whole_market._assets(EXCHANGE) if a.get("exchange") == EXCHANGE and client.stock_symbol_ok(a.get("symbol"))})


def _bars(issues: list[str], start: datetime, end: datetime) -> pd.DataFrame:
    """Their daily bars, asked for twice before giving up. Splits only: the
    exchange holds a stock that pays a dividend against its last close as it was."""
    from alpaca.data.enums import Adjustment, DataFeed
    from alpaca.data.timeframe import TimeFrame
    from src.data import client
    for last_try in (False, True):
        try:
            bars = client._stock_bars(client._get_data_client(), issues, timeframe=TimeFrame.Day, start=start, end=end,
                                      adjustment=Adjustment.SPLIT, feed=DataFeed.SIP)[1]
            if len(issues) == CHUNK and not len(bars):              # a few that nobody trades can have none
                raise RuntimeError(f"no prices at all of {len(issues)} issues")
            return bars
        except Exception:
            if last_try:
                raise
            time.sleep(5 * PAUSE)


def _count(days: list[date], now: datetime, records: list[dict]) -> list[dict]:
    """The record of each of these sessions. Raises when a request fails, or
    when the prices of one are not all there (against the others, and the ten
    of `records` before): nothing is kept then. After WAIT days, with a later
    session to go on, what there is has to do, or the session is left out: of
    the average, and of the WITHIN sessions that the signal has."""
    issues, up, down = _issues(), Counter(), Counter()
    start = datetime.combine(days[0] - timedelta(days=LOOK_BACK), dtime(0), ET)
    for i in range(0, len(issues), CHUNK):
        if i:
            time.sleep(PAUSE)
        bars = _bars(issues[i:i + CHUNK], start, now - FEED_BEHIND)
        for d, (rose, fell) in (moves(bars, days) if len(bars) else {}).items():
            up[d] += rose
            down[d] += fell
    moved = {d: up[d] + down[d] for d in days}
    usual = statistics.median([*moved.values(), *(r["up"] + r["down"] for r in records[-10:])])
    for d in days:
        if moved[d] < max(LEAST, ENOUGH * usual) and (d == days[-1] or (now.date() - d).days < WAIT):
            raise RuntimeError(f"only {moved[d]} of {len(issues)} issues have a change on {d}")
    if gone := [str(d) for d in days if moved[d] < LEAST]:
        logger.warning("Breadth thrust: left out, too few prices: %s", ", ".join(gone))
    return [{"id": str(d), "date": str(d), "up": up[d], "down": down[d]} for d in days if moved[d] >= LEAST]


# ---------------------------------------------------------------- once a day

def _store():
    from src.scanner import scorecard                   # not at the top: it brings the broker's library along
    with _making:
        _mem["store"] = _mem["store"] or scorecard.Store(KEY, MOST, 3650)
        return _mem["store"]


def _records() -> list[dict]:
    """The sessions counted, oldest first. Raises when they cannot be read.
    Nothing from before the "first" of the latest count from scratch: when that
    one could not be stored, the older ones are still there, with a gap between."""
    from src.data.redis_store import _get_redis
    from src.scanner import scorecard
    got = scorecard._load(_store())
    if not _store().read_ok and _get_redis() is not None:
        raise RuntimeError("the counts could not be read")
    got = sorted(got, key=lambda r: r["date"])
    return got[max((i for i, r in enumerate(got) if r.get("first")), default=0):]


def _last_closed(now: datetime) -> date | None:
    """The latest session whose closes can be read. None while the exchange's calendar cannot be."""
    from src.data import sessions
    for back in range(8):
        day = now.date() - timedelta(days=back)
        close = sessions.close_of(day)
        if not sessions.known(day):
            return None
        if close is not None and now >= datetime.combine(day, close, ET) + READY:
            return day
    return None


def _to_count(records: list[dict], last: date) -> list[date] | None:
    """The sessions up to `last` that are not counted yet, oldest first: all
    since the latest that is, however long the server slept, and some more than
    FIRST at the start. None while the exchange's calendar cannot be read."""
    from src.data import sessions
    first = date.fromisoformat(records[-1]["date"]) + timedelta(days=1) if records else last - timedelta(days=FIRST * 7 // 5 + 14)
    sessions.close_of(first)                            # reads the calendar that far back
    if first <= last and not (sessions.known(first) and sessions.known(last)):
        return None
    return [d for n in range((last - first).days + 1) if sessions.close_of(d := first + timedelta(days=n)) is not None]


def _ahead(state: dict) -> list[date]:
    """The sessions left for it to fire on. None of them while the exchange's calendar cannot be read."""
    from src.scanner.next_green_record import sessions_after
    return sessions_after(date.fromisoformat(state["day"]), state["left"]) if state["left"] else []


def due(now: datetime | None = None) -> bool:
    """Whether a close has not been dealt with, and no run failed within RETRY_EVERY."""
    if _mem["failed_at"] is not None and time.monotonic() - _mem["failed_at"] < RETRY_EVERY:
        return False
    last = _last_closed((now or datetime.now(ET)).astimezone(ET))
    return last is not None and _mem["done_for"] != last


def run(now: datetime | None = None) -> str | None:
    """Count the sessions that are not counted, and send what there is to say.
    Returns what was done, or None. Raises when something cannot be read or sent; due() then waits."""
    with _lock:
        try:
            return _run((now or datetime.now(ET)).astimezone(ET))
        except Exception:
            _mem["failed_at"] = time.monotonic()
            raise


def _run(now: datetime) -> str | None:
    from src.scanner import scorecard
    last = _last_closed(now)
    if last is None:
        return None
    records, done = _records(), []
    days = _to_count(records, last)
    if days is None:
        raise RuntimeError("the exchange's calendar could not be read")
    if len(days) > FIRST:                               # at the start; and after so long a sleep it begins afresh, for the average must not go on over a gap
        records, days = [], days[-FIRST:]
    if days:
        new = _count(days, now, records)
        if not records:
            new[0]["first"] = True
        records += new
        scorecard._save(records, _store())
        done.append(f"{len(new)} counted, the average {_average(averages(records)[-1])}% on {last}")
    if said := _tell(records):
        done.append(said)
    _mem.update(failed_at=None, done_for=last)
    return "; ".join(done) or None


# ---------------------------------------------------------------- the message

def _day(day: str) -> str:
    d = date.fromisoformat(day)
    return f"{d:%a %b} {d.day}"


def message(kind: str, low: dict, at: dict, left: int = 0, until: date | None = None) -> str:
    """What Telegram gets on the day it "fired", or was too "close" to call; `left`: the sessions it can still fire on, `until`: the last of them, where it is known."""
    n, year, usual = len(RECORD["signals"]), RECORD["average"][-1], RECORD["any_day"][-1]
    if kind == "fired":
        return (f"Breadth thrust: it fired at the close of {_day(at['day'])}.\n"
                f"The share of NYSE stocks that rose, averaged over about 10 days, went from {low['average_pct']}% on {_day(low['day'])} to {at['average_pct']}%.\n"
                f"It is rare: {n} times from 1965 to 2025. A year later the S&P 500 was higher each time, by {year}% on average (from any day: {usual}%). "
                f"{n} cases are few, and it says nothing about a single stock.\n"
                f"This is the app's own count, which can be a point off the exchange's: see whether others report it too. More on the Index Outlook page.")
    nearly = RECORD["nearly"]
    worst = nearly["worst"]
    by = f" until {_day(str(until))}" if until else ""
    still = f" By the app's count it can still fire{by} ({left} session{'s' if left > 1 else ''} left)." if left else ""
    return (f"Breadth thrust: too close to call at the close of {_day(at['day'])}.\n"
            f"The share of NYSE stocks that rose, averaged over about 10 days, went from {low['average_pct']}% on {_day(low['day'])} to {at['average_pct']}%. It has to go from under "
            f"{_pct(LOW):g}% to over {_pct(HIGH)}%, and the app's count can be a point off the exchange's: see whether others report it.{still}\n"
            f"Without that it is no signal: {nearly['times']} times from {RECORD['from'][:4]} to {RECORD['to'][:4]} it came this close and no further. A year later the S&P 500 "
            f"was up {nearly['average'][-1]}% on average (from any day: {usual}%), and down {-worst['pct']}% after {date.fromisoformat(worst['day']):%B %Y}.")


def _tell(records: list[dict]) -> str | None:
    """Send what is new and not told: first sent, then marked. A mark that is
    not stored lets it go out once more the next day: better twice than never.
    Raises when it cannot go out now, and gives a message up after MOST_SENDS."""
    from src.notifications import morning_message
    from src.scanner import scorecard
    avg, state = averages(records), reading(records)
    for kind, event in zip(("fired", "close"), events(avg)):
        if event is None or len(records) - 1 - event[1] >= TELL_WITHIN or records[event[1]].get("told"):
            continue
        low, at = ({"day": records[i]["date"], "average_pct": _average(avg[i])} for i in event)
        what = f"{kind} on {at['day']}"
        if why := morning_message.held_back():
            raise RuntimeError(f"{what}, but not told: {why}")
        if _mem["sends"][what] >= MOST_SENDS:
            return f"{what}, given up: Telegram did not take the message"
        _mem["sends"][what] += 1
        left = state["left"] if state["state"] == "armed" else 0
        ahead = _ahead(state) if left else []
        if not morning_message._send(message(kind, low, at, left, ahead[-1] if ahead else None)):
            raise RuntimeError(f"{what}, but Telegram did not take the message")
        records[event[1]]["told"] = kind
        scorecard._save(records, _store())
        return f"told: {what}"
    return None


# ---------------------------------------------------------------- the page

def view(now: datetime | None = None) -> dict:
    """GET /market/breadth-thrust. Never raises. "until": the last session it
    can still fire on; "waiting": sessions that are over and not counted yet
    (None while the calendar cannot be read)."""
    out = {"ok": True, "low_pct": _pct(LOW), "high_pct": _pct(HIGH), "within": WITHIN, "margin_pct": _pct(MARGIN), "now": None, "next": None, "until": None,
           "days": [], "waiting": [], "record": RECORD}
    try:
        records, last = _records(), _last_closed((now or datetime.now(ET)).astimezone(ET))
        state = reading(records)
        if state is None:
            return out
        missing = _to_count(records, last) if last else None
        ahead = _ahead(state)
        rows = [{"day": r["date"], "up": r["up"], "down": r["down"], "share_pct": _pct(r["up"] / (r["up"] + r["down"])), "average_pct": _average(a)}
                for r, a in zip(records, averages(records))]
        return {**out, "now": state, "next": str(ahead[0]) if ahead else None, "until": str(ahead[-1]) if ahead else None, "days": rows[-SHOWN:],
                "waiting": None if missing is None else [str(d) for d in missing]}
    except Exception as e:
        logger.warning("Breadth thrust: not shown: %s: %s", type(e).__name__, str(e)[:160])
        return {**out, "ok": False}
