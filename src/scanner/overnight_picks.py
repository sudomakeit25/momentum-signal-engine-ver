"""Tonight's overnight picks: stocks that most often rise from the close to
the next open, sent to Telegram before the close.

From the overnight screen (src/scanner/gap_stats.py, one shared fetch), a
stock is picked when, over completed sessions:
- it rose overnight (opened above the prior close, by any amount) on at
  least MIN_EDGE points more of the last 100 nights than SPY did: the market
  as a whole drifts up overnight more often than not (SPY on 56 of the 100
  nights to 2026-12-11), so a stock has to beat that to be worth holding;
- it still does: up on at least RECENT_MIN_PCT of the last 20 nights;
- its average night is positive (its up nights outweigh its down nights);
- it trades at MIN_PRICE or more.
Ranked by how far its 100-night rate is above SPY's, at most MAX_PICKS.

A second list, "biggest average nights", catches stocks whose edge is the
size of their overnight moves rather than how often they rise (NET to
2026-12-14: up on only 53 of 100 nights, fewer than SPY, but +2.25% on an
average up night against -1.63% down, +46% overnight against -18.6% in the
day): average close-to-open move over the last 100 nights above SPY's, still
positive over the last 20, MIN_PRICE or more, not already shown on (or left
out of) the first list, so a first-list candidate past its cap can still make
it; ranked by that average, at most BIG_MAX. Bigger moves both ways,
so riskier. Each also shows its typical night (the average without the
biggest and smallest 5% of nights) and is flagged when that is under half its
average: then a few big nights, often earnings reactions the picks would skip,
make most of it (NET: +0.43% average, +0.13% typical). It is "beyond chance"
when, night by night against SPY on the same nights, its average beats SPY's
by BIG_T standard errors. Scored as kind "overnight_pick_big", apart from the
first list.

Left out of either list: stocks reporting earnings on any day from today to
the next session's open (on a Friday that includes Monday morning; the gap is
about the report, not the habit) and stocks going ex-dividend at the next
session (the open drops by the dividend). Candidates are checked in batches
of the list's size plus HEAD_SPARE (under the FMP fallback's 30 a call) until
the list is full; only exclusions that would have made a list are named, with
the list. Ones whose earnings date is unknown, or could not be checked, are
flagged. Over 100
nights a stock needs about 15 points over SPY to be "beyond chance": three
standard errors rather than two, because about 190 stocks are compared and
at two a handful would clear the bar by luck alone.

Timing follows the exchange calendar (Alpaca's, cached for the day): nothing
on holidays, and on an early close (13:00 on 2026-12-24) everything moves up
with the close. The screen is warmed from WARM_BEFORE before the close; the
message goes out from SEND_BEFORE before the close (15:25 on a normal day),
from the intraday loop, waiting its turn behind any background scan rather
than giving up, once a day (remembered in Redis so a restart does not send it
again) and only while auto alerts are on. Every pick is logged to the
scorecard as kind "overnight_pick"; its "night" result (the next open
against that day's close) is the measure, shown with the list.
"""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from datetime import date, datetime, time as dtime, timedelta

logger = logging.getLogger("mse.overnight_picks")

KIND = "overnight_pick"
MIN_EDGE = 4.0                 # points above SPY's 100-night up rate
RECENT_MIN_PCT = 50.0          # up on at least half of the last 20 nights
MIN_PRICE = 5.0
MAX_PICKS = 10
BIG_KIND = "overnight_pick_big"
BIG_MAX = 5
BIG_T = 3.0                    # standard errors above SPY (paired by night) to count as beyond chance
DEFAULT_COST_BP = 2.0          # settings.overnight_cost_bp when it is missing or out of range
HEAD_SPARE = 7                 # candidates checked past each list's size, in case some report earnings
CHANCE_SE = 3.0                # the same bar for the first list: about 190 stocks are compared
WARM_BEFORE = timedelta(minutes=60)    # start building the screen this long before the close
SEND_BEFORE = timedelta(minutes=35)    # send from this long before the close ...
SEND_STOP_BEFORE = timedelta(minutes=5)  # ... until this long before it
DIVIDEND_LOOKAHEAD_DAYS = 120          # Alpaca filters dividends by payable date, which follows the ex-date
CALENDAR_RETRY_SECONDS = 300           # after a failed calendar read, use weekdays this long before asking again
SENT_KEY = "mse:overnight_picks:sent"
CACHE_SECONDS = 600

_lock = threading.Lock()
_cache: dict = {"at": 0.0, "day": None, "out": None}
_mem: dict = {}
_sessions: dict = {}           # {date: (session info, good until: monotonic seconds or None)}


def _et():
    from src.scanner.intraday_movers import ET
    return ET


def chance_band(n: int) -> float:
    """CHANCE_SE standard errors of a share near one half over n nights, in
    points: 15 over 100 nights."""
    return CHANCE_SE * 50 / math.sqrt(max(1, n))


def select(rows100: list[dict], rows20: list[dict], spy100: dict | None) -> tuple[list[dict], float | None]:
    """(candidates ranked best first, SPY's 100-night up rate). Pure."""
    if not spy100:
        return [], None
    spy = float(spy100["opened_higher_pct"])
    recent = {r["symbol"]: r for r in rows20}
    out = []
    for r in rows100:
        if r["symbol"] == spy100["symbol"]:
            continue
        r20 = recent.get(r["symbol"])
        edge = float(r["opened_higher_pct"]) - spy
        if (edge >= MIN_EDGE and r20 is not None and float(r20["opened_higher_pct"]) >= RECENT_MIN_PCT
                and float(r["overnight_avg"]) > 0 and float(r["last_close"]) >= MIN_PRICE):
            out.append({
                "symbol": r["symbol"],
                "up": r["opened_higher"], "sessions": r["sessions"],
                "up_pct": r["opened_higher_pct"],
                "recent_up": r20["opened_higher"], "recent_sessions": r20["sessions"],
                "edge": round(edge, 1),
                "beyond_chance": edge >= chance_band(r["sessions"]),
                "avg_night": r["overnight_avg"],
                "avg_up_night": r.get("avg_up_night"), "avg_down_night": r.get("avg_down_night"),
                "last_close": r["last_close"],
            })
    out.sort(key=lambda p: (p["edge"], p["avg_night"]), reverse=True)
    return out, spy


def select_big(rows100: list[dict], rows20: list[dict], spy100: dict | None, skip: set[str]) -> list[dict]:
    """The biggest-average-night candidates, best first. Pure."""
    if not spy100:
        return []
    spy_avg = float(spy100["overnight_avg"])
    recent = {r["symbol"]: r for r in rows20}
    out = []
    for r in rows100:
        sym = r["symbol"]
        if sym == spy100["symbol"] or sym in skip:
            continue
        r20 = recent.get(sym)
        avg = float(r["overnight_avg"])
        if not (avg > spy_avg and r20 is not None and float(r20["overnight_avg"]) > 0
                and float(r["last_close"]) >= MIN_PRICE):
            continue
        t = r.get("paired_t")
        typical = r.get("overnight_trimmed")
        out.append({
            "symbol": sym, "avg_night": avg, "spy_avg_night": spy_avg, "edge": round(avg - spy_avg, 2),
            "t": t, "beyond_chance": t is not None and round(t, 2) >= BIG_T,
            "typical_night": typical,
            "few_nights": typical is not None and avg > 0 and typical < avg / 2,
            "recent_avg_night": r20["overnight_avg"], "recent_sessions": r20["sessions"],
            "up": r["opened_higher"], "sessions": r["sessions"],
            "avg_up_night": r.get("avg_up_night"), "avg_down_night": r.get("avg_down_night"),
            "last_close": r["last_close"],
        })
    out.sort(key=lambda p: (p["avg_night"], p["t"] if p["t"] is not None else -99), reverse=True)
    return out


def _calendar(start: date, end: date) -> list[tuple[date, dtime]]:
    """[(trading day, its close)] from Alpaca's exchange calendar."""
    from alpaca.trading.requests import GetCalendarRequest

    from src.data.client import _get_trading_client
    days = _get_trading_client().get_calendar(GetCalendarRequest(start=start, end=end))
    return [(d.date, d.close.time()) for d in days]


def session_info(today: date) -> dict:
    """{"trading": today is a session, "close": its close (New York time),
    "next_session": the next session's date, "source"}. From the exchange
    calendar, cached for the day; on weekdays at 16:00 if it cannot be read."""
    hit = _sessions.get(today)
    if hit and (hit[1] is None or time.monotonic() < hit[1]):
        return hit[0]
    try:
        days = _calendar(today, today + timedelta(days=14))
        closes = dict(days)
        later = [d for d, _ in days if d > today]
        info = {"trading": today in closes, "close": closes.get(today, dtime(16, 0)),
                "next_session": later[0] if later else today + timedelta(days=1), "source": "calendar"}
    except Exception as e:
        logger.warning("Overnight picks: exchange calendar unavailable (%s); using weekdays", str(e)[:120])
        nxt = today + timedelta(days=1)
        while nxt.weekday() >= 5:
            nxt += timedelta(days=1)
        info = {"trading": today.weekday() < 5, "close": dtime(16, 0), "next_session": nxt, "source": "weekdays"}
        _sessions.clear()
        _sessions[today] = (info, time.monotonic() + CALENDAR_RETRY_SECONDS)
        return info
    _sessions.clear()
    _sessions[today] = (info, None)
    return info


def _reporting_through(symbols: list[str], today: date, last: date) -> tuple[set[str], set[str]]:
    """(symbols reporting on any day from today to `last`, symbols whose status
    is known), from the Nasdaq calendar, or FMP when Nasdaq cannot be read."""
    from src.data import earnings_calendar as ec
    days = [today + timedelta(days=k) for k in range((last - today).days + 1)]
    ec.ask_again()
    calendars = [ec.nasdaq_day(d) for d in days]
    if all(c is not None for c in calendars):
        listed = {r["symbol"] for c in calendars for r in c}
        return {s for s in symbols if s in listed}, set(symbols)
    return ec._fmp_lookup(symbols, {d.isoformat() for d in days})


def _today_closes(symbols: list[str], today: date) -> dict[str, float]:
    """Today's daily bar close so far (about 15 minutes behind) per symbol."""
    from src.data import client
    out = {}
    for sym, df in (client.get_multi_bars(symbols, days=5) or {}).items():
        if df is not None and len(df) and pd_date(df.index[-1]) == today:
            out[sym] = float(df["close"].iloc[-1])
    return out


def pd_date(ts) -> date:
    import pandas as pd
    return pd.Timestamp(ts).tz_convert(_et()).date() if pd.Timestamp(ts).tzinfo else pd.Timestamp(ts).date()


def _ex_dividend(symbols: list[str], on: date) -> dict[str, float]:
    """{symbol: dividend} for those going ex-dividend on `on`. Raises when the
    data cannot be read (the caller says so). Alpaca filters by the payable
    date, which comes after the ex-date, so the window runs well past `on`."""
    from alpaca.data.historical.corporate_actions import CorporateActionsClient
    from alpaca.data.requests import CorporateActionsRequest

    from config.settings import settings
    client = CorporateActionsClient(settings.alpaca_api_key, settings.alpaca_secret_key)
    res = client.get_corporate_actions(CorporateActionsRequest(
        symbols=symbols, start=on - timedelta(days=7), end=on + timedelta(days=DIVIDEND_LOOKAHEAD_DAYS)))
    out = {}
    for a in (getattr(res, "data", {}) or {}).get("cash_dividends", []) or []:
        if getattr(a, "ex_date", None) == on and getattr(a, "symbol", None) in symbols:
            out[a.symbol] = float(getattr(a, "rate", 0) or 0)
    return out


def tonight(now: datetime | None = None, use_cache: bool = True, patient: bool = False) -> dict:
    """Tonight's picks with what was left out and why, and the record so far.
    `patient` (the 15:25 send) waits its turn for the screen behind background
    scans instead of answering busy. Never raises."""
    now_et = (now or datetime.now(tz=_et())).astimezone(_et())
    today = now_et.date()
    if use_cache and now is None:
        with _lock:
            if _cache["out"] is not None and _cache["day"] == today and time.time() - _cache["at"] < CACHE_SECONDS:
                return _cache["out"]
    from src.scanner import gap_stats
    # every row (limit None), so the big list can reach stocks with a low up rate
    s100 = gap_stats.overnight_screen(sessions=100, sort="opened_higher", limit=None, now=now, patient=patient)
    s20 = (gap_stats.overnight_screen(sessions=20, sort="opened_higher", limit=None, now=now, patient=patient)
           if s100.get("ok") else s100)
    if not s100.get("ok") or not s20.get("ok"):
        return {"ok": False, "retry": True, "date": str(today), "picks": [], "left_out": [],
                "note": s100.get("note") or s20.get("note") or "The overnight screen is not available right now"}
    candidates, spy = select(s100["rows"], s20["rows"], s100.get("baseline"))
    cost = night_cost()
    notes: list[str] = []
    next_day = session_info(today)["next_session"]
    left_out: list[dict] = []

    def checked(syms: list[str]) -> tuple[set[str], set[str], dict[str, float]]:
        """(reporting before the next open, earnings status known, ex-dividend
        at the next open) for these symbols; a failed check adds one note."""
        earnings, known, ex_div = set(), set(), {}
        if not syms:
            return earnings, known, ex_div
        try:
            earnings, known = _reporting_through(syms, today, next_day)
        except Exception as e:
            if "Earnings dates could not be checked" not in notes:     # every pick then shows "earnings date unknown"
                notes.append("Earnings dates could not be checked")
            logger.warning("Overnight picks: earnings check failed: %s", str(e)[:120])
        try:
            ex_div = _ex_dividend(syms, next_day)
        except Exception as e:
            if "Ex-dividend dates could not be checked" not in notes:
                notes.append("Ex-dividend dates could not be checked")
            logger.warning("Overnight picks: dividend check failed: %s", str(e)[:120])
        return earnings, known, ex_div

    def keep(cands: list[dict], limit: int, which: str) -> list[dict]:
        """Up to `limit` candidates in order, skipping earnings and ex-dividend
        ones. Checked a batch of `limit + HEAD_SPARE` at a time (the FMP
        fallback looks up 30 symbols a call) until the list is full or the
        candidates run out; only exclusions that would have made the list are
        named as left out, with the list."""
        kept: list[dict] = []
        step = limit + HEAD_SPARE
        for start in range(0, len(cands), step):
            batch = cands[start:start + step]
            earnings, known, ex_div = checked([c["symbol"] for c in batch])
            for c in batch:
                if len(kept) >= limit:
                    return kept
                if c["symbol"] in earnings:
                    left_out.append({"symbol": c["symbol"], "why": "reports earnings before the next open", "list": which})
                elif c["symbol"] in ex_div:
                    left_out.append({"symbol": c["symbol"], "list": which,
                                     "why": f"goes ex-dividend ${ex_div[c['symbol']]:.2f} at the next open"})
                else:
                    kept.append({**c, "earnings_known": c["symbol"] in known,
                                 "avg_after_costs": after_costs(c.get("avg_night"), cost)})
            if len(kept) >= limit:
                break
        return kept

    picks = keep(candidates, MAX_PICKS, "picks")
    # the second list skips only what the first one shows or left out, so a
    # first-list candidate past its cap can still make the second list
    shown = {p["symbol"] for p in picks} | {x["symbol"] for x in left_out}
    big = keep(select_big(s100["rows"], s20["rows"], s100.get("baseline"), skip=shown), BIG_MAX, "big")
    out = {
        "ok": True, "date": str(today), "next_session": str(next_day), "spy_up_pct": spy,
        "spy_sessions": (s100.get("baseline") or {}).get("sessions"),
        "picks": picks, "left_out": left_out, "notes": notes,
        "record": record(),
        "big": big, "spy_avg_night": (s100.get("baseline") or {}).get("overnight_avg"),
        "spy_typical_night": (s100.get("baseline") or {}).get("overnight_trimmed"),
        "record_big": record(BIG_KIND),
        "cost_bp": cost_bp(), "night_cost": cost,
        "rules_big": ("Biggest average nights: average close-to-open move over the last 100 nights above SPY's, "
                      f"still positive over the last 20, ${MIN_PRICE:g} or more; bigger moves both ways."),
        "rules": (f"Up overnight on at least {MIN_EDGE:g} points more of the last 100 nights than SPY, "
                  f"on at least {RECENT_MIN_PCT:g}% of the last 20, a positive average night, ${MIN_PRICE:g} or more; "
                  "no earnings before the next open, not ex-dividend at the next open."),
        "note": "Buy near the close, sell at the open. Past frequencies, not a forecast.",
    }
    if now is None:
        with _lock:
            _cache.update(at=time.time(), day=today, out=out)
    return out


def cost_bp() -> float:
    """Basis points paid on each buy and each sell (settings.overnight_cost_bp,
    DEFAULT_COST_BP when missing, not a number or outside 0 to 100)."""
    try:
        from config.settings import settings
        bp = float(settings.overnight_cost_bp)
    except Exception:
        return DEFAULT_COST_BP
    return bp if 0 <= bp <= 100 else DEFAULT_COST_BP       # NaN fails both comparisons


def night_cost() -> float:
    """What one night costs, in percent: a buy at the close and a sell at the
    open (1bp = 0.01%), so 2bp each is 0.04%."""
    return round(2 * cost_bp() / 100, 4)


def after_costs(avg: float | None, cost: float | None = None) -> float | None:
    """An average night less the night's cost (subtracting is exact to well
    under 0.01% at these sizes)."""
    if not isinstance(avg, (int, float)):
        return None
    return round(avg - (night_cost() if cost is None else cost), 2)


def record(kind: str = KIND) -> dict:
    """How earlier picks of one list did overnight: {"nights", "up", "avg",
    "avg_after_costs"} from the scorecard's "night" results."""
    try:
        from src.scanner import scorecard
        records, whole = scorecard.history()
        if not whole:
            raise RuntimeError("not all alerts could be read")
        vals = [r["outcome"]["night"] for r in records
                if r.get("kind") == kind and "night" in (r.get("outcome") or {})]
    except Exception:
        return {"nights": 0, "up": 0, "avg": None, "avg_after_costs": None}
    mean = sum(vals) / len(vals) if vals else None
    return {"nights": len(vals), "up": sum(v > 0 for v in vals),
            "avg": None if mean is None else round(mean, 2), "avg_after_costs": after_costs(mean)}


def _pct(v) -> str:
    """"+1.23%", or "--" when there is no number (a stock with no down nights)."""
    return f"{v:+.2f}%" if isinstance(v, (int, float)) else "--"


def _net(d: dict) -> str:
    """" (+0.12% after costs)", or nothing for a build without the figure."""
    v = d.get("avg_after_costs")
    return f" ({v:+.2f}% after costs)" if isinstance(v, (int, float)) else ""


def message(t: dict, now_et: datetime) -> str:
    """The Telegram text."""
    lines = [f"MSE Tonight's overnight picks ({now_et:%a %b %-d})"]
    spy = t.get("spy_up_pct")
    n = t.get("spy_sessions") or 100
    lines.append(f"Up most nights from close to open, last {n} nights (SPY up {spy:.0f}%):" if spy is not None
                 else "Up most nights from close to open:")
    if not t["picks"]:
        lines.append("No stock clears the bar tonight.")
    for i, p in enumerate(t["picks"], 1):
        flag = "" if p["beyond_chance"] else " (within chance)"
        earn = "" if p.get("earnings_known", True) else " (earnings date unknown)"
        lines.append(f"{i}. {p['symbol']} ${p['last_close']:.2f}: up {p['up']}/{p['sessions']} (+{p['edge']:.0f} on SPY){flag}, "
                     f"last {p['recent_sessions']}: {p['recent_up']}, avg night {p['avg_night']:+.2f}%{_net(p)}{earn}")
    rec = t.get("record") or {}
    if rec.get("nights"):
        lines.append(f"Picks so far: up {rec['up']} of {rec['nights']} nights, avg {rec['avg']:+.2f}%{_net(rec)}.")
    if t.get("big"):
        spy_avg, spy_typ = t.get("spy_avg_night"), t.get("spy_typical_night")
        lines.append("Biggest average nights, bigger moves both ways"
                     + (f" (SPY avg {spy_avg:+.2f}%, typical {_pct(spy_typ)}):" if spy_avg is not None else ":"))
        for i, p in enumerate(t["big"], 1):
            flag = "" if p["beyond_chance"] else " (within chance)"
            few = " (mostly a few big nights)" if p.get("few_nights") else ""
            earn = "" if p.get("earnings_known", True) else " (earnings date unknown)"
            lines.append(f"{i}. {p['symbol']} ${p['last_close']:.2f}: avg night {p['avg_night']:+.2f}%{_net(p)}, "
                         f"typical {_pct(p.get('typical_night'))}{few}{flag}, up {p['up']}/{p['sessions']}, "
                         f"up nights {_pct(p.get('avg_up_night'))} / down {_pct(p.get('avg_down_night'))}, "
                         f"last {p['recent_sessions']} avg {p['recent_avg_night']:+.2f}%{earn}")
        rec_big = t.get("record_big") or {}
        if rec_big.get("nights"):
            lines.append(f"These picks so far: up {rec_big['up']} of {rec_big['nights']} nights, avg {rec_big['avg']:+.2f}%{_net(rec_big)}.")
    for note in t.get("notes", []):
        lines.append(note + ".")
    if isinstance(t.get("cost_bp"), (int, float)) and isinstance(t.get("night_cost"), (int, float)):
        lines.append(f"After costs: {t['cost_bp']:g}bp on each buy and sell, {t['night_cost']:.2f}% a night.")
    lines.append(t["note"])
    # last: a long message is cut from the end (Telegram's 4,000 characters),
    # and what was left out matters least
    for label, xs in (("Left out", [x for x in t["left_out"] if x.get("list", "picks") == "picks"]),
                      ("Left out of the biggest average nights", [x for x in t["left_out"] if x.get("list") == "big"])):
        if xs:
            lines.append(f"{label}: " + "; ".join(f"{x['symbol']} ({x['why']})" for x in xs))
    return "\n".join(lines)


UNKNOWN = "unknown"     # _sent_on: the stored mark could not be read and this process holds none


def _sent_on() -> str | None:
    """The day the picks were last sent; None when never; UNKNOWN when the
    stored mark could not be read and this process has no mark of its own.

    A failed read used to answer None after a restart, which reads as "not
    sent today": tonight's picks then went out a second time."""
    try:
        from src.data.redis_store import _get_redis
        r = _get_redis()
        raw = r.get(SENT_KEY) if r is not None else _mem.get(SENT_KEY)
    except Exception as e:
        if _mem.get("day"):
            return _mem["day"]
        logger.warning("Overnight picks: the sent mark could not be read: %s", str(e)[:120])
        return UNKNOWN
    try:
        stored = json.loads(raw).get("day") if raw else None
    except Exception:
        stored = None                   # a mark that cannot be decoded: as if none were stored
    if not isinstance(stored, str):
        stored = None                   # a day that is not text (a hand-edited mark) cannot be compared
    # The later of the stored day and this process's own. When the WRITE of
    # the mark failed but reads work, the store still holds an earlier day:
    # answering that sent the picks again every cycle.
    own = _mem.get("day")
    return max(d for d in (stored, own) if d) if (stored or own) else None


def _mark_sent(day: date) -> None:
    raw = json.dumps({"day": str(day), "at": datetime.now(tz=_et()).isoformat(timespec="seconds")})
    _mem["day"] = str(day)
    try:
        from src.data.redis_store import _get_redis
        r = _get_redis()
        if r is not None:
            r.set(SENT_KEY, raw)
        else:
            _mem[SENT_KEY] = raw
    except Exception as e:
        logger.warning("Overnight picks: sent mark not saved: %s", str(e)[:120])


def _window(now_et: datetime) -> tuple[datetime, datetime, datetime] | None:
    """(warm from, send from, send until) today, or None when there is no session."""
    info = session_info(now_et.date())
    if not info["trading"]:
        return None
    close = datetime.combine(now_et.date(), info["close"], tzinfo=_et())
    return close - WARM_BEFORE, close - SEND_BEFORE, close - SEND_STOP_BEFORE


def due(now: datetime | None = None) -> bool:
    now_et = (now or datetime.now(tz=_et())).astimezone(_et())
    w = _window(now_et)
    if w is None or not (w[1] <= now_et < w[2]):
        return False
    sent = _sent_on()
    return sent != UNKNOWN and sent != str(now_et.date())       # unknown: asked again at the next cycle


def warm(now: datetime | None = None) -> bool:
    """In the hour before the send, start building today's screen in the
    background if it is not built yet, so the send finds it ready. Never waits."""
    now_et = (now or datetime.now(tz=_et())).astimezone(_et())
    w = _window(now_et)
    if w is None or not (w[0] <= now_et < w[1]):
        return False
    try:
        from src.scanner import gap_stats
        hit = gap_stats._screen_cache.get("all")
        if hit and hit[2] == now_et.date():
            return False
        gap_stats._refresh_in_background(now_et.date())
        return True
    except Exception as e:
        logger.warning("Overnight picks: warm-up failed: %s", str(e)[:120])
        return False


def maybe_send(now: datetime | None = None) -> bool:
    """Send tonight's picks if it is time and they were not sent today. Logs
    the picks to the scorecard. Returns whether a message went out. Never
    raises; a busy screen is tried again on the next cycle."""
    now_et = (now or datetime.now(tz=_et())).astimezone(_et())
    if not due(now_et):
        return False
    started = time.monotonic()
    t = tonight(now=None if now is None else now_et, use_cache=now is None, patient=True)
    # the patient wait can be long: do not send once the window has closed
    after = now_et + timedelta(seconds=time.monotonic() - started)
    w = _window(after)
    if w is None or after >= w[2]:
        logger.warning("Overnight picks: ready only at %s, too close to the close; not sent", f"{after:%H:%M}")
        _mark_sent(now_et.date())
        return False
    if not t.get("ok"):
        logger.info("Overnight picks not ready: %s", t.get("note"))
        return False
    try:
        from src.notifications.dispatcher import dispatch_overnight_picks
        sent = dispatch_overnight_picks(message(t, now_et))
    except Exception as e:
        logger.warning("Overnight picks: send failed: %s", str(e)[:120])
        return False
    _mark_sent(now_et.date())
    try:
        from src.data import live_price
        from src.scanner import scorecard
        chosen = [(p, KIND) for p in t["picks"]] + [(p, BIG_KIND) for p in t.get("big", [])]
        syms = [p["symbol"] for p, _ in chosen]
        live = live_price.last_trades(syms)
        missing = [s for s in syms if s not in live]
        try:
            today_close = _today_closes(missing, now_et.date()) if missing else {}
        except Exception as e:                 # fall back to the last close rather than log nothing
            today_close = {}
            logger.warning("Overnight picks: today's prices unavailable: %s", str(e)[:120])
        # live, else today's bar so far, else the last completed close
        scorecard.log_alerts([{"symbol": p["symbol"], "kind": kind, "direction": "up",
                               "price": live.get(p["symbol"]) or today_close.get(p["symbol"]) or p["last_close"]}
                              for p, kind in chosen])
    except Exception as e:
        logger.warning("Overnight picks: not logged to the scorecard: %s", str(e)[:120])
    logger.info("Overnight picks %s: %s; biggest average nights: %s",
                "sent" if sent else "not sent (alerts off or Telegram unavailable)",
                ", ".join(p["symbol"] for p in t["picks"]) or "none",
                ", ".join(p["symbol"] for p in t.get("big", [])) or "none")
    return sent
