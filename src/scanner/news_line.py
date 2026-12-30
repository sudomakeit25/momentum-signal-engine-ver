"""The line of important news that runs across the top of every page of the
web app: the coming dates that move the whole market, days without a session,
and the newest headlines about the market as a whole.

The dates need no request (src/data/market_dates.py). The headlines come from
the news page's feeds, and a feed that does not answer costs its headlines,
never the dates.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from src.data import sessions
from src.data.market_dates import DATES, ET, KNOWN_UNTIL

logger = logging.getLogger("mse.news_line")

WEEK = 7                    # calendar days, today included, whose dates are all shown
AT_LEAST = 3                # dates shown however far off they are
HEADLINES = 5
MAX_AGE = timedelta(hours=24)
READ_EVERY = 5 * 60         # seconds between two looks at the feeds, also when they failed
WAIT = 2.0                  # seconds the dates wait for the headlines: later ones come with the page's next request
# A headline is about the market, not about one company, when it names what
# moves all of it. "Stocks", "markets", "bonds", "oil" and "yields" count only
# where a sentence starts with them: "6 stocks that look attractive" is a list
# of tips. "Fed" needs its capital: people are fed up with banks and brothers.
MARKET = re.compile(
    r"(?:^|: )(?:(?:u\.?s\.? )?stocks?(?! to (?:buy|own|sell|watch)\b)|markets|bonds|oil|yields)\b|"
    r"\b(?:(?-i:Fed|FED)(?! up\b)|federal reserve|fomc|(?:interest|mortgage) rates?|rate (?:cut|hike|decision)s?|"
    r"inflation|cpi|ppi|pce|(?:consumer|producer|wholesale) prices|retail sales|jobs report|payrolls?|unemployment|jobless|gdp|recession|"
    r"tariffs?|treasur(?:y|ies)|bond (?:yields?|markets?)|s&p 500|nasdaq|dow(?! inc\b)|wall street|stock (?:markets?|futures)|"
    r"(?:global|world|asian|european) (?:markets|stocks)|oil prices?|crude|opec|bitcoin|crypto|government shutdown|debt ceiling)\b", re.I)

_read_at = float("-inf")
_reader: threading.Thread | None = None     # the last one that read the feeds
_kept: list[dict] = []                      # newest first


def _item(kind: str, title: str, day=None, at: datetime | None = None, url: str | None = None, source: str | None = None) -> dict:
    return {"kind": kind, "title": title, "day": str(day) if day else None, "at": at.isoformat() if at else None,
            "url": url, "source": source}


def dates(now: datetime) -> list[dict]:
    """The dates and the days without a full session, in order: everything
    from today on within a week, and at least the next AT_LEAST dates. One of
    today stays until midnight in New York."""
    today = now.astimezone(ET).date()
    until = today + timedelta(days=WEEK)
    ahead = [d for d in DATES if d.at.date() >= today]
    week = sum(d.at.date() < until for d in ahead)
    out = [(d.at, _item("date", d.title, d.at.date(), d.at, d.url)) for d in ahead[:max(week, AT_LEAST)]]
    for day in (today + timedelta(days=i) for i in range(WEEK)):
        close = sessions.close_of(day)                          # a calendar that cannot be read has no holidays
        if day.weekday() > 4:
            continue
        if close is None:
            out.append((datetime.combine(day, datetime.min.time(), ET), _item("closed", "US stock market closed", day)))
        elif close < sessions.REGULAR_CLOSE:
            at = datetime.combine(day, close, ET)
            out.append((at, _item("closed", "US stock market closes early", day, at)))
    out = [item for _, item in sorted(out, key=lambda x: x[0])]
    if today.replace(day=1) >= KNOWN_UNTIL.replace(day=1):
        out.append(_item("note", f"Fed and report dates after {KNOWN_UNTIL:%B} {KNOWN_UNTIL.day}, {KNOWN_UNTIL.year} are not in the app yet"))
    return out


def _published(text) -> datetime | None:
    """A feed's date: "Wed, 30 Dec 2026 14:22:00 GMT" or "2026-12-30T14:22:00Z"."""
    for read in (parsedate_to_datetime, datetime.fromisoformat):
        try:
            when = read(str(text))
            return when if when.tzinfo else when.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            pass
    return None


def _read() -> list[dict]:
    """The feeds' headlines about the market, newest first, each once."""
    from src.scanner.news_sentiment import fetch_news
    found, seen, out = [], set(), []
    for a in fetch_news(max_age=READ_EVERY / 2):        # the pages keep them for 15 minutes
        title, when, link = " ".join(str(a.get("title") or "").split()), _published(a.get("pub_date")), str(a.get("link") or "")
        if when and MARKET.search(title):
            found.append((when, _item("news", title[:200], at=when, url=link if link.startswith(("https://", "http://")) else None,
                                      source=a.get("source"))))
    for _, item in sorted(found, key=lambda x: x[0], reverse=True):
        if item["title"].lower() not in seen:
            seen.add(item["title"].lower())
            out.append(item)
    return out


def _refresh() -> None:
    global _kept
    try:
        _kept = _read() or _kept
    except Exception as e:
        logger.warning("News line: headlines unavailable: %s", str(e)[:160])


def _read_when_due() -> bool:
    """One request has the feeds read, and waits WAIT at most; the others go
    on with what there is. True while they are still being read: from the live
    server that took them up to a quarter of a minute."""
    global _read_at, _reader
    if time.monotonic() - _read_at >= READ_EVERY:
        _read_at = time.monotonic()
        _reader = reader = threading.Thread(target=_refresh, name="news-line", daemon=True)
        reader.start()
        reader.join(WAIT)
    return _reader is not None and _reader.is_alive()


def headlines(now: datetime) -> list[dict]:
    """The newest HEADLINES of the last MAX_AGE. When the feeds do not answer,
    those read before go on being shown until they are too old."""
    ahead = -timedelta(hours=1)             # a feed's clock may be
    return [item for item in _kept if ahead <= now - datetime.fromisoformat(item["at"]) <= MAX_AGE][:HEADLINES]


def view(now: datetime | None = None) -> dict:
    """"items": [{kind, title, day, at, url, source}], the dates first and then
    the headlines; "reading": newer headlines are on their way, ask again soon."""
    now = now or datetime.now(timezone.utc)
    reading = _read_when_due()              # first: headlines that come in from here on are asked for again
    return {"items": dates(now) + headlines(now), "reading": reading}
