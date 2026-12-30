"""One Telegram message before the open with what the app's pages say about the
day: bitcoin, the Nasdaq 100 and the chip stocks since the last close, CLSK's
estimated open, the coin stocks with the largest estimated gaps, where the
three indexes closed against their averages and nearest levels, who reports,
what was filed since the close and what is halted.

Nothing is worked out here that a page does not already show: Crypto to the
Open (src/scanner/btc_open.py), Index Outlook, Earnings, Filings and Halts.

Sent once per trading day from settings.morning_message_et (08:30: a coin
stock's own trades before the open are its estimate from 8:00, and they beat
the estimate from bitcoin from then on), while the Notifications page's
auto-alert switch is on. The day is marked only once Telegram has taken the
message: until then it is put together and tried again, up to WINDOW after its
time and never after the open. While anything in it is not known (one coin's
price, one index, one company's filings) it waits up to PATIENCE from the
day's first try, then goes and names what is not known.

It is put together in its own threads, each part given PART_SECONDS (a part
can make several requests, each with a time limit of its own): a source that
does not answer costs its lines, and never holds up the filing and halt
alerts. The 09:25 check (heartbeat.py) is about the server; this one is about
the market.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import date, datetime, time as dtime, timedelta
from functools import lru_cache

from config.settings import settings

logger = logging.getLogger("mse.morning_message")

DEFAULT_AT, EARLIEST, LATEST, OPEN = dtime(8, 30), dtime(4, 0), dtime(9, 25), dtime(9, 30)
WINDOW = timedelta(minutes=55)
PATIENCE = timedelta(minutes=12)        # longer than a failed earnings calendar is kept
LAST_CALL = timedelta(minutes=3)        # before the window ends it goes with what there is
SEND_AGAIN, SEND_AGAIN_MOST = 180, 720  # seconds after Telegram did not take it, then twice as long each time up to
                                        # the second (it may have come through and only its answer been lost)
PART_SECONDS = 60.0
SENT_KEY = "mse:morning_message:sent"
SENT_KEEP_SECONDS = 4 * 86400
READ_AGAIN = 30                         # seconds after a failed read of whether today's was sent
MAIN = "CLSK"
GAPS_SHOWN = 3
GAP_WORTH = 1.0                         # % estimated gap before another coin stock is named
LARGE_CAP = 20e9                        # a company this large is named even when it is not followed
LARGE_SHOWN = 4
FILINGS_SHOWN = 5
NAMED = 4                               # stocks named in the list of what is not known; more are counted
PREVIEW_SECONDS = 300
PREVIEW_OLDEST = 900                    # the last one put together stands in for this long while the next is made

Part = tuple[str | None, list[str]]     # a part's lines, and what of it is not known


def _start() -> dict:
    """What a process that has just started knows."""
    return {"sent": None, "read_failed_at": None, "unsaved": None,
            "tried": None,              # (day, when it was first tried)
            "send_failed_at": None, "send_fails": 0, "preview": None, "preview_at": 0.0}


_lock, _preview_lock, _sent_lock = threading.Lock(), threading.Lock(), threading.Lock()
_mem: dict = _start()
_left: dict[str, dict[str, list[threading.Thread]]] = {"tick": {}, "preview": {}}       # each caller's last readings of each part


def _et():
    from src.data.sec_filings import ET
    return ET


def _money(v: float) -> str:
    return f"${v:.{4 if v < 1 else 2}f}"


def _pct(v: float, digits: int = 1) -> str:
    text = f"{v:+.{digits}f}%"
    return text[1:] if float(text[:-1]) == 0 else text      # "0.0%", not "-0.0%"


def _day(d: date) -> str:
    return f"{d:%a %b} {d.day}"


def _at(stamp: str, now: datetime) -> str:
    """"08:14" today, "Thu Dec 24, 16:05" on another day. New York time, as the first line says."""
    at = datetime.fromisoformat(stamp).astimezone(_et())
    return f"{at:%H:%M}" if at.date() == now.date() else f"{_day(at.date())}, {at:%H:%M}"


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _of(names: list[str], among: int) -> str:
    """Stocks by name, or counted when they are many."""
    return _join(names) if len(names) <= NAMED else f"{'all' if len(names) == among else f'{len(names)} of'} {among} stocks"


# ---------------------------------------------------------------- the parts (each from one page's answer)

def since_the_close(v: dict, now: datetime) -> Part:
    """Bitcoin, ether, the Nasdaq 100 and the chip stocks since the last
    close. The last two are trades about 15 minutes old, so their time is said."""
    moves = [*(v.get("coins") or {}).values(), *(v.get("markets") or {}).values(), v.get("chip")] if v.get("ok") else []
    known = [m for m in moves if m and m.get("move_pct") is not None]
    if not known or not v.get("last_close_at"):
        return None, ["the moves since the close"]
    said = [f"{m['name'].removeprefix('the ')} {_pct(m['move_pct'])}" + (f" (at {_at(m['as_of'], now)})" if m.get("as_of") else "") for m in known]
    closed = datetime.fromisoformat(v["last_close_at"])
    return f"Since {closed:%A}'s close: {', '.join(said)}.", [f"the move of {m['name'] if m else 'chip stocks'}" for m in moves if m not in known]


def _coin_stocks(v: dict) -> list[dict]:
    return [s for s in v.get("stocks") or [] if s.get("symbol") == MAIN or s.get("group") == "crypto"] if v.get("ok") else []


def the_open(v: dict, now: datetime) -> Part:
    """CLSK's estimated open, and the other coin stocks' largest gaps."""
    stocks = _coin_stocks(v)
    known = [s for s in stocks if s.get("gap_pct") is not None and s.get("open") is not None and s.get("last_close")]
    main = next((s for s in known if s["symbol"] == MAIN), None)
    others = [s for s in known if s["symbol"] != MAIN]
    unknown = [s["symbol"] for s in stocks if s not in known and s["symbol"] != MAIN]
    lines, gaps = [], []
    if main is None:
        gaps.append(f"{MAIN}'s open")
    else:
        rng = f"{_money(main['low'])} to {_money(main['high'])}" if main.get("low") is not None and main.get("high") is not None else ""
        moved = f"{_pct(main['gap_pct'])} from {_money(main['last_close'])}"
        if main.get("method") == "own" and main.get("own_price") and main.get("own_at"):
            lines.append(f"{MAIN} last traded at {_money(main['own_price'])} at {_at(main['own_at'], now)}, {moved}."
                         + (f" Range for the open: {rng}." if rng else ""))
        else:
            lines.append(f"{MAIN}: about {_money(main['open'])} at the open, {moved}{f' (range {rng})' if rng else ''}.")
    if not others:
        return "\n".join(lines) or None, [*gaps, "the other coin stocks' opens"]
    large = sorted((s for s in others if abs(s["gap_pct"]) >= GAP_WORTH), key=lambda s: abs(s["gap_pct"]), reverse=True)[:GAPS_SHOWN]
    if large:
        lines.append("Largest estimated gaps among the other coin stocks: "
                     + ", ".join(f"{s['symbol']} {_pct(s['gap_pct'])} ({_money(s['open'])})" for s in large) + ".")
    else:
        lines.append(f"{'None of the other coin stocks with an estimate' if unknown else 'No other coin stock'} is estimated to open "
                     f"{GAP_WORTH:g}% or more away from its close.")
    return "\n".join(lines), gaps + ([f"the open of {_of(unknown, len(stocks))}"] if unknown else [])


def index_line(card: dict) -> str:
    """Where one index closed, or stands, against its averages, and its nearest levels."""
    avgs = [a for a in card.get("averages") or [] if a.get("above") is not None]
    above, below = ([a["name"] for a in avgs if a["above"] is side] for side in (True, False))
    where = [f"{word} its {_join(names)} average{'s' if len(names) > 1 else ''}"
             for word, names in (("above", above), ("below", below)) if names]
    on = f" on {_day(date.fromisoformat(card['day']))}" if card.get("day") else ""
    stands = f"is at {_money(card['price'])} so far{on} (not a final close)" if card.get("in_progress") else f"closed at {_money(card['price'])}{on}"
    text = f"{card['name']} ({card['symbol']}) {stands}" + (f", {', '.join(where)}" if where else "") + "."
    levels = (card.get("levels") or {}) if card.get("analysis") is not False else {}       # else they would be the averages alone
    near = []
    for side in ("below", "above"):
        if rows := levels.get(side) or []:
            label = str(rows[0].get("label") or "").lower()
            near.append(f"{_money(rows[0]['price'])} {side}" + (f", {label}" if label else ""))
    return text + (f" Nearest levels: {'; '.join(near)}." if near else "")


def the_indexes(answer: dict, last_session: date | None) -> Part:
    """One line an index. One whose bars end before the last session's close
    is told with its day, and that close is not known."""
    lines, gaps = [], []
    for card in answer.get("indexes") or []:
        name = f"{card.get('name')} ({card.get('symbol')})"
        if not card.get("ok") or card.get("price") is None:
            gaps.append(name)
            continue
        lines.append(index_line(card))
        if card.get("analysis") is False:
            gaps.append(f"the nearest levels of {name}")
        if last_session and card.get("day") and card["day"] < last_session.isoformat():
            gaps.append(f"the last close of {name}")
    return "\n".join(lines) or None, gaps if lines or gaps else ["the indexes"]


def reports(today_rows: list[dict] | None, next_rows: list[dict] | None, today: date, next_day: date, names: set[str]) -> Part:
    """Who reports today and at the next session: the stocks followed, and
    today's largest others."""
    from src.data.earnings_calendar import session_label
    when = {"bmo": " (before the open)", "amc": " (after the close)", "": ""}

    def line(rows: list[dict]) -> str:
        return ", ".join(f"{r['symbol']}{when[session_label(r.get('time') or '')]}" for r in rows)

    said = []
    if today_rows is not None:
        mine = [r for r in today_rows if r["symbol"] in names]
        large = sorted((r for r in today_rows if r["symbol"] not in names and (r.get("market_cap") or 0) >= LARGE_CAP),
                       key=lambda r: r["market_cap"], reverse=True)[:LARGE_SHOWN]
        said.append(f"Reporting today: {line(mine)}." if mine else "None of the stocks followed report today.")
        if large:
            said.append(f"Large companies reporting: {line(large)}.")
    if soon := [r for r in next_rows or [] if r["symbol"] in names]:
        said.append(f"Next session, {_day(next_day)}: {line(soon)}.")
    return " ".join(said) or None, [f"the earnings calendar of {_day(d)}" for d, rows in ((today, today_rows), (next_day, next_rows)) if rows is None]


def filed(companies: dict, stocks: list[str], every: tuple, since: datetime, behind: list[str], now: datetime) -> Part:
    """The filings worth an alert since the last close. `behind`: the stocks
    whose filings are not known up to now."""
    rows = sorted((f for s in stocks if s in companies for f in companies[s]["filings"]
                   if (s in every or f["important"]) and since <= datetime.fromisoformat(f["at"]) <= now),
                  key=lambda f: f["at"], reverse=True)
    start, known = _at(since.isoformat(), now), len(stocks) - len(behind)
    gaps = [f"the latest filings of {_of(behind, len(stocks))}"] if behind else []
    if rows:
        text = f"Filed with the SEC since {start}:\n" + "\n".join(
            f"{f['symbol']} {f['form']}, {_at(f['at'], now)}: {f['what']}" for f in rows[:FILINGS_SHOWN])
        return text + (f"\nand {len(rows) - FILINGS_SHOWN} more" if len(rows) > FILINGS_SHOWN else ""), gaps
    if not known:
        return None, gaps
    among = f" by the other {known}" if behind else ""
    return f"No filing worth an alert{among} since {start}.", gaps


def halted(feed: dict, names: set[str], now: datetime, estimated: set[str] = frozenset()) -> Part:
    """What is halted. `estimated`: the stocks whose open the message estimates."""
    from src.data import trade_halts
    if not feed.get("ok"):
        return None, ["the trading halts"]

    def until(r: dict) -> str:
        return f", resuming at {_at(r['resumes_at'], now)}" if r["resumes_at"] else ""
    whole = sorted((r for r in feed["rows"] if r["kind"] == trade_halts.MARKET_WIDE
                    and (r["halted_at"][:10] == now.date().isoformat() or r["code"] == trade_halts.MARKET_STILL)),
                   key=lambda r: (r["halted_at"], r["code"] == trade_halts.MARKET_ENDING))
    if whole and whole[-1]["code"] != trade_halts.MARKET_ENDING and trade_halts.halted_now(whole[-1], now):
        r = whole[-1]                                       # (whatever stock carries it)
        return f"{r['why'][:1].upper()}{r['why'][1:]}, since {_at(r['halted_at'], now)}{until(r)}.", []
    odd = sorted(set(feed["unread"]) & names)               # listed, with a time that cannot be read
    gaps = [f"whether {_of(odd, len(names))} {'is' if len(odd) == 1 else 'are'} still halted"] if odd else []
    if not feed["whole"]:
        gaps.append("some of the trading halts")
    rows = [r for r in feed["rows"] if r["symbol"] in names and r["kind"] != trade_halts.MARKET_WIDE and trade_halts.halted_now(r, now)]
    if not rows:
        return None if gaps else "None of the stocks followed is halted.", gaps
    text = "Halted: " + "; ".join(f"{r['symbol']} since {_at(r['halted_at'], now)} ({r['why']}){until(r)}" for r in rows) + "."
    return text + (" The estimates of the open do not take that into account." if any(r["symbol"] in estimated for r in rows) else ""), gaps


# ---------------------------------------------------------------- reading them

def _sessions(today: date) -> dict:
    from src.scanner import overnight_picks
    return overnight_picks.session_info(today)


def _open_view(now: datetime) -> dict:
    from src.scanner import btc_open
    return btc_open.view(now=now)


def _outlook() -> dict:
    from src.api import routes
    return routes.market_outlook()


def _calendar(day: date) -> list[dict] | None:
    from src.data import earnings_calendar
    earnings_calendar.ask_again()
    return earnings_calendar.nasdaq_day(day)


def _within(left: dict[str, list[threading.Thread]], name: str, fn):
    """fn() in its own thread, given up after PART_SECONDS. While one given up
    hangs it is tried once more beside it, not a third time: one answer lost
    must not cost the part for the whole morning."""
    hanging = [t for t in left.get(name, []) if t.is_alive()]
    if len(hanging) > 1:
        raise TimeoutError("two readings of it have not ended")
    box: dict = {}

    def go():
        try:
            box["value"] = fn()
        except Exception as e:
            box["error"] = e

    worker = threading.Thread(target=go, name="morning-part", daemon=True)
    left[name] = [*hanging, worker]
    worker.start()
    worker.join(PART_SECONDS)
    if worker.is_alive():
        raise TimeoutError(f"took over {PART_SECONDS:g} s")
    if "error" in box:
        raise box["error"]
    return box["value"]


def _last_close(now: datetime) -> datetime:
    """The last close by the exchange's calendar: where the filings are
    counted from when the open's own page cannot say it."""
    from src.data import sessions
    for back in range(8):
        day = now.date() - timedelta(days=back)
        close = sessions.close_of(day)
        if close and datetime.combine(day, close, tzinfo=now.tzinfo) <= now:
            return datetime.combine(day, close, tzinfo=now.tzinfo)
    return now - timedelta(days=8)


def _trading(day: date) -> bool:
    """Whether the exchange opens that day. Every weekday, while its calendar
    does not answer (as _sessions says of one that cannot be read)."""
    try:
        return bool(_within(_left["tick"], "the exchange calendar", lambda: _sessions(day))["trading"])
    except TimeoutError as e:
        logger.warning("Morning message: the exchange calendar: %s; a weekday counts as a session", e)
        return day.weekday() < 5


def compose(now: datetime, caller: str = "tick") -> tuple[str, list[str]]:
    """(the message, what of it is not known). Each part is on its own: one
    that fails costs only its lines."""
    from src.data import trade_halts
    from src.notifications import event_alerts
    now = now.astimezone(_et())

    def read(name: str, fn, failed):
        try:
            return _within(_left[caller], name, fn)
        except Exception as e:
            logger.warning("Morning message: %s failed: %s: %s", name, type(e).__name__, str(e)[:120])
            return failed

    view = read("the open", lambda: _open_view(now), {})
    who = read("the stocks followed", event_alerts.followed, {"stocks": [MAIN], "others": [], "known": False})
    names, stocks = {*who["stocks"], *who["others"]}, who["stocks"]
    closed = datetime.fromisoformat(view["last_close_at"]) if view.get("ok") and view.get("last_close_at") else None

    def who_reports() -> Part:
        nxt = _sessions(now.date())["next_session"]
        return reports(_calendar(now.date()), _calendar(nxt), now.date(), nxt, names)

    parts: list[Part] = []
    begun = view["phase"] == "session" if view.get("ok") else now.weekday() < 5 and OPEN <= now.time() < dtime(16, 0)
    if begun:                                               # only ever on the page: it is not sent then
        parts.append(("The moves since the close and the estimates of the open are left out: the session has begun.", []))
    else:
        parts += [read("the moves since the close", lambda: since_the_close(view, now), (None, ["the moves since the close"])),
                  read(f"{MAIN}'s open", lambda: the_open(view, now), (None, [f"{MAIN}'s open", "the other coin stocks' opens"]))]
    parts.append(read("the indexes", lambda: the_indexes(_outlook(), closed.date() if closed else None), (None, ["the indexes"])))
    if not who["known"]:
        parts.append((None, ["which stocks are on the watchlist"]))
    parts.append(read("the earnings calendar", who_reports, (None, ["the earnings calendar"])))
    if settings.event_alerts_enabled:                       # switched off, nobody reads the filings
        parts.append(read("the filings", lambda: filed(event_alerts.lists(), stocks, event_alerts.EVERY_FILING, closed or _last_close(now),
                                                       event_alerts.behind(stocks, now), now), (None, ["the filings"])))
    estimated = set() if begun else {s["symbol"] for s in _coin_stocks(view)}
    parts.append(read("the trading halts", lambda: halted(trade_halts.current(), names, now, estimated), (None, ["the trading halts"])))
    missing = [gap for _, gaps in parts for gap in gaps]
    lines = [f"Morning message, {_day(now.date())}, {now:%H:%M} ET", *[text for text, _ in parts if text]]
    if missing:
        lines.append(f"Not known: {', '.join(missing)}.")
    lines.append("Estimates from past mornings, not a forecast.")
    return "\n\n".join(lines), missing


# ---------------------------------------------------------------- once a day

def _sent_on(again: bool = False) -> str | None:
    """The day the last message went, "" for none, None until it was read
    once. `again`: read it anew (another copy of the app may have sent it
    since, as while a new version takes over); what is known counts while it
    cannot be."""
    if _mem["sent"] is not None and not again:
        return _mem["sent"]
    if _mem["read_failed_at"] is not None and time.monotonic() - _mem["read_failed_at"] < READ_AGAIN:
        return _mem["sent"]
    from src.scanner import btc_open
    try:
        got = btc_open._redis_call(lambda r: r.get(SENT_KEY))
    except Exception as e:
        logger.warning("Morning message: whether it was sent could not be read: %s", str(e)[:120])
        _mem["read_failed_at"] = time.monotonic()
        return _mem["sent"]
    with _sent_lock:                    # a slow read must not put an older day over the one marked meanwhile
        _mem["sent"] = max(got if isinstance(got, str) else "", _mem["sent"] or "")
        return _mem["sent"]


def _mark(day: str) -> None:
    with _sent_lock:
        _mem.update(sent=day, unsaved=day)
    _save_mark()


def _save_mark() -> None:
    """Into Redis; a failed save is made again the next minute."""
    from src.scanner import btc_open
    day = _mem["unsaved"]
    try:
        btc_open._redis_call(lambda r: r.set(SENT_KEY, day, ex=SENT_KEEP_SECONDS))
        _mem["unsaved"] = None
    except Exception as e:
        logger.warning("Morning message: sent, but that could not be saved: %s", str(e)[:120])


def held_back() -> str | None:
    """Why a message could not go out now, or None."""
    from src.notifications import dispatcher, telegram
    try:
        if not dispatcher.load_config(strict=True).auto_alerts_enabled:
            return "auto alerts are off"
    except dispatcher.ConfigUnavailable:
        return "the auto-alert switch could not be read"
    return None if telegram.configured() else "no Telegram bot is set up"


def _send(body: str) -> bool:
    """Whether Telegram took it. Not through the queue of failed alerts: that
    one drops a message after half an hour, and this one is made anew."""
    from src.notifications import telegram
    return telegram.send_text(body)


@lru_cache(maxsize=4)
def _time_set(text: str) -> dtime:
    """The time set, or 08:30 when it is no time from 4:00 (the server is
    asleep before) to 9:25 (a minute can be missed). Kept, so that a wrong one is warned about once."""
    from src import keepalive
    at = keepalive._parse_hhmm(text, DEFAULT_AT, "morning message")
    if EARLIEST <= at <= LATEST:
        return at
    logger.warning("Morning message time %r is not between 4:00 and 9:25; using %s", text, DEFAULT_AT.strftime("%H:%M"))
    return DEFAULT_AT


def _window(now: datetime) -> tuple[datetime, datetime]:
    """From when to when the day's message can go: never after the open."""
    def at(t: dtime) -> datetime:
        return now.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
    start = at(_time_set(settings.morning_message_et))
    return start, min(start + WINDOW, at(OPEN))


def tick(now: datetime | None = None) -> str | None:
    """Send the day's message when it is due; the text sent, or None. Never raises."""
    if not settings.morning_message_enabled or not _lock.acquire(blocking=False):
        return None
    try:
        began, now = time.monotonic(), (now or datetime.now(tz=_et())).astimezone(_et())
        if _mem["unsaved"]:
            _save_mark()
        start, end = _window(now)
        if not start <= now < end or not _trading(now.date()):
            return None
        today = now.date().isoformat()
        if _mem["sent"] == today or _sent_on(again=True) in (None, today):
            return None
        if _mem["send_failed_at"] is not None and (time.monotonic() - _mem["send_failed_at"]
                                                   < min(SEND_AGAIN * 2 ** (_mem["send_fails"] - 1), SEND_AGAIN_MOST)):
            return None
        if why := held_back():
            logger.info("Morning message not sent: %s", why)
            return None
        if _mem["tried"] is None or _mem["tried"][0] != today:
            _mem.update(tried=(today, now), send_fails=0)
        text, missing = compose(now)
        took = timedelta(seconds=time.monotonic() - began)              # with silent sources it can be minutes, and the next try takes as long
        if missing and now + took < min(_mem["tried"][1] + PATIENCE, end - LAST_CALL - took):
            logger.info("Morning message waits for %s", ", ".join(missing))
            return None
        if now + took >= now.replace(hour=OPEN.hour, minute=OPEN.minute, second=0, microsecond=0):
            logger.warning("Morning message was not ready before the open")
            return None
        if not _send(text):
            _mem.update(send_failed_at=time.monotonic(), send_fails=_mem["send_fails"] + 1)
            return None
        _mem["send_failed_at"] = None
        _mark(today)
        logger.info("Morning message sent%s", f" without {', '.join(missing)}" if missing else "")
        return text
    except Exception as e:
        logger.warning("Morning message failed: %s: %s", type(e).__name__, str(e)[:160])
        return None
    finally:
        _lock.release()


def minute(now: datetime | None = None) -> None:
    """Called every minute from the event alerts' thread: tick() in a thread
    of its own when the message may be due. Never raises."""
    try:
        now = (now or datetime.now(tz=_et())).astimezone(_et())
        start, end = _window(now)
        due = start <= now < end and _mem["sent"] != now.date().isoformat()
        if settings.morning_message_enabled and (due or _mem["unsaved"]):       # (one beside another ends at once)
            threading.Thread(target=tick, args=(now,), name="morning-message", daemon=True).start()
    except Exception as e:
        logger.warning("Morning message not started: %s: %s", type(e).__name__, str(e)[:160])


# ---------------------------------------------------------------- the page

def preview(now: datetime | None = None) -> dict:
    """GET /morning-message: the message as it would read now, kept for a few
    minutes, when the last one went and what holds the next one back. One is
    put together at a time and nobody waits for another's. Sends nothing."""
    if _mem["preview"] is None or time.monotonic() - _mem["preview_at"] >= PREVIEW_SECONDS:
        if _preview_lock.acquire(blocking=False):
            try:
                text, missing = compose(now or datetime.now(tz=_et()), "preview")
                _mem.update(preview={"text": text, "missing": missing}, preview_at=time.monotonic())
            finally:
                _preview_lock.release()
    sent = _sent_on()
    about = {"enabled": bool(settings.morning_message_enabled), "at": _time_set(settings.morning_message_et).strftime("%H:%M"),
             "wait_minutes": int(PATIENCE.total_seconds() // 60),
             "last_sent": sent or None, "last_sent_known": sent is not None, "held_back": held_back()}
    kept = _mem["preview"]
    if kept is None or time.monotonic() - _mem["preview_at"] >= PREVIEW_OLDEST:
        return {"ok": False, "note": "The message is being put together, which can take two minutes. It shows here once it is ready.", **about}
    return {"ok": True, **about, **kept}
