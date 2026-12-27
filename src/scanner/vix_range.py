"""How large the next day is likely to be: by the VIX, and by the one-day VIX,
each with its record. Neither says which way.

Both are read from what S&P options cost. The VIX looks 30 days ahead and
sorts days by size: since 2012 a typical S&P day (the middle one of the
absolute close-to-close moves) was 0.33% after an evening with the VIX under
16 and 1.60% after one over 30, while the share of days that closed higher was
53 to 57% in every zone (checked 2026-12-27). So it can set the size of a
position, not its side.

The one-day VIX (VIX1D) is the move expected of the next session, as a yearly
figure: divided by the square root of the 252 sessions of a year it is that
session's, close to close. A move inside it is no surprise; a bell curve would
keep 68% of days inside, the S&P kept 74% of 922. Its record starts with
the day it was first published (FIRST_RANGE): the figures before were worked
out afterwards.

A single stock follows the VIX less, some not at all: over the five years to
2026-12-24 the rank correlation of the evening's VIX with the size of the next
day was 0.36 for SPY, 0.21 for NVDA, 0.11 for TSLA, 0.06 for CLSK and 0.01 for
IREN, where 0.10 to 0.15 can still be chance (see _relation). For some the
stock's own last 20 days say more (CLSK 0.12). stock_view() measures both for
any stock and says how much each is worth.

Source: Cboe's own daily files (free, no key). On 2026-12-24 the one-day VIX
was written at 17:31 New York time, the VIX and the S&P after 21:00.
"""

from __future__ import annotations

import logging
import math
import re
import threading
import time
from datetime import date, datetime, timedelta
from statistics import median
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from src.data.public_feeds import FeedError, get_bytes, my_turn

logger = logging.getLogger("mse.vix_range")

ET = ZoneInfo("America/New_York")
# (cdn.cboe.com, the address on Cboe's pages, answers with a redirect to this host, which get_bytes refuses)
_BASE = "https://cdn-api.cboe.com/api/global/us_indices/daily_prices/"
FILES = {                                       # name: (address, the column of the close, the fewest days of a whole file)
    "vix": (_BASE + "VIX_History.csv", "CLOSE", 3000),
    "vix1d": (_BASE + "VIX1D_History.csv", "CLOSE", 600),
    "spx": (_BASE + "SPX_History.csv", "SPX", 3000),
}
MAX_BYTES = 4 * 1024 * 1024                     # the longest is under half a megabyte
FIRST_YEAR = 2012                               # days before are not kept
FIRST_RANGE = date(2023, 4, 24)                 # Cboe began to publish the one-day VIX
SESSIONS_A_YEAR = 252
READ_EVERY = 30 * 60                            # a file that lacks the last finished session is asked for this often
FAILED_AGAIN = 10 * 60                          # after a failure, while an earlier reading is there to show
FIRST_AGAIN = 60                                # after a failure with nothing there
READ_SECONDS = 10                               # for one file, start to end; they take a fraction of one
LONGEST_GAP = 5                                 # calendar days from one session to the next; more is a hole in the file

CUTS = (16.0, 20.0, 25.0, 30.0)                 # the zones: under 16, 16 to 20, 20 to 25, 25 to 30, 30 and over
FEW = 20                                        # a zone with fewer days than this has no typical day
RECENT = 20                                     # sessions listed one by one

OWN_DAYS = 20                                   # the stock's own last days that are averaged
STOCK_DAYS = 1830                               # calendar days of its bars: five years, as the "What followed" card reads
STOCK_LEAST = 250                               # sessions with a next day needed before anything is said
SAYS_A_LOT = 0.20                               # rank correlation
SURE, SHIFTED = 3.5, 60                         # see _relation
SYMBOL = re.compile(r"[A-Z]{1,5}(\.[A-Z])?")

_lock = threading.Lock()
_mem: dict[str, dict] = {}                      # name: {"closes", "read_at", "failed_at"}


# --- the arithmetic (no network) --------------------------------------------

def closes(raw: bytes, column: str, least: int = 0) -> dict[date, float]:
    """{session: close} from one of Cboe's files, in date order. Rows that
    cannot be read are left out, and those of a weekend (the S&P's file has
    Sunday 2026-12-06 with Friday's close: a session of 0% that never was). A
    file without the column, or with fewer than `least` days, is not used."""
    lines = raw.decode("utf-8", "replace").splitlines()
    head = [h.strip().upper() for h in lines[0].split(",")] if lines else []
    if head[:1] != ["DATE"] or column not in head:
        raise FeedError("not the file expected")
    at, out = head.index(column), {}
    for line in lines[1:]:
        row = line.split(",")
        try:
            month, day, year = (int(x) for x in row[0].split("/"))
            if year < FIRST_YEAR:
                continue
            value = float(row[at])
            when = date(year, month, day)
        except (ValueError, IndexError):
            continue
        if math.isfinite(value) and value > 0 and when.weekday() < 5:
            out[when] = value
    if len(out) < least:
        raise FeedError(f"only {len(out)} days in it")
    return {day: out[day] for day in sorted(out)}


def zone_of(level: float) -> int:
    """Which zone a VIX is in: 0 for under 16, 4 for 30 and over."""
    return sum(level >= cut for cut in CUTS)


def next_moves(price: dict[date, float]) -> dict[date, tuple[date, float]]:
    """{session: (the session after it, the change to that one's close in %)}."""
    days = sorted(price)
    return {a: (b, (price[b] / price[a] - 1) * 100) for a, b in zip(days, days[1:]) if (b - a).days <= LONGEST_GAP}


def _groups(rows: list[tuple[int, float]], count: int) -> list[dict]:
    """rows: (group, the next session's change in %). For each group its days,
    its typical day and the position that swings by the same amount of money as
    on a typical day of group 0. Too few days to tell: None."""
    out = []
    for g in range(count):
        moves = [m for k, m in rows if k == g]
        out.append({"days": len(moves), "typical_pct": median(abs(m) for m in moves) if len(moves) >= FEW else None,
                    "up_pct": round(100 * sum(m > 0 for m in moves) / len(moves)) if len(moves) >= FEW else None})
    calm = out[0]["typical_pct"]
    for row in out:
        typical = row["typical_pct"]
        row["size_pct"] = round(100 * calm / typical) if calm and typical else None
        row["typical_pct"] = None if typical is None else round(typical, 2)
    return out


def size_card(vix: dict[date, float], spx: dict[date, float]) -> dict:
    """The VIX's last close, and how large the S&P's next day was after
    evenings in each zone."""
    after = next_moves(spx)
    days = [d for d in vix if d in after]
    if not days:
        raise FeedError("no session with a VIX before it")
    rows = [(zone_of(vix[d]), after[d][1]) for d in days]
    zones = _groups(rows, len(CUTS) + 1)
    calm = zones[0]["typical_pct"]
    for g, zone in enumerate(zones):
        moves = [abs(m) for k, m in rows if k == g]
        zone["from"], zone["to"] = (0.0, *CUTS)[g], (*CUTS, None)[g]
        # a large day is one of over twice the calm zone's typical day
        zone["large_pct"] = round(100 * sum(m > 2 * calm for m in moves) / len(moves)) if calm and len(moves) >= FEW else None
    last = max(vix)
    return {"vix": vix[last], "day": last.isoformat(), "zone": zone_of(vix[last]), "zones": zones,
            "large_is": None if calm is None else round(2 * calm, 2),
            "up_pct": round(100 * sum(m > 0 for _, m in rows) / len(rows)),
            "from": after[days[0]][0].isoformat(), "to": after[days[-1]][0].isoformat(), "days": len(rows)}


def expected_move(vix1d: float) -> float:
    """The move in % that the one-day VIX expects of the next session."""
    return vix1d / math.sqrt(SESSIONS_A_YEAR)


def range_record(vix1d: dict[date, float], spx: dict[date, float]) -> list[dict]:
    """Each session since the one-day VIX is published: the move expected of
    it the evening before and the one that came, oldest first. The one-day VIX
    has a row for every session and no other day: where the next close of the
    S&P is not of the same day, one file lacks a session or has a day that was
    none, and the change is left out."""
    after, evenings = next_moves(spx), sorted(vix1d)
    following = dict(zip(evenings, evenings[1:]))
    return [{"day": after[d][0], "expected": expected_move(vix1d[d]), "move": after[d][1]}
            for d in evenings if d >= FIRST_RANGE and d in after and following.get(d, after[d][0]) == after[d][0]]


def _inside(row: dict, times: float = 1.0) -> bool:
    return abs(row["move"]) < times * row["expected"]


def _share(rows: list[dict], times: float = 1.0) -> int | None:
    return round(100 * sum(_inside(r, times) for r in rows) / len(rows)) if rows else None


def range_card(vix1d: dict[date, float], spx: dict[date, float], next_session, now: datetime) -> dict:
    """The range for the session after the one-day VIX's last close, and how
    often such ranges held. `next_session(day)` gives (the session after day,
    when it closes), or (None, None) where that is not known."""
    last = max(vix1d)
    pct = expected_move(vix1d[last])
    close = spx.get(last)               # the S&P's own file comes hours after the one-day VIX
    coming, closes_at = next_session(last)
    rows = range_record(vix1d, spx)
    same = [r for r in rows if coming is not None and r["day"].weekday() == coming.weekday()]
    worst = max(rows, key=lambda r: abs(r["move"]) / r["expected"], default=None)
    return {
        "vix1d": vix1d[last], "day": last.isoformat(), "pct": round(pct, 2),
        "close": close, "points": None if close is None else round(close * pct / 100, 1),
        "low": None if close is None else round(close * (1 - pct / 100), 2),
        "high": None if close is None else round(close * (1 + pct / 100), 2),
        "for_day": None if coming is None else coming.isoformat(),
        "over": closes_at is not None and now >= closes_at,     # that session has closed: the next range is not out yet
        "record": {
            "days": len(rows), "from": rows[0]["day"].isoformat() if rows else None, "to": rows[-1]["day"].isoformat() if rows else None,
            "inside": sum(_inside(r) for r in rows), "inside_pct": _share(rows), "one_and_half_pct": _share(rows, 1.5),
            "twice_pct": _share(rows, 2.0), "weekday_days": len(same), "weekday_pct": _share(same) if len(same) >= FEW else None,
            "worst": None if worst is None else {"day": worst["day"].isoformat(), "move_pct": round(worst["move"], 2),
                                                 "times": round(abs(worst["move"]) / worst["expected"], 1)}},
        # newest first; with more digits than are shown: the page rounds, and rounding twice can end a figure off
        "recent": [{"day": r["day"].isoformat(), "expected_pct": round(r["expected"], 6), "move_pct": round(r["move"], 6),
                    "inside": _inside(r)} for r in rows[:-RECENT - 1:-1]],
    }


def _relation(a: list[float], b: list[float]) -> tuple[float, float]:
    """The rank correlation of two series that run side by side, and the floor
    it has to reach to be more than chance.

    Both have quiet and wild spells that last weeks, so two that have nothing
    to do with each other go together for a while all the same. So each is also
    set against the other at every wrong offset of SHIFTED sessions or more: 19
    of 20 of those stay under the floor. Over a short history that is no sure
    guide either, so the floor is never under SURE / sqrt(sessions): 0.10 for
    five years, 0.22 for one. Of made-up pairs with spells and nothing in
    common 6 to 11 in 100 reach it; a fixed 0.08 was reached by 15 to 35."""
    x, y = (pd.Series(v, dtype=float).rank().to_numpy() for v in (a, b))
    x, y, n = x - x.mean(), y - y.mean(), len(x)
    both = math.sqrt(float(x @ x) * float(y @ y))
    if both == 0:
        return 0.0, 1.0                             # a constant has no ranks
    late = np.fft.irfft(np.fft.rfft(y) * np.conj(np.fft.rfft(x)), n) / both      # [k]: b taken k sessions later, the end joined to the start
    return float(x @ y) / both, max(SURE / math.sqrt(n), float(np.quantile(late[SHIFTED:n - SHIFTED], 0.95)))


def word(says: float, floor: float) -> str:
    return "nothing" if says < floor else "a lot" if says >= max(SAYS_A_LOT, 1.5 * floor) else "a little"


def stock_card(price: dict[date, float], vix: dict[date, float]) -> dict:
    """The same question for one stock: how large its next day was, by the VIX
    of the evening before and by the average size of its own last OWN_DAYS
    days (cut into fifths of its own history). `says` is the rank correlation
    with the size of the next day."""
    after, days = next_moves(price), sorted(price)
    sizes = [abs(price[b] / price[a] - 1) * 100 for a, b in zip(days, days[1:])]        # sizes[i]: the day days[i + 1]
    own = {days[i]: sum(sizes[i - OWN_DAYS:i]) / OWN_DAYS for i in range(OWN_DAYS, len(days))}
    known = [d for d in days if d in own and d in after and d in vix]
    if len(known) < STOCK_LEAST:
        raise FeedError(f"only {len(known)} sessions to go by, {STOCK_LEAST} are needed")
    moves = [after[d][1] for d in known]
    cuts = [float(q) for q in pd.Series([own[d] for d in known]).quantile([0.2, 0.4, 0.6, 0.8])]
    fifth = {d: sum(own[d] >= cut for cut in cuts) for d in own}
    by_own = _groups([(fifth[d], m) for d, m in zip(known, moves)], 5)
    for g, row in enumerate(by_own):
        row["from"], row["to"] = (0.0, *(round(c, 2) for c in cuts))[g], (*(round(c, 2) for c in cuts), None)[g]
    now = days[-1]
    says_vix, vix_floor = _relation([vix[d] for d in known], [abs(m) for m in moves])
    says_own, own_floor = _relation([own[d] for d in known], [abs(m) for m in moves])
    return {"day": now.isoformat(), "from": after[known[0]][0].isoformat(), "to": after[known[-1]][0].isoformat(), "days": len(known),
            "typical_pct": round(median(abs(m) for m in moves), 2),
            "by_vix": _groups([(zone_of(vix[d]), m) for d, m in zip(known, moves)], len(CUTS) + 1),
            "vix_says": round(says_vix, 2), "vix_word": word(says_vix, vix_floor),
            "by_own": by_own, "own_now_pct": round(own[now], 2), "own_now": fifth[now],
            "own_says": round(says_own, 2), "own_word": word(says_own, own_floor)}


# --- reading ----------------------------------------------------------------

def _has_closed(day: date, now: datetime) -> bool:
    """Whether `day` is a session, and over."""
    from src.data import sessions
    close = sessions.close_of(day)
    return close is not None and now >= datetime.combine(day, close, tzinfo=ET)


def last_closed(now: datetime) -> date:
    """The last session that is over."""
    day = now.date()
    for _ in range(10):
        if _has_closed(day, now):
            return day
        day -= timedelta(days=1)
    return day


def _behind(last: date, now: datetime) -> bool:
    """Whether a session is over that came after `last`. Not said without the
    exchange's calendar: a holiday would pass for one."""
    from src.data import sessions
    day = last_closed(now)
    return last < day and sessions.known(day)


def next_session(day: date) -> tuple[date | None, datetime | None]:
    """The session after `day` and when it closes. (None, None) when the
    exchange's calendar cannot be read: a guess would name a holiday."""
    from src.data import sessions
    for ahead in range(1, 11):
        coming = day + timedelta(days=ahead)
        close = sessions.close_of(coming)
        if not sessions.known(coming):
            return None, None
        if close is not None:
            return coming, datetime.combine(coming, close, tzinfo=ET)
    return None, None


def is_us_ticker(symbol: str) -> bool:
    """The shape of a US ticker, and none that the client reads elsewhere:
    SHEL.L trades in London, GCUSD is gold."""
    from src.data import client
    return SYMBOL.fullmatch(symbol) is not None and not client._use_fmp_historical(symbol)


def _read(name: str, now: datetime) -> None:
    """Read one file again when it lacks the last session that is over: a row
    that came before the close is not taken for one. The days read before stay
    when it cannot be read, or an older copy comes back."""
    kept = _mem.setdefault(name, {"closes": None, "read_at": None, "failed_at": None})
    mono = time.monotonic()
    if kept["closes"] is not None and max(kept["closes"]) >= last_closed(now):
        return
    if kept["read_at"] is not None and mono - kept["read_at"] < READ_EVERY:
        return
    if kept["failed_at"] is not None and mono - kept["failed_at"] < (FIRST_AGAIN if kept["closes"] is None else FAILED_AGAIN):
        return
    url, column, least = FILES[name]
    try:
        fresh = _to_a_session(closes(get_bytes(url, MAX_BYTES, READ_SECONDS), column, least), now)
        if not fresh:
            raise FeedError("no session that is over in it")
        if kept["closes"] is not None and max(fresh) < max(kept["closes"]):
            raise FeedError(f"it ends at {max(fresh)}, the one before at {max(kept['closes'])}")
        kept.update(closes=fresh, read_at=mono, failed_at=None)
    except Exception as e:
        logger.warning("Cboe's %s file not read: %s: %s", name, type(e).__name__, str(e)[:160])
        kept["failed_at"] = mono


def _to_a_session(file: dict[date, float], now: datetime) -> dict[date, float]:
    """Up to the last day in it that was a session and is over. Cboe publishes
    the VIX on some holidays too, when only its options trade (34 days from
    2022 to 2026, the one-day VIX on none): no S&P close belongs to them."""
    days = list(file)
    while days and not _has_closed(days[-1], now):
        days.pop()
    return file if len(days) == len(file) else {d: file[d] for d in days}


def _files(names: tuple[str, ...], now: datetime) -> dict[str, dict[date, float]]:
    """The closes of each file asked for, those that could be read."""
    def there() -> bool:
        return all((_mem.get(name) or {}).get("closes") for name in names)

    last_closed(now)            # asks the exchange's calendar, which can hang: before the lock is taken, or the others get no cards meanwhile
    if my_turn(_lock, there):
        try:
            for name in names:
                _read(name, now)
        finally:
            _lock.release()
    return {name: (_mem.get(name) or {}).get("closes") or {} for name in names}


def _spy(day: date) -> float | None:
    """SPY's close of that session, from the bars the page's index cards read."""
    from src.data import client
    from src.scanner import index_outlook
    from src.scanner import recent_performance as rp
    bars = rp._clean(client.get_bars("SPY", days=index_outlook.HISTORY_DAYS))
    return float(bars.loc[day, "close"]) if day in bars.index else None


def _size(got: dict, now: datetime) -> dict:
    return {**size_card(got["vix"], got["spx"]), "behind": _behind(max(got["vix"]), now)}


def _range(got: dict, now: datetime) -> dict:
    card, spy = range_card(got["vix1d"], got["spx"], next_session, now), None
    try:
        close, pct = _spy(date.fromisoformat(card["day"])), expected_move(card["vix1d"]) / 100
        if close:
            spy = {"close": round(close, 2), "low": round(close * (1 - pct), 2), "high": round(close * (1 + pct), 2)}
    except Exception as e:
        logger.warning("SPY's close for the range not read: %s", str(e)[:120])
    return {**card, "spy": spy}


def view(now: datetime | None = None) -> dict:
    """GET /market/vix: {"ok", "size", "range"}, each part None with a note
    where its files could not be read. Never raises."""
    now = (now or datetime.now(tz=ET)).astimezone(ET)
    out: dict = {"ok": False, "size": None, "range": None, "note": None}
    got = _files(("vix", "vix1d", "spx"), now)
    for part, first, build in (("size", "vix", _size), ("range", "vix1d", _range)):
        try:
            if got[first] and got["spx"]:
                out[part] = build(got, now)
        except Exception as e:
            logger.warning("The %s card was not built: %s: %s", part, type(e).__name__, str(e)[:160])
    out["ok"] = out["size"] is not None and out["range"] is not None
    if not out["ok"]:
        out["note"] = "Cboe's figures could not be read just now."
    return out


def stock_view(symbol: str, now: datetime | None = None) -> dict:
    """GET /market/vix/{symbol}: stock_card() for one stock. Never raises."""
    now = (now or datetime.now(tz=ET)).astimezone(ET)
    symbol = (symbol or "").strip().upper()
    base = {"symbol": symbol, "ok": False, "note": None}
    if not is_us_ticker(symbol):
        return {**base, "note": "That does not look like a US ticker."}
    try:
        from src.data import client
        from src.scanner import recent_performance as rp
        vix = _files(("vix",), now)["vix"]
        if not vix:
            return {**base, "note": "Cboe's figures could not be read just now."}
        bars = rp._clean(client.get_bars(symbol, days=STOCK_DAYS))
        if len(bars) and rp._in_progress(bars.index[-1], now):
            bars = bars.iloc[:-1]                   # a session still under way has no close yet
        if bars.empty:
            return {**base, "note": f"No daily prices for {symbol}."}
        ends = bars.index[-1]
        if (last_closed(now) - ends).days > LONGEST_GAP:            # renamed, delisted or not trading
            return {**base, "note": f"The prices of {symbol} end on {ends:%b} {ends.day}, {ends.year}."}
        card = stock_card({day: float(c) for day, c in bars["close"].items()}, vix)
        last = max(vix)
        return {**base, "ok": True, "zone": zone_of(vix[last]), "vix_day": last.isoformat(), **card}
    except FeedError as e:
        return {**base, "note": f"Too little history for {symbol}: {e}."}
    except Exception as e:
        logger.warning("VIX card for %s not built: %s: %s", symbol, type(e).__name__, str(e)[:160])
        return {**base, "note": f"The prices of {symbol} could not be read just now."}
