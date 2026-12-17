"""Scorecard: did the alerts work?

Every detection (intraday setups, forming-setup watches, intraday patterns,
spikes, reversals) is logged once per symbol, kind and day with the price at
the time. Later the price is looked up at fixed horizons:

    15 minutes, 1 hour, that day's close, 1 session later, 5 sessions later

Returns are signed by the alert's direction, so a positive number always
means the alert was right. For setups that carried a stop and a target, the
scorecard also records which was touched first that day.

Nothing here predicts anything. It is the measurement that says which
detectors deserve attention, alerts, or automation.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import date, datetime, time as dtime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

from src.data import client
from src.data.redis_store import _get_redis

logger = logging.getLogger("mse.scorecard")

ET = ZoneInfo("America/New_York")
_KEY = "mse:scorecard"
# About 190 alerts a day: 7,000 keeps the 30 days the mutes and records judge
# (4,000 kept only about 21 by 2026-12-17). About 2 MB in Redis.
_MAX_RECORDS = 7000
_KEEP_DAYS = 90
# One server process writes these records, so a copy read from Redis or
# just written is current: reads within this many seconds reuse it (the
# alert loop logs up to four times a cycle, each a read of about 2 MB).
FRESH_SECONDS = 120
HORIZONS = ("m15", "h1", "eod", "d1", "d5", "night")
# Optional fields an alert may carry into its record (the Buy now? verdicts
# keep the setup they saw and the daily rating, for later study).
EXTRA_FIELDS = ("setup", "daily", "why")
# "night": the next session's open against the alert day's close, the move an
# overnight hold makes (src/scanner/overnight_picks.py). Measured for every
# alert; the scorecard page shows the first five.
# The regular close. On early-close days (13:00, e.g. 2026-12-24) the bars from
# 13:00 to 16:00 are after-hours and still count; there is no holiday calendar
# here (the intraday loop's own market-hours gate has the same gap).
SESSION_CLOSE = dtime(16, 0)
LAST_BAR = dtime(15, 55)       # the session's last 5-minute bar starts here

_lock = threading.RLock()
_loaded_at = 0.0                # when the main store was last read from (or written to) Redis
_mem: list[dict] | None = None      # in-process copy; the store when Redis is absent
_last_refresh = 0.0
_BARS5_CHUNK = 10   # symbols per five-minute-bar request when measuring outcomes


# -------------------------------------------------------------------- store

class Store:
    """Another set of records kept and scored like the alerts, under its own
    Redis key (the Buy now? verdicts scored on every stock,
    src/scanner/buy_check_shadow.py), so it never pushes alerts out of the
    main one. The functions below take one; without, they use the main store."""

    def __init__(self, key: str, max_records: int, keep_days: int):
        self.key, self.max_records, self.keep_days = key, max_records, keep_days
        self.mem: list[dict] | None = None
        self.last_refresh = 0.0
        self.loaded_at = 0.0


def _load(store: Store | None = None) -> list[dict]:
    global _mem, _loaded_at
    with _lock:
        cached = _mem if store is None else store.mem
        loaded_at = _loaded_at if store is None else store.loaded_at
        if cached is not None and time.time() - loaded_at < FRESH_SECONDS:
            return list(cached)
        redis = _get_redis()
        if redis is not None:
            try:
                raw = redis.get(_KEY if store is None else store.key)
                data = json.loads(raw) if isinstance(raw, str) else (raw or [])
                if isinstance(data, list):
                    cached = data
                    if store is None:
                        _loaded_at = time.time()
                    else:
                        store.loaded_at = time.time()
            except Exception as e:
                logger.warning("Scorecard read failed: %s", str(e)[:120])
        if store is None:
            _mem = cached
        else:
            store.mem = cached
        return list(cached or [])


def _save(records: list[dict], store: Store | None = None) -> None:
    global _mem
    with _lock:
        keep_days = _KEEP_DAYS if store is None else store.keep_days
        most = _MAX_RECORDS if store is None else store.max_records
        cutoff = (datetime.now(tz=ET).date() - timedelta(days=keep_days)).isoformat()
        records = [r for r in records if r.get("date", "") >= cutoff][-most:]
        if store is None:
            _mem = records
        else:
            store.mem = records
        redis = _get_redis()
        if redis is not None:                  # what was just written is current
            if store is None:
                globals()["_loaded_at"] = time.time()
            else:
                store.loaded_at = time.time()
        if redis is not None:
            try:
                redis.set(_KEY if store is None else store.key, json.dumps(records, separators=(",", ":")))
            except Exception as e:
                logger.warning("Scorecard write failed: %s", str(e)[:120])


def _read(store: Store | None) -> list[dict]:
    """_load for the given store, called exactly as before for the main one."""
    return _load() if store is None else _load(store)


def _write(records: list[dict], store: Store | None) -> None:
    if store is None:
        _save(records)
    else:
        _save(records, store)


# ------------------------------------------------------------------ logging

def log_alerts(alerts: list[dict], now: datetime | None = None, store: Store | None = None) -> int:
    """Record alerts not yet recorded today. Each alert needs symbol, kind,
    direction ("up"/"down") and price; stop, target and time are optional;
    any other keys listed in EXTRA_FIELDS are kept. Returns how many were new."""
    usable = [
        a for a in alerts
        if a.get("symbol") and a.get("kind") and a.get("direction") in ("up", "down")
        and isinstance(a.get("price"), (int, float)) and a["price"] > 0
    ]
    if not usable:
        return 0
    stamp = (now or datetime.now(tz=ET)).astimezone(ET)
    with _lock:
        records = _read(store)
        seen = {r["id"] for r in records}
        added = 0
        for a in usable:
            ts = a.get("time") or stamp.isoformat(timespec="seconds")
            try:
                when = datetime.fromisoformat(str(ts))
                when = when.replace(tzinfo=ET) if when.tzinfo is None else when.astimezone(ET)
            except ValueError:
                when = stamp
            day = when.date().isoformat()
            rid = f"{day}:{a['symbol']}:{a['kind']}:{a['direction']}"
            if rid in seen:
                continue
            seen.add(rid)
            records.append({
                "id": rid, "ts": when.isoformat(timespec="seconds"), "date": day,
                "symbol": a["symbol"], "kind": a["kind"], "direction": a["direction"],
                "price": round(float(a["price"]), 4),
                "stop": a.get("stop"), "target": a.get("target"),
                # the scanner's (delayed) price when the alert went out at the live price
                "signal_price": a.get("signal_price"),
                # the tape when the alert fired (src/scanner/chop.py), to measure whether Choppy matters
                "chop": a.get("chop"), "choppy": a.get("choppy"),
                **{k: a[k] for k in EXTRA_FIELDS if a.get(k) is not None},
                "outcome": {}, "final": False,
            })
            added += 1
        if added:
            _write(records, store)
        return added


def from_signal(s) -> dict:
    """A Signal (entry / stop / target) as a scorecard alert."""
    return {
        "symbol": s.symbol, "kind": s.setup_type.value,
        "direction": "up" if s.action.value == "BUY" else "down",
        "price": s.entry, "stop": s.stop_loss, "target": s.target,
        "time": s.timestamp.isoformat() if getattr(s, "timestamp", None) else None,
    }


# --------------------------------------------------------------- evaluation

def _signed(price: float, entry: float, direction: str) -> float:
    move = (price / entry - 1) * 100
    return round(move if direction == "up" else -move, 2)


def _to_et(df: pd.DataFrame) -> pd.DataFrame:
    idx = pd.to_datetime(df.index)
    if idx.tz is None:
        idx = idx.tz_localize("UTC")
    out = df.copy()
    out.index = idx.tz_convert(ET)
    return out.sort_index()


def evaluate(record: dict, bars5: pd.DataFrame | None, daily: pd.DataFrame | None,
             today: date) -> dict:
    """Fill in whatever horizons the data now allows. Pure: returns a new
    outcome dict and does not touch the record."""
    out = dict(record.get("outcome") or {})
    entry, direction = float(record["price"]), record["direction"]
    when = datetime.fromisoformat(record["ts"])
    day = when.date()

    if bars5 is not None and not bars5.empty:
        b = _to_et(bars5)
        # the regular session only: a thin after-hours print must not count
        # as the stop or the target being reached
        same = b[(b.index.date == day) & (b.index > when) & (b.index.time < SESSION_CLOSE)]
        if not same.empty:
            for name, minutes in (("m15", 15), ("h1", 60)):
                if name not in out:
                    at = same[same.index >= when + timedelta(minutes=minutes)]
                    if not at.empty:
                        out[name] = _signed(float(at["close"].iloc[0]), entry, direction)
            stop, target = record.get("stop"), record.get("target")
            if stop and target and "first_touch" not in out and day < today:
                out["first_touch"] = _first_touch(same, float(stop), float(target), direction)

    if daily is not None and not daily.empty:
        d = daily.sort_index()
        idx = pd.to_datetime(d.index)
        if idx.tz is not None:
            idx = idx.tz_convert("UTC")
        days = [ts.date() for ts in idx]
        closes = d["close"].astype(float).tolist()
        opens = d["open"].astype(float).tolist() if "open" in d.columns else None
        if day in days:
            i = days.index(day)
            if "night" not in out and opens is not None and i + 1 < len(days) and days[i + 1] <= today:
                out["night"] = _signed(opens[i + 1], closes[i], direction)
            if day < today and "eod" not in out:
                out["eod"] = _signed(closes[i], entry, direction)
            for name, n in (("d1", 1), ("d5", 5)):
                j = i + n
                # a session only counts once it has closed
                if name not in out and j < len(closes) and days[j] < today:
                    out[name] = _signed(closes[j], entry, direction)
    r = _r_multiple(record, out)
    if r is not None and "r" not in out:
        out["r"] = r
    return out


def _r_multiple(record: dict, out: dict) -> float | None:
    """The result in multiples of the risk (entry to stop): the reward at the
    target if it was touched first, -1 at the stop, otherwise the move at the
    close over the risk. None until both the first touch and the close are in."""
    stop, target = record.get("stop"), record.get("target")
    touch, close_move = out.get("first_touch"), out.get("eod")
    if not stop or not target or touch is None or close_move is None:
        return None
    entry = float(record["price"])
    risk = abs(entry - float(stop))
    if risk <= 0:
        return None
    if touch == "stop":
        return -1.0
    if touch == "target":
        return round(abs(float(target) - entry) / risk, 2)
    return round(close_move / (risk / entry * 100), 2)


def _first_touch(bars: pd.DataFrame, stop: float, target: float, direction: str) -> str:
    for _, bar in bars.iterrows():
        hi, lo = float(bar["high"]), float(bar["low"])
        hit_target = hi >= target if direction == "up" else lo <= target
        hit_stop = lo <= stop if direction == "up" else hi >= stop
        if hit_target and hit_stop:
            return "stop"          # both inside one bar: assume the worse
        if hit_stop:
            return "stop"
        if hit_target:
            return "target"
    return "neither"


def refresh_outcomes(now: datetime | None = None, min_interval: float = 300.0,
                     store: Store | None = None) -> int:
    """Look up prices for records that are not final. Returns how many
    records changed. Throttled, since it fetches bars."""
    global _last_refresh
    last = _last_refresh if store is None else store.last_refresh
    if now is None and time.time() - last < min_interval:
        return 0
    if store is None:
        _last_refresh = time.time()
    else:
        store.last_refresh = time.time()
    today = (now or datetime.now(tz=ET)).astimezone(ET).date()

    with _lock:
        records = _read(store)
    pending = [r for r in records if not r.get("final")]
    if not pending:
        return 0

    symbols = sorted({r["symbol"] for r in pending})

    def _needs_bars(r: dict) -> bool:
        """Five-minute bars are needed for the 15-minute and 1-hour results,
        and, from the day after, for which of stop and target came first
        (and with it the result in R). Only regular-session bars count
        (evaluate), so a result that falls after the 15:55 bar can never
        arrive and is not fetched for: an alert after 15:00 gets no 1-hour
        result, one after 15:40 no 15-minute result, and one at 15:55 or
        later no first touch and no R."""
        age = (today - date.fromisoformat(r["date"])).days
        out = r.get("outcome") or {}
        if age > 6:
            return False
        try:
            when = datetime.fromisoformat(r["ts"]).astimezone(ET)
        except (KeyError, TypeError, ValueError):
            return False

        def reachable(minutes: int) -> bool:
            at = when + timedelta(minutes=minutes)
            return at.date() == when.date() and at.time() <= LAST_BAR

        wanted = {h for h, m in (("m15", 15), ("h1", 60)) if reachable(m)}
        if not wanted <= set(out):
            return True
        return (age >= 1 and bool(r.get("stop") and r.get("target")) and "first_touch" not in out
                and when.time() < LAST_BAR)

    recent = sorted({r["symbol"] for r in pending if _needs_bars(r)})
    try:
        daily = client.get_multi_bars(symbols, days=40)
    except Exception as e:
        logger.warning("Scorecard: price data unavailable: %s", str(e)[:160])
        return 0

    by_id = {r["id"]: r for r in pending}
    by_symbol: dict[str, list[dict]] = {}
    for r in pending:
        by_symbol.setdefault(r["symbol"], []).append(r)
    changed = 0

    def _score(syms: list[str], bars5: dict[str, pd.DataFrame]) -> None:
        nonlocal changed
        for sym in syms:
            for r in by_symbol.get(sym, []):
                try:
                    new = evaluate(r, bars5.get(sym), daily.get(sym), today)
                except Exception as e:
                    logger.debug("Scorecard: evaluate failed for %s: %s", r["id"], e)
                    continue
                age = (today - date.fromisoformat(r["date"])).days
                final = "d5" in new or age > 12        # past 12 days nothing more will arrive
                if new != (r.get("outcome") or {}) or final != r.get("final"):
                    r["outcome"], r["final"] = new, final
                    changed += 1

    recent_set = set(recent)
    _score([s for s in symbols if s not in recent_set], {})
    # Five-minute bars a few symbols at a time: fetching them for every
    # pending alert at once (over 100 symbols on a busy day) took the host
    # to 478 MB of its 512 MB on 2026-11-11. A piece that fails is left
    # pending and tried again next time.
    if recent:
        from alpaca.data.timeframe import TimeFrame, TimeFrameUnit
        for i in range(0, len(recent), _BARS5_CHUNK):
            chunk = recent[i:i + _BARS5_CHUNK]
            try:
                bars5 = client.get_multi_bars(
                    chunk, timeframe=TimeFrame(5, TimeFrameUnit.Minute), days=8
                )
            except Exception as e:
                logger.warning("Scorecard: 5-minute bars unavailable for %s...: %s",
                               chunk[0], str(e)[:160])
                continue
            _score(chunk, bars5)
            del bars5

    if changed:
        with _lock:
            current = _read(store)             # merge: alerts may have been logged meanwhile
            for r in current:
                if r["id"] in by_id:
                    r["outcome"], r["final"] = by_id[r["id"]]["outcome"], by_id[r["id"]]["final"]
            _write(current, store)
    return changed


# ------------------------------------------------------------------ summary

def summarize(records: list[dict]) -> list[dict]:
    """Per kind and direction: how many alerts, and for each horizon the
    number measured, the share that went the alert's way, and the average
    signed move."""
    groups: dict[tuple[str, str], list[dict]] = {}
    for r in records:
        groups.setdefault((r["kind"], r["direction"]), []).append(r)
    rows = []
    for (kind, direction), items in groups.items():
        row: dict = {"kind": kind, "direction": direction, "alerts": len(items)}
        for h in HORIZONS:
            vals = [r["outcome"][h] for r in items if h in (r.get("outcome") or {})]
            row[h] = {
                "n": len(vals),
                "win_pct": round(sum(v > 0 for v in vals) / len(vals) * 100, 0) if vals else None,
                "avg_pct": round(sum(vals) / len(vals), 2) if vals else None,
            }
        rs = [r["outcome"]["r"] for r in items if "r" in (r.get("outcome") or {})]
        row["r"] = {"n": len(rs), "avg": round(sum(rs) / len(rs), 2),
                    "win_pct": round(sum(v > 0 for v in rs) / len(rs) * 100, 0)} if rs else None
        touches = [r["outcome"]["first_touch"] for r in items
                   if "first_touch" in (r.get("outcome") or {})]
        row["first_touch"] = {
            "n": len(touches),
            "target": touches.count("target"), "stop": touches.count("stop"),
            "neither": touches.count("neither"),
        } if touches else None
        rows.append(row)
    rows.sort(key=lambda r: r["alerts"], reverse=True)
    return rows


def summarize_by_chop(records: list[dict]) -> list[dict]:
    """All alerts that carry a chop reading, split into Choppy and not: how
    many, and per horizon the share that went the alert's way and the
    average signed move. Shows whether the Choppy flag is worth acting on."""
    rows = []
    # "Buy now?" verdicts (src/scanner/buy_check.py) are not alerts: a BUY is
    # only given on a tape that is not Choppy, so they would bias the split.
    records = [r for r in records if r.get("kind") != "buy_check"]
    for flag in (False, True):
        items = [r for r in records if r.get("choppy") is flag]
        row: dict = {"choppy": flag, "alerts": len(items)}
        for h in HORIZONS:
            vals = [r["outcome"][h] for r in items if h in (r.get("outcome") or {})]
            row[h] = {
                "n": len(vals),
                "win_pct": round(sum(v > 0 for v in vals) / len(vals) * 100, 0) if vals else None,
                "avg_pct": round(sum(vals) / len(vals), 2) if vals else None,
            }
        rows.append(row)
    return rows


def report(days: int = 30, refresh: bool = True) -> dict:
    """Summary plus the most recent alerts, for the API."""
    if refresh:
        try:
            refresh_outcomes()
        except Exception as e:
            logger.warning("Scorecard refresh failed: %s", str(e)[:160])
    cutoff = (datetime.now(tz=ET).date() - timedelta(days=days)).isoformat()
    records = [r for r in _load() if r.get("date", "") >= cutoff]
    recent = sorted(records, key=lambda r: r["ts"], reverse=True)[:150]
    return {
        "days": days,
        "total_alerts": len(records),
        "first_date": min((r["date"] for r in records), default=""),
        "summary": summarize(records),
        "by_chop": summarize_by_chop(records),
        "recent": recent,
        "horizons": {"m15": "15 min", "h1": "1 hour", "eod": "Close", "d1": "+1 day", "d5": "+5 days",
                     "night": "Next open"},
    }
