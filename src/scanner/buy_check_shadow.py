"""Buy now? (src/scanner/buy_check.py) on every stock, every 30 minutes,
sent nowhere: the record it needs to be judged and tuned.

A page view logs a verdict only for the stock someone opened: three in the
30 days to 2026-12-17, too few to say whether a BUY beats a WAIT. Here the
intraday loop hands over what it already has each cycle (the pattern
universe, its patterns with their plans, the tape of each stock) and, every
EVERY_SECONDS during the check's hours, each stock gets the same decision
(buy_check.decide, with the setup's track record) at its live price. The
daily rating comes from one batch of daily bars a day (buy_check reads it
per stock, which would be a request a stock).

Each stock's first BUY, first AVOID, first WAIT and first held-back buy
setup (a V reversal, breakout or gap recovery it said WAIT on, with the stop,
target and why: BLOCKED_KIND) of the day are kept in
their own store (KEY, through scorecard.Store, so they never push alerts out
of the main scorecard) and scored like alerts: 15 minutes, 1 hour, the
close, the next days, and for a BUY its stop and target. BUY and AVOID are
kind "buy_check" (up and down, as from page views); WAIT is WAIT_KIND,
scored as if up: what the stocks did when it said wait, the yardstick a BUY
has to beat. Each record keeps the setup it saw and the daily rating.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from src.scanner.analyzer import ANALYZER_DAYS

logger = logging.getLogger(__name__)

KEY = "mse:buy_check_shadow"
WAIT_KIND = "buy_check_wait"
BLOCKED_KIND = "buy_check_blocked"   # a buy setup it said WAIT on (Choppy, muted, its record...): did holding back pay?
EVERY_SECONDS = 1800
MAX_RECORDS = 7000                   # about 200 a day (one per stock and verdict) for 30 days; about 0.5 MB packed
KEEP_DAYS = 35
REFRESH_SECONDS = 7200               # scoring fetches bars: every two hours is enough for a record
DAILY_DAYS = ANALYZER_DAYS           # the analyzer's history, so the record rates a stock as the page does

_lock = threading.Lock()
_state: dict = {"last_tick": 0.0, "day": None, "daily": {}}
_store = None


def store():
    """The shadow store (created on first use)."""
    global _store
    if _store is None:
        from src.scanner import scorecard
        _store = scorecard.Store(KEY, MAX_RECORDS, KEEP_DAYS)
    return _store


def _daily_batch(symbols: list[str]) -> dict[str, dict | None]:
    """The daily rating of each symbol (verdict, grade, trend) from one fetch."""
    import pandas as pd
    from src.data import client
    from src.scanner.analyzer import analyze_symbol
    bars = client.get_multi_bars(list(symbols) + ["SPY"], days=DAILY_DAYS)
    spy = bars.get("SPY")
    spy = spy if spy is not None else pd.DataFrame()
    out: dict[str, dict | None] = {}
    for sym in symbols:
        df = bars.get(sym)
        if df is None or df.empty:
            out[sym] = None
            continue
        try:
            d = analyze_symbol(sym, df=df, spy_df=spy)
        except Exception:
            d = None
        out[sym] = None if not d or d.get("error") else {k: d.get(k) for k in ("verdict", "grade", "trend")}
    return out


def due(now: datetime | None = None) -> bool:
    """A pass is due: the check's hours, and EVERY_SECONDS since the last."""
    from src.scanner import buy_check
    now_et = (now or datetime.now(tz=buy_check._et())).astimezone(buy_check._et())
    return buy_check._session_open(now_et) and time.time() - _state["last_tick"] >= EVERY_SECONDS


def refresh_due() -> bool:
    return time.time() - store().last_refresh >= REFRESH_SECONDS


def tick(symbols: list[str], patterns: list, chop_map: dict, now: datetime | None = None) -> int:
    """From the intraday loop each cycle: every EVERY_SECONDS during the
    check's hours, decide on every symbol and log the verdicts. Returns how
    many records were new. Never raises."""
    try:
        return _tick(symbols, patterns, chop_map, now)
    except Exception as e:
        logger.warning("Buy now? on every stock failed: %s", str(e)[:160])
        return 0


def _tick(symbols, patterns, chop_map, now) -> int:
    from src.data import live_price
    from src.notifications import alert_mute
    from src.scanner import buy_check, scorecard
    now_et = (now or datetime.now(tz=buy_check._et())).astimezone(buy_check._et())
    if not buy_check._session_open(now_et):
        return 0
    with _lock:
        if time.time() - _state["last_tick"] < EVERY_SECONDS:
            return 0
        _state["last_tick"] = time.time()
        if _state["day"] != now_et.date():
            _state.update(day=now_et.date(), daily={})
        daily = _state["daily"]
    symbols = sorted({s for s in symbols if s})
    if not symbols:
        return 0
    missing = [s for s in symbols if s not in daily]
    if missing:
        try:
            daily.update(_daily_batch(missing))
        except Exception as e:                  # judged without them, AVOIDs would read as WAITs: next cycle instead
            _state["last_tick"] = 0.0
            logger.warning("Buy now? on every stock: daily bars unavailable, trying next cycle: %s", str(e)[:120])
            return 0
    live = live_price.last_trades(symbols, now)
    by_symbol: dict[str, list] = {}
    for p in patterns:
        by_symbol.setdefault(p.symbol, []).append(p)
    try:
        auto = alert_mute.muted()
    except Exception:
        auto = {}
    records = buy_check.track_records()
    if not buy_check.records_available(records):    # every buy setup would read "no record": next cycle instead
        _state["last_tick"] = 0.0
        logger.warning("Buy now? on every stock: scorecard unreadable, trying next cycle")
        return 0
    record = buy_check.record_lookup(records)
    alerts, counts = [], {"buy": 0, "wait": 0, "avoid": 0, "held back": 0}
    for sym in symbols:
        pats = by_symbol.get(sym, [])
        reading = chop_map.get(sym) or {}
        verdict, reasons = buy_check.decide(pats, daily.get(sym), reading.get("choppy"),
                                            lambda k, d: alert_mute.reason_for(k, d, auto), True, True,
                                            record=record)
        main = next((p for p in pats if p.pattern_type not in buy_check.BUY_SIDE), None) or (pats[0] if pats else None)
        price = live.get(sym) or ((main.entry_price or main.trigger_price) if main is not None else None)
        if not price:
            continue
        # a WAIT with a setup is a held-back buy setup (a falling setup is an AVOID)
        held_back = verdict == "wait" and main is not None
        kind, direction = ((buy_check.KIND, "up") if verdict == "buy" else
                           (buy_check.KIND, "down") if verdict == "avoid" else
                           (BLOCKED_KIND, "up") if held_back else (WAIT_KIND, "up"))
        alert = {"symbol": sym, "kind": kind, "direction": direction, "price": price,
                 "signal_price": getattr(main, "trigger_price", None),
                 "chop": reading.get("score"), "choppy": reading.get("choppy"),
                 "setup": main.pattern_type if main is not None else None,
                 "daily": (daily.get(sym) or {}).get("verdict")}
        if verdict == "buy" or held_back:
            alert.update(stop=main.stop_price, target=main.target_price)
        if held_back:
            alert["why"] = buy_check.why_waiting(reasons[0] if reasons else "")
        alerts.append(alert)
        counts["held back" if held_back else verdict] += 1
    added = scorecard.log_alerts(alerts, now=now, store=store()) if alerts else 0
    logger.info("Buy now? on every stock: %d buy, %d held back, %d wait, %d avoid (%d new records)",
                counts["buy"], counts["held back"], counts["wait"], counts["avoid"], added)
    return added


def refresh() -> int:
    """Score the shadow records (from the refresh loop). Never raises."""
    try:
        from src.scanner import scorecard
        return scorecard.refresh_outcomes(min_interval=REFRESH_SECONDS, store=store())
    except Exception as e:
        logger.warning("Buy now? on every stock: scoring failed: %s", str(e)[:120])
        return 0


def summary(days: int = 30) -> dict:
    """GET /buy-check-record: how many verdicts are kept and, for each of
    BUY, AVOID and WAIT, what came after them (scorecard.summarize rows).
    Never raises."""
    from datetime import timedelta
    from src.scanner import buy_check, scorecard
    try:
        cutoff = (datetime.now(tz=buy_check._et()).date() - timedelta(days=days)).isoformat()
        recs = [r for r in scorecard._load(store()) if str(r.get("date") or "") >= cutoff]
    except Exception as e:
        return {"ok": False, "note": f"The record could not be read: {str(e)[:80]}"}
    names = {(buy_check.KIND, "up"): "buy", (buy_check.KIND, "down"): "avoid", (WAIT_KIND, "up"): "wait",
             (BLOCKED_KIND, "up"): "blocked"}
    rows = {names[(row["kind"], row["direction"])]: row for row in scorecard.summarize(recs)
            if (row["kind"], row["direction"]) in names}
    return {"ok": True, "days": days, "records": len(recs),
            "since": min((r["date"] for r in recs), default=None),
            "latest": max((r.get("ts") or "" for r in recs), default=None) or None,
            "by_verdict": rows,
            "note": ("Buy now? on every stock in the app's list every 30 minutes during market hours, sent "
                     "nowhere. Each stock's first BUY, AVOID and WAIT of a day are kept; WAIT is scored as "
                     "if up, the yardstick a BUY has to beat.")}
