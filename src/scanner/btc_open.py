"""Crypto points to the open: crypto stocks' opening gaps from their coin's
move since the last close (bitcoin for the miners, MSTR, COIN, HOOD, BTBT and
GLXY; ether for the ether holders BMNR and SBET).

Bitcoin trades around the clock and the miners do not, so from one close to
the next open a miner's gap follows bitcoin's move over the same hours.
CLSK, 2022 to 2026, in each half: correlation 0.76 and 0.77, a gap of about
1.0 to 1.1 times bitcoin's move, the same direction 92% and 96% of the time
when bitcoin moved 2% or more, a typical miss of about 1.1 to 1.3 points.

For each stock, from its FIT_SESSIONS sessions before the day:
- "ratio": its gap as a multiple of bitcoin's overnight move (least squares
  through zero);
- "typical_miss": the median size of that fit's misses, in points, and
  "range_miss", the size nine in ten of them stayed within;
- how often the gap went bitcoin's way when bitcoin moved BIG_MOVE% or more.
The estimate is bitcoin's move from the last close (the exchange calendar's,
13:00 on an early close) to now, times the ratio; the range is plus or minus
range_miss. Out of sample the opens are wilder than the fit's own nights:
over the 250 sessions to December 2026, across the miners, a range of nine
in ten in-sample misses held 87% of the opens (81% in the last 60), eight in
ten held 74% (64%), and the median miss about 4 in 10. Once the session is
open, the stock's actual gap is set against what bitcoin said at 9:30.

The record replays the last RECORD_SESSIONS sessions, each estimated from a
fit on the sessions before it only (what the estimate would have said that
morning), against the actual open, and how often the open fell inside that
morning's range. A stock whose daily bars stopped (BITF's in April 2026)
is left out.

The stocks beyond the miners came from a search of 2,082 stock and factor
tests, 2022 to 2026, where only crypto overnight moves held in both halves
(|t| >= 3): bitcoin for MARA 0.84/0.80, BTBT 0.79/0.77, GLXY 0.63/0.73, MSTR
0.87/0.90, COIN 0.66/0.83, HOOD 0.42/0.68; ether for BMNR 0.51/0.92 and SBET
0.53/0.92 (about 190 nights in each half, since they became ether holders).

A build stays good until the next open comes into the daily data (about
9:50 on a trading day; none on nights, weekends and holidays). Each build is
saved in Redis, so after a restart (the free server sleeps when idle) the
saved one is answered at once; one that is no longer good is still answered
while a new one is made in the background. Only with no build anywhere does
a request wait for one.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

BTC, ETH = "BTC/USD", "ETH/USD"
DRIVERS = {                    # each stock's coin, in the order shown
    BTC: ["CLSK", "MSTR", "COIN", "MARA", "RIOT", "HUT", "IREN", "CIFR", "WULF", "CORZ", "BTDR", "BTBT", "GLXY", "HOOD"],
    ETH: ["BMNR", "SBET"],
}
SYMBOLS = [s for syms in DRIVERS.values() for s in syms]
DRIVER_OF = {s: coin for coin, syms in DRIVERS.items() for s in syms}
COIN_NAMES = {BTC: "bitcoin", ETH: "ether"}
FIT_SESSIONS = 250
MIN_FIT = 120                  # sessions a fit needs
RECORD_SESSIONS = 60
BIG_MOVE = 2.0                 # % bitcoin moved overnight: the "same direction" test
RECORD_MOVE = 1.0              # the record's direction test (60 sessions have few 2% nights)
RANGE_QUANTILE = 0.9           # the range holds this share of a fit's own misses (about 8 in 10 opens out of sample)
HISTORY_DAYS = 480             # calendar days of history: FIT_SESSIONS + RECORD_SESSIONS sessions and some
STALE_SESSIONS = 5             # a stock whose last daily bar is older than this many sessions is left out
OPEN_DELAY = timedelta(minutes=20)      # the delayed daily bar has a session's open this long after it (9:50)
MAX_AGE_SECONDS = 3 * 24 * 3600   # a backstop: a build is made again after this even with no new open
OPEN_RETRY_SECONDS = 300       # a build missing a stock's latest open is made again this soon,
OPEN_RETRY_WINDOW = timedelta(hours=1)  # within this of that open (to 10:30: about 8 builds; a halted stock stays without)
FAILURE_BACKOFF_SECONDS = 120  # after a failed build, no other for this long
REDIS_KEY = "mse:btc_open"
SAVED_SECONDS = 7 * 24 * 3600  # Redis keeps the last build this long (past MAX_AGE_SECONDS: answered while rebuilt)
KEEP_SESSIONS_DAYS = 14        # sessions kept with a build (the view needs the last close and the next open)
REDIS_SECONDS = 4.0            # a Redis read or write taking longer is given up (upstash_redis sets no timeout)
LOAD_RETRY_SECONDS = 30        # after a failed read of the saved build, read again after this
BACKGROUND_RETRY_SECONDS = 60  # a background build put off (another heavy step, or memory) is tried after this
FIT_KEYS = ("ratio", "typical_miss", "range_miss", "corr", "big_same_pct", "big_n")   # what the view reads
CLOSES_CACHE_SECONDS = 300
# the closes are read up to FEED_DELAY ago and kept CLOSES_CACHE_SECONDS: final once both have passed
CLOSE_SETTLES = timedelta(minutes=22)
LIVE_CACHE_SECONDS = 30
USER_WAIT_SECONDS = 20
FEED_DELAY = timedelta(minutes=16)      # the free plan's consolidated feed ends 15 minutes ago

_lock = threading.Lock()
_load_lock = threading.Lock()
_cache: dict = {"entry": None, "loaded": False, "load_failed_at": 0.0, "failed_at": 0.0, "bg_retry_at": 0.0,
                "closes": None, "closes_at": 0.0, "live": None, "live_at": 0.0}


def _et():
    from zoneinfo import ZoneInfo
    return ZoneInfo("America/New_York")


# ---------------------------------------------------------------- the maths

def fit(coin_moves: np.ndarray, gaps: np.ndarray) -> dict | None:
    """{"ratio", "typical_miss", "range_miss", "corr", "big_n", "big_same_pct",
    "n"} from paired overnight moves (the stock's coin, the stock's gap), in percent.
    Pure."""
    x, y = np.asarray(coin_moves, dtype=float), np.asarray(gaps, dtype=float)
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    if len(x) < MIN_FIT or not np.any(x):
        return None
    ratio = float(np.sum(x * y) / np.sum(x * x))
    miss = np.abs(y - ratio * x)
    big = np.abs(x) >= BIG_MOVE
    corr = float(np.corrcoef(x, y)[0, 1]) if np.std(x) > 0 and np.std(y) > 0 else None
    return {"ratio": round(ratio, 3), "typical_miss": round(float(np.median(miss)), 2),
            "range_miss": round(float(np.quantile(miss, RANGE_QUANTILE)), 2),
            "corr": None if corr is None else round(corr, 2), "n": int(len(x)),
            "big_n": int(big.sum()),
            "big_same_pct": round(float((np.sign(x[big]) == np.sign(y[big])).mean() * 100), 0) if big.any() else None}


def price_digits(price: float) -> int:
    """Cents, or four places under $1 (a cent is 2% of a $0.50 stock)."""
    return 4 if price < 1 else 2


def estimate(f: dict, coin_move: float, last_close: float) -> dict:
    """The estimated gap and open, and the range (plus or minus range_miss)."""
    gap = f["ratio"] * coin_move
    miss = f["range_miss"]
    digits = price_digits(last_close)
    return {"gap_pct": round(gap, 2), "open": round(last_close * (1 + gap / 100), digits),
            "low": round(last_close * (1 + (gap - miss) / 100), digits),
            "high": round(last_close * (1 + (gap + miss) / 100), digits)}


def nights(sessions: list[tuple[date, datetime, datetime]], btc_at, stock: pd.DataFrame) -> pd.DataFrame:
    """One row per session after the first: bitcoin's move from the previous
    session's close to this one's open, and the stock's gap, in percent.
    `sessions` is [(day, open time, close time)]; `btc_at(t)` bitcoin's price
    at t or None; `stock` daily bars indexed by date."""
    rows = []
    for (pday, _, pclose), (day, dopen, _) in zip(sessions[:-1], sessions[1:]):
        if pday not in stock.index or day not in stock.index:
            continue
        b0, b1 = btc_at(pclose), btc_at(dopen)
        prev_close, today_open = float(stock.loc[pday, "close"]), float(stock.loc[day, "open"])
        if not b0 or not b1 or prev_close <= 0:
            continue
        rows.append({"date": day, "btc": (b1 / b0 - 1) * 100, "gap": (today_open / prev_close - 1) * 100})
    return pd.DataFrame(rows, columns=["date", "btc", "gap"]).set_index("date")


def record(n: pd.DataFrame, sessions: int = RECORD_SESSIONS) -> dict:
    """Each of the last `sessions` rows estimated from a fit on the rows
    before it only, against the actual gap: the median miss, how often the
    gap went bitcoin's way when it moved RECORD_MOVE% or more, and how often
    it fell inside that morning's range. Pure."""
    out = []
    for i in range(max(0, len(n) - sessions), len(n)):
        f = fit(n["btc"].iloc[max(0, i - FIT_SESSIONS):i].to_numpy(), n["gap"].iloc[max(0, i - FIT_SESSIONS):i].to_numpy())
        if f is None:
            continue
        btc, gap = float(n["btc"].iloc[i]), float(n["gap"].iloc[i])
        out.append({"btc": btc, "est": f["ratio"] * btc, "gap": gap, "band": f["range_miss"]})
    if not out:
        return {"days": 0}
    r = pd.DataFrame(out)
    miss = (r["gap"] - r["est"]).abs()
    moved = r[r["btc"].abs() >= RECORD_MOVE]
    return {"days": int(len(r)), "median_miss": round(float(miss.median()), 2),
            "inside_pct": round(float((miss <= r["band"]).mean() * 100), 0),
            "moved_days": int(len(moved)),
            "same_direction_pct": (round(float((np.sign(moved["gap"]) == np.sign(moved["btc"])).mean() * 100), 0)
                                   if len(moved) else None)}


# ---------------------------------------------------------------- data

def _sessions(start: date, end: date) -> list[tuple[date, datetime, datetime]]:
    """[(day, open, close)] in New York time, from the exchange calendar
    (Alpaca gives naive New York times)."""
    from alpaca.trading.requests import GetCalendarRequest
    from src.data.client import _get_trading_client
    et = _et()
    out = []
    for d in _get_trading_client().get_calendar(GetCalendarRequest(start=start, end=end)):
        o, c = d.open, d.close
        o = o.replace(tzinfo=et) if o.tzinfo is None else o.astimezone(et)
        c = c.replace(tzinfo=et) if c.tzinfo is None else c.astimezone(et)
        out.append((d.date, o, c))
    return out


def _coin_bars(start: datetime, end: datetime) -> dict[str, pd.DataFrame]:
    """Each coin's half-hour bars (open, close), New York time, in one request."""
    from alpaca.data.historical import CryptoHistoricalDataClient
    from alpaca.data.requests import CryptoBarsRequest
    from alpaca.data.timeframe import TimeFrame, TimeFrameUnit
    coins = list(DRIVERS)
    df = CryptoHistoricalDataClient().get_crypto_bars(CryptoBarsRequest(
        symbol_or_symbols=coins, timeframe=TimeFrame(30, TimeFrameUnit.Minute), start=start, end=end)).df
    out = {}
    for coin in coins:
        if df is None or df.empty or coin not in df.index.get_level_values(0):
            out[coin] = pd.DataFrame(columns=["open", "close"], dtype=float)
            continue
        bars = df.xs(coin)[["open", "close"]].astype(float)
        bars.index = bars.index.tz_convert(_et())
        out[coin] = bars.sort_index()
    return out


def price_at(bars: pd.DataFrame, t: datetime) -> float | None:
    """Bitcoin at `t`: the open of the half-hour bar starting then, else the
    close of the one ending then; None when neither is there."""
    if bars is None or bars.empty:
        return None
    ts = pd.Timestamp(t)
    if ts in bars.index:
        return float(bars.loc[ts, "open"])
    prev = ts - pd.Timedelta(minutes=30)
    if prev in bars.index:
        return float(bars.loc[prev, "close"])
    return None


def _coin_now() -> dict[str, float | None]:
    """Each coin's latest trade price."""
    from alpaca.data.historical import CryptoHistoricalDataClient
    from alpaca.data.requests import CryptoLatestTradeRequest
    trades = CryptoHistoricalDataClient().get_crypto_latest_trade(CryptoLatestTradeRequest(symbol_or_symbols=list(DRIVERS)))
    out = {}
    for coin in DRIVERS:
        t = trades.get(coin) if isinstance(trades, dict) else None
        out[coin] = float(t.price) if t is not None and getattr(t, "price", None) else None
    return out


def _daily(symbols: list[str], days: int, now_et: datetime) -> dict[str, pd.DataFrame]:
    """Daily bars by symbol, indexed by New York date, read straight from
    Alpaca (the client's 15-minute disk cache would hide today's open after
    the open and the official close after the close)."""
    from alpaca.data.enums import Adjustment, DataFeed
    from alpaca.data.requests import StockBarsRequest
    from alpaca.data.timeframe import TimeFrame
    from src.data.client import _get_data_client
    df = _get_data_client().get_stock_bars(StockBarsRequest(
        symbol_or_symbols=symbols, timeframe=TimeFrame.Day, start=now_et - timedelta(days=days),
        end=now_et - FEED_DELAY, adjustment=Adjustment.ALL, feed=DataFeed.SIP)).df
    out = {}
    if df is None or df.empty:
        return out
    for sym, g in df.groupby(level=0):
        d = g.droplevel(0)
        d.index = [pd.Timestamp(i).tz_convert(_et()).date() for i in d.index]
        out[str(sym)] = d[~pd.Index(d.index).duplicated(keep="last")]
    return out


def _last_closes(now_et: datetime, day: date) -> dict[str, float]:
    """Each stock's close on `day` (the last session), read fresh every
    CLOSES_CACHE_SECONDS: the fits are built once a day, and a close taken
    then would be the day's price at that hour. By date, so a partial bar
    for a later day never stands in for it."""
    hit = _cache["closes"]
    if hit is not None and hit[0] == day and time.time() - _cache["closes_at"] < CLOSES_CACHE_SECONDS:
        return hit[1]
    closes = {s: float(d.loc[day, "close"]) for s, d in _daily(SYMBOLS, 10, now_et).items() if day in d.index}
    _cache.update(closes=(day, closes), closes_at=time.time())
    return closes


def _live(last_close: datetime, now_et: datetime) -> dict[str, tuple[float | None, float | None]]:
    """{coin: (price at the last close, price now)}, kept LIVE_CACHE_SECONDS."""
    hit = _cache["live"]
    if hit is not None and hit[0] == last_close and time.time() - _cache["live_at"] < LIVE_CACHE_SECONDS:
        return hit[1]
    bars = _coin_bars(last_close - timedelta(hours=1), now_et)
    nows = _coin_now()
    out = {coin: (price_at(bars.get(coin), last_close), nows.get(coin)) for coin in DRIVERS}
    _cache.update(live=(last_close, out), live_at=time.time())
    return out


def _build(now_et: datetime) -> dict:
    """The fits and records for every stock (heavy: about a year of bars).
    Raises when nothing usable came back."""
    # ten days ahead too, for the next open
    sessions = _sessions((now_et - timedelta(days=HISTORY_DAYS)).date(), now_et.date() + timedelta(days=10))
    coins = _coin_bars(now_et - timedelta(days=HISTORY_DAYS), now_et)
    daily = _daily(SYMBOLS, HISTORY_DAYS, now_et)
    # only sessions whose open has passed, so today's gap is known before it counts
    done = [s for s in sessions if s[1] <= now_et]
    recent = {d for d, _, _ in done[-STALE_SESSIONS:]}
    out = {}
    for sym in SYMBOLS:
        bars = daily.get(sym)
        if bars is None or not len(bars) or not (set(bars.index) & recent):
            continue                                       # no bars, or they stopped
        coin = coins.get(DRIVER_OF[sym])
        n = nights(done, lambda t: price_at(coin, t), bars)    # n["btc"]: the stock's own coin
        # the fit for the next open uses every night so far; the record replays the last ones
        f = fit(n["btc"].to_numpy()[-FIT_SESSIONS:], n["gap"].to_numpy()[-FIT_SESSIONS:])
        if f is None:
            continue
        out[sym] = {"fit": f, "record": record(n), "last_night": (n.index[-1], float(n["btc"].iloc[-1]),
                                                                   float(n["gap"].iloc[-1])) if len(n) else None,
                    "fit_before_last": fit(n["btc"].to_numpy()[-FIT_SESSIONS - 1:-1], n["gap"].to_numpy()[-FIT_SESSIONS - 1:-1])}
    if not out:
        raise RuntimeError("no stock could be fitted (coin or daily bars missing)")
    keep_from = (now_et - timedelta(days=KEEP_SESSIONS_DAYS)).date()
    return {"stocks": out, "sessions": [s for s in sessions if s[0] >= keep_from], "symbols": list(SYMBOLS),
            "drivers": {coin: list(syms) for coin, syms in DRIVERS.items()}}


# ---------------------------------------------------------------- keeping a build

def _opens_since(sessions: list, since: datetime, now_et: datetime) -> list[datetime]:
    """Opens that came into the daily data after `since`, up to now."""
    return [o for _, o, _ in sessions if since < o + OPEN_DELAY <= now_et]


def _expires(built: dict, now_et: datetime) -> float:
    """When a build made now is to be made again (wall clock): soon while a
    stock's latest open is missing, within OPEN_RETRY_WINDOW of that open;
    otherwise after MAX_AGE_SECONDS. (An open coming into the data ends a
    build sooner: _fresh.)"""
    opened = [(d, o) for d, o, _ in built["sessions"] if o + OPEN_DELAY <= now_et]
    if opened:
        day, o = opened[-1]
        missing = any(not s["last_night"] or s["last_night"][0] != day for s in built["stocks"].values())
        if missing and now_et < o + OPEN_RETRY_WINDOW:
            return time.time() + OPEN_RETRY_SECONDS
    return time.time() + MAX_AGE_SECONDS


def _fresh(entry: dict, now_et: datetime) -> bool:
    """A build is good until the next open comes into the data, its expiry,
    or a change of the stocks or their coins."""
    built = entry["built"]
    return (time.time() < entry["expires"] and built.get("drivers") == DRIVERS       # the coins name every stock
            and not _opens_since(built["sessions"], entry["built_at"], now_et))


def _dump(entry: dict) -> str:
    built = entry["built"]
    return json.dumps({
        "v": 1, "built_at": entry["built_at"].isoformat(), "expires": entry["expires"],
        "symbols": built.get("symbols"), "drivers": built.get("drivers"),
        "sessions": [[d.isoformat(), o.isoformat(), c.isoformat()] for d, o, c in built["sessions"]],
        "stocks": {sym: {**s, "last_night": ([s["last_night"][0].isoformat(), s["last_night"][1], s["last_night"][2]]
                                             if s["last_night"] else None)}
                   for sym, s in built["stocks"].items()},
    }, separators=(",", ":"))


def _parse(raw) -> dict | None:
    """A saved build, or None when it is unreadable."""
    try:
        j = json.loads(raw)
        if not isinstance(j, dict) or j.get("v") != 1:
            return None
        et = _et()
        sessions = [(date.fromisoformat(d), datetime.fromisoformat(o).astimezone(et),
                     datetime.fromisoformat(c).astimezone(et)) for d, o, c in j["sessions"]]
        stocks = {}
        for sym, s in j["stocks"].items():
            fb = s.get("fit_before_last", "missing")
            if (not isinstance(s.get("fit"), dict) or any(k not in s["fit"] for k in FIT_KEYS)
                    or not isinstance(s.get("record"), dict) or fb == "missing"
                    or (fb is not None and (not isinstance(fb, dict) or "ratio" not in fb))):
                return None                                    # saved by code that kept other fields
            ln = s.get("last_night")
            stocks[sym] = {**s, "last_night": (date.fromisoformat(ln[0]), float(ln[1]), float(ln[2])) if ln else None}
        built_at = datetime.fromisoformat(j["built_at"]).astimezone(et)
        return {"built": {"stocks": stocks, "sessions": sessions, "symbols": j.get("symbols"), "drivers": j.get("drivers"),
                          "built_at": built_at.isoformat(timespec="minutes")},
                "built_at": built_at, "expires": float(j["expires"])}
    except Exception:
        return None


def _redis_call(fn):
    """fn(redis client), given up after REDIS_SECONDS (upstash_redis sets no
    HTTP timeout: a hung call is left to its own thread). None when Redis is
    not set up."""
    from src.data.redis_store import _get_redis
    r = _get_redis()
    if r is None:
        return None
    box: dict = {}

    def go():
        try:
            box["value"] = fn(r)
        except Exception as e:
            box["error"] = e

    worker = threading.Thread(target=go, name="btc-open-redis", daemon=True)
    worker.start()
    worker.join(REDIS_SECONDS)
    if worker.is_alive():
        raise TimeoutError(f"Redis took over {REDIS_SECONDS:.0f} s")
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _save(entry: dict) -> None:
    """Into Redis. Never called holding _lock: a slow write must not hold up builds."""
    try:
        _redis_call(lambda r: r.set(REDIS_KEY, _dump(entry), ex=SAVED_SECONDS))
    except Exception as e:
        logger.warning("Bitcoin open: could not save the build: %s", str(e)[:120])


def _load_saved() -> dict | None:
    """The build saved in Redis, read once after a restart. Requests arriving
    while it is read wait for that read; a failed read is tried again after
    LOAD_RETRY_SECONDS."""
    if _cache["loaded"] or time.time() - _cache["load_failed_at"] < LOAD_RETRY_SECONDS:
        return _cache["entry"]
    if not _load_lock.acquire(timeout=REDIS_SECONDS + 1):
        return _cache["entry"]
    try:
        if _cache["loaded"]:
            return _cache["entry"]
        try:
            raw = _redis_call(lambda r: r.get(REDIS_KEY))
        except Exception as e:
            _cache["load_failed_at"] = time.time()
            logger.warning("Bitcoin open: could not read the saved build: %s", str(e)[:120])
            return _cache["entry"]
        _cache["loaded"] = True
        entry = _parse(raw) if raw else None
        if entry is not None and _cache["entry"] is None:
            _cache["entry"] = entry
        return _cache["entry"]
    finally:
        _load_lock.release()


def _keep(built: dict, now_et: datetime) -> dict:
    """In memory (the caller saves it to Redis once _lock is released)."""
    built["built_at"] = now_et.isoformat(timespec="minutes")
    entry = {"built": built, "built_at": now_et, "expires": _expires(built, now_et)}
    _cache.update(entry=entry, failed_at=0.0)
    return entry


def _spawn(fn) -> None:
    threading.Thread(target=fn, name="btc-open-refresh", daemon=True).start()


def _build_if_room(now_et: datetime) -> dict | None:
    """_build, unless memory is short (checked once holding the heavy guard)."""
    from src import heavy
    return None if heavy.should_skip("bitcoin open estimate") else _build(now_et)


def _background_build(now_et: datetime) -> dict | None:
    """A new entry, or None when the build was put off or failed. Waits for
    the heavy guard up to its WAIT_LIMIT but never runs beside another step."""
    from src import heavy
    try:
        built = heavy.try_run("bitcoin open estimate", heavy.WAIT_LIMIT, _build_if_room, now_et)
    except heavy.Busy:
        built = None
    except Exception as e:
        _cache["failed_at"] = time.time()
        logger.warning("Bitcoin open: background build failed: %s", str(e)[:160])
        return None
    if built is None:                                      # another step all along, or no memory: later
        _cache["bg_retry_at"] = time.time() + BACKGROUND_RETRY_SECONDS
        return None
    return _keep(built, now_et)


def _rebuild_in_background(now_et: datetime) -> None:
    """Make a new build while the old one is answered; one at a time."""
    if not _lock.acquire(blocking=False):
        return

    def work():
        entry = None
        try:
            entry = _background_build(now_et)
        finally:
            _lock.release()
        if entry is not None:
            _save(entry)

    try:
        _spawn(work)
    except Exception as e:                 # e.g. "can't start new thread": do not keep the lock
        _lock.release()
        logger.warning("Bitcoin open: background build not started: %s", str(e)[:120])


def _fits(now_et: datetime) -> dict:
    """The current build. One in memory, or after a restart the one saved in
    Redis, is answered at once; when it is no longer fresh a new one is made
    in the background (not within FAILURE_BACKOFF_SECONDS of a failure). Only
    with no build at all does the request build, waiting up to
    USER_WAIT_SECONDS for another request's build and for the heavy-step
    guard: raises heavy.Busy, or the failure."""
    from src import heavy
    entry = _cache["entry"] or _load_saved()
    backing_off = time.time() - _cache["failed_at"] < FAILURE_BACKOFF_SECONDS
    if entry is not None:
        if not backing_off and time.time() >= _cache["bg_retry_at"] and not _fresh(entry, now_et):
            _rebuild_in_background(now_et)
        return entry["built"]
    if backing_off:
        raise RuntimeError("the last build failed moments ago")
    if not _lock.acquire(timeout=USER_WAIT_SECONDS):
        raise heavy.Busy("btc open")
    try:
        if _cache["entry"] is not None:                    # another request built it meanwhile
            return _cache["entry"]["built"]
        try:
            built = heavy.try_run("bitcoin open estimate", USER_WAIT_SECONDS, _build, now_et)
        except heavy.Busy:
            raise
        except Exception:
            _cache["failed_at"] = time.time()
            raise
        entry = _keep(built, now_et)
    finally:
        _lock.release()
    _save(entry)
    return entry["built"]


# ---------------------------------------------------------------- the view

def view(now: datetime | None = None) -> dict:
    """GET /btc-open. Before the open: each coin's move since the last close
    and each stock's estimated open from its own coin. During the session:
    what the coin said at 9:30 against the actual open. Never raises. "btc"
    repeats coins[BTC] for app builds from before ether."""
    from src import heavy
    now_et = (now or datetime.now(tz=_et())).astimezone(_et())
    try:
        built = _fits(now_et)
    except heavy.Busy:
        return {"ok": False, "retry": True, "note": "The server is busy with a scan; try again in a minute", "stocks": []}
    except Exception as e:
        logger.warning("Bitcoin open: build failed: %s", str(e)[:160])
        return {"ok": False, "retry": True, "note": "Coin or stock prices could not be read right now", "stocks": []}
    sessions = built["sessions"]
    last = next(((d, c) for d, _, c in reversed(sessions) if c <= now_et), None)
    if last is None:
        return {"ok": False, "retry": True, "note": "No session close found", "stocks": []}
    last_day, last_close = last
    nxt = next(((d, o) for d, o, _ in sessions if o > last_close), None)
    in_session = nxt is None or now_et >= nxt[1]          # today's open has happened (or no later session known)
    live: dict = {}
    closes: dict[str, float] = {}
    if not in_session:
        try:
            live = _live(last_close, now_et)
        except Exception as e:
            logger.warning("Bitcoin open: live price failed: %s", str(e)[:120])
        try:
            closes = _last_closes(now_et, last_day)
        except Exception as e:
            logger.warning("Bitcoin open: closes failed: %s", str(e)[:120])
    coins_out, moves = {}, {}
    for coin in DRIVERS:
        then, price = live.get(coin, (None, None))
        moves[coin] = (price / then - 1) * 100 if then and price else None
        coins_out[coin] = {"name": COIN_NAMES.get(coin, coin), "at_close": None if then is None else round(then, 2),
                           "now": None if price is None else round(price, 2),
                           "move_pct": None if moves[coin] is None else round(moves[coin], 2)}
    rows = []
    for sym in SYMBOLS:                                    # a saved build may have other stocks
        s = built["stocks"].get(sym)
        if s is None:
            continue
        f = s["fit"]
        coin = DRIVER_OF[sym]
        move = moves.get(coin)
        row = {"symbol": sym, "driver": coin, "driver_name": COIN_NAMES.get(coin, coin), "ratio": f["ratio"],
               "typical_miss": f["typical_miss"], "range_miss": f["range_miss"], "corr": f["corr"],
               "big_same_pct": f["big_same_pct"], "big_n": f["big_n"], "record": s["record"]}
        if in_session:
            ln = s["last_night"]
            fb = s["fit_before_last"]
            if ln and fb and ln[0] == now_et.date():           # today's open is in the data (from about 9:50)
                said = fb["ratio"] * ln[1]
                row["today"] = {"date": str(ln[0]), "coin_pct": round(ln[1], 2), "btc_pct": round(ln[1], 2),
                                "said_gap_pct": round(said, 2), "actual_gap_pct": round(ln[2], 2),
                                "miss": round(ln[2] - said, 2)}
        elif move is not None and closes.get(sym):
            row["last_close"] = round(closes[sym], price_digits(closes[sym]))
            row.update(estimate(f, move, closes[sym]))
        rows.append(row)
    return {
        "ok": True, "phase": "session" if in_session else "before_open",
        "last_close_at": last_close.isoformat(timespec="minutes"),
        "next_open_at": nxt[1].isoformat(timespec="minutes") if nxt else None,
        # the delayed daily close becomes the official one about 20 minutes after the close
        "closes_final": in_session or now_et >= last_close + CLOSE_SETTLES,
        "built_at": built.get("built_at"),                 # when the fits and records were made
        "coins": coins_out,
        "btc": {k: v for k, v in coins_out[BTC].items() if k != "name"},
        "stocks": rows,
        "note": ("Each stock's open from its coin's move since the last close, at its own ratio over the last "
                 f"{FIT_SESSIONS} sessions; the range is as wide as nine of its misses in ten. The record replays the "
                 f"last {RECORD_SESSIONS} sessions, each from the sessions before it, and counts how often the open "
                 "fell inside that morning's range. Past behaviour, not a forecast."),
    }
