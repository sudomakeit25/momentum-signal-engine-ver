"""Alerts on what happens to the companies followed: a filing with the SEC
(src/data/sec_filings.py) and a trading halt (src/data/trade_halts.py).

Followed: the coin stocks, the probability map's six, and the server's
watchlist. CLSK gets an alert for every filing sec_filings keeps (all but
insiders' own trades and funds' holdings); the others only for the ones marked
important (about four a week across all of them, counted over the three months
to 2026-12-26).

Own thread, a turn a minute. A turn reads the halts feed on trading days from
4:00 to 20:00, and the filings of the few stocks that are most overdue.

The free host sleeps from 16:45 to 4:00 and through the weekend. What was
filed meanwhile is told when it wakes, with its time, up to LATE old. A halt
that began meanwhile is told only if it still lasts. One told before and
lifted meanwhile has left the feed by then, and that is told.

Sent once each, through Telegram, following the Notifications page's
auto-alert switch. What was already seen is kept in Redis:
- filings by the SEC's number for them, per company (GOOG and GOOGL are one),
  since they do not appear in the order they were accepted (one accepted at
  17:45 can appear the next morning, after one accepted at 20:00). A company
  never read before is only noted: its old filings are not news.
- While what was sent cannot be read, or the alert switch cannot, nothing is
  sent and nothing is noted: it waits, and is told as soon as they can be.
- a halt with the last thing said of its end, so that what is said last is what
  the list says now (halt_news).
"""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import date, datetime, time as dtime, timedelta

from config.settings import settings
from src.data import sec_filings, trade_halts
from src.data.public_feeds import FeedError

logger = logging.getLogger("mse.event_alerts")
ET = sec_filings.ET

TICK = 60
START_DELAY = 75                        # after the start-up's own reads
EVERY_FILING = ("CLSK",)                # told about every filing, not only the important ones
OPEN_FROM, OPEN_UNTIL = dtime(6, 0), dtime(22, 0)     # the SEC takes filings in, New York time
FIRST_EVERY, OTHERS_EVERY = 5 * 60, 15 * 60           # seconds between readings of one stock
CLOSED_EVERY = 6 * 3600                 # the same outside those hours
PER_TURN = 4                            # stocks read in one turn
FAILED_AGAIN = 10 * 60                  # a stock that could not be read is tried again after this
STALE = timedelta(minutes=40)           # a list this old in the SEC's hours: two readings were missed
LATE = timedelta(days=5)                # an older filing is noted, not sent (covers a holiday weekend)
HALTS_FROM, HALTS_UNTIL = dtime(4, 0), dtime(20, 0)
LINES_MAX = 5                           # filings in one message

SEEN_KEY = "mse:event_alerts:seen"
SEEN_KEEP_SECONDS = 30 * 86400
HALT_KEEP = timedelta(days=10)
READ_AGAIN = 30                         # seconds after a failed read of what was seen, or of a watchlist never read
FOLLOWED_KEEP = 10 * 60                 # seconds one reading of the watchlist serves
NOTED_MAX = 400                         # filings remembered per company
HALTS_SENT = 200                        # rows in the page's answer (a halt of the whole market can list every stock)

_lock = threading.Lock()                # one turn at a time


def _start() -> dict:
    """What a process that has just started knows."""
    return {"seen": None, "read_failed_at": None,
            "to_save": 0,               # turns that still save again after a save that failed
            "companies": {}, "read_at": {}, "asked": {}, "errors": {},
            "untold": [],               # stocks whose last reading was not yet held against what was seen
            "unsure": set(),            # what the last reading of the halts gave and the next must give too
            "watchlist": None,          # None until it was read once
            "followed": None, "followed_at": 0.0}


_mem: dict = _start()


def _now() -> datetime:
    return datetime.now(tz=ET)


# ---------------------------------------------------------------- who is followed

def followed() -> dict:
    """{"stocks": those whose filings can be read, "others": followed for
    halts only, "known": whether the watchlist was ever read}. While the
    watchlist cannot be read, the one last read counts."""
    if _mem["followed"] is not None and time.monotonic() - _mem["followed_at"] < (FOLLOWED_KEEP if _mem["followed"]["known"] else READ_AGAIN):
        return _mem["followed"]
    from src.data.redis_store import watchlist_for_update
    from src.scanner.btc_open import BTC, DRIVERS, ETH
    from src.scanner.map_record import FOCUS
    try:                                # (get_watchlist answers a failed read with an empty list)
        _mem["watchlist"] = [s for s in watchlist_for_update() if isinstance(s, str)]
    except Exception as e:
        logger.warning("Event alerts: the watchlist could not be read, the last one counts: %s", str(e)[:120])
    names = list(dict.fromkeys([*EVERY_FILING, *DRIVERS[BTC], *DRIVERS[ETH], *FOCUS, *(_mem["watchlist"] or [])]))
    who = {"stocks": [s for s in names if s in sec_filings.CIKS], "others": [s for s in names if s not in sec_filings.CIKS],
           "known": _mem["watchlist"] is not None}
    _mem.update(followed=who, followed_at=time.monotonic())
    return who


# ---------------------------------------------------------------- what was seen

def _is_record(key: str, record) -> bool:
    """Whether this is the record of a halt, or of what is told once (halt_news)."""
    if not isinstance(record, dict) or not isinstance(record.get("at"), str):
        return False
    if record.get("said") is None:
        return True
    try:
        return isinstance(record["said"], str) and datetime.fromisoformat(key.partition(" ")[2]).tzinfo is not None
    except ValueError:
        return False


def _clean(raw) -> dict:
    """What Redis holds, or nothing seen when it holds something else."""
    try:
        stored = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        stored = {}
    filings, halts = (stored.get(part) if isinstance(stored, dict) else None for part in ("filings", "halts"))
    return {"filings": {s: [i for i in ids if isinstance(i, str)] for s, ids in filings.items() if isinstance(ids, list)} if isinstance(filings, dict) else {},
            "halts": {k: r for k, r in halts.items() if _is_record(k, r)} if isinstance(halts, dict) else {}}


def _seen() -> dict | None:
    """What was seen, read from Redis once and then kept in memory. None while
    it cannot be read."""
    if _mem["seen"] is not None:
        return _mem["seen"]
    if _mem["read_failed_at"] is not None and time.monotonic() - _mem["read_failed_at"] < READ_AGAIN:
        return None
    from src.scanner import btc_open
    try:
        _mem["seen"] = _clean(btc_open._redis_call(lambda r: r.get(SEEN_KEY)))
    except Exception as e:
        logger.warning("Event alerts: what was sent could not be read, nothing is sent: %s", str(e)[:120])
        _mem["read_failed_at"] = time.monotonic()
        return None
    return _mem["seen"]


def _save_seen() -> None:
    """Into Redis. After a failed save the next two turns save again: the
    failed one can still land late, on top of the first of them."""
    from src.scanner import btc_open
    body = json.dumps(_mem["seen"])
    try:
        btc_open._redis_call(lambda r: r.set(SEEN_KEY, body, ex=SEEN_KEEP_SECONDS))
    except Exception as e:
        logger.warning("Event alerts: what was sent could not be saved: %s", str(e)[:120])
        _mem["to_save"] = 2


def can_send() -> bool:
    """Whether the owner's alert switch can be read. Until it was read once,
    the dispatcher takes a failed read for "alerts are off": what is handed to
    it then is dropped, not tried again."""
    from src.notifications.dispatcher import ConfigUnavailable, load_config
    try:
        load_config(strict=True)
        return True
    except ConfigUnavailable as e:
        logger.warning("Event alerts: the alert switch could not be read, nothing is sent: %s", str(e)[:120])
        return False


def _send(body: str, about: str = "") -> bool:
    from src.notifications.dispatcher import dispatch_stock_alert
    return dispatch_stock_alert(body, about)


# ---------------------------------------------------------------- filings

def _clock(stamp: str, now: datetime) -> str:
    """"16:05 ET" today, "Thu Dec 24, 16:05 ET" on another day."""
    at = datetime.fromisoformat(stamp).astimezone(ET)
    return f"{at:%H:%M} ET" if at.date() == now.date() else f"{at:%a %b} {at.day}, {at:%H:%M} ET"


def filing_message(company: dict, rows: list[dict], now: datetime) -> str:
    """One message for the new filings on a company, newest first. Not all
    are its own: a holder or an exchange files some."""
    lines = [f"{company['symbol']} ({company['name']}), new at the SEC:"]
    for r in rows[:LINES_MAX]:
        lines.append(f"{r['form']}, {_clock(r['at'], now)}: {r['what']}\n{r['url']}")
    if len(rows) > LINES_MAX:
        lines.append(f"and {len(rows) - LINES_MAX} more, on the app's Filings and Halts page")
    return "\n\n".join(lines)


def news_in(company: dict, known: list[str] | None, now: datetime) -> list[dict]:
    """The company's filings to tell about: not seen, not too old, and
    important unless every filing is wanted. None are for a stock never read."""
    if known is None:
        return []
    seen, every = set(known), company["symbol"] in EVERY_FILING
    return [f for f in company["filings"]
            if f["id"] not in seen and (every or f["important"]) and now - datetime.fromisoformat(f["at"]) <= LATE]


def _taking_filings(now: datetime) -> bool:
    return now.weekday() < 5 and OPEN_FROM <= now.time() < OPEN_UNTIL


def _due(stocks: list[str], now: datetime, mono: float) -> list[str]:
    """The stocks to read this turn, the most overdue first."""
    open_now, waiting = _taking_filings(now), []
    for n, sym in enumerate(stocks):
        asked = _mem["asked"].get(sym)
        if asked is None:
            waiting.append((float("-inf"), n, sym))
            continue
        every = CLOSED_EVERY if not open_now else FIRST_EVERY if sym in EVERY_FILING else OTHERS_EVERY
        if sym in _mem["errors"]:
            every = min(every, FAILED_AGAIN)
        if mono - asked >= every:
            waiting.append((asked + every, n, sym))
    return [sym for _, _, sym in sorted(waiting)[:PER_TURN]]


def filings_turn(now: datetime | None = None) -> list[str]:
    """Read the stocks that are due and send what is new; the ids sent."""
    now = (now or _now()).astimezone(ET)
    stocks = followed()["stocks"]
    for part in ("asked", "companies", "errors", "read_at"):            # one no longer followed is read at once when it is again
        for gone in [s for s in _mem[part] if s not in stocks]:
            _mem[part].pop(gone, None)
    for sym in _due(stocks, now, time.monotonic()):
        _mem["asked"][sym] = time.monotonic()
        try:
            company = sec_filings.read(sym, now)
        except FeedError as e:
            logger.warning("Filings of %s not read: %s", sym, e)
            _mem["errors"][sym] = str(e)
            continue
        _mem["errors"].pop(sym, None)
        _mem["companies"][sym] = company
        _mem["read_at"][sym] = now.isoformat(timespec="minutes")
        if sym not in _mem["untold"]:
            _mem["untold"].append(sym)
    return _tell_filings(now)


def _tell_filings(now: datetime) -> list[str]:
    """Hold the lists just read, and any still waiting, against what was seen:
    send what is new and note it. The ids sent."""
    done: list[str] = []
    seen = _seen() if _mem["untold"] else None
    while seen is not None and _mem["untold"]:
        sym = _mem["untold"].pop(0)                 # taken off first: one that fails must not hold up the rest
        company = _mem["companies"].get(sym)
        if company is None:                         # no longer followed
            continue
        number = str(sec_filings.CIKS[sym])
        known = seen["filings"].get(number)
        news = news_in(company, known, now)
        if news:
            if not can_send():
                _mem["untold"].insert(0, sym)
                break
            _send(filing_message(company, news, now))      # a failed send is tried again by the dispatcher
            done += [f["id"] for f in news]
        fresh = [f["id"] for f in company["filings"] if f["id"] not in set(known or [])]
        if known is None or fresh:                  # added to, not replaced: a short answer must not make old ones new
            seen["filings"][number] = (fresh + (known or []))[:NOTED_MAX]
            _save_seen()
    return done


def lists() -> dict:
    """{stock: what was last read of its filings}, for the morning message."""
    return dict(_mem["companies"])


def behind(stocks: list[str], now: datetime) -> list[str]:
    """The stocks whose filings are not known up to now: not read yet, not
    read at the last attempt, or, while the SEC takes filings in, read longer
    ago than STALE."""
    errors, read_at = dict(_mem["errors"]), dict(_mem["read_at"])
    return [s for s in stocks if s in errors or s not in read_at
            or (_taking_filings(now) and now - datetime.fromisoformat(read_at[s]) > STALE)]


# ---------------------------------------------------------------- halts

OFF_LIST = "off the list"               # said of a halt that is listed no more


def _halt_key(row: dict) -> str:
    return f"{row['symbol']} {row['halted_at']}"


def halt_news(feed: dict, watched: set[str], told: dict, now: datetime) -> list[dict]:
    """What is to be told of the halts: [{"key", "said", "text", "twice"}].

    "said" is what the list says of a halt's end: the time trading resumes, to
    the minute, "" when none is set, or OFF_LIST. `told` holds, by the halt's
    key, what was said of it last: whatever differs from that is news, so that
    the last thing said is always what the list says now. "said" is None for
    what is told once: a halt of the whole market, by day and level whatever
    stock carries it, and a stock listed with a time that cannot be read.

    A halt of an earlier day is told only while it lasts, one over HALT_KEEP
    old never; the end of one that was told is told however long it lasted.
    OFF_LIST is said of a halt of an earlier day without a time to resume (it
    was lifted while the server slept), by a list that is whole and does not
    show the stock as halted.

    "twice" marks what rests on something not being there: it is told only
    when the next reading says the same. Without a "text" it is only noted:
    a new halt of the stock was just told instead."""
    out: list[dict] = []
    listed, once, halted, new = set(), set(told), set(feed["unread"]), set()

    def add(key: str, said: str | None, text: str | None, twice: bool = False) -> None:
        out.append({"key": key, "said": said, "text": text, "twice": twice})

    for r in sorted(feed["rows"], key=lambda r: r["halted_at"]):
        began, clock = datetime.fromisoformat(r["halted_at"]), _clock(r["halted_at"], now)
        lasting, resumes = trade_halts.halted_now(r, now), r["resumes_at"]
        if lasting:
            halted.add(r["symbol"])                 # by a halt of the whole market too
        if r["kind"] == trade_halts.MARKET_WIDE:
            key = f"market {began.date()} {r['code']}"
            if key not in once and began.date() == now.date():
                once.add(key)
                ending = r["code"] == trade_halts.MARKET_ENDING
                add(key, None, f"The halt of the whole market that began at {clock} is ending." if ending else f"Trading halted at {clock}: {r['why']}.")
            continue
        if r["symbol"] not in watched:
            continue
        key, says = _halt_key(r), resumes[:16] if resumes else ""
        listed.add(key)
        if key not in told:
            if now - began > HALT_KEEP or (began.date() != now.date() and not lasting):
                continue
            new.add(r["symbol"])
            end = "No time to resume is set yet" if not resumes else f"Trading {'resumes' if lasting else 'resumed'} at {_clock(resumes, now)}"
            add(key, says, f"{r['symbol']} halted at {clock}: {r['why']}. {end}.")
        elif says != told[key]["said"]:
            if resumes:
                verb = "resumed" if not lasting else "now resumes" if told[key]["said"] else "resumes"
                add(key, says, f"{r['symbol']} {verb} trading at {_clock(resumes, now)} (halted at {clock}).")
            else:                                   # taken back, or listed again
                add(key, says, f"{r['symbol']} is listed as halted, with no time to resume now (halted at {clock}).", twice=True)

    for symbol in sorted(set(feed["unread"]) & watched):
        key = f"{symbol} unread {now.date()}"
        if key not in told:
            add(key, None, f"The list of halts has a row for {symbol} with a time that could not be read. It may be halted.", twice=True)

    if feed["rows"] and feed["whole"]:              # some old halt is always listed: an empty list says nothing
        for key, last in told.items():
            symbol, _, at = key.partition(" ")
            if last["said"] != "" or key in listed or symbol not in watched or datetime.fromisoformat(at).date() >= now.date():
                continue
            if symbol in new:
                add(key, OFF_LIST, None)
            elif symbol not in halted:
                add(key, OFF_LIST, f"{symbol} is no longer on the list of halted stocks (halted at {_clock(at, now)}).", twice=True)
    return out


def _trading_day(day: date) -> bool:
    from src.scanner import overnight_picks
    return bool(overnight_picks.session_info(day)["trading"])


def halts_turn(now: datetime | None = None) -> list[str]:
    """Read the feed in its hours and send what is new; the keys sent."""
    now = (now or _now()).astimezone(ET)
    if not HALTS_FROM <= now.time() < HALTS_UNTIL or not _trading_day(now.date()):
        return []
    feed = trade_halts.current()
    if not feed["ok"]:
        return []
    seen = _seen()
    if seen is None:
        return []
    who = followed()
    watched = {*who["stocks"], *who["others"]}
    news = halt_news(feed, watched, seen["halts"], now)
    unsure = {n["key"] for n in news if n["twice"]}
    news = [n for n in news if not n["twice"] or n["key"] in _mem["unsure"]]
    _mem["unsure"] = unsure
    if not news or not can_send():
        return []
    for n in news:
        if n["text"]:                               # said again after something else was said it is news, even within the half hour
            _send(n["text"], f"{n['key']} after {seen['halts'].get(n['key'], {}).get('at')}")
        seen["halts"][n["key"]] = {"said": n["said"], "at": now.isoformat(timespec="minutes")}
    if feed["whole"] and not feed["unread"]:        # the record of a halt is kept for as long as it is listed, or its end would not be told
        keep, cutoff = {_halt_key(r) for r in feed["rows"]} | unsure, (now - HALT_KEEP - timedelta(days=1)).isoformat(timespec="minutes")
        seen["halts"] = {k: r for k, r in seen["halts"].items() if k in keep or r["at"] >= cutoff}
    _save_seen()
    return [n["key"] for n in news if n["text"]]


# ---------------------------------------------------------------- the thread, and the page

def turn(now: datetime | None = None) -> list[str]:
    """One turn. Each part is on its own: a failure costs only that part."""
    done: list[str] = []
    if not _lock.acquire(blocking=False):
        return done
    try:
        if _mem["to_save"]:
            _mem["to_save"] -= 1
            _save_seen()
        for name, part in (("halts", halts_turn), ("filings", filings_turn)):
            try:
                done += part(now)
            except Exception as e:
                logger.warning("Event alerts: the %s part failed: %s: %s", name, type(e).__name__, str(e)[:160])
        return done
    finally:
        _lock.release()


def run(stop: threading.Event) -> None:
    """Background thread started from the app's lifespan. Also gives the
    morning message (morning_message.py) and the forecasts of 9:15
    (next_green_record.py) their minute. Never raises."""
    from src.notifications import morning_message
    from src.scanner import next_green_record
    if stop.wait(START_DELAY):
        return
    while not stop.is_set():
        if settings.event_alerts_enabled:
            sent = turn()
            if sent:
                logger.info("Event alerts: %s", ", ".join(sent))
        morning_message.minute()
        next_green_record.minute()
        stop.wait(TICK)


def view(now: datetime | None = None) -> dict:
    """GET /filings: what the companies followed filed lately and what is
    halted now. Reads the halts feed (at most once a minute) and never the
    SEC: the filings are the ones the thread last read."""
    now = (now or _now()).astimezone(ET)
    who = followed()
    companies = dict(_mem["companies"])
    rows = [{**f, "name": companies[s]["name"], "alerted": s in EVERY_FILING or f["important"]}
            for s in who["stocks"] if s in companies for f in companies[s]["filings"]]
    rows.sort(key=lambda r: (r["at"], r["id"]), reverse=True)
    feed, watched = trade_halts.current(), set(who["stocks"]) | set(who["others"])
    first = sorted(sorted(feed["rows"], key=lambda r: r["halted_at"], reverse=True),        # the ones followed, then those halted now
                   key=lambda r: (r["symbol"] not in watched, not trade_halts.halted_now(r, now)))[:HALTS_SENT]
    halts = [{**r, "followed": r["symbol"] in watched, "halted_now": trade_halts.halted_now(r, now)} for r in first]
    unread = sorted(set(feed["unread"]), key=lambda s: (s not in watched, s))[:HALTS_SENT]
    return {"ok": True, "now": now.isoformat(timespec="minutes"), "days": sec_filings.KEEP_DAYS,
            "every_filing": list(EVERY_FILING), "followed": who["stocks"],
            "waiting": [s for s in who["stocks"] if s not in companies and s not in _mem["errors"]],
            "unread": {s: e for s, e in dict(_mem["errors"]).items() if s in who["stocks"]},
            "read_at": {s: at for s, at in dict(_mem["read_at"]).items() if s in companies},
            "not_covered": who["others"], "alerts_on": bool(settings.event_alerts_enabled), "filings": rows,
            "halts": {"ok": feed["ok"], "read_at": feed["read_at"], "total": len(feed["rows"]), "rows": halts,
                      "whole": feed["whole"], "unread": unread}}
