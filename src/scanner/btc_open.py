"""Bitcoin points to the open: the crypto miners' opening gaps from bitcoin's
move since the last close.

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
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import date, datetime, timedelta, time as dtime

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

SYMBOLS = ["CLSK", "MARA", "RIOT", "IREN", "CIFR", "WULF", "HUT", "CORZ", "BTDR"]
FIT_SESSIONS = 250
MIN_FIT = 120                  # sessions a fit needs
RECORD_SESSIONS = 60
BIG_MOVE = 2.0                 # % bitcoin moved overnight: the "same direction" test
RECORD_MOVE = 1.0              # the record's direction test (60 sessions have few 2% nights)
RANGE_QUANTILE = 0.9           # the range holds this share of a fit's own misses (about 8 in 10 opens out of sample)
HISTORY_DAYS = 480             # calendar days of history: FIT_SESSIONS + RECORD_SESSIONS sessions and some
STALE_SESSIONS = 5             # a stock whose last daily bar is older than this many sessions is left out
OPEN_IN_DATA = dtime(9, 50)    # the delayed daily bar has today's open by then
FIT_CACHE_SECONDS = 6 * 3600
OPEN_RETRY_SECONDS = 300       # a build after OPEN_IN_DATA missing a stock's open is tried again this soon,
OPEN_RETRY_UNTIL = dtime(10, 30)   # until then (about 8 builds at most; a halted stock stays without one)
FAILURE_BACKOFF_SECONDS = 120  # after a failed build, requests wait this long before another
CLOSES_CACHE_SECONDS = 300
# the closes are read up to FEED_DELAY ago and kept CLOSES_CACHE_SECONDS: final once both have passed
CLOSE_SETTLES = timedelta(minutes=22)
LIVE_CACHE_SECONDS = 30
USER_WAIT_SECONDS = 20
FEED_DELAY = timedelta(minutes=16)      # the free plan's consolidated feed ends 15 minutes ago
BTC = "BTC/USD"

_lock = threading.Lock()
_cache: dict = {"fits": None, "expires": 0.0, "stage": None, "failed_at": 0.0,
                "closes": None, "closes_at": 0.0, "live": None, "live_at": 0.0}


def _et():
    from zoneinfo import ZoneInfo
    return ZoneInfo("America/New_York")


# ---------------------------------------------------------------- the maths

def fit(btc_moves: np.ndarray, gaps: np.ndarray) -> dict | None:
    """{"ratio", "typical_miss", "range_miss", "corr", "big_n", "big_same_pct",
    "n"} from paired overnight moves (bitcoin, the stock's gap), in percent.
    Pure."""
    x, y = np.asarray(btc_moves, dtype=float), np.asarray(gaps, dtype=float)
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


def estimate(f: dict, btc_move: float, last_close: float) -> dict:
    """The estimated gap and open, and the range (plus or minus range_miss)."""
    gap = f["ratio"] * btc_move
    miss = f["range_miss"]
    return {"gap_pct": round(gap, 2), "open": round(last_close * (1 + gap / 100), 2),
            "low": round(last_close * (1 + (gap - miss) / 100), 2),
            "high": round(last_close * (1 + (gap + miss) / 100), 2)}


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


def _btc_bars(start: datetime, end: datetime) -> pd.DataFrame:
    """Bitcoin's half-hour bars (open, close), New York time."""
    from alpaca.data.historical import CryptoHistoricalDataClient
    from alpaca.data.requests import CryptoBarsRequest
    from alpaca.data.timeframe import TimeFrame, TimeFrameUnit
    df = CryptoHistoricalDataClient().get_crypto_bars(CryptoBarsRequest(
        symbol_or_symbols=BTC, timeframe=TimeFrame(30, TimeFrameUnit.Minute), start=start, end=end)).df
    if df is None or df.empty:
        return pd.DataFrame(columns=["open", "close"], dtype=float)
    out = df.xs(BTC)[["open", "close"]].astype(float)
    out.index = out.index.tz_convert(_et())
    return out.sort_index()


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


def _btc_now() -> float | None:
    from alpaca.data.historical import CryptoHistoricalDataClient
    from alpaca.data.requests import CryptoLatestTradeRequest
    trade = CryptoHistoricalDataClient().get_crypto_latest_trade(CryptoLatestTradeRequest(symbol_or_symbols=BTC))
    t = trade.get(BTC) if isinstance(trade, dict) else None
    return float(t.price) if t is not None and getattr(t, "price", None) else None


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


def _live_btc(last_close: datetime, now_et: datetime) -> tuple[float | None, float | None]:
    """(bitcoin at the last close, bitcoin now), kept LIVE_CACHE_SECONDS."""
    hit = _cache["live"]
    if hit is not None and hit[0] == last_close and time.time() - _cache["live_at"] < LIVE_CACHE_SECONDS:
        return hit[1], hit[2]
    then = price_at(_btc_bars(last_close - timedelta(hours=1), now_et), last_close)
    now = _btc_now()
    _cache.update(live=(last_close, then, now), live_at=time.time())
    return then, now


def _build(now_et: datetime) -> dict:
    """The fits and records for every stock (heavy: about a year of bars).
    Raises when nothing usable came back."""
    # ten days ahead too, for the next open
    sessions = _sessions((now_et - timedelta(days=HISTORY_DAYS)).date(), now_et.date() + timedelta(days=10))
    btc = _btc_bars(now_et - timedelta(days=HISTORY_DAYS), now_et)
    daily = _daily(SYMBOLS, HISTORY_DAYS, now_et)
    # only sessions whose open has passed, so today's gap is known before it counts
    done = [s for s in sessions if s[1] <= now_et]
    recent = {d for d, _, _ in done[-STALE_SESSIONS:]}
    out = {}
    for sym in SYMBOLS:
        bars = daily.get(sym)
        if bars is None or not len(bars) or not (set(bars.index) & recent):
            continue                                       # no bars, or they stopped
        n = nights(done, lambda t: price_at(btc, t), bars)
        # the fit for the next open uses every night so far; the record replays the last ones
        f = fit(n["btc"].to_numpy()[-FIT_SESSIONS:], n["gap"].to_numpy()[-FIT_SESSIONS:])
        if f is None:
            continue
        out[sym] = {"fit": f, "record": record(n), "last_night": (n.index[-1], float(n["btc"].iloc[-1]),
                                                                   float(n["gap"].iloc[-1])) if len(n) else None,
                    "fit_before_last": fit(n["btc"].to_numpy()[-FIT_SESSIONS - 1:-1], n["gap"].to_numpy()[-FIT_SESSIONS - 1:-1])}
    if not out:
        raise RuntimeError("no stock could be fitted (bitcoin or daily bars missing)")
    return {"stocks": out, "sessions": sessions}


def _stage(now_et: datetime) -> tuple[date, bool]:
    """(today, today's open should be in the data): on a trading day, from
    OPEN_IN_DATA; never on a weekend or holiday."""
    trading = now_et.weekday() < 5
    try:
        from src.scanner import overnight_picks
        trading = overnight_picks.session_info(now_et.date())["trading"]
    except Exception:
        pass
    return now_et.date(), bool(trading and now_et.time() >= OPEN_IN_DATA)


def _fits(now_et: datetime) -> dict:
    """The day's fits, built once a day and again once today's open is in the
    data, under the heavy-step guard. A build after OPEN_IN_DATA missing any
    stock's open today is kept only OPEN_RETRY_SECONDS, until OPEN_RETRY_UNTIL
    (after that, for the day: a stock halted at the open does not set off a
    build every five minutes all session). When a build
    cannot run (another holds the guard, it fails, or one failed under
    FAILURE_BACKOFF_SECONDS ago), the day's earlier build is served if there
    is one; without one, raises heavy.Busy or the failure."""
    from src import heavy

    def fresh() -> bool:
        return _cache["fits"] is not None and _cache["stage"] == stage and time.time() < _cache["expires"]

    stage = _stage(now_et)
    if fresh():
        return _cache["fits"]
    earlier = _cache["fits"] if _cache["stage"] and _cache["stage"][0] == stage[0] else None
    if time.time() - _cache["failed_at"] < FAILURE_BACKOFF_SECONDS:
        if earlier is not None:
            return earlier
        raise RuntimeError("the last build failed moments ago")
    # with something to show, nobody waits while another request builds
    if not _lock.acquire(timeout=0 if earlier is not None else USER_WAIT_SECONDS):
        if earlier is not None:
            return earlier
        raise heavy.Busy("btc open")
    try:
        if fresh():
            return _cache["fits"]
        try:
            built = heavy.try_run("bitcoin open estimate", USER_WAIT_SECONDS, _build, now_et)
        except heavy.Busy:
            if earlier is not None:
                return earlier
            raise
        except Exception:
            _cache["failed_at"] = time.time()
            if earlier is not None:
                return earlier
            raise
        all_in = all(s["last_night"] and s["last_night"][0] == stage[0] for s in built["stocks"].values())
        retry = stage[1] and not all_in and now_et.time() < OPEN_RETRY_UNTIL
        keep = OPEN_RETRY_SECONDS if retry else FIT_CACHE_SECONDS
        _cache.update(fits=built, stage=stage, expires=time.time() + keep, failed_at=0.0)
        return built
    finally:
        _lock.release()


# ---------------------------------------------------------------- the view

def view(now: datetime | None = None) -> dict:
    """GET /btc-open. Before the open: bitcoin's move since the last close and
    each stock's estimated open. During the session: what bitcoin said at
    9:30 against the actual open. Never raises."""
    from src import heavy
    now_et = (now or datetime.now(tz=_et())).astimezone(_et())
    try:
        built = _fits(now_et)
    except heavy.Busy:
        return {"ok": False, "retry": True, "note": "The server is busy with a scan; try again in a minute", "stocks": []}
    except Exception as e:
        logger.warning("Bitcoin open: build failed: %s", str(e)[:160])
        return {"ok": False, "retry": True, "note": "Bitcoin or the miners' prices could not be read right now", "stocks": []}
    sessions = built["sessions"]
    last = next(((d, c) for d, _, c in reversed(sessions) if c <= now_et), None)
    if last is None:
        return {"ok": False, "retry": True, "note": "No session close found", "stocks": []}
    last_day, last_close = last
    nxt = next(((d, o) for d, o, _ in sessions if o > last_close), None)
    in_session = nxt is None or now_et >= nxt[1]          # today's open has happened (or no later session known)
    btc_then = btc_now = None
    closes: dict[str, float] = {}
    if not in_session:
        try:
            btc_then, btc_now = _live_btc(last_close, now_et)
        except Exception as e:
            logger.warning("Bitcoin open: live price failed: %s", str(e)[:120])
        try:
            closes = _last_closes(now_et, last_day)
        except Exception as e:
            logger.warning("Bitcoin open: closes failed: %s", str(e)[:120])
    btc_move = (btc_now / btc_then - 1) * 100 if btc_then and btc_now else None
    rows = []
    for sym, s in built["stocks"].items():
        f = s["fit"]
        row = {"symbol": sym, "ratio": f["ratio"], "typical_miss": f["typical_miss"], "range_miss": f["range_miss"],
               "corr": f["corr"], "big_same_pct": f["big_same_pct"], "big_n": f["big_n"], "record": s["record"]}
        if in_session:
            ln = s["last_night"]
            fb = s["fit_before_last"]
            if ln and fb and ln[0] == now_et.date():           # today's open is in the data (from about 9:50)
                said = fb["ratio"] * ln[1]
                row["today"] = {"date": str(ln[0]), "btc_pct": round(ln[1], 2), "said_gap_pct": round(said, 2),
                                "actual_gap_pct": round(ln[2], 2), "miss": round(ln[2] - said, 2)}
        elif btc_move is not None and closes.get(sym):
            row["last_close"] = round(closes[sym], 2)
            row.update(estimate(f, btc_move, closes[sym]))
        rows.append(row)
    rows.sort(key=lambda r: SYMBOLS.index(r["symbol"]))
    return {
        "ok": True, "phase": "session" if in_session else "before_open",
        "last_close_at": last_close.isoformat(timespec="minutes"),
        "next_open_at": nxt[1].isoformat(timespec="minutes") if nxt else None,
        # the delayed daily close becomes the official one about 20 minutes after the close
        "closes_final": in_session or now_et >= last_close + CLOSE_SETTLES,
        "btc": {"at_close": None if btc_then is None else round(btc_then, 2),
                "now": None if btc_now is None else round(btc_now, 2),
                "move_pct": None if btc_move is None else round(btc_move, 2)},
        "stocks": rows,
        "note": ("Each miner's open from bitcoin's move since the last close, at its own ratio over the last "
                 f"{FIT_SESSIONS} sessions; the range is as wide as nine of its misses in ten. The record replays the "
                 f"last {RECORD_SESSIONS} sessions, each from the sessions before it, and counts how often the open "
                 "fell inside that morning's range. Past behaviour, not a forecast."),
    }
