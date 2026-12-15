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

Left out, and named in the message: stocks reporting earnings on any day
from today to the next session's open (on a Friday that includes Monday
morning; the gap is about the report, not the habit) and stocks going
ex-dividend at the next session (the open drops by the dividend); ones whose
earnings date is unknown, or could not be checked, are flagged. Over 100
nights about 10 points either way is within chance, so each pick says
whether its edge is beyond that.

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
    """About two standard errors of a share near one half over n nights."""
    return 100 / math.sqrt(max(1, n))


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
    s100 = gap_stats.overnight_screen(sessions=100, sort="opened_higher", limit=200, now=now, patient=patient)
    s20 = (gap_stats.overnight_screen(sessions=20, sort="opened_higher", limit=200, now=now, patient=patient)
           if s100.get("ok") else s100)
    if not s100.get("ok") or not s20.get("ok"):
        return {"ok": False, "retry": True, "date": str(today), "picks": [], "left_out": [],
                "note": s100.get("note") or s20.get("note") or "The overnight screen is not available right now"}
    candidates, spy = select(s100["rows"], s20["rows"], s100.get("baseline"))
    syms = [c["symbol"] for c in candidates]
    notes = []
    next_day = session_info(today)["next_session"]
    earnings, known = set(), set()
    try:
        earnings, known = _reporting_through(syms, today, next_day) if syms else (set(), set())
    except Exception as e:
        notes.append("Earnings dates could not be checked")         # every pick then shows "earnings date unknown"
        logger.warning("Overnight picks: earnings check failed: %s", str(e)[:120])
    ex_div: dict[str, float] = {}
    try:
        ex_div = _ex_dividend(syms, next_day) if syms else {}
    except Exception as e:
        notes.append("Ex-dividend dates could not be checked")
        logger.warning("Overnight picks: dividend check failed: %s", str(e)[:120])
    picks, left_out = [], []
    for c in candidates:
        if c["symbol"] in earnings:
            left_out.append({"symbol": c["symbol"], "why": "reports earnings before the next open"})
        elif c["symbol"] in ex_div:
            left_out.append({"symbol": c["symbol"], "why": f"goes ex-dividend ${ex_div[c['symbol']]:.2f} at the next open"})
        elif len(picks) < MAX_PICKS:
            picks.append({**c, "earnings_known": c["symbol"] in known})
    out = {
        "ok": True, "date": str(today), "next_session": str(next_day), "spy_up_pct": spy,
        "spy_sessions": (s100.get("baseline") or {}).get("sessions"),
        "picks": picks, "left_out": left_out, "notes": notes,
        "record": record(),
        "rules": (f"Up overnight on at least {MIN_EDGE:g} points more of the last 100 nights than SPY, "
                  f"on at least {RECENT_MIN_PCT:g}% of the last 20, a positive average night, ${MIN_PRICE:g} or more; "
                  "no earnings before the next open, not ex-dividend at the next open."),
        "note": "Buy near the close, sell at the open. Past frequencies, not a forecast.",
    }
    if now is None:
        with _lock:
            _cache.update(at=time.time(), day=today, out=out)
    return out


def record() -> dict:
    """How earlier picks did overnight: {"nights", "up", "avg"} from the
    scorecard's "night" results."""
    try:
        from src.scanner import scorecard
        vals = [r["outcome"]["night"] for r in scorecard._load()
                if r.get("kind") == KIND and "night" in (r.get("outcome") or {})]
    except Exception:
        return {"nights": 0, "up": 0, "avg": None}
    return {"nights": len(vals), "up": sum(v > 0 for v in vals),
            "avg": round(sum(vals) / len(vals), 2) if vals else None}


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
                     f"last {p['recent_sessions']}: {p['recent_up']}, avg night {p['avg_night']:+.2f}%{earn}")
    if t["left_out"]:
        lines.append("Left out: " + "; ".join(f"{x['symbol']} ({x['why']})" for x in t["left_out"]))
    for note in t.get("notes", []):
        lines.append(note + ".")
    rec = t.get("record") or {}
    if rec.get("nights"):
        lines.append(f"Picks so far: up {rec['up']} of {rec['nights']} nights, avg {rec['avg']:+.2f}%.")
    lines.append(t["note"])
    return "\n".join(lines)


def _sent_on() -> str | None:
    try:
        from src.data.redis_store import _get_redis
        r = _get_redis()
        raw = r.get(SENT_KEY) if r is not None else _mem.get(SENT_KEY)
        return json.loads(raw).get("day") if raw else None
    except Exception:
        return _mem.get("day")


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
    return w is not None and w[1] <= now_et < w[2] and _sent_on() != str(now_et.date())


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
        syms = [p["symbol"] for p in t["picks"]]
        live = live_price.last_trades(syms)
        missing = [s for s in syms if s not in live]
        try:
            today_close = _today_closes(missing, now_et.date()) if missing else {}
        except Exception as e:                 # fall back to the last close rather than log nothing
            today_close = {}
            logger.warning("Overnight picks: today's prices unavailable: %s", str(e)[:120])
        # live, else today's bar so far, else the last completed close
        scorecard.log_alerts([{"symbol": p["symbol"], "kind": KIND, "direction": "up",
                               "price": live.get(p["symbol"]) or today_close.get(p["symbol"]) or p["last_close"]}
                              for p in t["picks"]])
    except Exception as e:
        logger.warning("Overnight picks: not logged to the scorecard: %s", str(e)[:120])
    logger.info("Overnight picks %s: %s", "sent" if sent else "not sent (alerts off or Telegram unavailable)",
                ", ".join(p["symbol"] for p in t["picks"]) or "none")
    return sent
