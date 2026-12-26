"""What a company filed with the SEC lately, in plain words.

Source: data.sec.gov's list of a company's filings (free, no key), read by
the company's number (its CIK). The SEC's own list of tickers and numbers is
on a host that refuses programs without a contact address, so the numbers of
the stocks followed are kept here. Each was read back from the SEC on
2026-12-26 with its ticker, and read() checks the ticker again every time: a
company that changes its ticker (Bitfarms became Keel, KEEL) stops being read
under the old one instead of being shown as someone else.

Left out are insiders' own trades (Forms 3, 4, 5 and 144) and funds' holdings
(Schedule 13G): 244 papers in the three months to 2026-12-26 of the 16 coin
stocks, against 79 8-Ks and 7 papers to sell securities. Every other form is
kept, a rare one as "a filing of type ...".

"important" marks what an alert is worth sending for on any stock: a sale of
shares or notes, new debt, results, a deal, a delisting notice, a change of
control, auditor or top people. Not marked: the "information for investors"
and "other news" 8-Ks, which MSTR and BMNR send nearly every week, papers for
shareholder votes, and amendments. A foreign company (BTDR) reports all of
this on one form, the 6-K, and the SEC's list does not say what is in it, so
every 6-K is marked.

The same paper is on the lists of both companies it concerns. A Schedule 13D
on RIOT's list says who holds RIOT, or that RIOT holds somebody else: the
number of the company held (005-...) is in the row only on the list of the
company held.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
from zoneinfo import ZoneInfo

from src.data.public_feeds import FeedError, get_bytes

ET = ZoneInfo("America/New_York")
_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
MAX_BYTES = 12 * 1024 * 1024
KEEP_DAYS = 90                  # filings older than this are not kept

CIKS = {
    # the coin stocks
    "CLSK": 827876, "MSTR": 1050446, "COIN": 1679788, "MARA": 1507605, "RIOT": 1167419, "HUT": 1964789,
    "IREN": 1878848, "CIFR": 1819989, "WULF": 1083301, "CORZ": 1839341, "BTDR": 1899123, "BTBT": 1710350,
    "GLXY": 1859392, "HOOD": 1783879, "BMNR": 1829311, "SBET": 1981535, "KEEL": 1812477, "HIVE": 1720424,
    "CAN": 1780652, "APLD": 1144879,
    # others often on a watchlist
    "NVDA": 1045810, "AVGO": 1730168, "TSLA": 1318605, "AAPL": 320193, "MSFT": 789019, "AMZN": 1018724,
    "META": 1326801, "GOOGL": 1652044, "GOOG": 1652044, "AMD": 2488, "PLTR": 1321655, "SMCI": 1375365,
    "NFLX": 1065280, "INTC": 50863, "MU": 723125, "RKLB": 1819994, "ASTS": 1780312, "LUNR": 1844452,
    "SOFI": 1818874, "NBIS": 1513845, "CRWV": 1769628,
}

# 8-K items: what each says, and whether it is worth an alert on any stock.
ITEMS = {
    "1.01": ("signed a major agreement", True),
    "1.02": ("ended a major agreement", True),
    "1.03": ("bankruptcy or receivership", True),
    "1.05": ("a cybersecurity incident", True),
    "2.01": ("completed buying or selling a business or assets", True),
    "2.02": ("reported results", True),
    "2.03": ("took on debt", True),
    "2.04": ("a debt fell due early", True),
    "2.05": ("job cuts or closures", True),
    "2.06": ("a write-down of assets", True),
    "3.01": ("a delisting notice, or a move to another exchange", True),
    "3.02": ("sold shares, or notes that can turn into shares, privately", True),
    "3.03": ("changed shareholders' rights, as with a share split or a new class of shares", True),
    "4.01": ("changed its auditor", True),
    "4.02": ("earlier accounts should not be relied on", True),
    "5.01": ("control of the company changed", True),
    "5.02": ("a change among directors or top executives, or in their pay", True),
    "5.03": ("changed its charter or bylaws, or its financial year", False),
    "5.07": ("results of a shareholder vote", False),
    "7.01": ("information for investors", False),
    "8.01": ("other news the company chose to report", False),
}
CONVERTIBLE = {"2.03", "3.02"}          # both in one 8-K: how a sale of convertible notes is reported

SALE, NEWS, REPORT, HOLDER, DEAL = "sale", "news", "report", "holder", "deal"
LEFT_OUT = {"3", "4", "5", "144", "SC 13G", "SCHEDULE 13G"}
_SHELF = "filed to be able to sell shares or other securities (a shelf registration)"
FORMS = {
    "S-1": (SALE, "registered shares or other securities for sale", True),
    "F-1": (SALE, "registered shares or other securities for sale", True),
    "S-3": (SALE, _SHELF, True),
    "F-3": (SALE, _SHELF, True),
    "S-3ASR": (SALE, _SHELF + ", in force at once", True),
    "F-3ASR": (SALE, _SHELF + ", in force at once", True),
    "424B1": (SALE, "terms of a sale of shares or other securities", True),
    "424B2": (SALE, "terms of a sale of shares or other securities", True),
    "424B4": (SALE, "terms of a sale of shares or other securities", True),
    "424B5": (SALE, "terms of a sale of shares or other securities", True),
    "424B3": (SALE, "a prospectus, often for holders selling their shares rather than the company", True),
    "424B7": (SALE, "a prospectus, often for holders selling their shares rather than the company", True),
    "FWP": (SALE, "a term sheet for a sale of securities", True),
    "RW": (SALE, "withdrew a registration to sell securities", True),
    "D": (SALE, "sold securities privately", True),
    "EFFECT": (SALE, "a registration of securities took effect", False),
    "S-8": (SALE, "shares for employees' pay plans", False),
    "S-4": (DEAL, "shares to be issued for a merger", True),
    "F-4": (DEAL, "shares to be issued for a merger", True),
    "425": (DEAL, "a message about a merger", False),
    "DEFM14A": (DEAL, "asks shareholders to vote on a merger", True),
    "SC TO-T": (DEAL, "an offer to buy its shares", True),
    "SC TO-I": (DEAL, "an offer by the company to buy its own securities", True),
    "10-K": (REPORT, "annual report", False),
    "20-F": (REPORT, "annual report", False),
    "40-F": (REPORT, "annual report", False),
    "10-Q": (REPORT, "quarterly report", False),
    "6-K": (REPORT, "a foreign company's news or report (the form does not say what it is about)", True),
    "ARS": (REPORT, "the annual report sent to shareholders", False),
    "DEF 14A": (REPORT, "papers for a shareholder vote", False),
    "DEFA14A": (REPORT, "more papers for a shareholder vote", False),
    "PRE 14A": (REPORT, "a draft of the papers for a shareholder vote", False),
    "PX14A6G": (REPORT, "a shareholder's appeal to the others before a vote", False),
    "13F-HR": (REPORT, "the shares it held in other companies at the end of a quarter", False),
    "CORRESP": (REPORT, "a letter to the SEC's staff, made public later", False),
    "UPLOAD": (REPORT, "a letter from the SEC's staff, made public later", False),
    "NT 10-K": (REPORT, "will file its annual report late", True),
    "NT 10-Q": (REPORT, "will file its quarterly report late", True),
    "SC 13D": (HOLDER, "a holder of over 5% that may seek influence", True),
    "SCHEDULE 13D": (HOLDER, "a holder of over 5% that may seek influence", True),
    "25": (NEWS, "takes one of its securities off its exchange, sometimes to list it on another", True),
    "25-NSE": (NEWS, "an exchange is removing one of its securities", True),
    "8-A12B": (NEWS, "registered one of its securities for an exchange", False),
    "CERT": (NEWS, "an exchange approved one of its securities for listing", False),
}
ABOUT_ANOTHER = {               # the same forms when they are about somebody else's shares
    "SC 13D": (HOLDER, "reports that it holds over 5% of another company", False),
    "SCHEDULE 13D": (HOLDER, "reports that it holds over 5% of another company", False),
    "SC TO-T": (DEAL, "offers to buy another company's shares", True),
}

_ACCESSION = re.compile(r"\d{10}-\d{2}-\d{6}\Z")


def describe(form: str, items: str = "", number: str = "") -> dict | None:
    """{"kind", "what", "important"} of a filing, or None for one left out.
    `number` is the SEC's file number in the row: none on a holder's or a
    bidder's own list."""
    form = (form or "").strip().upper()
    amended = form.endswith("/A")
    base = form[:-2].strip() if amended else form
    if not base or base in LEFT_OUT:
        return None
    if base == "8-K":
        codes = [c.strip() for c in (items or "").split(",") if c.strip() in ITEMS]
        parts = [ITEMS[c][0] for c in codes]
        if CONVERTIBLE <= set(codes):
            parts.append("debt and shares together usually mean a sale of convertible notes")
        kind = SALE if "3.02" in codes else NEWS
        what = "; ".join(parts) or "news from the company"
        important = any(ITEMS[c][1] for c in codes)
    elif base in ABOUT_ANOTHER and not (number or "").strip():
        kind, what, important = ABOUT_ANOTHER[base]
    else:
        kind, what, important = FORMS.get(base, (NEWS, f"a filing of type {base[:20]}", False))
    return {"kind": kind, "what": what + (" (amended)" if amended else ""), "important": important and not amended}


def _link(cik: int, accession: str, document: str) -> str:
    """The document's page at the SEC, or the filing's index page. (Opened by
    the reader's browser; nothing here reads that host.)"""
    folder = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}"
    document = (document or "").strip()
    # (some shelf registrations name their fee table as the main document)
    if not document or document.startswith("/") or ".." in document or "filingfees" in document.lower():
        return f"{folder}/{accession}-index.htm"
    return f"{folder}/{quote(document, safe='/')}"


def _accepted(stamp) -> datetime | None:
    """The time the SEC took the filing in (sent in UTC), in New York time."""
    try:
        at = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return at.astimezone(ET)


def parse(symbol: str, data: dict, now: datetime | None = None) -> dict:
    """{"symbol", "name", "filings": newest first} from the SEC's answer.
    FeedError when it is not this ticker's, or not a list of filings."""
    now = (now or datetime.now(tz=ET)).astimezone(ET)
    if not isinstance(data, dict):
        raise FeedError("not a company's filings")
    tickers = [str(t).upper().replace("-", ".") for t in data.get("tickers") or []]
    if symbol.upper() not in tickers:
        raise FeedError(f"the SEC lists this company as {', '.join(tickers) or 'having no ticker'}, not {symbol}")
    try:
        recent = data["filings"]["recent"]
        columns = [recent[k] for k in ("accessionNumber", "form", "items", "fileNumber", "acceptanceDateTime", "primaryDocument")]
        cik = int(data["cik"])
    except (KeyError, TypeError, ValueError):
        raise FeedError("not a company's filings") from None
    if any(not isinstance(c, list) for c in columns) or len({len(c) for c in columns}) != 1:
        raise FeedError("a list of filings with parts missing")
    since, rows = now - timedelta(days=KEEP_DAYS), []
    for accession, form, items, number, stamp, document in zip(*columns):
        at, said = _accepted(stamp), describe(str(form or ""), str(items or ""), str(number or ""))
        if at is None or said is None or at < since or not _ACCESSION.match(str(accession)):
            continue
        rows.append({"id": str(accession), "symbol": symbol.upper(), "form": str(form), "at": at.isoformat(timespec="minutes"),
                     "url": _link(cik, str(accession), str(document or "")), **said})
    rows.sort(key=lambda r: (r["at"], r["id"]), reverse=True)       # the SEC's own order is not quite by time
    return {"symbol": symbol.upper(), "name": str(data.get("name") or symbol), "filings": rows}


def read(symbol: str, now: datetime | None = None) -> dict:
    """The company's filings of the last KEEP_DAYS days, from the SEC."""
    cik = CIKS.get(symbol.upper())
    if cik is None:
        raise FeedError(f"no company number is known for {symbol}")
    body = get_bytes(_URL.format(cik=cik), MAX_BYTES)
    try:
        data = json.loads(body)
    except ValueError:
        raise FeedError("not JSON") from None
    return parse(symbol, data, now)
