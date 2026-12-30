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

Alerts priced from the delayed bars are graded from the first trade after
the alert (bar_priced, real_entry). The free plan's bars are about 15
minutes late, so a price read from them is one the alert's reader could no
longer get: EZGO's V on 2026-12-22 went out at 11:03 at the 10:45 bar's
$2.70 while the stock had traded at $3.45 and was halted, reopening at
$4.08. That covers the pattern alerts without a live price (all of them
before 2026-12-14, when live prices began) and the movers and spike setups,
which are always priced from the bars and timed at the bar's start (their
alert went out about ALERT_LAG later). Such a record keeps the price it was
sent with; outcome["entry"] holds the price and time it is graded from, and
every result, the stop and target touch, R and SPY's windows start there.

Nothing here predicts anything. It is the measurement that says which
detectors deserve attention, alerts, or automation.
"""

from __future__ import annotations

import base64
import json
import logging
import math
import threading
import time
import zlib
from datetime import date, datetime, time as dtime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

from src.data import client
from src.data.redis_store import _get_redis
from src.scanner.trade_plan import MAX_RISK_PCT

logger = logging.getLogger("mse.scorecard")

ET = ZoneInfo("America/New_York")
_KEY = "mse:scorecard"
_KEEP_DAYS = 90
# This list goes back and forth some 200 times a session, so alerts older than
# RECENT_DAYS leave it for a second one (OLDER, _put_away): no refresh changes
# them any more (REGRADE_DAYS, SPY_DAYS), and the mutes and the Buy now? gate
# judge the last 30 days. The second is written once a day and read when
# somebody asks for more than RECENT_DAYS (history, went_out).
RECENT_DAYS = 40
# About 217 alerts a day (2026-12): RECENT_DAYS are some 6,000, 0.4 MB packed.
# A guard against a flood, not a limit to reach: what it cuts off is lost. At
# 7,000 for all 90 days the list was full after about 32 sessions; this holds
# RECENT_DAYS of 460 alerts a day, and full it still fits the store's month.
_MAX_RECORDS = 14_000
# One server process writes these records, so a copy read from Redis or
# just written is current: reads within this many seconds reuse it (the
# alert loop logs up to four times a cycle, each a read of the whole list).
FRESH_SECONDS = 120
# The whole list goes out with every change and comes back with most reads,
# some 200 times a session. As plain JSON that was most of the 7 GB the store
# had moved by 2026-12-29, and Upstash allows 10 GB a month on the free plan.
# So it is kept packed (_pack), about a sixth of the size. Packed lists have
# their own key. A plain one is read once, when there is no packed one yet,
# and stays as it was, for a return to the code before this: that would take
# a packed list for a broken one and start again with an empty one. Before
# coming forward again after such a return, merge the two: what the older
# code logged is only in the plain list, which is not read any more. The code
# of 2026-12-29 reads packed lists but not OLDER, and cuts this one at 7,000.
PACKED = ":packed"
OLDER = "mse:scorecard_older" + PACKED      # not in the plain form: it is younger than the packing
HORIZONS = ("m15", "h1", "eod", "d1", "d5", "night")
# Optional fields an alert may carry into its record (the Buy now? verdicts
# keep the setup they saw and the daily rating, for later study).
# at_close: logged at its session's close (v_bottoms); priced: "live" or "bar"
# (pattern alerts, src/data/live_price.py)
EXTRA_FIELDS = ("setup", "daily", "why", "at_close", "priced")
# "night": the next session's open against the alert day's close, the move an
# overnight hold makes (src/scanner/overnight_picks.py). Measured for every
# alert; the scorecard page shows the first five.
# The regular close. On early-close days (13:00, e.g. 2026-12-24) it comes
# from the exchange calendar (_close_of): the bars from 13:00 to 16:00 are
# after-hours and do not count.
SESSION_OPEN = dtime(9, 30)
SESSION_CLOSE = dtime(16, 0)
LAST_BAR = dtime(15, 55)       # the last 5-minute bar of a 16:00 session starts here

_lock = threading.RLock()
_loaded_at = 0.0                # when the main store was last read from (or written to) Redis
_read_ok = False                # the main store's records have been read at least once (see _load)
_mem: list[dict] | None = None      # in-process copy; the store when Redis is absent
_older_packed: str | None = None    # OLDER as last read or written: under 1 MB, unpacked for each use (16 MB)
_last_refresh = 0.0
_BARS5_CHUNK = 10   # symbols per five-minute-bar request when measuring outcomes
SPY = "SPY"
SPY_DAYS = 40       # calendar days of SPY bars: the 30 days the page shows and their 5-day results
BETA_SESSIONS = 60  # daily returns a stock's beta to SPY is measured over, before the alert's day
BETA_MIN = 30       # fewer returns than this: no beta
BETA_DAYS = 100     # calendar days of daily bars before SPY_DAYS for it
BETA_LIMIT = 4.0    # |beta| beyond this (mostly leveraged and inverse funds): left out of vs_market
MARKET_HORIZONS = ("eod", "d1", "d5", "night")      # where a daily beta fits
# Grading from the first trade after the alert (bar_priced, real_entry):
PATTERN_KINDS = ("v_reversal", "v_reversal_wide", "inverted_v", "breakout", "breakdown", "gap_recovery")
LIVE_PRICES_FROM = "2026-12-14"     # pattern alerts before this had no live price (a3b3186)
# movers and spike setups: priced from the bars and timed at the bar's start.
# The two daily-bar kinds (exhaustion_top, capitulation_low) are priced from
# the day's bar so far, which is as delayed: graded from the first trade after
# they were logged, not from the bar's stamp (midnight).
BAR_TIMED_KINDS = ("range_breakout", "vwap_reclaim", "vwap_rejection", "higher_low",
                   "failed_breakout", "failed_breakdown", "volume_ignition",
                   "exhaustion_top", "capitulation_low")
# The kinds that go to Telegram. The others on record are only measured: gaps
# before the open, Spike Watch's setups, group moves, the Buy now? verdicts.
TELEGRAM_KINDS = frozenset({*PATTERN_KINDS, "range_breakout", "vwap_reclaim", "vwap_rejection", "higher_low",
                            "v_bottom", "overnight_pick", "overnight_pick_big", "deep_dip_12", "deep_dip_16"})
# a 5-minute bar is readable about 15 minutes after it closes: 20 minutes after it starts
ALERT_LAG = timedelta(minutes=20)
REGRADE_DAYS = 40           # older records are left as they were
REGRADE_DAYS_PER_RUN = 2    # past days re-graded per refresh (each a few bar requests)
REGRADE_CHUNK = 50          # symbols per request: one session of 5-minute bars is 78 per symbol
REGRADE_RETRY_SECONDS = 1800    # a day whose bars failed is set aside this long
_regrade_retry_at: dict = {}    # {day: when it may be tried again}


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
        self.read_ok = False        # the stored records have been read at least once (see _load)


def _pack(records: list[dict]) -> str:
    text = json.dumps(records, separators=(",", ":"))
    return base64.b64encode(zlib.compress(text.encode())).decode()


def _unpack(packed: str) -> list[dict]:
    """What _pack was given. ValueError when it cannot be decoded, as from json."""
    try:
        return json.loads(zlib.decompress(base64.b64decode(packed)))
    except zlib.error as e:
        raise ValueError(str(e)) from e


def _load(store: Store | None = None) -> list[dict]:
    """The records: the copy in memory while it is fresh, otherwise read
    again from Redis.

    A read can fail (a timeout, an error). Until
    the stored records have been read once, _save keeps what it is given in
    memory and does not write: after a restart, one failed first read used
    to be answered with an empty list, the new alert was added to it, and
    that one record replaced the whole stored history (the 30-day record,
    the automatic mutes, the Buy now? gates). Records held here that the
    stored copy lacks (logged before it could be read, or after a write that
    failed) are added back when it is read."""
    global _mem, _loaded_at, _read_ok
    with _lock:
        cached = _mem if store is None else store.mem
        loaded_at = _loaded_at if store is None else store.loaded_at
        if cached is not None and time.time() - loaded_at < FRESH_SECONDS:
            return list(cached)
        redis = _get_redis()
        if redis is not None:
            try:
                key = _KEY if store is None else store.key
                packed = redis.get(key + PACKED)
                raw = redis.get(key) if packed is None else None        # plain, from before 2026-12-30
                try:
                    data = _unpack(packed) if packed is not None else json.loads(raw) if isinstance(raw, str) else (raw or [])
                    if not isinstance(data, list):
                        raise ValueError(f"a {type(data).__name__}, not a list")
                except ValueError as e:
                    # It will not decode next time either. Treated as read and
                    # empty, so the next write replaces it; waiting for it
                    # would mean nothing is ever written again.
                    logger.error("Scorecard: the stored records cannot be decoded (%s); starting again", str(e)[:120])
                    data = []
                if cached:
                    have = {r.get("id") for r in data if isinstance(r, dict)}
                    unsaved = [r for r in cached if r.get("id") not in have]
                    if unsaved:
                        logger.info("Scorecard: %d records not yet stored were kept on read", len(unsaved))
                        data = data + unsaved
                if raw and data:
                    # Only where nothing is packed yet: a wrong "nothing there"
                    # must not put this older list over the packed one.
                    if not redis.set(key + PACKED, _pack(data), nx=True):
                        raise RuntimeError("there is a packed list after all")
                    logger.info("Scorecard: %s had no packed list: read the plain one and packed it (%d records)", key, len(data))
                cached = data
                if store is None:
                    _loaded_at, _read_ok = time.time(), True
                else:
                    store.loaded_at, store.read_ok = time.time(), True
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
        records = [r for r in records if r.get("date", "") >= cutoff]
        if store is None and len(records) > most:
            logger.error("Scorecard: over its limit of %d, the %d oldest alerts are lost", most, len(records) - most)
        records = records[-most:]
        if store is None:
            _mem = records
        else:
            store.mem = records
        redis = _get_redis()
        if redis is not None and not (_read_ok if store is None else store.read_ok):
            # Never over stored records that have not been read (see _load):
            # these stay in memory and are merged in when the read works.
            logger.warning("Scorecard: %d records kept in memory, not written: the stored ones have not been read yet",
                           len(records))
            return
        if redis is not None:                  # what was just written is current
            if store is None:
                globals()["_loaded_at"] = time.time()
            else:
                store.loaded_at = time.time()
        if redis is not None:
            try:
                redis.set((_KEY if store is None else store.key) + PACKED, _pack(records))
            except Exception as e:
                logger.warning("Scorecard write failed: %s", str(e)[:120])


def _older(fresh: bool = False) -> list[dict]:
    """The alerts _put_away has moved, oldest first. Raises when they cannot
    be read: a page would show too few, a writer would lose them. `fresh`:
    from the store, not the copy in memory."""
    global _older_packed
    with _lock:
        packed = None if fresh else _older_packed
        if packed is None:
            redis = _get_redis()
            packed = redis.get(OLDER) if redis is not None else None
            _older_packed = packed              # "nothing there" is asked again each time
    records = _unpack(packed) if packed else []
    if not isinstance(records, list):
        raise ValueError(f"a {type(records).__name__}, not a list")
    return records


def _put_away(today: date) -> int:
    """Move the alerts older than RECENT_DAYS from the main list to the older
    one; returns how many left. The older list is written first: a run cut
    short leaves an alert in both lists, never in neither, and the next one
    finishes. An older list that cannot be read, or that turns up where the
    store said there was none, is not written over: the alerts stay in the
    main list, and every pass tries again."""
    global _older_packed
    cutoff = (today - timedelta(days=RECENT_DAYS)).isoformat()
    with _lock:
        records = _load()
        old = [r for r in records if r.get("date", "") < cutoff]
        redis = _get_redis()
        if not old or redis is None:
            return 0
        try:
            both = {r["id"]: r for r in _older(fresh=True) + old}
            first = (today - timedelta(days=_KEEP_DAYS)).isoformat()
            packed = _pack([r for r in both.values() if r.get("date", "") >= first])
            if not redis.set(OLDER, packed, **({"nx": True} if _older_packed is None else {})):
                raise RuntimeError("there is an older list after all")
        except Exception as e:
            logger.warning("Scorecard: %d older alerts not put away: %s", len(old), str(e)[:120])
            return 0
        _older_packed = packed
        _save([r for r in records if r.get("date", "") >= cutoff])
        logger.info("Scorecard: %d alerts from before %s put away", len(old), cutoff)
        return len(old)


def history(days: int | None = None) -> tuple[list[dict], bool]:
    """(the alerts of the last `days` days, or all of them, oldest first, those
    put away included; whether these are all). Not all: the older ones could
    not be read, or the main list not once since the start, when _load has
    only what was logged since."""
    with _lock:                                 # this list first: what is moved meanwhile is then in both, not in neither
        records, whole = _load(), _read_ok or _get_redis() is None
    if whole and (days is None or days > RECENT_DAYS):
        try:
            have = {r.get("id") for r in records}
            records = [r for r in _older() if r.get("id") not in have] + records
        except Exception as e:
            logger.warning("Scorecard: the older alerts could not be read: %s", str(e)[:120])
            whole = False
    if days is not None:
        cutoff = (datetime.now(tz=ET).date() - timedelta(days=days)).isoformat()
        records = [r for r in records if r.get("date", "") >= cutoff]
    return records, whole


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
                # when it was logged, for an alert timed at its bar's start (real_entry)
                **({"logged_at": stamp.isoformat(timespec="seconds")} if a.get("time") else {}),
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


def bar_priced(record: dict) -> bool:
    """Whether the record's price came from the delayed bars, not a live
    trade: its "priced" field when it has one; the movers and spike setups
    always; a pattern alert whose price is its signal price (no live trade
    within live_price.MAX_AGE_SECONDS), or with no signal price before
    LIVE_PRICES_FROM."""
    priced = record.get("priced")
    if priced in ("live", "bar"):
        return priced == "bar"
    kind = record.get("kind")
    if kind in BAR_TIMED_KINDS:
        return True
    if kind in PATTERN_KINDS:
        signal = record.get("signal_price")
        if signal is None:
            return str(record.get("date", "")) < LIVE_PRICES_FROM
        try:
            return abs(float(record["price"]) - float(signal)) < 1e-9
        except (TypeError, ValueError):
            return False
    return False


def alert_time(record: dict) -> datetime:
    """When the alert went out: its time, except for the setups timed at
    their bar's start, which went out when logged (logged_at) or, before
    that was kept, about ALERT_LAG after the bar started."""
    when = datetime.fromisoformat(record["ts"])
    if record.get("kind") in BAR_TIMED_KINDS:
        logged = record.get("logged_at")
        return datetime.fromisoformat(logged) if logged else when + ALERT_LAG
    return when


def went_out() -> list[list]:
    """[symbol, kind, 1 up or 0 down, when it went out in seconds, price] of
    every record of the TELEGRAM_KINDS, oldest first. Whether that one did go
    out is not on record: one muted or on a choppy tape is here too. The time
    is when it was logged where that is kept (a V bottom of the day is stamped
    with the close, and goes out hours later). A spoiled record is left out.
    Raises when not all can be read: a trade would be taken for one without
    an alert."""
    records, whole = history()
    if not whole:
        raise RuntimeError("not all alerts could be read")
    rows = []
    for r in records:
        try:
            if r["kind"] not in TELEGRAM_KINDS:
                continue
            out = datetime.fromisoformat(r["logged_at"]) if r.get("logged_at") else alert_time(r)
            rows.append([str(r["symbol"]), r["kind"], 1 if r["direction"] == "up" else 0, int(out.timestamp()), float(r["price"])])
        except (KeyError, TypeError, ValueError):
            continue
    return sorted(rows, key=lambda row: row[3])


def _close_of(day: date) -> dtime:
    """That session's regular close: 13:00 on a half-day (the exchange
    calendar, src.data.sessions), otherwise 16:00."""
    from src.data import sessions
    return sessions.close_of(day) or SESSION_CLOSE


def _last_bar(day: date) -> dtime:
    """When that session's last 5-minute bar starts (15:55; 12:55 on a half-day)."""
    close = _close_of(day)
    minutes = close.hour * 60 + close.minute - 5
    return dtime(minutes // 60, minutes % 60)


def real_entry(record: dict, bars5: pd.DataFrame | None, today: date) -> dict | None:
    """The first trade at or after the alert: the open of the first regular-
    session 5-minute bar starting then, as {"price", "at"}. {"price": None,
    "at": None} when that session ended without one (halted to the close,
    or an alert at the close); None while it is not known (the bars after
    the alert not in yet, or none for that day). Pure."""
    at = alert_time(record).astimezone(ET)
    day = at.date()
    if bars5 is None or bars5.empty:
        return None
    b = _to_et(bars5)
    after = b[(b.index.date == day) & (b.index >= at)
              & (b.index.time >= SESSION_OPEN) & (b.index.time < _close_of(day))]
    if not after.empty:
        return {"price": round(float(after["open"].iloc[0]), 4),
                "at": after.index[0].to_pydatetime().isoformat(timespec="seconds")}
    # the bars reach that day (any bar on it, pre-market included, or later): none came after the alert
    if day < today and bool((b.index.date >= day).any()):
        return {"price": None, "at": None}
    return None


def graded_at(record: dict, out: dict) -> datetime:
    """When the graded entry was: the first trade after the alert for a
    bar-priced record, otherwise the alert's own time."""
    at = (out.get("entry") or {}).get("at")
    return datetime.fromisoformat(at) if at else datetime.fromisoformat(record["ts"])


def _plan_at(record: dict, entry: float, real: bool = False):
    """(stop, target, risk) of the record's plan from this entry; "past" when
    the entry is already at or beyond the stop; "wide" when a graded entry
    (real) is more than trade_plan.MAX_RISK_PCT from it, a plan the alerts
    never make; None without a stop. A target the entry has already passed
    is dropped: stop, otherwise the close."""
    stop, target = record.get("stop"), record.get("target")
    if not stop:
        return None
    stop, up = float(stop), record["direction"] == "up"
    risk = entry - stop if up else stop - entry
    if risk <= 0:
        return "past"
    if real and risk / entry * 100 > MAX_RISK_PCT:
        return "wide"
    target = float(target) if target else None
    if target is not None and (target <= entry if up else target >= entry):
        target = None
    return stop, target, risk


def evaluate(record: dict, bars5: pd.DataFrame | None, daily: pd.DataFrame | None,
             today: date) -> dict:
    """Fill in whatever horizons the data now allows. Pure: returns a new
    outcome dict and does not touch the record. A bar-priced record
    (bar_priced) is graded from the first trade after the alert (real_entry):
    nothing until that is known, and results measured before from its
    delayed price are dropped (its beta is kept)."""
    out = dict(record.get("outcome") or {})
    entry, direction = float(record["price"]), record["direction"]
    when, real = datetime.fromisoformat(record["ts"]), False
    if bar_priced(record):
        got = out.get("entry")
        if got is None:
            got = real_entry(record, bars5, today)
            if got is None:
                return out
            spy = out.get("spy") or {}
            out = {"entry": got, **({"spy": {"beta": spy["beta"]}} if "beta" in spy else {})}
        if not got.get("price"):
            return out                  # no trade after the alert that session: not graded
        entry, when, real = float(got["price"]), datetime.fromisoformat(got["at"]), True
    day = when.date()

    if bars5 is not None and not bars5.empty:
        b = _to_et(bars5)
        # the regular session only: a thin after-hours print must not count
        # as the stop or the target being reached. A real entry is the open of
        # its bar, so that bar's range counts.
        started = b.index >= when if real else b.index > when
        same = b[(b.index.date == day) & started & (b.index.time < _close_of(day))]
        if not same.empty:
            for name, minutes in (("m15", 15), ("h1", 60)):
                if name not in out:
                    at = same[same.index >= when + timedelta(minutes=minutes)]
                    if not at.empty:
                        out[name] = _signed(float(at["close"].iloc[0]), entry, direction)
            plan = _plan_at(record, entry, real)
            # no target (V-reversals, trade_plan.CLOSE_EXIT): the stop or the close
            if plan is not None and "first_touch" not in out and day < today:
                out["first_touch"] = ({"past": "past stop", "wide": "stop too far"}[plan] if isinstance(plan, str)
                                      else _first_touch(same, plan[0], plan[1], direction))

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
            if (day < today and "eod" not in out and when.astimezone(ET).time() < _close_of(day)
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
    close are in, and for alerts without a stop or whose graded entry was
    already past it. Measured from the graded entry (outcome["entry"])."""
    touch, close_move = out.get("first_touch"), out.get("eod")
    if touch not in ("stop", "target", "neither") or close_move is None:
        return None
    graded = (out.get("entry") or {}).get("price")
    entry = float(graded or record["price"])
    plan = _plan_at(record, entry, real=bool(graded))
    if not isinstance(plan, tuple):
        return None              # no stop, the entry already past it, or a graded entry too far from it
    stop, target, risk = plan
    if touch == "stop":
        return -1.0
    if touch == "target" and target is not None:
        return round(abs(target - entry) / risk, 2)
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
    bars = {day: g[g.index.time < _close_of(day)]["close"].astype(float) for day, g in b.groupby(b.index.date)}
    bars = {day: s for day, s in bars.items() if len(s)}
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
    when = graded_at(record, out).astimezone(ET)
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
    return at.date() == when.date() and at.time() <= _last_bar(when.date())


def _wants_spy(r: dict, spy: dict) -> bool:
    """A record with a result SPY has no counterpart for yet, or no beta, on
    a day SPY's bars cover."""
    out = r.get("outcome") or {}
    if not any(h in out for h in HORIZONS):
        return False
    try:
        when = graded_at(r, out).astimezone(ET)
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


def _day_bars(symbols: list[str], day: date) -> dict[str, pd.DataFrame]:
    """One past session's regular-hours 5-minute bars by symbol."""
    from alpaca.data.enums import Adjustment
    from alpaca.data.requests import StockBarsRequest
    from alpaca.data.timeframe import TimeFrame, TimeFrameUnit
    df = client._get_data_client().get_stock_bars(StockBarsRequest(
        symbol_or_symbols=symbols, timeframe=TimeFrame(5, TimeFrameUnit.Minute),
        start=datetime.combine(day, dtime(9, 30), ET), end=datetime.combine(day, SESSION_CLOSE, ET),
        adjustment=Adjustment.ALL)).df
    if df is None or df.empty:
        return {}
    return {sym: g.droplevel(0) for sym, g in df.groupby(level=0)}


def _regrade_old(records: list[dict], today: date) -> set[str]:
    """Grade bar-priced records from the first trade after the alert where the
    regular refresh will not: past days whose records are final or more than
    6 days old (it fetches 5-minute bars only up to 6 days back), within
    REGRADE_DAYS, the newest REGRADE_DAYS_PER_RUN days per call. Changes the
    records in place; returns their ids. A day whose bars cannot be read is
    tried again on a later call."""
    todo: dict[date, list[dict]] = {}
    for r in records:
        if not bar_priced(r) or "entry" in (r.get("outcome") or {}):
            continue
        try:
            day = date.fromisoformat(r["date"])
        except (KeyError, TypeError, ValueError):
            continue
        age = (today - day).days
        if 0 < age <= REGRADE_DAYS and (r.get("final") or age > 6):
            todo.setdefault(day, []).append(r)
    changed: set[str] = set()
    now = time.time()
    # a day that failed waits REGRADE_RETRY_SECONDS, so it cannot hold back the older ones
    ready = [d for d in sorted(todo, reverse=True) if _regrade_retry_at.get(d, 0.0) <= now]
    for day in ready[:REGRADE_DAYS_PER_RUN]:
        recs = todo[day]
        symbols = sorted({r["symbol"] for r in recs})
        try:
            daily = client.get_multi_bars(symbols, days=(today - day).days + 15)
        except Exception as e:
            logger.warning("Scorecard: daily bars to re-grade %s unavailable: %s", day, str(e)[:160])
            _regrade_retry_at[day] = now + REGRADE_RETRY_SECONDS
            continue
        for i in range(0, len(symbols), REGRADE_CHUNK):
            chunk = symbols[i:i + REGRADE_CHUNK]
            try:
                bars5 = _day_bars(chunk, day)
            except Exception as e:
                logger.warning("Scorecard: bars to re-grade %s unavailable: %s", day, str(e)[:160])
                _regrade_retry_at[day] = now + REGRADE_RETRY_SECONDS
                continue
            for r in recs:
                if r["symbol"] not in chunk:
                    continue
                if r["symbol"] in bars5:
                    try:
                        new = evaluate(r, bars5[r["symbol"]], daily.get(r["symbol"]), today)
                    except Exception as e:
                        logger.debug("Scorecard: re-grade failed for %s: %s", r["id"], e)
                        _regrade_retry_at[day] = now + REGRADE_RETRY_SECONDS
                        continue
                else:       # no trade at all that session
                    spy = (r.get("outcome") or {}).get("spy") or {}
                    new = {"entry": {"price": None, "at": None},
                           **({"spy": {"beta": spy["beta"]}} if "beta" in spy else {})}
                if "entry" not in new:
                    continue
                r["outcome"] = new
                r["final"] = "d5" in new or (today - day).days > 12
                changed.add(r["id"])
    if changed:
        logger.info("Scorecard: %d delayed-price records re-graded from the first trade after the alert",
                    len(changed))
    return changed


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
    if store is None:
        _put_away(today)

    # Results are written once and kept. Until the exchange calendar has been
    # read, a half-day's close would be the fallback's 16:00 and its
    # after-hours bars would be graded for good: wait for the next pass.
    from src.data import sessions
    sessions.close_of(today)               # one read covers every day a record can be from
    if not sessions.known(today):
        logger.warning("Scorecard: exchange calendar not read yet, grading waits for the next pass")
        return 0

    with _lock:
        records = _read(store)
    regraded = _regrade_old(records, today) if records else set()
    pending = [r for r in records if not r.get("final")]
    spy = _spy_data() if records else None
    if not pending and not regraded and not (spy and any(_wants_spy(r, spy) for r in records)):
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
        if bar_priced(r):
            got = out.get("entry")
            if got is None:
                return True             # the first trade after the alert (real_entry)
            if not got.get("price"):
                return False            # no trade after it that session: nothing to measure
        try:
            when = graded_at(r, out).astimezone(ET)
        except (KeyError, TypeError, ValueError):
            return False

        def reachable(minutes: int) -> bool:
            at = when + timedelta(minutes=minutes)
            return at.date() == when.date() and at.time() <= _last_bar(when.date())

        wanted = {h for h, m in (("m15", 15), ("h1", 60)) if reachable(m)}
        if not wanted <= set(out):
            return True
        return (age >= 1 and bool(r.get("stop")) and "first_touch" not in out
                and when.time() < _last_bar(when.date()))

    recent = sorted({r["symbol"] for r in pending if _needs_bars(r)})
    try:
        daily = client.get_multi_bars(symbols, days=40) if symbols else {}
    except Exception as e:
        logger.warning("Scorecard: price data unavailable: %s", str(e)[:160])
        return 0

    by_symbol: dict[str, list[dict]] = {}
    for r in pending:
        by_symbol.setdefault(r["symbol"], []).append(r)
    changed_ids: set[str] = set(regraded)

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
                   if (r.get("outcome") or {}).get("first_touch") in ("target", "stop", "neither")]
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
    records, whole = history(days)
    recent = sorted(records, key=lambda r: r["ts"], reverse=True)[:150]
    return {
        "days": days,
        "whole": whole,             # False: some alerts could not be read (history)
        "total_alerts": len(records),
        "first_date": min((r["date"] for r in records), default=""),
        "summary": summarize(records),
        "by_chop": summarize_by_chop(records),
        "recent": recent,
        "horizons": {"m15": "15 min", "h1": "1 hour", "eod": "Close", "d1": "+1 day", "d5": "+5 days",
                     "night": "Next open"},
    }
