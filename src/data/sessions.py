"""The exchange's sessions and their closing times, from Alpaca's calendar.

Most days the regular session is 09:30 to 16:00 New York time. A few days a
year close at 13:00 (the day after Thanksgiving, Christmas Eve) and some
weekdays are holidays. Code that assumed 16:00 on every weekday kept sending
alerts until 15:45 on half-days, built from the thin trades after the 13:00
close, graded them against after-hours prints, and scanned on holidays.

`close_of(day)` is the one place to ask. It reads a few months of the
calendar in one request and answers from memory after that. When the calendar
cannot be read it falls back to "weekdays, 16:00" (what the code assumed
before) and asks again after RETRY_SECONDS.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import date, datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

logger = logging.getLogger("mse.sessions")

ET = ZoneInfo("America/New_York")
REGULAR_OPEN = dtime(9, 30)
REGULAR_CLOSE = dtime(16, 0)

# Calendar days to ask for to be sure of a year of daily bars (252 sessions):
# 380 days hold about 261. Several pages asked for 200 to 260 calendar days
# (138 to 179 bars) and then looked for a 200-day average or a 52-week high
# in them, so "above the 200-day average" was always 0%, the "200" average
# was the 50, and a year's return could never be worked out.
YEAR_OF_BARS_DAYS = 380
BACK_DAYS = 100          # the scorecard grades alerts up to 40 days back and reads 90 days
AHEAD_DAYS = 14
RETRY_SECONDS = 300
WAIT_SECONDS = 5.0       # how long a caller waits for another thread's read before falling back

_lock = threading.Lock()                   # guards the names below; never held across the request
_closes: dict[date, dtime] = {}            # session date -> its close
_known: tuple[date, date] | None = None    # the dates the calendar has been read for
_retry_at = 0.0
_reading = False                           # a thread is asking Alpaca right now
_reading_since = 0.0                       # since then


def _read(start: date, end: date) -> dict[date, dtime]:
    """{session date: close} from Alpaca's calendar. Raises when unreadable."""
    from alpaca.trading.requests import GetCalendarRequest

    from src.data.client import _get_trading_client
    days = _get_trading_client().get_calendar(GetCalendarRequest(start=start, end=end))
    out = {d.date: d.close.time() for d in days}
    if not out:
        raise ValueError(f"empty calendar for {start} to {end}")
    return out


def _fallback(day: date) -> dtime | None:
    return REGULAR_CLOSE if day.weekday() < 5 else None


def close_of(day: date) -> dtime | None:
    """The regular close of `day`, New York time; None when it is not a session.

    One thread at a time asks Alpaca, without holding the lock: the request
    can take a minute when Alpaca does not answer, and the callers include
    the auto-trader's 30-second guard. A caller that finds another thread
    asking waits for its answer until WAIT_SECONDS after that one began, then
    uses the fallback: a page that asks about twenty days waits once."""
    global _known, _retry_at, _reading, _reading_since
    if isinstance(day, datetime):
        day = day.date()
    give_up = time.monotonic() + WAIT_SECONDS
    while True:
        with _lock:
            if _known is not None and _known[0] <= day <= _known[1]:
                return _closes.get(day)
            if time.monotonic() < _retry_at:
                return _fallback(day)
            if not _reading:
                _reading, _reading_since = True, time.monotonic()
                # Read once for every day asked so far and this one, so asking
                # about an old day and then today again does not read twice.
                start, end = day - timedelta(days=BACK_DAYS), day + timedelta(days=AHEAD_DAYS)
                if _known is not None:
                    start, end = min(start, _known[0]), max(end, _known[1])
                break
            give_up = min(give_up, _reading_since + WAIT_SECONDS)
        if time.monotonic() >= give_up:
            return _fallback(day)
        time.sleep(0.02)
    closes, error = None, None
    try:
        closes = _read(start, end)
    except Exception as e:
        error = e
    finally:
        with _lock:
            _reading = False
            if closes is not None:
                _closes.clear()
                _closes.update(closes)
                _known = (start, end)
            else:
                _retry_at = time.monotonic() + RETRY_SECONDS
    if closes is None:
        logger.warning("Exchange calendar unreadable (%s: %s); assuming weekdays close at 16:00",
                       type(error).__name__, str(error).splitlines()[0][:120] if str(error) else "")
        return _fallback(day)
    return closes.get(day)


def is_session(day: date) -> bool:
    return close_of(day) is not None


def known(day: date) -> bool:
    """Whether close_of(day) is answered from the calendar, not the
    "weekdays, 16:00" fallback. For code that keeps what it computes: the
    Scorecard grades a record once, so it must not grade a half-day with the
    fallback's close."""
    if isinstance(day, datetime):
        day = day.date()
    with _lock:
        return _known is not None and _known[0] <= day <= _known[1]


def _et(now: datetime | None) -> datetime:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(ET)


def is_open(now: datetime | None = None) -> bool:
    """Inside the regular session of a trading day: 09:30 up to its close."""
    et = _et(now)
    close = close_of(et.date())
    return close is not None and REGULAR_OPEN <= et.time() < close
