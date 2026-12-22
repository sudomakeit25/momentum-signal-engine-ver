"""Daily V bottoms: liquid stocks that fell hard over a few days and have
since won back a good part of it, found once a day after the close.

The intraday V scans (src/scanner/intraday_patterns.py, src/scanner/wide_v.py)
look at the last 90 minutes. This looks at daily bars: within the last
LOOKBACK sessions before the latest one, the lowest low; the highest high in
the FALL_DAYS sessions before that low at least MIN_DROP% above it; the
latest close back up by at least MIN_RECOVERY of the fall; and no new low on
the latest session. Run over every liquid common stock (the weekly
whole-market build's list, src/scanner/whole_market.py) once each session
is over, kept in Redis, sent as one Telegram summary, and each scored from
the next open (kind "v_bottom").

When: from SETTLE after the session's close (the free feed's daily bar is
final about 20 minutes after it), at quiet times; a session missed in the
evening is built the next morning before the open.

No measured edge: over 2025-06 to 2026-12 (1,991 liquid stocks, 392
sessions), no version of the rule beat the average liquid stock: next day
+0.05 to +0.13 points, 47% to 49% beating it; over 5 days the strict rules
won from mid-2025 to March 2026 and lost as much after (this rule: +1.76 and
-1.72 points). A loose rule (10%, a third, low in 10 sessions) also matched
about 400 stocks a day. Built and sent on request (2026-12-22) with the
strict rule, about 14 a day; the scorecard grades each one.
"""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from datetime import date, datetime, time as dtime, timedelta

import pandas as pd

logger = logging.getLogger(__name__)

KEY = "mse:v_bottoms"
LOOKBACK = 5                 # sessions before the latest one the low may be in
FALL_DAYS = 10               # sessions before the low the high may be in
MIN_DROP = 20.0              # % from that high to the low
MIN_RECOVERY = 0.5           # share of the fall won back by the latest close
SETTLE = timedelta(minutes=30)
BUSY_FROM, BUSY_TO = dtime(9, 25), dtime(16, 30)     # weekdays: the intraday scans' hours, no build
BATCH = 200
PAUSE_SECONDS = 0.6
MAX_FAILED_SHARE = 0.2
RETRY_AFTER = 1800
HISTORY_DAYS = 45            # calendar days of bars: LOOKBACK + FALL_DAYS + 1 sessions and some
SEND_LINES = 10

_lock = threading.Lock()
_state: dict = {"failed_at": 0.0, "stored": None, "loaded_at": 0.0, "calendar": None}
_mem: dict = {}


def _et():
    from zoneinfo import ZoneInfo
    return ZoneInfo("America/New_York")


# ---------------------------------------------------------------- the rule (pure)

def find(symbol: str, bars: pd.DataFrame) -> dict | None:
    """The V bottom in daily bars (high, low, close, indexed by date, the
    latest session last), or None."""
    if bars is None or len(bars) < LOOKBACK + 2:
        return None
    d = bars.sort_index()
    lows, highs, closes = (d[c].astype(float).to_numpy() for c in ("low", "high", "close"))
    t = len(d) - 1
    first = t - LOOKBACK
    low_at = first + int(lows[first:t].argmin())
    low = lows[low_at]
    if lows[t] < low or low <= 0:
        return None                                       # still falling: a new low on the latest session
    start = max(0, low_at - FALL_DAYS)
    if start >= low_at:
        return None
    before = highs[start:low_at]
    high_at = start + len(before) - 1 - int(before[::-1].argmax())     # the last peak before the fall
    high = highs[high_at]
    drop = round((low / high - 1) * 100, 6)              # 6 places: an exact boundary counts
    if not math.isfinite(drop) or drop > -MIN_DROP:
        return None
    won_back = round((closes[t] - low) / (high - low), 6)
    if won_back < MIN_RECOVERY:
        return None
    return {"symbol": symbol, "high_date": str(d.index[high_at]), "high": round(float(high), 4),
            "low_date": str(d.index[low_at]), "low": round(float(low), 4), "close": round(float(closes[t]), 4),
            "drop_pct": round(drop, 1), "won_back_pct": round(won_back * 100), "days_down": low_at - high_at,
            "days_since_low": t - low_at}


# ---------------------------------------------------------------- when

def _calendar(today: date) -> list[tuple[date, dtime]]:
    """The sessions of the last two weeks, read once a day; weekdays at 16:00 when unreadable."""
    hit = _state["calendar"]
    if hit and hit[0] == today:
        return hit[1]
    try:
        from src.scanner import overnight_picks
        days = overnight_picks._calendar(today - timedelta(days=14), today)
    except Exception as e:
        logger.warning("V bottoms: calendar unavailable (%s); using weekdays", str(e)[:120])
        days = [(today - timedelta(days=i), dtime(16, 0)) for i in range(14, -1, -1)
                if (today - timedelta(days=i)).weekday() < 5]
        return days
    _state["calendar"] = (today, days)
    return days


def last_session(now_et: datetime) -> date | None:
    """The latest session whose daily bar is final (SETTLE after its close)."""
    today = now_et.date()
    done = [d for d, close in _calendar(today)
            if d < today or (d == today and now_et >= datetime.combine(d, close, tzinfo=now_et.tzinfo) + SETTLE)]
    return max(done) if done else None


def is_busy(now_et: datetime) -> bool:
    return now_et.weekday() < 5 and BUSY_FROM <= now_et.time() < BUSY_TO


def due(now_et: datetime, stored: dict | None) -> bool:
    """A build for the latest finished session not built yet, at a quiet
    time, not within RETRY_AFTER of a failure."""
    if time.time() - _state["failed_at"] < RETRY_AFTER or is_busy(now_et):
        return False
    session = last_session(now_et)
    return session is not None and (stored or {}).get("date") != session.isoformat()


# ---------------------------------------------------------------- the build

def _universe() -> list[str]:
    from src.scanner import whole_market
    stored = whole_market.load() or {}
    names = stored.get("liquid_symbols") or [r.get("symbol") for r in stored.get("rows") or []]
    return list(dict.fromkeys(n for n in names if n))


def build(now: datetime | None = None) -> dict:
    """Every liquid stock's V bottom for the latest finished session.
    Raises when it cannot be trusted (no session, no stocks, too many failed
    batches)."""
    from src.scanner import whole_market
    now_et = (now or datetime.now(tz=_et())).astimezone(_et())
    session = last_session(now_et)
    symbols = _universe()
    if session is None or not symbols:
        raise RuntimeError("no finished session or no stocks")
    start = datetime.combine(session - timedelta(days=HISTORY_DAYS), dtime(0), tzinfo=_et())
    end = now_et - timedelta(minutes=16)                  # the free feed's 15-minute delay
    rows, failed, total = [], 0, math.ceil(len(symbols) / BATCH)
    for n, i in enumerate(range(0, len(symbols), BATCH)):
        if n:
            time.sleep(PAUSE_SECONDS)
        try:
            frames = whole_market._bars(symbols[i:i + BATCH], start, end)
        except Exception as e:
            failed += 1
            logger.warning("V bottoms: batch %d failed: %s", n + 1, str(e)[:120])
            if failed / total > MAX_FAILED_SHARE:
                raise RuntimeError(f"stopped after {failed} of {total} batches failed") from e
            continue
        for sym, bars in frames.items():
            d = bars.copy()
            d.index = [pd.Timestamp(x).tz_convert(_et()).date() for x in d.index]
            d = d[[x <= session for x in d.index]]
            if d.empty or d.index[-1] != session:
                continue                                  # no bar for the session (halted, delisted)
            try:
                row = find(sym, d)
            except Exception:
                row = None
            if row:
                rows.append(row)
        del frames
    rows.sort(key=lambda r: r["drop_pct"])
    return {"date": session.isoformat(), "built_at": now_et.isoformat(timespec="minutes"), "scanned": len(symbols),
            "batches_failed": failed, "rule": {"lookback": LOOKBACK, "fall_days": FALL_DAYS, "min_drop": MIN_DROP,
                                               "min_recovery_pct": round(MIN_RECOVERY * 100)},
            "rows": rows}


def _session_close(session: date) -> datetime:
    close = dict(_calendar(session)).get(session, dtime(16, 0))
    return datetime.combine(session, close, tzinfo=_et())


def message(result: dict) -> str | None:
    """The Telegram summary, or None when there is nothing to say."""
    rows = result.get("rows") or []
    if not rows:
        return None
    day = date.fromisoformat(result["date"])
    lines = [f"MSE daily V bottoms, {day:%a %b} {day.day}: {len(rows)} stock{'s' if len(rows) != 1 else ''} fell "
             f"{MIN_DROP:g}%+ within {FALL_DAYS} sessions and won back half or more",
             "History 2025-26: no edge over the average stock. Each is graded on the Scorecard."]
    for r in rows[:SEND_LINES]:
        lines.append(f"• {r['symbol']} ${r['close']:.2f}: {r['drop_pct']:+.0f}% in {r['days_down']} "
                     f"session{'s' if r['days_down'] != 1 else ''} to {r['low_date'][5:]}, won back {r['won_back_pct']}%")
    if len(rows) > SEND_LINES:
        lines.append(f"and {len(rows) - SEND_LINES} more")
    return "\n".join(lines)


def _publish(result: dict) -> None:
    """Score each from the session's close (graded from the next open) and send the summary."""
    from src.notifications.dispatcher import dispatch_v_bottoms
    from src.scanner import scorecard
    when = _session_close(date.fromisoformat(result["date"])).isoformat(timespec="seconds")
    try:
        scorecard.log_alerts([{"symbol": r["symbol"], "kind": "v_bottom", "direction": "up", "price": r["close"],
                               "time": when, "at_close": True} for r in result["rows"]])
    except Exception as e:
        logger.warning("V bottoms: scorecard logging failed: %s", str(e)[:120])
    body = message(result)
    if body:
        dispatch_v_bottoms(body)


# ---------------------------------------------------------------- storage

def _save(result: dict) -> None:
    raw = json.dumps(result, separators=(",", ":"))
    _mem[KEY] = raw
    try:
        from src.scanner import btc_open
        btc_open._redis_call(lambda r: r.set(KEY, raw))
    except Exception as e:
        logger.warning("V bottoms: could not store the build: %s", str(e)[:120])
    _state.update(stored=result, loaded_at=time.time())


def load(force: bool = False) -> dict | None:
    """The last build, from memory for 10 minutes, then Redis."""
    if not force and _state["stored"] is not None and time.time() - _state["loaded_at"] < 600:
        return _state["stored"]
    raw = None
    try:
        from src.scanner import btc_open
        raw = btc_open._redis_call(lambda r: r.get(KEY))
    except Exception as e:
        logger.warning("V bottoms: could not read the stored build: %s", str(e)[:120])
    raw = raw or _mem.get(KEY)
    try:
        stored = json.loads(raw) if raw else None
    except (TypeError, ValueError):
        stored = None
    if stored is not None or _state["stored"] is None:
        _state.update(stored=stored, loaded_at=time.time())
    return _state["stored"]


# ---------------------------------------------------------------- from the loop

def build_in_background(now: datetime | None = None) -> bool:
    """Build, store and publish in a thread unless one is running; True when started."""
    if not _lock.acquire(blocking=False):
        return False

    def work():
        try:
            from src import heavy
            if heavy.should_skip("v bottoms"):
                return
            result = heavy.run("v bottoms", build, now)
            # sent and scored before it is stored: a restart in between sends it
            # twice rather than never (stored, the session counts as done)
            _publish(result)
            _save(result)
            logger.info("V bottoms: %d for %s among %d stocks", len(result["rows"]), result["date"], result["scanned"])
        except Exception as e:
            _state["failed_at"] = time.time()
            logger.warning("V bottoms: build failed: %s", str(e)[:160])
        finally:
            _lock.release()

    try:
        threading.Thread(target=work, name="v-bottoms", daemon=True).start()
        return True
    except Exception as e:
        _lock.release()
        logger.warning("V bottoms: build not started: %s", str(e)[:120])
        return False


def maybe_build(now: datetime | None = None) -> bool:
    """From the intraday loop: start a build when one is due. Never raises."""
    try:
        now_et = (now or datetime.now(tz=_et())).astimezone(_et())
        if due(now_et, load()):
            return build_in_background(now)
    except Exception as e:
        logger.warning("V bottoms: check failed: %s", str(e)[:120])
    return False


def view() -> dict:
    """GET /v-bottoms."""
    stored = load()
    if not stored:
        return {"ok": False, "note": "Not built yet: the first list comes after the next close.", "rows": []}
    return {"ok": True, **stored}
