"""Alerts on chosen stocks (CLSK) for a possible 5% or 10% move.

What CLSK's history supports (2022-11 to 2026-12, 1,024 sessions, split into
halves by date):
- Direction: only bitcoin's overnight move. On the 57 nights bitcoin moved
  4.5% or more (a 5% CLSK gap at about 1.1 times bitcoin), CLSK gapped the
  same way every time, and by 5% or more 71% and 70% of the time in each half.
  About 16 such nights a year. Through 2026 the chip stocks' move came to
  count for more than bitcoin's (src/scanner/btc_open.py): the estimate the
  gap alert reads now adds it, and from 8:00 on the morning of the open is
  the stock's own last trade before the open.
- Size: wild stretches are followed by more. After the last 5 sessions
  averaged a 10%+ high-to-low swing, a 10%+ swing day followed 54% and 43% of
  the time, against 41% and 27% on any day. Nothing about which way.
- A 5% move within the day happens on 71% to 77% of all days, so "a 5% move is
  possible" says nothing; the live alert reports a move that has happened.

Three alerts, each sent once through Telegram, following the Notifications
page's auto-alert switch:
1. "gap": before the open (from GAP_AFTER_CLOSE after the close, when the
   closing prices are final, to GAP_BEFORE_OPEN before the open), when the
   stock's estimated gap (src/scanner/btc_open.py: from its coin and the
   chip stocks, or from its own pre-market price) reaches 5%, and again if
   it reaches 10%; once per night, level and direction.
2. "wild": once a trading day between WILD_FROM and WILD_UNTIL, when the last
   WILD_SESSIONS sessions averaged a WILD_RANGE% swing, with the odds measured
   on the stock's last WILD_HISTORY sessions, and only when they are above an
   ordinary day's.
3. "move": during the session, when the live price is 5% or 10% from the
   previous close; once per day, level and direction. A move beyond
   MOVE_SANITY is taken for a split (an adjusted close against a raw live
   price), not a move.
They are checked from the intraday loop every 5 minutes at any hour, so only
while the server is awake.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import date, datetime, timedelta, time as dtime

import pandas as pd

logger = logging.getLogger(__name__)

SYMBOLS = ["CLSK"]
LEVELS = (5.0, 10.0)                    # % moves alerted, each once
WILD_RANGE = 10.0                       # % average high-to-low swing that counts as wild
WILD_SESSIONS = 5
WILD_HISTORY = 500                      # sessions the heads-up's odds are measured over
WILD_HISTORY_DAYS = 800                 # calendar days of bars fetched for them
WILD_MIN_DAYS = 20                      # wild stretches needed in the history to quote odds
WILD_FROM, WILD_UNTIL = dtime(8, 30), dtime(10, 30)
SESSION_OPEN = dtime(9, 30)
GAP_AFTER_CLOSE = timedelta(minutes=30)
GAP_BEFORE_OPEN = timedelta(minutes=5)
MOVE_SANITY = 35.0                      # % a move past this is a split or a bad print, not an alert
SENT_KEY = "mse:stock_alerts:sent"
SENT_KEEP_DAYS = 4
SENT_RETRY_SECONDS = 30                 # after a failed read of what was sent, read again after this

_lock = threading.Lock()
_mem: dict = {"sent": None, "sent_read": False, "sent_failed_at": 0.0, "prev_close": {}, "wild": {}}


def _et():
    from zoneinfo import ZoneInfo
    return ZoneInfo("America/New_York")


def _signed(v: float, d: int = 1) -> str:
    return f"{v:+.{d}f}%"


def _money(v: float) -> str:
    return f"${v:.{4 if v < 1 else 2}f}"


def level_reached(move_pct: float) -> float | None:
    """The highest of LEVELS that the move reaches either way, or None."""
    hit = [lvl for lvl in LEVELS if abs(move_pct) >= lvl]
    return max(hit) if hit else None


def _keys(kind: str, sym: str, when: str, move: float, lvl: float) -> list[str]:
    """One key per level up to the one reached: reaching 10% first marks 5% too."""
    way = "up" if move > 0 else "down"
    return [f"{kind}:{sym}:{when}:{way}:{x:g}" for x in LEVELS if x <= lvl]


# ---------------------------------------------------------------- the checks (pure)

def gap_alerts(v: dict, now_et: datetime) -> list[dict]:
    """From btc_open.view() before the open: an alert for each listed stock
    whose estimated gap reaches a level, inside the window."""
    if not v.get("ok") or v.get("phase") != "before_open" or not v.get("last_close_at") or not v.get("next_open_at"):
        return []
    last_close, nxt = datetime.fromisoformat(v["last_close_at"]), datetime.fromisoformat(v["next_open_at"])
    if not last_close + GAP_AFTER_CLOSE <= now_et <= nxt - GAP_BEFORE_OPEN:
        return []
    # each stock's driver and its move: a coin, or for the space stocks the market
    coins = {**(v.get("coins") or {}), **(v.get("markets") or {})}
    out = []
    for s in v.get("stocks", []):
        gap = s.get("gap_pct")
        if s.get("symbol") not in SYMBOLS or gap is None:
            continue
        lvl = level_reached(gap)
        if lvl is None:
            continue
        keys = _keys("gap", s["symbol"], nxt.date().isoformat(), gap, lvl)
        out.append({"key": keys[-1], "keys": keys,
                    "body": _gap_body(s, coins.get(s.get("driver"), {}), v.get("chip") or {})})
    return out


def _gap_body(s: dict, coin: dict, chip: dict | None = None) -> str:
    """What the estimate rests on: the stock's own last trade before the open
    (method "own": up to an hour before the feed's 15 minutes, so its time is
    given), or its coin's move and, when they count, the chip stocks'. The
    record quoted is the walk-forward one (each night estimated from the
    nights before it), not the fit's own nights."""
    name = s.get("driver_name") or coin.get("name") or "bitcoin"
    rng = f" (range {_money(s['low'])} to {_money(s['high'])})" if s.get("low") is not None and s.get("high") is not None else ""
    if s.get("method") == "own" and s.get("own_price"):
        at = f", at {s['own_at'][11:16]} New York time" if s.get("own_at") else ""
        body = (f"{s['symbol']} last traded at {_money(s['own_price'])} before the open{at}: {_signed(s['gap_pct'])} "
                f"from {_money(s['last_close'])}{rng}.")
        if s.get("model_gap_pct") is not None:
            body += f" Its coin and the chip stocks point to {_signed(s['model_gap_pct'])}."
        return body + " Its own last trade, not a promise."
    move = coin.get("move_pct")
    said = f"{name} {_signed(move, 2)}" if move is not None else f"{name}'s move"
    chips = (chip or {}).get("move_pct")
    both = bool(s.get("chip_ratio")) and chips is not None
    if both:
        said += f" and {(chip or {}).get('name') or 'chip stocks'} {_signed(chips, 2)}"
    body = (f"{s['symbol']}: {said} since the close {'point' if both else 'points'} to a {_signed(s['gap_pct'])} open, "
            f"about {_money(s['open'])}{rng}, from {_money(s['last_close'])}.")
    rec = s.get("record") or {}
    if rec.get("same_direction_pct") is not None and rec.get("moved_days"):
        body += (f" Over the last {rec.get('days')} sessions, when the estimate at 9:30 called 1%+, {s['symbol']} opened "
                 f"that way {rec['same_direction_pct']:.0f}% of {rec['moved_days']} times.")
    return body + " An estimate from past nights, not a promise."


def wild_stats(daily: pd.DataFrame, today: date) -> dict | None:
    """The last WILD_SESSIONS sessions' average high-to-low swing before
    today, and over the last WILD_HISTORY sessions how often a WILD_RANGE%
    swing day followed a stretch like that, against any day. None without
    enough history."""
    d = daily[[i < today for i in daily.index]]
    rng = (d["high"] / d["low"] - 1) * 100
    if len(rng) < WILD_SESSIONS + 1:
        return None
    hist = pd.DataFrame({"rng": rng, "prior": rng.rolling(WILD_SESSIONS).mean().shift(1)}).dropna().iloc[-WILD_HISTORY:]
    after = hist[hist["prior"] >= WILD_RANGE]
    if len(after) < WILD_MIN_DAYS:
        return None
    return {"avg": float(rng.iloc[-WILD_SESSIONS:].mean()),
            "p_after": float((after["rng"] >= WILD_RANGE).mean() * 100), "n_after": int(len(after)),
            "p_base": float((hist["rng"] >= WILD_RANGE).mean() * 100), "n_base": int(len(hist))}


def wild_alert(sym: str, stats: dict | None, today: date) -> dict | None:
    """The heads-up, when the stretch is wild and such stretches have been
    followed by wild days more often than ordinary ones."""
    if stats is None or stats["avg"] < WILD_RANGE or stats["p_after"] <= stats["p_base"]:
        return None
    key = f"wild:{sym}:{today.isoformat()}"
    body = (f"{sym} heads-up: its last {WILD_SESSIONS} sessions averaged a {stats['avg']:.1f}% high-to-low range. "
            f"After stretches like that, a {WILD_RANGE:g}%+ swing day followed {stats['p_after']:.0f}% of the time "
            f"({stats['n_after']} days in the last {stats['n_base']} sessions), against {stats['p_base']:.0f}% on any day. "
            "It says nothing about which way.")
    return {"key": key, "keys": [key], "body": body}


def move_alert(sym: str, price: float | None, prev_close: float | None, day: date, now_et: datetime) -> dict | None:
    """The live move from the previous close, when it reaches a level."""
    if not price or not prev_close:
        return None
    move = (price / prev_close - 1) * 100
    lvl = level_reached(move)
    if lvl is None:
        return None
    if abs(move) > MOVE_SANITY:
        logger.warning("Stock alerts: %s %+.1f%% from %.4f looks like a split or a bad print; not sent", sym, move, prev_close)
        return None
    keys = _keys("move", sym, day.isoformat(), move, lvl)
    body = (f"{sym} {_signed(move, 2)} today at {_money(price)} (previous close {_money(prev_close)}), "
            f"{now_et:%H:%M} ET. A move that happened, not a forecast.")
    return {"key": keys[-1], "keys": keys, "body": body}


# ---------------------------------------------------------------- data

def _session(today: date) -> dict:
    from src.scanner import overnight_picks
    return overnight_picks.session_info(today)


def _in_session(now_et: datetime) -> bool:
    info = _session(now_et.date())
    return bool(info["trading"]) and SESSION_OPEN <= now_et.time() < info["close"]


def _prev_close(sym: str, today: date, now_et: datetime) -> float | None:
    """The close of the last session before today, kept for the day."""
    hit = _mem["prev_close"].get((sym, today))
    if hit is not None:
        return hit
    from src.scanner import btc_open
    d = btc_open._daily([sym], 10, now_et).get(sym)
    if d is None:
        return None
    before = d[[i < today for i in d.index]]                # not today's partial bar
    if before.empty:
        return None
    close = float(before["close"].iloc[-1])
    _mem["prev_close"] = {k: c for k, c in _mem["prev_close"].items() if k[1] == today}
    _mem["prev_close"][(sym, today)] = close
    return close


def _live_prices(symbols: list[str]) -> dict[str, float]:
    from src.data import live_price
    return live_price.last_trades(symbols)


def _gap_view(now_et: datetime) -> dict:
    from src.scanner import btc_open
    return btc_open.view(now=now_et)


def _wild_daily(sym: str, now_et: datetime) -> pd.DataFrame | None:
    from src.scanner import btc_open
    return btc_open._daily([sym], WILD_HISTORY_DAYS, now_et).get(sym)


def _wild_stats_today(sym: str, today: date, now_et: datetime) -> dict | None:
    """wild_stats from completed sessions, fetched once a day."""
    key = (sym, today)
    if key not in _mem["wild"]:
        daily = _wild_daily(sym, now_et)
        _mem["wild"] = {k: v for k, v in _mem["wild"].items() if k[1] == today}
        _mem["wild"][key] = wild_stats(daily, today) if daily is not None else None
    return _mem["wild"][key]


# ---------------------------------------------------------------- what was sent

def _load_sent() -> dict:
    """{key: when sent}: read from Redis once a start, then kept in memory. A
    failed read leaves what memory has and is tried again after
    SENT_RETRY_SECONDS; a later read is merged with it."""
    if _mem["sent"] is not None and (_mem["sent_read"] or time.time() - _mem["sent_failed_at"] < SENT_RETRY_SECONDS):
        return _mem["sent"]
    from src.scanner import btc_open
    try:
        raw = btc_open._redis_call(lambda r: r.get(SENT_KEY))
    except Exception as e:
        logger.warning("Stock alerts: could not read what was sent: %s", str(e)[:120])
        _mem["sent_failed_at"] = time.time()
        if _mem["sent"] is None:
            _mem["sent"] = {}
        return _mem["sent"]
    try:
        stored = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        stored = {}
    stored = stored if isinstance(stored, dict) else {}
    merged = {**stored, **(_mem["sent"] or {})}
    _mem.update(sent=merged, sent_read=True)
    if merged != stored:                                    # marked while Redis was unreadable: save them now
        try:
            btc_open._redis_call(lambda r: r.set(SENT_KEY, json.dumps(merged), ex=SENT_KEEP_DAYS * 86400))
        except Exception as e:
            logger.warning("Stock alerts: could not save what was sent: %s", str(e)[:120])
    return merged


def _mark(keys: list[str], now_et: datetime) -> None:
    """Into memory, and into Redis once it has been read (a write before that
    would drop what an earlier start sent)."""
    from src.scanner import btc_open
    sent = _load_sent()
    for k in keys:
        sent[k] = now_et.isoformat(timespec="minutes")
    cutoff = (now_et - timedelta(days=SENT_KEEP_DAYS)).isoformat(timespec="minutes")
    for k in [k for k, when in sent.items() if when < cutoff]:
        del sent[k]
    if not _mem["sent_read"]:
        return
    try:
        btc_open._redis_call(lambda r: r.set(SENT_KEY, json.dumps(sent), ex=SENT_KEEP_DAYS * 86400))
    except Exception as e:
        logger.warning("Stock alerts: could not save what was sent: %s", str(e)[:120])


def _send(body: str) -> bool:
    from src.notifications.dispatcher import dispatch_stock_alert
    return dispatch_stock_alert(body)


# ---------------------------------------------------------------- the loop's call

def candidates(now_et: datetime) -> list[dict]:
    """Every alert due now, sent or not. Each check is on its own: one that
    fails costs only its alerts."""
    out: list[dict] = []
    today = now_et.date()
    try:
        in_session = _in_session(now_et)
    except Exception as e:
        logger.warning("Stock alerts: calendar unreadable: %s", str(e)[:120])
        return out
    if not in_session:
        try:
            out += gap_alerts(_gap_view(now_et), now_et)
        except Exception as e:
            logger.warning("Stock alerts: gap check failed: %s", str(e)[:120])
    try:
        if _session(today)["trading"] and WILD_FROM <= now_et.time() < WILD_UNTIL:
            for sym in SYMBOLS:                             # bars fetched once a day
                a = wild_alert(sym, _wild_stats_today(sym, today, now_et), today)
                if a:
                    out.append(a)
    except Exception as e:
        logger.warning("Stock alerts: wild-days check failed: %s", str(e)[:120])
    if in_session:
        try:
            prices = _live_prices(SYMBOLS)
            for sym in SYMBOLS:
                a = move_alert(sym, prices.get(sym), _prev_close(sym, today, now_et), today, now_et)
                if a:
                    out.append(a)
        except Exception as e:
            logger.warning("Stock alerts: live move check failed: %s", str(e)[:120])
    return out


def tick(now: datetime | None = None) -> list[str]:
    """Send each due alert not sent before; the keys sent. Marked sent even
    when alerts are switched off, so turning them on does not send old ones.
    Never raises."""
    now_et = (now or datetime.now(tz=_et())).astimezone(_et())
    if not _lock.acquire(blocking=False):
        return []
    try:
        done = []
        for a in candidates(now_et):
            if a["key"] in _load_sent():
                continue
            _send(a["body"])
            _mark(a["keys"], now_et)
            done.append(a["key"])
        return done
    except Exception as e:
        logger.warning("Stock alerts failed: %s", str(e)[:160])
        return []
    finally:
        _lock.release()


def status(now: datetime | None = None) -> dict:
    """GET /stock-alerts: what would be sent now and what was sent lately,
    without sending. Never raises."""
    now_et = (now or datetime.now(tz=_et())).astimezone(_et())
    try:
        due = candidates(now_et)
        sent = dict(_load_sent())                           # a copy: a tick may change it meanwhile
        return {"ok": True, "symbols": SYMBOLS, "levels": list(LEVELS), "now": now_et.isoformat(timespec="minutes"),
                "due": [{"key": a["key"], "sent": a["key"] in sent, "body": a["body"]} for a in due],
                "sent": dict(sorted(sent.items(), key=lambda kv: kv[1], reverse=True))}
    except Exception as e:
        logger.warning("Stock alerts status failed: %s", str(e)[:160])
        return {"ok": False, "symbols": SYMBOLS, "due": [], "sent": {}}
