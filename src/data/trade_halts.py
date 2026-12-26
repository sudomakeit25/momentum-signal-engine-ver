"""Trading halts on every US exchange, from Nasdaq's free feed.

The feed carries the day's halts and older ones not yet lifted, on NYSE and
the other exchanges too. Nasdaq asks readers not to come more than once a
minute (its <ttl> is 1), so one reading is kept for a minute whoever asks.

A halt of the whole market can put every stock on the list, thousands of rows
of more than a kilobyte: it is taken apart row by row, never held as a whole
tree (the server has 512 MB).
"""

from __future__ import annotations

import io
import logging
import re
import threading
import time
import xml.etree.ElementTree as XML
from datetime import datetime
from zoneinfo import ZoneInfo

from src.data.public_feeds import FeedError, get_bytes

logger = logging.getLogger("mse.halts")
ET = ZoneInfo("America/New_York")
URL = "https://www.nasdaqtrader.com/rss.aspx?feed=tradehalts"
MAX_BYTES = 24 * 1024 * 1024
WHOLE_SECONDS = 10              # a page waits for this read
KEEP_SECONDS = 60
_NS = "{http://www.nasdaqtrader.com/}"
_SYMBOL = re.compile(r"[A-Z][A-Z0-9.\-/=+^]{0,14}\Z")

VOLATILITY, MARKET_WIDE = "volatility", "market"
_PAUSE = "a volatility pause after a fast price move, usually five minutes"
PAUSES = ("LUDP", "LUDS", "M", "T5", "T7")
MARKET_ENDING, MARKET_STILL = "MWCQ", "MWC0"
# Nasdaq's codes (nasdaqtrader.com, "Trade Halt Codes", read 2026-12-26). The
# ones that say a halt is ending carry its time to resume in the same row.
REASONS = {
    "LUDP": _PAUSE, "LUDS": _PAUSE, "M": _PAUSE, "T5": _PAUSE,
    "T7": "a volatility pause, with quotes back but no trading yet",
    "T1": "news from the company is on its way",
    "T2": "the company's news is out and being read",
    "T3": "the news is out and a time to resume is set",
    "T6": "unusual market activity",
    "T8": "a fund whose holdings are halted",
    "T12": "the exchange asked the company for more information",
    "H4": "the company does not meet the exchange's rules",
    "H9": "the company is behind with its reports",
    "H10": "suspended by the SEC",
    "H11": "a regulator's concern",
    "O1": "an operational problem",
    "IPO1": "a new listing that has not opened yet",
    "M1": "a corporate action",
    "M2": "no quotation available",
    "MWC1": "the whole market is halted after a 7% fall in the S&P 500",
    "MWC2": "the whole market is halted after a 13% fall in the S&P 500",
    "MWC3": "the whole market is halted for the day after a 20% fall in the S&P 500",
    MARKET_STILL: "the whole market is still halted from the day before",
    MARKET_ENDING: "the halt of the whole market is ending",
    "D": "removed from the exchange",
    "R4": "the exchange's questions about its listing are settled, and trading is to resume",
    "R9": "its reports to the SEC are in order again, and trading is to resume",
    "C3": "no news came from the company, and trading is to resume",
    "C4": "it meets the exchange's rules again, and trading is to resume",
    "C9": "it has handed in what the exchange asked for, and trading is to resume",
    "C11": "another regulator has ended its halt, and trading is to resume",
    "R1": "a new listing can be traded",
    "R2": "it can be traded again",
    "IPOQ": "a new listing, with quotes only so far",
    "IPOE": "a new listing whose first trade was put back",
}

_lock = threading.Lock()
_mem: dict = {"at": 0.0, "rows": None, "unread": [], "whole": False, "read_at": None, "error": None}


def _kind(code: str) -> str:
    if code.startswith("MWC"):
        return MARKET_WIDE
    return VOLATILITY if code in PAUSES else "other"


def _when(day: str, clock: str) -> str | None:
    """"12/24/2026", "16:50:00.000" as New York time, or None."""
    try:
        at = datetime.strptime(f"{day.strip()} {clock.strip().split('.')[0]}", "%m/%d/%Y %H:%M:%S")
    except ValueError:
        return None
    return at.replace(tzinfo=ET).isoformat(timespec="seconds")


def _row(item) -> dict | None:
    """One halt, "halted_at" None when its time cannot be read; None without a stock."""
    def text(name: str) -> str:
        return (item.findtext(_NS + name) or "").strip()
    symbol, code = text("IssueSymbol").upper(), text("ReasonCode").upper()
    if not _SYMBOL.match(symbol):
        return None
    resumes_on = text("ResumptionDate")
    return {"symbol": symbol, "name": text("IssueName"), "market": text("Market"), "code": code,
            "kind": _kind(code), "why": REASONS.get(code, f"reason code {code}" if code else "no reason given"),
            "halted_at": _when(text("HaltDate"), text("HaltTime")), "quotes_at": _when(resumes_on, text("ResumptionQuoteTime")),
            "resumes_at": _when(resumes_on, text("ResumptionTradeTime"))}


def parse(body: bytes) -> dict:
    """{"rows": the feed's halts, newest first, "unread": the stocks listed
    with a time that cannot be read, "whole": whether it lists as many as it
    says}. A halt on two rows counts once, with the latest time to resume.
    FeedError when it is not the feed: an error page must not read as "nothing
    is halted"."""
    halts, unread, items, said, path, channel = {}, [], 0, "", [], None
    try:
        for event, element in XML.iterparse(io.BytesIO(body), events=("start", "end")):
            if event == "start":
                path.append(element.tag)
                if path == ["rss", "channel"]:
                    channel = element
            else:
                if path == ["rss", "channel", _NS + "numItems"]:
                    said = (element.text or "").strip()
                elif path == ["rss", "channel", "item"]:
                    items += 1
                    row = _row(element)
                    if row and row["halted_at"]:
                        key = (row["symbol"], row["halted_at"], row["kind"] == MARKET_WIDE and row["code"])     # of the whole market: its end is a row too
                        if key not in halts or (row["resumes_at"] or "") > (halts[key]["resumes_at"] or ""):
                            halts[key] = row
                    elif row:
                        unread.append(row["symbol"])
                    channel.clear()             # what was read is let go
                path.pop()
    except XML.ParseError as e:
        raise FeedError(f"not a feed ({e})") from None
    if channel is None:
        raise FeedError("not the halts feed")
    whole = not said.isdecimal() or items >= int(said)
    if not whole or unread:
        logger.warning("Trading halts: %d rows of the %s it says, %d with a time that could not be read", items, said or "?", len(unread))
    return {"rows": sorted(halts.values(), key=lambda r: (r["halted_at"], r["symbol"]), reverse=True), "unread": unread, "whole": whole}


def halted_now(row: dict, now: datetime) -> bool:
    """Whether trading has not resumed at `now`."""
    return row["resumes_at"] is None or datetime.fromisoformat(row["resumes_at"]) > now


def current(now_mono: float | None = None) -> dict:
    """{"ok", "rows", "unread", "whole", "read_at", "error"}: the feed (see
    parse), read at most once every KEEP_SECONDS. After a failed reading "ok"
    is False and there are no rows: an old list would show a stock as halted
    that trades again."""
    now_mono = time.monotonic() if now_mono is None else now_mono
    with _lock:
        if _mem["read_at"] is None or now_mono - _mem["at"] >= KEEP_SECONDS:
            _mem.update(at=now_mono, read_at=datetime.now(tz=ET).isoformat(timespec="seconds"))
            try:
                _mem.update(parse(get_bytes(URL, MAX_BYTES, WHOLE_SECONDS)), error=None)
            except FeedError as e:
                logger.warning("Trading halts not read: %s", e)
                _mem.update(rows=None, unread=[], whole=False, error=str(e))
        return {"ok": _mem["rows"] is not None, "rows": list(_mem["rows"] or []), "unread": list(_mem["unread"]), "whole": _mem["whole"],
                "read_at": _mem["read_at"], "error": _mem["error"]}
