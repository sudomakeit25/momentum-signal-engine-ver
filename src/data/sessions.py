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
BACK_DAYS = 100          # the scorecard grades alerts up to 40 days back and reads 90 days
AHEAD_DAYS = 14
RETRY_SECONDS = 300

_lock = threading.Lock()
_closes: dict[date, dtime] = {}            # session date -> its close
_known: tuple[date, date] | None = None    # the dates the calendar has been read for
_retry_at = 0.0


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
    """The regular close of `day`, New York time; None when it is not a session."""
    global _known, _retry_at
    if isinstance(day, datetime):
        day = day.date()
    with _lock:
        if _known is not None and _known[0] <= day <= _known[1]:
            return _closes.get(day)
        if time.monotonic() < _retry_at:
            return _fallback(day)
        # Read once for every day asked so far and this one, so asking about
        # an old day and then today again does not read twice.
        start, end = day - timedelta(days=BACK_DAYS), day + timedelta(days=AHEAD_DAYS)
        if _known is not None:
            start, end = min(start, _known[0]), max(end, _known[1])
        try:
            closes = _read(start, end)
        except Exception as e:
            _retry_at = time.monotonic() + RETRY_SECONDS
            logger.warning("Exchange calendar unreadable (%s: %s); assuming weekdays close at 16:00",
                           type(e).__name__, str(e).splitlines()[0][:120] if str(e) else "")
            return _fallback(day)
        _closes.clear()
        _closes.update(closes)
        _known = (start, end)
        return _closes.get(day)


def is_session(day: date) -> bool:
    return close_of(day) is not None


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
