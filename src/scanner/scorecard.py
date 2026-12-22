"""Scorecard: did the alerts work?

Every detection (intraday setups, forming-setup watches, intraday patterns,
spikes, reversals) is logged once per symbol, kind and day with the price at
the time. Later the price is looked up at fixed horizons:

    15 minutes, 1 hour, that day's close, 1 session later, 5 sessions later

Returns are signed by the alert's direction, so a positive number always
means the alert was right. For setups that carried a stop, the scorecard
also records which of the stop and the target was touched first that day
(a V-reversal has no target since 12-22: the stop or the close).

Each result also has SPY's move over the same window, signed the same way
(outcome["spy"]), and the stock's beta to SPY from the daily returns of the
BETA_SESSIONS sessions before the alert. The summary gives the stock's
result against the market: minus beta x SPY's ("vs_market"), and plainly
minus SPY's ("vs_spy"). In a rising month every buy alert looks right and
every sell alert wrong, and the alerted stocks move about twice as much as
SPY, so subtracting SPY once is not enough.

vs_market is for the daily windows only (MARKET_HORIZONS: a daily beta
over-subtracts within the hour, where these stocks moved about 1.5 times
SPY against a daily beta of about 2, 2026-11/12), and leaves out alerts
with |beta| > BETA_LIMIT (betas of -9 to +9 decided the averages): mostly
leveraged and inverse funds, plus a few very volatile stocks (BTDR, IREN,
CRDO in 2026-12). What is left after the market's share still carries other
common moves (bitcoin's, for crypto stocks) and the error of a beta from
60 returns.

Nothing here predicts anything. It is the measurement that says which
detectors deserve attention, alerts, or automation.
"""

from __future__ import annotations

import json
import logging
import math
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
EXTRA_FIELDS = ("setup", "daily", "why", "at_close")    # at_close: logged at its session's close (v_bottoms)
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
SPY = "SPY"
SPY_DAYS = 40       # calendar days of SPY bars: the 30 days the page shows and their 5-day results
BETA_SESSIONS = 60  # daily returns a stock's beta to SPY is measured over, before the alert's day
BETA_MIN = 30       # fewer returns than this: no beta
BETA_DAYS = 100     # calendar days of daily bars before SPY_DAYS for it
BETA_LIMIT = 4.0    # |beta| beyond this (mostly leveraged and inverse funds): left out of vs_market
MARKET_HORIZONS = ("eod", "d1", "d5", "night")      # where a daily beta fits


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
            # no target (V-reversals, trade_plan.CLOSE_EXIT): the stop or the close
            if stop and "first_touch" not in out and day < today:
                out["first_touch"] = _first_touch(same, float(stop), float(target) if target else None, direction)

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
            # an alert at or after the close has no move to the close (it would be 0);
            # at_close covers a session's own early close (13:00)
            if (day < today and "eod" not in out and when.astimezone(ET).time() < SESSION_CLOSE
                    and not record.get("at_close")):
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
    close over the risk. A plan without a target (sold at the close) is -1 at
    the stop, otherwise the close. None until both the first touch and the
    close are in, and for alerts without a stop."""
    stop, target = record.get("stop"), record.get("target")
    touch, close_move = out.get("first_touch"), out.get("eod")
    if not stop or touch is None or close_move is None:
        return None
    entry = float(record["price"])
    risk = abs(entry - float(stop))
    if risk <= 0:
        return None
    if touch == "stop":
        return -1.0
    if touch == "target" and target:
        return round(abs(float(target) - entry) / risk, 2)
    return round(close_move / (risk / entry * 100), 2)


def _first_touch(bars: pd.DataFrame, stop: float, target: float | None, direction: str) -> str:
    """"stop", "target" or "neither" (held to the close). With no target only
    the stop can be touched."""
    for _, bar in bars.iterrows():
        hi, lo = float(bar["high"]), float(bar["low"])
        hit_target = target is not None and (hi >= target if direction == "up" else lo <= target)
        hit_stop = lo <= stop if direction == "up" else hi >= stop
        if hit_target and hit_stop:
            return "stop"          # both inside one bar: assume the worse
        if hit_stop:
            return "stop"
        if hit_target:
            return "target"
    return "neither"


# ------------------------------------------------------------- against SPY

def prepare_spy(five: pd.DataFrame | None, daily: pd.DataFrame | None) -> dict | None:
    """SPY's regular-session 5-minute closes by day and its daily bars, for
    spy_moves. None without both. Pure."""
    if five is None or five.empty or daily is None or daily.empty:
        return None
    b = _to_et(five)
    b = b[b.index.time < SESSION_CLOSE]
    bars = {day: g["close"].astype(float) for day, g in b.groupby(b.index.date)}
    # the request starts SPY_DAYS ago at the time of day it ran, so its first
    # day may begin late: a wrong price at the time of an alert that morning
    if len(bars) > 1:
        from collections import Counter
        first = min(bars)
        # the usual first bar (4:00); the latest day may also have overnight bars from 0:00
        usual = Counter(s.index[0].time() for day, s in bars.items() if day != first).most_common(1)[0][0]
        if bars[first].index[0].time() > usual:
            del bars[first]
    days = _dates(daily)
    d = daily.sort_index()
    closes = d["close"].astype(float).tolist()
    return {"bars": bars, "days": days, "pos": {x: i for i, x in enumerate(days)},
            "open": d["open"].astype(float).tolist(), "close": closes,
            "daily_close": pd.Series(closes, index=days)}


def _dates(daily: pd.DataFrame) -> list[date]:
    """Daily bars' dates, as evaluate reads them."""
    idx = pd.to_datetime(daily.sort_index().index)
    if idx.tz is not None:
        idx = idx.tz_convert("UTC")
    return [ts.date() for ts in idx]


def beta_before(stock: pd.Series, spy: pd.Series, day: date) -> float | None:
    """The stock's beta to SPY: the slope of its daily returns on SPY's over
    the BETA_SESSIONS sessions before `day` (both closes indexed by date).
    None with fewer than BETA_MIN returns. Pure."""
    both = pd.concat([stock.astype(float), spy.astype(float)], axis=1, join="inner").sort_index()
    both = both[[d < day for d in both.index]]
    r = both.pct_change().dropna().iloc[-BETA_SESSIONS:]
    if len(r) < BETA_MIN:
        return None
    var = float(r.iloc[:, 1].var())
    if not var or not math.isfinite(var):
        return None
    b = float(r.iloc[:, 0].cov(r.iloc[:, 1])) / var
    return round(b, 2) if math.isfinite(b) else None


def _spy_entry(spy: dict, when: datetime) -> float | None:
    """SPY when the alert went out: the close of its last 5-minute bar that
    had ended by then (16:00's for an alert after the close); before the
    day's first bar, the last session's close. None when the day has no
    bars (too old, or not a session)."""
    bars = spy["bars"].get(when.date())
    if bars is None:
        return None
    ended = bars[bars.index <= when - timedelta(minutes=5)]
    if not ended.empty:
        return float(ended.iloc[-1])
    i = spy["pos"].get(when.date())
    return spy["close"][i - 1] if i else None


def spy_moves(record: dict, out: dict, spy: dict) -> dict:
    """SPY's move, signed by the alert's direction, over each window the
    alert has a result for: from SPY at the alert's time to the same
    15-minute and 1-hour bars, that day's close and the closes 1 and 5
    sessions on; "night" is SPY's next open against that day's close. Keeps
    what is there. Pure."""
    have = dict(out.get("spy") or {})
    direction = record["direction"]
    when = datetime.fromisoformat(record["ts"]).astimezone(ET)
    entry = have.get("entry")
    if entry is None:
        entry = _spy_entry(spy, when)
        if entry is None:
            return have
        have["entry"] = round(entry, 4)
    bars = spy["bars"].get(when.date())
    for name, minutes in (("m15", 15), ("h1", 60)):
        if name in out and name not in have and bars is not None:
            at = bars[bars.index >= when + timedelta(minutes=minutes)]
            if not at.empty:
                have[name] = _signed(float(at.iloc[0]), entry, direction)
    i = spy["pos"].get(when.date())
    if i is not None:
        if "eod" in out and "eod" not in have:
            have["eod"] = _signed(spy["close"][i], entry, direction)
        for name, n in (("d1", 1), ("d5", 5)):
            if name in out and name not in have and i + n < len(spy["days"]):
                have[name] = _signed(spy["close"][i + n], entry, direction)
        if "night" in out and "night" not in have and i + 1 < len(spy["days"]):
            have["night"] = _signed(spy["open"][i + 1], spy["close"][i], direction)
    return have


def _spy_can(h: str, when: datetime) -> bool:
    """Whether SPY can have this window: the 15-minute and 1-hour ones only
    inside the session (records from before 2026-12-12 kept results from
    after-hours bars that SPY's regular-session bars cannot match)."""
    minutes = {"m15": 15, "h1": 60}.get(h)
    if minutes is None:
        return True
    at = when + timedelta(minutes=minutes)
    return at.date() == when.date() and at.time() <= LAST_BAR


def _wants_spy(r: dict, spy: dict) -> bool:
    """A record with a result SPY has no counterpart for yet, or no beta, on
    a day SPY's bars cover."""
    out = r.get("outcome") or {}
    if not any(h in out for h in HORIZONS):
        return False
    try:
        when = datetime.fromisoformat(r["ts"]).astimezone(ET)
    except (KeyError, TypeError, ValueError):
        return False
    if when.date() not in spy["bars"]:
        return False
    have = out.get("spy") or {}
    return ("entry" not in have or "beta" not in have
            or any(h in out and h not in have and _spy_can(h, when) for h in HORIZONS))


def _spy_data() -> dict | None:
    """SPY's bars for spy_moves; None when they cannot be read."""
    from alpaca.data.timeframe import TimeFrame, TimeFrameUnit
    try:
        five = client.get_multi_bars([SPY], timeframe=TimeFrame(5, TimeFrameUnit.Minute), days=SPY_DAYS).get(SPY)
        daily = client.get_multi_bars([SPY], days=SPY_DAYS + BETA_DAYS).get(SPY)
    except Exception as e:
        logger.warning("Scorecard: SPY bars unavailable: %s", str(e)[:160])
        return None
    return prepare_spy(five, daily)


def _stock_closes(symbols: list[str]) -> dict[str, pd.Series] | None:
    """Daily closes by date for the betas; None when they cannot be read (a
    symbol with no bars is simply missing)."""
    try:
        bars = client.get_multi_bars(symbols, days=SPY_DAYS + BETA_DAYS)
    except Exception as e:
        logger.warning("Scorecard: daily bars for betas unavailable: %s", str(e)[:160])
        return None
    out = {}
    for sym, df in (bars or {}).items():
        if df is not None and not df.empty:
            out[sym] = pd.Series(df.sort_index()["close"].astype(float).tolist(), index=_dates(df))
    return out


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
    spy = _spy_data() if records else None
    if not pending and not (spy and any(_wants_spy(r, spy) for r in records)):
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
        return (age >= 1 and bool(r.get("stop")) and "first_touch" not in out
                and when.time() < LAST_BAR)

    recent = sorted({r["symbol"] for r in pending if _needs_bars(r)})
    try:
        daily = client.get_multi_bars(symbols, days=40) if symbols else {}
    except Exception as e:
        logger.warning("Scorecard: price data unavailable: %s", str(e)[:160])
        return 0

    by_symbol: dict[str, list[dict]] = {}
    for r in pending:
        by_symbol.setdefault(r["symbol"], []).append(r)
    changed_ids: set[str] = set()

    def _score(syms: list[str], bars5: dict[str, pd.DataFrame]) -> None:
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
                    changed_ids.add(r["id"])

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

    # SPY over the same windows, for every record with a result SPY lacks,
    # final ones included (the first run fills in the last SPY_DAYS)
    if spy:
        want = [r for r in records if _wants_spy(r, spy)]
        need_beta = sorted({r["symbol"] for r in want if "beta" not in ((r.get("outcome") or {}).get("spy") or {})})
        closes = _stock_closes(need_beta) if need_beta else {}
        for r in want:
            out = r.get("outcome") or {}
            moves = spy_moves(r, out, spy)
            # a beta once SPY has a price at the alert; None for a stock with
            # too little history, left to try again when the bars could not be read
            if "entry" in moves and "beta" not in moves and closes is not None:
                stock = closes.get(r["symbol"])
                day = datetime.fromisoformat(r["ts"]).astimezone(ET).date()
                moves["beta"] = beta_before(stock, spy["daily_close"], day) if stock is not None else None
            if moves != (out.get("spy") or {}):
                r["outcome"] = {**out, "spy": moves}
                changed_ids.add(r["id"])

    if changed_ids:
        by_id = {r["id"]: r for r in records if r["id"] in changed_ids}
        with _lock:
            current = _read(store)             # merge: alerts may have been logged meanwhile
            for r in current:
                if r["id"] in by_id:
                    r["outcome"], r["final"] = by_id[r["id"]]["outcome"], by_id[r["id"]]["final"]
            _write(current, store)
    return len(changed_ids)


# ------------------------------------------------------------------ summary

def _beat(excess: list[float]) -> dict | None:
    return {"n": len(excess), "avg": round(sum(excess) / len(excess), 2),
            "beat_pct": round(sum(v > 0 for v in excess) / len(excess) * 100, 0)} if excess else None


def _horizon(items: list[dict], h: str) -> dict:
    """For one horizon: how many measured, the share that went the alert's
    way, the average signed move, and against the market over the alerts
    SPY was measured for too: "vs_market", the stock's result minus beta x
    SPY's (with the average beta and how many alerts were left out for a
    beta beyond BETA_LIMIT; daily windows only), and "vs_spy", minus SPY's; each with
    the average and the share that beat it."""
    outs = [r.get("outcome") or {} for r in items]
    vals = [o[h] for o in outs if h in o]
    paired = [o for o in outs if h in o and h in (o.get("spy") or {})]
    betas = [o for o in paired if isinstance(o["spy"].get("beta"), (int, float))]
    usable = [o for o in betas if abs(o["spy"]["beta"]) <= BETA_LIMIT]
    market = _beat([o[h] - o["spy"]["beta"] * o["spy"][h] for o in usable]) if h in MARKET_HORIZONS else None
    if market:
        market["beta"] = round(sum(o["spy"]["beta"] for o in usable) / len(usable), 2)
        market["left_out"] = len(betas) - len(usable)           # beta beyond BETA_LIMIT either way
    return {
        "n": len(vals),
        "win_pct": round(sum(v > 0 for v in vals) / len(vals) * 100, 0) if vals else None,
        "avg_pct": round(sum(vals) / len(vals), 2) if vals else None,
        "vs_market": market,
        "vs_spy": _beat([o[h] - o["spy"][h] for o in paired]),
    }


def summarize(records: list[dict]) -> list[dict]:
    """Per kind and direction: how many alerts, and for each horizon the
    number measured, the share that went the alert's way, the average
    signed move, and the same against the market (_horizon)."""
    groups: dict[tuple[str, str], list[dict]] = {}
    for r in records:
        groups.setdefault((r["kind"], r["direction"]), []).append(r)
    rows = []
    for (kind, direction), items in groups.items():
        row: dict = {"kind": kind, "direction": direction, "alerts": len(items)}
        for h in HORIZONS:
            row[h] = _horizon(items, h)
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
            row[h] = _horizon(items, h)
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
