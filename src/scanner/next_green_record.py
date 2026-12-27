"""The record behind the Next Green Day page: what next_green.py said before
each session, and what came.

Every evening, once the day's prices are final, the next session's chances
are saved for every TRACKED stock, with the dates by which a green, a +5% and
a +10% day are more likely than not, and 80% likely. At 9:15 the chances of
the session about to open are saved too, from each stock's price before the
open (about 15 minutes old, as the free feed gives it). After the close each
is marked against what happened and against the stock's own usual share.
Nothing is saved once the session it is about has opened, and nothing is
filled in or changed afterwards: a day the server slept through has no
forecast.

Storage: one key in Redis (KEY; in memory when Redis is not set up), always
written whole, so a run that fails part way changes nothing and nothing is
marked twice. The forecasts of the last KEEP sessions are kept one by one,
older ones in the totals. Another method gets another key and starts its own
record; "tested" (next_green_tested.json, made by scripts/next_green_check.py)
is what this method would have said on past sessions.
"""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from datetime import date, datetime, time as dtime, timedelta
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

from src.data.public_feeds import my_turn
from src.scanner import next_green as ng

logger = logging.getLogger("mse.next_green")

ET = ZoneInfo("America/New_York")
VERSION = 1
KEY = f"mse:next_green:v{VERSION}"
DATED = ("green", "up5", "up10")        # the ones a date is given for
AHEAD = 40                              # sessions looked ahead; a day less likely than not by then gets no date
KEEP = 60                               # sessions kept one by one: more than AHEAD, so that every date is marked
SHOWN = 20                              # sessions of a stock on the page
HISTORY_DAYS = 2200                     # calendar days of bars: ng.WINDOW sessions
CHUNK = 11                              # stocks fetched at once, to keep memory flat
MISSING_OK = 3                          # stocks without the day's bar before the prices count as not there yet
RETRY_EVERY = 30 * 60                   # seconds after a failed evening run
RESULTS_SECONDS = 60                    # for asking when the companies report
OPEN, PRE_OPEN = dtime(9, 30), dtime(4, 0)
MORNING, LAST_TRY, MORNING_END = dtime(9, 15), dtime(9, 25), dtime(9, 29)       # nothing is saved for a session after the last: saving takes a moment
LARGEST_GAP = math.log(1.8)             # a price further from the close than this is a split (2 for 1, give or take 10%) or a bad print
TRADES_KEPT = 60                        # seconds
READ_AGAIN, FAILED_AGAIN = 300, 30      # seconds until the page asks Redis again, and after it did not answer
TESTED = Path(__file__).with_name("next_green_tested.json")

_lock = threading.Lock()                # one run at a time reads, changes and writes the key
_read_lock, _trades_lock = threading.Lock(), threading.Lock()       # one reads for the page, the others go on


def _start() -> dict:
    return {"state": None, "read_at": None, "unread": False, "done_for": None, "failed_at": None, "morning_done": None, "trades": None, "trades_at": 0.0}


_mem: dict = _start()


# ---------------------------------------------------------------- storage

def _new() -> dict:
    return {"since": None, "as_of": None, "ahead": [], "pools": {}, "stocks": {}, "days": [], "marked": 0, "totals": {}, "updated": None}


def _load() -> dict | None:
    """The saved record. A Redis error is raised: a run that took it for "no
    record yet" would write an empty one over it."""
    from src.data.redis_store import _get_redis
    from src.scanner import btc_open
    if _get_redis() is None:
        return json.loads(json.dumps(_mem["state"])) if _mem["state"] else None
    raw = btc_open._redis_call(lambda r: r.get(KEY))
    return json.loads(raw) if raw else None


def _save(state: dict, now: datetime) -> None:
    from src.scanner import btc_open
    state["updated"] = now.isoformat(timespec="minutes")
    btc_open._redis_call(lambda r: r.set(KEY, json.dumps(state, separators=(",", ":"))))
    _mem.update(state=state, read_at=time.monotonic(), unread=False)


def _current() -> dict | None:
    """The record for the page: from memory, asked of Redis again now and
    then. What is known stands while it cannot be read ("unread")."""
    def fresh() -> bool:
        return _mem["read_at"] is not None and time.monotonic() - _mem["read_at"] < (FAILED_AGAIN if _mem["unread"] else READ_AGAIN)

    if not fresh() and my_turn(_read_lock, lambda: _mem["state"] is not None):
        try:
            if not fresh():
                got, known = _load(), _mem["state"]
                if got and (known is None or got["updated"] >= known["updated"]):       # (a run may have saved meanwhile)
                    _mem["state"] = got
                _mem.update(read_at=time.monotonic(), unread=False)
        except Exception as e:
            _mem.update(read_at=time.monotonic(), unread=True)
            logger.warning("Next green day: the record could not be read: %s", str(e)[:120])
        finally:
            _read_lock.release()
    return _mem["state"]


# ---------------------------------------------------------------- marking

def _bp(p: float) -> int:
    return int(round(p * 10_000))


def _pct(move: float | None) -> float | None:
    """A log move in %."""
    return None if move is None else round((math.exp(move) - 1) * 100, 3)


def mark(totals: dict, kind: str, event: str, sym: str, said: float, own: float, came: bool) -> None:
    """Add one forecast to the totals: how many, the sum said, how many came,
    and the squared misses of what was said and of the usual share. "bins":
    the same by tenths of what was said, all stocks together."""
    of = totals.setdefault(kind, {}).setdefault(event, {"stocks": {}, "bins": [[0, 0.0, 0] for _ in range(10)]})
    t = of["stocks"].setdefault(sym, [0, 0.0, 0, 0.0, 0.0])
    t[:] = [t[0] + 1, round(t[1] + said, 4), t[2] + int(came), round(t[3] + (said - came) ** 2, 5), round(t[4] + (own - came) ** 2, 5)]
    b = of["bins"][min(int(said * 10), 9)]
    b[:] = [b[0] + 1, round(b[1] + said, 4), b[2] + int(came)]


def _mark_due(state: dict, moves: dict[str, dict[date, float]], cal: list[date]) -> int:
    """Mark every forecast whose session, or whose date, is over. `moves`:
    each stock's change in % by session; `cal`: the finished sessions, oldest
    first. Returns how many stocks' sessions were marked."""
    at, totals, done = {str(d): i for i, d in enumerate(cal)}, state["totals"], 0
    for e in state["days"]:
        i, first = at.get(e["after"]), not e["came"]
        if i is None or i + 1 >= len(cal):
            continue
        for sym, said in e["said"].items():
            got, own = moves.get(sym) or {}, [p / 1e4 for p in e["own"][sym]]
            if sym not in e["came"]:
                move = got.get(cal[i + 1])
                if move is None and i + 2 >= len(cal):
                    continue                            # its bar may still come
                e["came"][sym] = None if move is None else round(move, 4)
                if move is not None:
                    done += 1
                    for j, event in enumerate(ng.EVENTS):
                        came = bool(ng.happened(event, move))
                        mark(totals, "evening", event, sym, said[j] / 1e4, own[j], came)
                        if sym in e["am"]:
                            mark(totals, "morning", event, sym, e["am"][sym][j] / 1e4, own[j], came)
            for key, kind in (("by", "date"), ("sure", "sure")):
                for j, event in enumerate(DATED):
                    k, p = e[key][sym][j]
                    if not k or i + k >= len(cal) or (cal[i + k] not in got and i + k + 1 >= len(cal)):
                        continue                        # none, or not over, or its last session's bar may still come
                    there = [got[d] for d in cal[i + 1:i + k + 1] if d in got]
                    if there:                           # (none: it did not trade)
                        mark(totals, kind, event, sym, p / 1e4, 1 - (1 - own[j]) ** k, any(ng.happened(event, m) for m in there))
                    e[key][sym][j] = [0, p]
        state["marked"] += first and bool(e["came"])
    return done


def summary(totals: dict, sym: str | None = None) -> dict:
    """{kind: {event: {"n", "said", "came", "better", "bins"}}}, for one stock
    or all. "better": how much smaller the squared misses are than the usual
    share's, in %; None until there are some."""
    out: dict = {}
    for kind, events in totals.items():
        for event, of in events.items():
            rows = [of["stocks"][sym]] if sym in of["stocks"] else [] if sym else list(of["stocks"].values())
            n, said, came, miss, usual = (sum(r[i] for r in rows) for i in range(5)) if rows else (0, 0, 0, 0, 0)
            if n:
                out.setdefault(kind, {})[event] = {
                    "n": n, "said": round(said / n, 4), "came": round(came / n, 4), "better": round(100 * (1 - miss / usual), 1) if usual else None,
                    "bins": [] if sym else [{"from": i / 10, "n": b[0], "said": round(b[1] / b[0], 3), "came": round(b[2] / b[0], 3)}
                                            for i, b in enumerate(of["bins"]) if b[0]]}
    return out


# ---------------------------------------------------------------- the forecasts

def sessions_after(day: date, count: int) -> list[date]:
    """The next `count` sessions; none when the exchange's calendar cannot be read."""
    from src.data import sessions
    last = day + timedelta(days=count * 7 // 5 + 14)
    sessions.close_of(last)                             # one reading that covers them all
    if not (sessions.known(last) and sessions.known(day)):
        return []
    days = (day + timedelta(days=n) for n in range(1, (last - day).days + 1))
    return [d for d in days if sessions.close_of(d) is not None][:count]


def card(stock: dict, state: dict, gap: float | None = None) -> dict:
    """{event: {"next", "by", "likely", "sure"}} for one stock from the last
    close, or from its price before the open (`gap`, a log move). "by": the
    chance that such a day has come by each session ahead; "likely" and
    "sure": the first one by which it is 50% and 80%, counted from 1."""
    size, own, pools = stock["size"], stock["own"], state["pools"]
    plain, special = (ng.next_session(size, own, pools["day"], results) for results in (False, True))
    sessions = [special if day == stock.get("jump") else plain for day in state["ahead"]]
    if gap is not None:
        sessions[0] = ng.this_morning(size, gap, pools["rest"])
    out = {}
    for event in ng.EVENTS:
        by = ng.come_by([s[event] for s in sessions])
        out[event] = {"next": sessions[0][event], "by": by, "likely": ng.first_by(by), "sure": ng.first_by(by, 0.8)}
    return out


def _stock(d) -> tuple[dict, dict] | None:
    """What is kept of a stock, and its past(); None with too few sessions."""
    p = ng.past(d)
    if np.isfinite(p["day"]).sum() < ng.MIN_SESSIONS or not math.isfinite(p["size"][-1]):
        return None
    return {"close": float(d["close"].iloc[-1]), "size": round(float(p["size"][-1]), 6), "own": {e: round(float(x), 5) for e, x in ng.usual(p["move"]).items()}}, p


def _results(symbols, before: dict, as_of: date) -> dict[str, str | None]:
    """When each company reports next, where the plan covers it. On that day
    itself the date known stands (the source may name the next one already),
    and so does one still ahead when there is no answer, or no time left."""
    from src.data import fmp_client
    until, today, out = time.monotonic() + RESULTS_SECONDS, str(as_of), {}
    for sym in symbols:
        had, known, day = (before.get(sym) or {}).get("results"), False, None
        if had != today and time.monotonic() < until:
            try:
                known, day = fmp_client.get_symbol_next_earnings(sym, today=today)
            except Exception:
                pass
        out[sym] = day if known else had if had and had >= today else None
    return out


def _jump(sym: str, results: str | None, as_of: str, ahead: list[str]) -> str | None:
    """The session ahead that is the first to trade on the results of that day."""
    early = sym in ng.EARLY
    if not results or (early and results <= as_of):
        return None                                     # none known, or traded on already
    return next((day for day in ahead if day > results or (early and day == results)), None)


def _bars(symbols: list[str], as_of: date) -> dict:
    """Daily bars up to as_of, from each company's FIRST_DAY."""
    from src.data import client
    from src.scanner.probability_map import clean_bars
    out = {}
    for i in range(0, len(symbols), CHUNK):
        got = client.get_multi_bars(symbols[i:i + CHUNK], days=HISTORY_DAYS)
        for sym in symbols[i:i + CHUNK]:
            d = clean_bars(got.get(sym))
            first = date.fromisoformat(ng.FIRST_DAY.get(sym, "1990-01-01"))
            out[sym] = d[[first <= x <= as_of for x in d.index]] if len(d) else d
    return out


# ---------------------------------------------------------------- the runs

def due(now: datetime | None = None) -> bool:
    """Not within RETRY_EVERY of a failed run. No I/O."""
    return _mem["failed_at"] is None or time.monotonic() - _mem["failed_at"] >= RETRY_EVERY


def needs_work(now: datetime | None = None) -> bool:
    """Whether a session has finished that this process has not dealt with."""
    from src.scanner import map_record
    cal = map_record.sessions((now or datetime.now(ET)).astimezone(ET))
    return bool(cal) and _mem["done_for"] != cal[-1]


def _clock(now: datetime | None):
    """The time from `now` on, in New York: a run that waited or read for long sees how late it has become."""
    start, began = (now or datetime.now(ET)).astimezone(ET), time.monotonic()
    return lambda: start + timedelta(seconds=time.monotonic() - began)


def run_evening(now: datetime | None = None) -> str | None:
    """Mark what is over and save the next session's forecasts. Returns what
    was done, or None. Raises, with nothing written, when prices, calendar or
    storage are not there; due() then waits."""
    clock = _clock(now)
    with _lock:
        try:
            return _evening(clock)
        except Exception:
            _mem["failed_at"] = time.monotonic()
            raise


def _evening(clock) -> str | None:
    from src.scanner import map_record
    cal = map_record.sessions(clock())
    if not cal:
        return None
    as_of, state = cal[-1], _load() or _new()
    if state["as_of"] and state["as_of"] >= str(as_of):
        _mem.update(done_for=as_of, state=state, read_at=time.monotonic())
        return None
    ahead = sessions_after(as_of, AHEAD)
    if len(ahead) < AHEAD:
        raise RuntimeError("the exchange's calendar could not be read")
    bars = _bars(list(ng.TRACKED), as_of)
    late = [s for s, d in bars.items() if not len(d) or d.index[-1] != as_of]
    if len(late) > MISSING_OK:
        raise RuntimeError(f"no bar of {as_of} yet for {', '.join(late[:8])}")
    known = {s: got for s, d in bars.items() if len(d) and (got := _stock(d))}
    marked = _mark_due(state, {s: dict(zip(d.index, known[s][1]["move"])) for s, d in bars.items() if s in known}, cal)
    state["pools"] = {part: ng.pool([p[part] for _, p in known.values()]) for part in ("day", "rest")}
    results = _results([s for s in known if s not in late], state["stocks"], as_of)
    state.update(as_of=str(as_of), ahead=[str(d) for d in ahead])
    state["stocks"] = {s: {**known[s][0], "results": day, "jump": _jump(s, day, state["as_of"], state["ahead"])} for s, day in results.items()}
    now = clock()
    in_time = now < datetime.combine(ahead[0], MORNING_END, tzinfo=ET)
    if in_time:
        entry = {"day": state["ahead"][0], "after": str(as_of), "at": now.isoformat(timespec="minutes"), "said": {}, "own": {}, "by": {}, "sure": {},
                 "am_at": None, "am": {}, "came": {}}
        for s, stock in state["stocks"].items():
            c = card(stock, state)
            entry["said"][s], entry["own"][s] = [_bp(c[e]["next"]) for e in ng.EVENTS], [_bp(stock["own"][e]) for e in ng.EVENTS]
            for key, first in (("by", "likely"), ("sure", "sure")):
                entry[key][s] = [[c[e][first] or 0, _bp(c[e]["by"][(c[e][first] or 1) - 1])] for e in DATED]
        state["days"].append(entry)
        state["since"] = state["since"] or entry["day"]
    state["days"] = state["days"][-KEEP:]
    _save(state, now)
    _mem.update(done_for=as_of, failed_at=None)
    return (f"marked {marked} stocks, " if marked else "") + (f"saved {len(state['stocks'])} forecasts for {ahead[0]}" if in_time
                                                             else f"no forecast for {ahead[0]}: too late for it")


def _latest(now: datetime) -> dict[str, float]:
    """Each tracked stock's latest price of today before the open, kept a minute."""
    from src.scanner import btc_open

    def fresh() -> bool:
        return _mem["trades"] is not None and time.monotonic() - _mem["trades_at"] <= TRADES_KEPT

    if not fresh() and my_turn(_trades_lock, lambda: _mem["trades"] is not None):
        try:
            if not fresh():
                _mem.update(trades=btc_open._ext_trades(list(ng.TRACKED)), trades_at=time.monotonic())
        finally:
            _trades_lock.release()
    return _of_today(_mem["trades"] or {}, now)


def _of_today(trades: dict, now: datetime) -> dict[str, float]:
    start, end = (datetime.combine(now.date(), t, tzinfo=ET) for t in (PRE_OPEN, OPEN))
    return {s: price for s, (price, at) in trades.items() if start <= at < end}


def _gap(stock: dict, price: float | None) -> float | None:
    """The log move from the last close to that price; None without one, or when it is none to believe."""
    gap = math.log(price / stock["close"]) if price else None
    return gap if gap is not None and abs(gap) <= LARGEST_GAP else None


def run_morning(now: datetime | None = None) -> str | None:
    """Save the chances of the session about to open. Returns what was done, or None."""
    from src.scanner import btc_open
    clock = _clock(now)
    with _lock:
        state, now = _load(), clock()
        entry = state["days"][-1] if state and state["days"] else None
        if entry is None or entry["day"] != str(now.date()) or not MORNING <= now.time() < MORNING_END:
            return None
        if entry["am_at"] is None:
            prices, now = _of_today(btc_open._ext_trades(list(ng.TRACKED)), now), clock()
            if now.time() >= MORNING_END:
                return None                             # the answer took too long
            for s in entry["said"]:
                gap = _gap(state["stocks"][s], prices.get(s))
                if gap is not None:
                    c = ng.this_morning(state["stocks"][s]["size"], gap, state["pools"]["rest"])
                    entry["am"][s] = [_bp(c[e]) for e in ng.EVENTS] + [_pct(gap)]
            if not entry["am"] or (len(entry["am"]) < len(entry["said"]) - MISSING_OK and now.time() < LAST_TRY):
                return None                             # too few have traded: asked again the next minute
            entry["am_at"] = now.isoformat(timespec="minutes")
            _save(state, now)
        _mem["morning_done"] = now.date()
        return f"{len(entry['am'])} chances for today's session"


def _morning(now: datetime) -> None:
    try:
        done = run_morning(now)
        if done:
            logger.info("Next green day: %s", done)
    except Exception as e:
        logger.warning("Next green day: the chances of this morning were not saved: %s: %s", type(e).__name__, str(e)[:160])


def minute(now: datetime | None = None) -> None:
    """Called every minute from the event alerts' thread: the chances of 9:15,
    in a thread of their own. Never raises."""
    try:
        now = (now or datetime.now(ET)).astimezone(ET)
        if MORNING <= now.time() < MORNING_END and now.weekday() < 5 and _mem["morning_done"] != now.date() and not _lock.locked():
            threading.Thread(target=_morning, args=(now,), name="next-green", daemon=True).start()
    except Exception as e:
        logger.warning("Next green day: the morning step was not started: %s", str(e)[:160])


# ---------------------------------------------------------------- the page

@lru_cache(maxsize=1)
def tested() -> dict | None:
    """What this method would have said on past sessions; the figures of another one are not shown beside its record."""
    try:
        got = json.loads(TESTED.read_text(encoding="utf-8"))
        if got.pop("version") != VERSION:
            raise ValueError("made with another method")
        return got
    except Exception as e:
        logger.warning("Next green day: %s could not be read: %s", TESTED.name, str(e)[:120])
        return None


def _other(sym: str, state: dict) -> dict | str:
    """A stock that is not tracked, from its own bars; or why there is nothing."""
    from src.scanner.vix_range import is_us_ticker
    if not is_us_ticker(sym):
        return "That does not look like a US ticker."
    d = _bars([sym], date.fromisoformat(state["as_of"]))[sym]
    if not len(d) or str(d.index[-1]) != state["as_of"]:
        return f"No daily prices for {sym} up to the last close."
    got = _stock(d)
    return got[0] if got else f"Too little history for {sym}: {ng.MIN_SESSIONS} sessions are needed."


def _stage(day: str, now: datetime) -> str:
    """The first session ahead is still "ahead", or "open", or "over" with its prices not in yet."""
    from src.data import sessions
    d = date.fromisoformat(day)
    if now < datetime.combine(d, OPEN, tzinfo=ET):
        return "ahead"
    return "open" if now < datetime.combine(d, sessions.close_of(d) or dtime(16, 0), tzinfo=ET) else "over"


def _gaps(stocks: dict, state: dict, now: datetime) -> tuple[dict[str, float], str | None]:
    """Each stock's log move from the last close to its price before the open
    of the session ahead, and which: "now", or once it has opened "9:15".
    Raises when the prices of now cannot be read ("failed" on the page)."""
    from src.scanner import btc_open
    if state["ahead"][0] != str(now.date()) or now.time() < PRE_OPEN:
        return {}, None
    if now.time() >= OPEN:
        entry = state["days"][-1] if state["days"] else None
        saved = entry["am"] if entry and entry["day"] == state["ahead"][0] else {}
        return {s: math.log1p(x[-1] / 100) for s, x in saved.items()}, "9:15" if saved else None
    prices = _latest(now)
    others = [s for s in stocks if s not in ng.TRACKED]
    if others:
        prices |= _of_today(btc_open._ext_trades(others), now)
    return {s: gap for s, x in stocks.items() if (gap := _gap(x, prices.get(s))) is not None}, "now"


def _shown(c: dict) -> dict:
    return {e: {"next": round(x["next"], 4), "by": [round(p, 4) for p in x["by"]], "likely": x["likely"], "sure": x["sure"]} for e, x in c.items()}


def view(symbol: str = "CLSK", now: datetime | None = None) -> dict:
    """GET /next-green: the chosen stock, every tracked one in short, the
    record so far and what the method would have said before. Never raises."""
    now, sym = (now or datetime.now(ET)).astimezone(ET), (symbol or "").strip().upper()
    past = tested()
    out: dict = {"ok": False, "symbol": sym, "note": None, "stock": None, "stocks": [], "record": None,
                 "tested": past and {**{k: v for k, v in past.items() if k != "stocks"}, "stock": past["stocks"].get(sym)}}
    state = _current()
    if not state or not state["as_of"]:
        return {**out, "note": "The saved forecasts could not be read just now." if _mem["unread"]
                else "Nothing has been worked out yet: the first forecasts are made after the next close."}
    try:
        stock = state["stocks"].get(sym) or _other(sym, state)
        stocks = state["stocks"] if isinstance(stock, str) else {**state["stocks"], sym: stock}
        try:
            gaps, gap_from = _gaps(stocks, state, now)
        except Exception as e:
            gaps, gap_from = {}, "failed"
            logger.warning("Next green day: the prices before the open could not be read: %s", str(e)[:120])
        cards = {s: card(x, state, gaps.get(s)) for s, x in stocks.items()}
        out.update(ok=True, as_of=state["as_of"], sessions=state["ahead"], stage=_stage(state["ahead"][0], now), updated=state["updated"], gap_from=gap_from,
                   stocks=[{"symbol": s, "close": x["close"], "gap_pct": _pct(gaps.get(s)), "next": {e: round(cards[s][e]["next"], 4) for e in ng.EVENTS},
                            "likely": {e: cards[s][e]["likely"] for e in DATED}} for s, x in state["stocks"].items()],
                   record={"since": state["since"], "sessions": state["marked"], "all": summary(state["totals"]), "stock": summary(state["totals"], sym)})
        if isinstance(stock, str):
            return {**out, "note": stock}
        out["stock"] = {
            "tracked": sym in ng.TRACKED, "saved": sym in state["stocks"], "close": stock["close"], "gap_pct": _pct(gaps.get(sym)),
            "moves_pct": round(100 * stock["size"] / math.sqrt(math.pi / 2), 1), "results": stock.get("results"), "jump": stock.get("jump"),
            "own": stock["own"], "chances": _shown(cards[sym]),
            "days": [{"day": e["day"], "said": [p / 1e4 for p in e["said"][sym][:len(DATED)]], "am": [p / 1e4 for p in e["am"][sym][:len(DATED)]] if sym in e["am"] else None,
                      "came": e["came"].get(sym), "marked": sym in e["came"]} for e in reversed(state["days"]) if sym in e["said"]][:SHOWN]}
    except Exception as e:
        logger.warning("Next green day for %s not built: %s: %s", sym, type(e).__name__, str(e)[:160])
        out.update(ok=False, note=f"{sym} could not be worked out just now.")
    return out
