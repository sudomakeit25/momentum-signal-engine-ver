""""Buy now?": a verdict on one stock's chart at this moment.

For the stock on screen it combines what the app already measures:
- the intraday setup on today's 5-minute bars, judged by the same detectors
  and rules as the alerts (src/scanner/intraday_patterns.py, gap_recovery.py);
- the daily trend and grade from the analyzer (src/scanner/analyzer.py);
- whether the tape is Choppy (src/scanner/chop.py);
- the live price and a trade plan: entry, stop, target at 2R
  (src/data/live_price.py, src/scanner/trade_plan.py);
- whether that setup type is muted, and its record on the scorecard.

The verdict, with every reason behind it:
- BUY: a rising setup now (V reversal, breakout, gap recovery) that is not
  muted, not on a Choppy tape, has a stop within 15%, has not already broken
  that stop, and the daily trend is not rated "avoid".
- AVOID: a falling setup now (inverted V, breakdown); or a rising one whose
  live price is already through its stop; or no setup and a daily "avoid".
- WAIT: anything else, including outside 09:35-15:45 New York time, when the
  intraday detectors do not run.

This is a fixed rule set, not a forecast, and it is measured like the alerts:
every BUY and AVOID during the session is logged to the scorecard as kind
"buy_check" (up for BUY, down for AVOID; one per stock, direction and day),
so its record shows on the scorecard and next to each verdict. Because a page
view writes to the shared scorecard (it keeps the newest 4,000 records), at
most MAX_LOGGED_PER_DAY stocks a day are logged for each of BUY and AVOID, and
only at a live or chart price, never at the daily bar's price. When today's chart cannot be read the
answer is WAIT and nothing is logged. The bars are about 15 minutes behind on
the data plan; the live price is not.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from datetime import datetime, time as dtime, timedelta

logger = logging.getLogger("mse.buy_check")

KIND = "buy_check"
OPEN = dtime(9, 35)            # the intraday loop's hours (src/main.py _is_market_hours_et)
CLOSE = dtime(15, 45)
WINDOW_MINUTES = 90
CACHE_SECONDS = 60
RECORD_DAYS = 30
RECORD_CACHE_SECONDS = 600
MAX_LOGGED_PER_DAY = 20        # stocks a day per verdict (BUY, AVOID), from page views
_TICKER = re.compile(r"[A-Z]{1,5}(\.[A-Z])?")
BUY_SIDE = ("v_reversal", "breakout", "gap_recovery")
NAMES = {"v_reversal": "V reversal", "inverted_v": "inverted V", "breakout": "breakout",
         "breakdown": "breakdown", "gap_recovery": "gap recovery"}

_lock = threading.Lock()
_cache: dict[str, tuple[float, dict]] = {}
_records: dict = {"at": 0.0, "rows": {}}
_logged: dict = {"day": None, "ids": set()}     # what this process logged today


def _et():
    from src.scanner.intraday_movers import ET
    return ET


def _session_open(now) -> bool:
    return now.weekday() < 5 and OPEN <= now.time() < CLOSE


def _daily(symbol: str) -> dict | None:
    try:
        from src.scanner.analyzer import analyze_symbol
        d = analyze_symbol(symbol)
    except Exception as e:
        logger.warning("Buy check: daily analysis failed for %s: %s", symbol, str(e)[:120])
        return None
    if not d or d.get("error"):
        return None
    return {k: d.get(k) for k in ("verdict", "grade", "trend", "composite_score",
                                  "strengths", "weaknesses", "price", "change_pct")}


def _intraday(symbol: str, now) -> tuple[list, str | None]:
    """(confirmed patterns now, time of the newest bar judged)."""
    from src.data import client
    from src.scanner import intraday_patterns as ip
    bars = client.get_intraday_multi_bars([symbol], minutes_back=WINDOW_MINUTES + 30,
                                          timeframe_minutes=5).get(symbol)
    patterns, bars_to = [], None
    if bars is not None and not bars.empty:
        window = ip.session_window(bars, WINDOW_MINUTES, 5, now=now)
        if len(window) >= 6:
            bars_to = window.index[-1].astimezone(_et()).strftime("%H:%M")
            for fn in ip._DETECTORS:
                try:
                    p = fn(window, symbol)
                except Exception as e:
                    logger.debug("Buy check: %s failed on %s: %s", fn.__name__, symbol, e)
                    continue
                if p is not None and p.volume_confirmed:
                    patterns.append(p)
                    break
    try:
        from src.scanner.gap_recovery import scan_gap_recoveries
        patterns += scan_gap_recoveries([symbol], now=now)
    except Exception as e:
        logger.debug("Buy check: gap scan failed on %s: %s", symbol, e)
    return patterns, bars_to


def _choppy(symbol: str) -> dict | None:
    try:
        from src.scanner import chop
        return chop.for_symbols([symbol], minutes_back=WINDOW_MINUTES + 30).get(symbol)
    except Exception:
        return None


def track_records(now: float | None = None) -> dict[tuple[str, str], dict]:
    """{(kind, direction): {"n", "right_pct", "avg_move", "n_r", "avg_r"}} at
    the close over the last RECORD_DAYS days, read at most every 10 minutes."""
    now = time.time() if now is None else now
    with _lock:
        if _records["at"] and now - _records["at"] < RECORD_CACHE_SECONDS:
            return _records["rows"]
    rows: dict = {}
    try:
        from src.scanner import scorecard
        cutoff = (datetime.now(tz=_et()).date() - timedelta(days=RECORD_DAYS)).isoformat()
        for row in scorecard.summarize([r for r in scorecard._load() if str(r.get("date") or "") >= cutoff]):
            close, r = row.get("eod") or {}, row.get("r") or {}
            rows[(row["kind"], row["direction"])] = {
                "n": close.get("n") or 0, "right_pct": close.get("win_pct"), "avg_move": close.get("avg_pct"),
                "n_r": r.get("n") or 0, "avg_r": r.get("avg"),
            }
    except Exception as e:
        logger.warning("Buy check: scorecard unavailable: %s", str(e)[:120])
    with _lock:
        _records.update(at=now, rows=rows)
    return rows


def _record_text(name: str, rec: dict | None) -> str:
    if not rec or not rec.get("n"):
        return f"{name}: no scored results yet"
    text = f"{name}: right at the close {rec['right_pct']:.0f}% of {rec['n']} in {RECORD_DAYS} days"
    if rec.get("n_r"):
        text += f", average {rec['avg_r']:+.2f}R over {rec['n_r']}"
    return text


def decide(patterns: list, daily: dict | None, choppy: bool | None, mute_reason, session_open: bool,
           chart_ok: bool = True) -> tuple[str, list[str]]:
    """(verdict, reasons). Pure: `mute_reason(kind, direction)` gives the
    mute reason or None. Patterns already carry their plan. `chart_ok` is
    False when today's bars could not be read."""
    from src.scanner import trade_plan
    reasons: list[str] = []
    daily_avoid = bool(daily) and daily.get("verdict") == "avoid"
    if daily:
        reasons.append(f"Daily trend {daily.get('trend', '?')}, rated {daily.get('verdict', '?')} "
                       f"(grade {daily.get('grade', '?')})")
    else:
        reasons.append("Daily analysis unavailable")
    if not session_open:
        reasons.insert(0, "Outside 09:35-15:45 New York time: no intraday setup is judged")
        return "wait", reasons
    if not chart_ok:
        reasons.insert(0, "Today's chart could not be read right now; try again in a minute")
        return "wait", reasons
    sell = [p for p in patterns if p.pattern_type not in BUY_SIDE]
    buy = [p for p in patterns if p.pattern_type in BUY_SIDE]
    if sell:
        p = sell[0]
        reasons.insert(0, f"Falling setup now: {NAMES.get(p.pattern_type, p.pattern_type)} "
                          f"({p.move_pct:+.1f}%)")
        return "avoid", reasons
    if not buy:
        if daily_avoid:
            reasons.insert(0, "No setup on today's chart, and the daily trend is rated avoid")
            return "avoid", reasons
        reasons.insert(0, "No setup on today's chart right now")
        return "wait", reasons
    p = buy[0]
    name = NAMES.get(p.pattern_type, p.pattern_type)
    if trade_plan.broken(p):
        reasons.insert(0, f"The {name} already broke: price ${p.entry_price:.2f} is through its stop "
                          f"${trade_plan.stop_level(p):.2f}")
        return "avoid", reasons
    muted = mute_reason(p.pattern_type, "up")
    if muted:
        reasons.insert(0, f"{name.capitalize()} setup now, but its alerts are muted ({muted})")
        return "wait", reasons
    if choppy:
        reasons.insert(0, f"{name.capitalize()} setup now, but the tape is Choppy")
        return "wait", reasons
    if daily_avoid:
        reasons.insert(0, f"{name.capitalize()} setup now, but the daily trend is rated avoid")
        return "wait", reasons
    if not (p.stop_price and p.target_price):
        reasons.insert(0, f"{name.capitalize()} setup now, but its stop is more than 15% away")
        return "wait", reasons
    reasons.insert(0, f"{name.capitalize()} setup now, tape not Choppy, stop ${p.stop_price:.2f}")
    return "buy", reasons


def _log(symbol: str, verdict: str, p, price: float | None, chop_reading: dict | None, day) -> None:
    if verdict not in ("buy", "avoid") or not price:
        return
    rid = f"{symbol}:{verdict}"
    with _lock:
        if _logged["day"] != day:
            _logged.update(day=day, ids=set())
        same_verdict = sum(1 for i in _logged["ids"] if i.endswith(f":{verdict}"))
        if rid in _logged["ids"] or same_verdict >= MAX_LOGGED_PER_DAY:
            return
        _logged["ids"].add(rid)          # held while writing, so a second request does not write too
    try:
        from src.scanner import scorecard
        alert = {"symbol": symbol, "kind": KIND, "direction": "up" if verdict == "buy" else "down",
                 "price": price, "signal_price": getattr(p, "trigger_price", None)}
        if verdict == "buy" and p is not None:
            alert.update(stop=p.stop_price, target=p.target_price)
        if chop_reading:
            alert.update(chop=chop_reading.get("score"), choppy=chop_reading.get("choppy"))
        scorecard.log_alerts([alert])
    except Exception as e:
        with _lock:
            _logged["ids"].discard(rid)  # a failed write may be tried again on a later check
        logger.warning("Buy check: not logged to the scorecard: %s", str(e)[:120])


def check(symbol: str, now: datetime | None = None, use_cache: bool = True) -> dict:
    """The verdict on `symbol` now, with its reasons, plan and records. Never raises."""
    symbol = (symbol or "").upper().strip()
    if not _TICKER.fullmatch(symbol):
        return {"symbol": symbol[:12], "verdict": "wait", "reasons": ["Not a stock ticker"], "ok": False}
    if use_cache and now is None:
        with _lock:
            hit = _cache.get(symbol)
            if hit and time.time() - hit[0] < CACHE_SECONDS:
                return hit[1]
    from src.data import live_price
    from src.notifications import alert_mute
    from src.scanner import trade_plan
    now_et = (now or datetime.now(tz=_et())).astimezone(_et())
    session = _session_open(now_et)
    daily = _daily(symbol)
    patterns, bars_to, chop_reading, chart_ok = [], None, None, True
    if session:
        try:
            patterns, bars_to = _intraday(symbol, now_et)
        except Exception as e:
            chart_ok = False
            logger.warning("Buy check: intraday bars failed for %s: %s", symbol, str(e)[:120])
        chop_reading = _choppy(symbol)
    live = live_price.last_trades([symbol]) if session else {}
    trade_plan.attach(patterns, live)
    records = track_records()
    try:
        auto = alert_mute.muted()
    except Exception:
        auto = {}
    verdict, reasons = decide(patterns, daily, (chop_reading or {}).get("choppy"),
                              lambda k, d: alert_mute.reason_for(k, d, auto), session, chart_ok)
    main = next((p for p in patterns if p.pattern_type not in BUY_SIDE), None) or (patterns[0] if patterns else None)
    # Scored only at a live price or the chart's own price, never a stale daily close.
    scored_price = live.get(symbol) or ((main.entry_price or main.trigger_price) if main else None)
    price = scored_price or (daily or {}).get("price")
    if session and chart_ok:
        _log(symbol, verdict, main if verdict == "buy" else None, scored_price, chop_reading, now_et.date())
    track = [_record_text(f"{NAMES.get(p.pattern_type, p.pattern_type).capitalize()} alerts",
                          records.get((p.pattern_type, "down" if p.pattern_type not in BUY_SIDE else "up")))
             for p in ([main] if main is not None else [])]
    track += [_record_text("This check's BUYs", records.get((KIND, "up"))),
              _record_text("This check's AVOIDs", records.get((KIND, "down")))]
    out = {
        "ok": True,
        "symbol": symbol,
        "verdict": verdict,
        "reasons": reasons,
        "checked_at": now_et.isoformat(timespec="seconds"),
        "session_open": session,
        "bars_to": bars_to,
        "live_price": live.get(symbol),
        "price": price,
        # where `price` came from: the live trade, the chart's bars, or the daily bar
        # (today's, about 15 minutes behind, during the session)
        "price_source": ("live" if live.get(symbol) else "chart" if scored_price else "daily" if price else None),
        "pattern": main.to_dict() if main else None,
        "plan": ({"entry": main.entry_price, "stop": main.stop_price, "target": main.target_price}
                 if main is not None and verdict == "buy" else None),
        "choppy": (chop_reading or {}).get("choppy"),
        "chop_score": (chop_reading or {}).get("score"),
        "daily": daily,
        "track_record": track,
        "note": ("A fixed rule set, not advice. The chart's bars are about 15 minutes behind on "
                 "this data plan; the price is live when the market is open."),
    }
    if now is None:
        t = time.time()
        with _lock:
            for k in [k for k, (at, _) in _cache.items() if t - at >= CACHE_SECONDS]:
                del _cache[k]
            _cache[symbol] = (t, out)
    return out
