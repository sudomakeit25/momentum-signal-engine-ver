"""Crypto points to the open: crypto stocks' opening gaps from their coin's
move since the last close (bitcoin for the miners, MSTR, COIN, HOOD, BTBT and
GLXY; ether for the ether holders BMNR and SBET), from the chip stocks' move
since then and, on the morning itself, from the stock's own pre-market price.

Bitcoin trades around the clock and the miners do not, so from one close to
the next open a miner's gap follows bitcoin's move over the same hours.
CLSK, 2022 to 2026, in each half: correlation 0.76 and 0.77, a gap of about
1.0 to 1.1 times bitcoin's move, the same direction 92% and 96% of the time
when bitcoin moved 2% or more, a typical miss of about 1.1 to 1.3 points.

The chip stocks: through 2026 the miners turned into AI data-centre
companies and came to follow the chip stocks more than bitcoin (CLSK's day
per 1% of bitcoin fell from 1.14% to 0.40% over the year, per 1% of the chip
ETF it rose from 0.60% to 1.10%). On 2026-12-22 bitcoin was up 2% at 4:30
(1.3% by the open) while the chip ETF gapped down 4.5% on an export bill:
the estimate said CLSK +2.4% and it opened -2.7%. So each stock is fitted to two things at once,
its coin's overnight move and the chip ETF's (CHIP) own opening gap, and
before the open the chip ETF's move is its latest trade outside the session
against its close (after hours, overnight and pre-market, on the
consolidated feed the free plan serves 15 minutes late). Replayed for all 16
stocks over the 206 sessions from 2026-03, each morning fitted only on the
sessions before it, the typical miss fell from 1.22 to 0.95 points at 9:00
and from 1.50 to 1.26 at 4:30, in both halves of the days (t 4.0 and 6.0 at
9:00). Twelve stocks gained. MSTR, COIN, BMNR and SBET did not (chip ratios
of 0.03 to 0.2; COIN's later half was slightly worse with them): they are
fitted the same way, since choosing per stock from its last 60 sessions came
out no better than always using both (1.360 against 1.362 points).
While the chip ETF's move is not known (it has not traded since the close,
or its price could not be read) the estimate is the coin alone at the
coin-alone ratio ("coin_ratio", with its own wider range): the coin's share
of the two-way fit alone would say about half as much (it missed by 1.34
points at 9:00 against 1.22).

The stock's own price: from OWN_FROM on the morning of the open, a stock
that traded within OWN_FRESH is estimated from that trade instead, which by
then carries the coin, the chips and everything else. Typical miss, with the
trades 15 minutes late as the app has them: 0.92 points at 8:00, 0.67 at
9:00 and 0.59 at 9:25, against 1.11, 0.96 and 0.96 for the fit: better on
73%, 77% and 88% of the days and in both halves (per-day t 7.2, 9.2 and
12.2). At 7:00 it was 1.08 against 1.19 and better on 63% of the days, but
short of the rule in one half (t 2.7 and 3.7), and at 6:00 better on 55%:
the fit stays until 8:00. (On 2026-12-23 at 7:03 the fit missed the 16
opens by 0.69 points and the own prices, up to 44 minutes old, by 1.05.)
Half the price and half the fit was worse than the price alone.

For each stock, from its FIT_SESSIONS sessions before the day (250 until
2026-12-23; with the ratios moving through the year 120 missed slightly
less, 0.955 against 0.987 points at 9:00, and 60 sessions 0.969):
- "ratio" and "chip_ratio": its gap as a multiple of its coin's overnight
  move plus a multiple of the chip ETF's gap (least squares through zero;
  the coin alone, chip_ratio 0, when the chip ETF's bars are missing);
- "typical_miss": the median size of that fit's misses, in points, and
  "range_miss", the size nine in ten of them stayed within;
- how often the gap went the estimate's way when it called BIG_MOVE% or more.
The estimate is the coin's move from the last close (the exchange calendar's,
13:00 on an early close) to now times the ratio, plus the chip ETF's move
times the chip ratio. The range is plus or minus range_miss, widened for the
hours left to the open (widened()): the fit's misses are measured at 9:30
and an estimate made earlier misses by more. Unwidened it held 63% of the
opens at 8 PM and 86% at 9 AM; widened, 84% to 88% at every hour from 8 PM
to 9 AM, in both halves. An estimate from the stock's own price has its own
range, from the hours between that trade and the open (own_range(): 88% to
90% of the opens from 6:00 to 9:25 with the trades 15 minutes late). Once
the session is open, the stock's actual gap is set against what the fit
said at 9:30.

The space stocks (the page's second section, GROUP_OF) have no coin: their
driver is the market, the Nasdaq 100 ETF (MARKET), read the way the chip ETF
is: its own opening gap in the fit, and before the open its latest trade
outside the session against its close. No chip ETF for them. Two replays
over the same 206 sessions.
As the app runs it (16 stocks, fits on 120 sessions, the feed 16 minutes
late): typical miss 1.48 points with no estimate at all; from QQQ 1.36 at
8 PM, 1.09 at 4:30, 0.96 at 8:00 and 0.90 at 9:00. On the stocks that had
traded in the hour, their own last trade missed by 0.97 at 8:00 and 0.76 at
9:00 against the fit's 1.03 and 0.95 on the same stocks and days: better in
both halves from 8:00 (per-day t 5.3 and 9.2) and not at 7:00 (2.8 and 2.6
in the halves), as for the crypto stocks. Their fits' own misses hold nearly
as many opens early as late, so their range widens less (WIDEN_PER_HOUR:
86% to 90% of the opens inside at every hour from 8 PM to 9:25).
The search for a driver (the 13 most traded, fits on 60 sessions, live
prices): QQQ against no estimate, per-day t 6.5 to 7.6 from 4:30, in both
halves. SpaceX (SPCX, listed 2026-06) is not their driver: alone it missed
by more than QQQ (1.06 against 0.73 at 9:00 since it listed) and added
nothing to it. The sector's leaders together (SPCX, RKLB, ASTS) added a
little to QQQ (0.86 to 0.76 at 9:00) but short of the rule (t 2.8 in each
half), and the small caps' ETF (IWM) missed by more than QQQ (1.09 against
0.86).

The record replays the last RECORD_SESSIONS sessions, each estimated from a
fit on the sessions before it only (what the estimate would have said at
9:30 that morning), against the actual open, and how often the open fell
inside that morning's unwidened range. A stock whose daily bars stopped
(BITF's in April 2026) is left out.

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
import math
import threading
import time
from datetime import date, datetime, time as dtime, timedelta, timezone

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

BTC, ETH = "BTC/USD", "ETH/USD"
MARKET = "QQQ"                 # the Nasdaq 100 ETF: the space stocks' driver
COINS = (BTC, ETH)             # drivers on the crypto feed, around the clock; any other driver is an ETF
DRIVERS = {                    # each stock's driver (its coin, or the market), in the order shown
    BTC: ["CLSK", "MSTR", "COIN", "MARA", "RIOT", "HUT", "IREN", "CIFR", "WULF", "CORZ", "BTDR", "BTBT", "GLXY", "HOOD"],
    ETH: ["BMNR", "SBET"],
    MARKET: ["SPCX", "RKLB", "ASTS", "VSAT", "PL", "KRMN", "LUNR", "RDW", "GSAT", "FLY", "VOYG", "MDA", "BKSY", "SATL",
             "YSS", "SPCE"],
}
SYMBOLS = [s for syms in DRIVERS.values() for s in syms]
DRIVER_OF = {s: coin for coin, syms in DRIVERS.items() for s in syms}
COIN_NAMES = {BTC: "bitcoin", ETH: "ether", MARKET: "the Nasdaq 100"}       # every driver's name
GROUP_OF = {BTC: "crypto", ETH: "crypto", MARKET: "space"}                  # the page's section for a driver's stocks
CHIP = "SMH"                   # the chip ETF the coins' stocks are fitted to beside their coin
CHIP_NAME = "chip stocks"
CHIP_FOR = (BTC, ETH)          # the drivers whose stocks are also fitted to the chip ETF (not the market's)
FIT_SESSIONS = 120
MIN_FIT = 60                   # sessions a fit needs
RECORD_SESSIONS = 60
BIG_MOVE = 2.0                 # % gap the estimate called: the "same direction" test
RECORD_MOVE = 1.0              # the record's direction test (60 sessions have few 2% calls)
RANGE_QUANTILE = 0.9           # the range holds this share of a fit's own misses, measured at 9:30
RANGE_WIDEN_PER_HOUR = 0.12    # the range's variance grows by this share of itself for each hour left to the open
WIDEN_PER_HOUR = {MARKET: 0.02}         # by driver, where it is not RANGE_WIDEN_PER_HOUR
OWN_FROM = dtime(8, 0)         # from then on the morning of the open, a stock's own price is its estimate
OWN_FRESH = timedelta(minutes=60)       # when it traded this recently
OWN_RANGE = (0.30, 0.30)       # that estimate's range: range_miss x sqrt(a + b x hours to the open)
OWN_SANITY = 35.0              # % from the close: a price beyond it is a split or a bad print, not used
CHIP_SANITY = 15.0             # the same for the chip ETF's move, and a market ETF's
HISTORY_DAYS = 300             # calendar days of history: FIT_SESSIONS + RECORD_SESSIONS sessions and some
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
EXT_CACHE_SECONDS = 60         # the latest trades outside the session are read this often (they are 15 minutes old)
USER_WAIT_SECONDS = 20
FEED_DELAY = timedelta(minutes=16)      # the free plan's consolidated feed ends 15 minutes ago

_lock = threading.Lock()
_load_lock = threading.Lock()
_cache: dict = {"entry": None, "loaded": False, "load_failed_at": 0.0, "failed_at": 0.0, "bg_retry_at": 0.0,
                "closes": None, "closes_at": 0.0, "live": None, "live_at": 0.0}


def _et():
    from zoneinfo import ZoneInfo
    return ZoneInfo("America/New_York")


def _coins() -> list[str]:
    """The drivers that are coins (read from the crypto feed)."""
    return [d for d in DRIVERS if d in COINS]


def _etf_drivers() -> list[str]:
    """The drivers that are ETFs (read like stocks: daily bars and latest trades)."""
    return [d for d in DRIVERS if d not in COINS]


def _other_symbols() -> list[str]:
    """What is read beside the stocks: the chip ETF and the ETF drivers."""
    return [CHIP] + [d for d in _etf_drivers() if d != CHIP]


# ---------------------------------------------------------------- the maths

def fit(coin_moves: np.ndarray, gaps: np.ndarray, chip_moves: np.ndarray | None = None) -> dict | None:
    """{"ratio", "chip_ratio", "typical_miss", "range_miss", "corr", "big_n",
    "big_same_pct", "n"} from paired overnight moves in percent: the stock's
    coin, the stock's gap and, when given, the chip ETF's gap. Least squares
    through zero on the coin and the chips together; on the coin alone
    (chip_ratio 0) without chip moves for MIN_FIT of the nights, or when the
    two cannot be told apart. "coin_ratio" and "coin_range_miss" are the
    coin alone on the same nights, for when the chips' move is not known.
    "big" and "corr" are about the estimate on the nights it was fitted on:
    those it called BIG_MOVE% or more, and how it ran with the gap. Pure."""
    x, y = np.asarray(coin_moves, dtype=float), np.asarray(gaps, dtype=float)
    c = None if chip_moves is None else np.asarray(chip_moves, dtype=float)
    ok = np.isfinite(x) & np.isfinite(y)
    if c is not None:
        with_chips = ok & np.isfinite(c)
        if with_chips.sum() >= MIN_FIT:
            ok = with_chips
        else:
            c = None                                       # the chip ETF's bars missing: the coin alone
    x, y = x[ok], y[ok]
    if len(x) < MIN_FIT or not np.any(x):
        return None
    coin_ratio = float(np.sum(x * y) / np.sum(x * x))
    coin_miss = np.abs(y - coin_ratio * x)
    ratio, chip_ratio, est = coin_ratio, 0.0, coin_ratio * x
    if c is not None:
        both = np.column_stack([x, c[ok]])
        if np.linalg.matrix_rank(both) == 2:
            (ratio, chip_ratio), *_ = np.linalg.lstsq(both, y, rcond=None)
            ratio, chip_ratio = float(ratio), float(chip_ratio)
            est = both @ np.array([ratio, chip_ratio])
    miss = np.abs(y - est)
    big = np.abs(est) >= BIG_MOVE
    corr = float(np.corrcoef(est, y)[0, 1]) if np.std(est) > 0 and np.std(y) > 0 else None
    return {"ratio": round(ratio, 3), "chip_ratio": round(chip_ratio, 3),
            "coin_ratio": round(coin_ratio, 3),
            "coin_range_miss": round(float(np.quantile(coin_miss, RANGE_QUANTILE)), 2),
            "typical_miss": round(float(np.median(miss)), 2),
            "range_miss": round(float(np.quantile(miss, RANGE_QUANTILE)), 2),
            "corr": None if corr is None else round(corr, 2), "n": int(len(x)),
            "big_n": int(big.sum()),
            "big_same_pct": round(float((np.sign(est[big]) == np.sign(y[big])).mean() * 100), 0) if big.any() else None}


def price_digits(price: float) -> int:
    """Cents, or four places under $1 (a cent is 2% of a $0.50 stock)."""
    return 4 if price < 1 else 2


def widened(range_miss: float, hours: float, per_hour: float = RANGE_WIDEN_PER_HOUR) -> float:
    """The fit's range for an estimate made `hours` before the open: its
    misses are measured at 9:30, and the coin and the chips keep moving
    until then (`per_hour`: WIDEN_PER_HOUR for the driver)."""
    return range_miss * math.sqrt(1 + per_hour * max(hours, 0.0))


def own_range(range_miss: float, hours: float) -> float:
    """The range of an estimate from the stock's own price, `hours` before
    the open, as a share of the fit's range_miss."""
    return range_miss * math.sqrt(OWN_RANGE[0] + OWN_RANGE[1] * max(hours, 0.0))


def chips_known(chip_move: float | None) -> bool:
    return chip_move is not None and math.isfinite(chip_move)


def said(f: dict, coin_move: float, chip_move: float | None) -> float:
    """What a fit says for a night: the coin's part plus the chips'. With the
    chip ETF's move not known, the coin alone at the coin-alone ratio (the
    coin's share of the two-way fit would say about half as much)."""
    if not chips_known(chip_move):
        return f.get("coin_ratio", f["ratio"]) * coin_move
    return f["ratio"] * coin_move + f.get("chip_ratio", 0.0) * chip_move


def base_range(f: dict, chip_move: float | None) -> float:
    """The fit's nine-in-ten miss at 9:30: the coin's alone when the chips'
    move is not known."""
    return f["range_miss"] if chips_known(chip_move) else f.get("coin_range_miss", f["range_miss"])


def estimate(f: dict, coin_move: float, last_close: float, chip_move: float | None = None,
             band: float | None = None) -> dict:
    """The estimated gap and open from the coin's move and the chip ETF's
    (said()), and the range: plus or minus `band` (the fit's own at 9:30 when
    not given)."""
    gap = said(f, coin_move, chip_move)
    miss = base_range(f, chip_move) if band is None else band
    digits = price_digits(last_close)
    return {"gap_pct": round(gap, 2), "open": round(last_close * (1 + gap / 100), digits),
            "low": round(last_close * (1 + (gap - miss) / 100), digits),
            "high": round(last_close * (1 + (gap + miss) / 100), digits)}


def estimate_from_price(price: float, last_close: float, band: float) -> dict:
    """The same from the stock's own price outside the session: that price as
    the open, and plus or minus `band` points around its gap."""
    gap = (price / last_close - 1) * 100
    digits = price_digits(last_close)
    return {"gap_pct": round(gap, 2), "open": round(price, digits),
            "low": round(last_close * (1 + (gap - band) / 100), digits),
            "high": round(last_close * (1 + (gap + band) / 100), digits)}


def _gap(bars: pd.DataFrame | None, pday: date, day: date) -> float:
    """The open on `day` against the close on `pday`, in percent; nan without both."""
    if bars is None or pday not in bars.index or day not in bars.index:
        return float("nan")
    prev_close, today_open = float(bars.loc[pday, "close"]), float(bars.loc[day, "open"])
    if not (prev_close > 0 and today_open > 0):
        return float("nan")
    return (today_open / prev_close - 1) * 100


def nights(sessions: list[tuple[date, datetime, datetime]], btc_at, stock: pd.DataFrame,
           chip: pd.DataFrame | None = None, driver: pd.DataFrame | None = None) -> pd.DataFrame:
    """One row per session after the first: the driver's move from the
    previous session's close to this one's open ("btc"), the stock's gap and
    the chip ETF's own gap ("chip", nan when its bars are not given or lack
    the night), in percent. `sessions` is [(day, open time, close time)];
    `btc_at(t)` a coin's price at t or None; `stock` and `chip` daily bars
    indexed by date. For a driver that is an ETF, its daily bars are given as
    `driver` instead of `btc_at`: its move is then its own gap, and a night
    it has no bar for is left out."""
    rows = []
    for (pday, _, pclose), (day, dopen, _) in zip(sessions[:-1], sessions[1:]):
        if pday not in stock.index or day not in stock.index:
            continue
        if driver is not None:
            move = _gap(driver, pday, day)
            if not math.isfinite(move):
                continue
        else:
            b0, b1 = btc_at(pclose), btc_at(dopen)
            if not b0 or not b1:
                continue
            move = (b1 / b0 - 1) * 100
        prev_close, today_open = float(stock.loc[pday, "close"]), float(stock.loc[day, "open"])
        if prev_close <= 0:
            continue
        rows.append({"date": day, "btc": move, "gap": (today_open / prev_close - 1) * 100,
                     "chip": _gap(chip, pday, day)})
    return pd.DataFrame(rows, columns=["date", "btc", "gap", "chip"]).set_index("date")


def record(n: pd.DataFrame, sessions: int = RECORD_SESSIONS) -> dict:
    """Each of the last `sessions` rows estimated from a fit on the rows
    before it only (the coin and, with a "chip" column, the chip ETF),
    against the actual gap: the median miss, how often the gap went the
    estimate's way when it called RECORD_MOVE% or more, and how often it
    fell inside that morning's range. Pure."""
    chips = n["chip"].to_numpy() if "chip" in n.columns else None
    out = []
    for i in range(max(0, len(n) - sessions), len(n)):
        lo = max(0, i - FIT_SESSIONS)
        f = fit(n["btc"].iloc[lo:i].to_numpy(), n["gap"].iloc[lo:i].to_numpy(), None if chips is None else chips[lo:i])
        if f is None:
            continue
        est = said(f, float(n["btc"].iloc[i]), None if chips is None else float(chips[i]))
        out.append({"est": est, "gap": float(n["gap"].iloc[i]), "band": f["range_miss"]})
    if not out:
        return {"days": 0}
    r = pd.DataFrame(out)
    miss = (r["gap"] - r["est"]).abs()
    moved = r[r["est"].abs() >= RECORD_MOVE]
    return {"days": int(len(r)), "median_miss": round(float(miss.median()), 2),
            "inside_pct": round(float((miss <= r["band"]).mean() * 100), 0),
            "moved_days": int(len(moved)),
            "same_direction_pct": (round(float((np.sign(moved["gap"]) == np.sign(moved["est"])).mean() * 100), 0)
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
    coins = _coins()                                       # the market is not on the crypto feed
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
    trades = CryptoHistoricalDataClient().get_crypto_latest_trade(CryptoLatestTradeRequest(symbol_or_symbols=_coins()))
    out = {}
    for coin in _coins():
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
    closes = {s: float(d.loc[day, "close"]) for s, d in _daily(SYMBOLS + _other_symbols(), 10, now_et).items()
              if day in d.index}
    _cache.update(closes=(day, closes), closes_at=time.time())
    return closes


def _ext_trades(symbols: list[str]) -> dict[str, tuple[float, datetime]]:
    """{symbol: (price, New York time)} of each symbol's latest trade on the
    consolidated feed as the free plan serves it, 15 minutes late: trades
    after hours, overnight and before the open included."""
    from alpaca.data.enums import DataFeed
    from alpaca.data.requests import StockLatestTradeRequest
    from src.data.client import _get_data_client
    trades = _get_data_client().get_stock_latest_trade(
        StockLatestTradeRequest(symbol_or_symbols=symbols, feed=DataFeed.DELAYED_SIP))
    out = {}
    for sym in symbols:
        t = trades.get(sym) if isinstance(trades, dict) else None
        price, stamp = getattr(t, "price", None), getattr(t, "timestamp", None)
        if not isinstance(price, (int, float)) or isinstance(price, bool) or not price > 0 or not isinstance(stamp, datetime):
            continue
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        out[sym] = (float(price), stamp.astimezone(_et()))
    return out


def _ext(last_close: datetime) -> dict[str, tuple[float, datetime]]:
    """The stocks', the chip ETF's and the ETF drivers' latest trades since
    the last close, {symbol: (price, time)}, kept EXT_CACHE_SECONDS. A symbol
    that has not traded since the close is left out."""
    hit = _cache.get("ext")
    if hit is not None and hit[0] == last_close and time.time() - _cache.get("ext_at", 0.0) < EXT_CACHE_SECONDS:
        return hit[1]
    out = {s: pt for s, pt in _ext_trades(SYMBOLS + _other_symbols()).items() if pt[1] > last_close}
    _cache.update(ext=(last_close, out), ext_at=time.time())
    return out


def _live(last_close: datetime, now_et: datetime) -> dict[str, tuple[float | None, float | None]]:
    """{coin: (price at the last close, price now)}, kept LIVE_CACHE_SECONDS."""
    hit = _cache["live"]
    if hit is not None and hit[0] == last_close and time.time() - _cache["live_at"] < LIVE_CACHE_SECONDS:
        return hit[1]
    if not _coins():                                       # nothing to ask the crypto feed for
        return {}
    bars = _coin_bars(last_close - timedelta(hours=1), now_et)
    nows = _coin_now()
    out = {coin: (price_at(bars.get(coin), last_close), nows.get(coin)) for coin in _coins()}
    _cache.update(live=(last_close, out), live_at=time.time())
    return out


def _build(now_et: datetime) -> dict:
    """The fits and records for every stock (heavy: about a year of bars).
    Raises when nothing usable came back."""
    # ten days ahead too, for the next open
    sessions = _sessions((now_et - timedelta(days=HISTORY_DAYS)).date(), now_et.date() + timedelta(days=10))
    coins = _coin_bars(now_et - timedelta(days=HISTORY_DAYS), now_et) if _coins() else {}
    daily = _daily(SYMBOLS + _other_symbols(), HISTORY_DAYS, now_et)
    # only sessions whose open has passed, so today's gap is known before it counts
    done = [s for s in sessions if s[1] <= now_et]
    recent = {d for d, _, _ in done[-STALE_SESSIONS:]}
    out = {}
    for sym in SYMBOLS:
        bars = daily.get(sym)
        if bars is None or not len(bars) or not (set(bars.index) & recent):
            continue                                       # no bars, or they stopped
        driver = DRIVER_OF[sym]
        # the chip ETF's bars for a coin's stock (none there: fitted to its coin alone); none for the market's
        chip = daily.get(CHIP) if driver in CHIP_FOR else None
        if driver in COINS:
            coin = coins.get(driver)
            n = nights(done, lambda t: price_at(coin, t), bars, chip)    # n["btc"]: the stock's own coin
        else:                                              # an ETF: its own gap is its overnight move
            n = nights(done, None, bars, chip, driver=daily.get(driver, pd.DataFrame()))
        x, y, c = n["btc"].to_numpy(), n["gap"].to_numpy(), n["chip"].to_numpy()
        # the fit for the next open uses every night so far; the record replays the last ones
        f = fit(x[-FIT_SESSIONS:], y[-FIT_SESSIONS:], c[-FIT_SESSIONS:])
        if f is None:
            continue
        last_chip = float(c[-1]) if len(c) and math.isfinite(c[-1]) else None
        out[sym] = {"fit": f, "record": record(n),
                    "last_night": (n.index[-1], float(x[-1]), float(y[-1])) if len(n) else None,
                    "last_night_chip": last_chip,          # the chip ETF's own gap that night
                    "fit_before_last": fit(x[-FIT_SESSIONS - 1:-1], y[-FIT_SESSIONS - 1:-1], c[-FIT_SESSIONS - 1:-1])}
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
        # one saved before the chip stocks (no chip_ratio) still says what it said then: it is
        # answered at once and, being expired, made again behind the answer
        before_chips = any("chip_ratio" not in s["fit"] for s in stocks.values())
        return {"built": {"stocks": stocks, "sessions": sessions, "symbols": j.get("symbols"), "drivers": j.get("drivers"),
                          "built_at": built_at.isoformat(timespec="minutes")},
                "built_at": built_at, "expires": 0.0 if before_chips else float(j["expires"])}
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

def _etf_move(symbol: str, name: str, closes: dict, ext: dict) -> tuple[float | None, dict]:
    """(an ETF's move since its close in percent, what the page shows of it):
    its latest trade since the close against its close. No move until it has
    traded since the close, without its close, or beyond CHIP_SANITY."""
    close, trade = closes.get(symbol), ext.get(symbol)
    move = None
    if close and trade:
        moved = (trade[0] / close - 1) * 100
        if abs(moved) <= CHIP_SANITY:
            move = moved
    return move, {"symbol": symbol, "name": name, "at_close": None if not close else round(close, 2),
                  "now": round(trade[0], 2) if move is not None else None,
                  "move_pct": None if move is None else round(move, 2),
                  "as_of": trade[1].isoformat(timespec="minutes") if move is not None else None}


def view(now: datetime | None = None) -> dict:
    """GET /btc-open. Before the open: each coin's, the chip ETF's and the
    market's move since the last close, and each stock's estimated open:
    from its driver (its coin, or the market for the space stocks) and, for
    the coins' stocks, the chips ("method": "model"), or from OWN_FROM on
    the morning of the open from its own price when it traded within
    OWN_FRESH ("own"). "group" names each stock's section of the page.
    During the session: what the fit said at 9:30 against the actual open.
    Never raises. "coins" holds the coins only and "btc" repeats coins[BTC],
    for app builds from before ether and before the market."""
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
    ext: dict[str, tuple[float, datetime]] = {}            # trades since the close, about 15 minutes old
    if not in_session:
        try:
            live = _live(last_close, now_et)
        except Exception as e:
            logger.warning("Bitcoin open: live price failed: %s", str(e)[:120])
        try:
            closes = _last_closes(now_et, last_day)
        except Exception as e:
            logger.warning("Bitcoin open: closes failed: %s", str(e)[:120])
        try:
            ext = _ext(last_close)
        except Exception as e:
            logger.warning("Bitcoin open: prices outside the session failed: %s", str(e)[:120])
    # the chip ETF's and the ETF drivers' moves since their close; none until they have traded after it
    chip_out, chip_move = None, None
    markets_out, moves = {}, {}
    if not in_session:
        chip_move, chip_out = _etf_move(CHIP, CHIP_NAME, closes, ext)
        for etf in _etf_drivers():
            moves[etf], markets_out[etf] = _etf_move(etf, COIN_NAMES.get(etf, etf), closes, ext)
    hours = max((nxt[1] - now_et).total_seconds() / 3600, 0.0) if nxt and not in_session else 0.0
    # the morning of the open, from OWN_FROM: a stock's own price is its estimate
    own_hours = not in_session and nxt is not None and now_et.date() == nxt[0] and now_et.time() >= OWN_FROM
    coins_out = {}
    for coin in _coins():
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
        coin = DRIVER_OF[sym]                                  # its driver: a coin, or the market
        move = moves.get(coin)
        chip = chip_move if coin in CHIP_FOR else None         # the chips' move, for a coin's stock only
        per_hour = WIDEN_PER_HOUR.get(coin, RANGE_WIDEN_PER_HOUR)
        # "ratio": the stock's gap per 1% of its driver with nothing else known (what app builds from
        # before the chips show); "coin_weight" and "chip_ratio": the two together
        row = {"symbol": sym, "group": GROUP_OF.get(coin, "crypto"), "driver": coin,
               "driver_name": COIN_NAMES.get(coin, coin),
               "ratio": f.get("coin_ratio", f["ratio"]), "coin_weight": f["ratio"],
               "chip_ratio": f.get("chip_ratio", 0.0),
               "typical_miss": f["typical_miss"], "range_miss": f["range_miss"], "corr": f["corr"],
               "big_same_pct": f["big_same_pct"], "big_n": f["big_n"], "record": s["record"]}
        if in_session:
            ln = s["last_night"]
            fb = s["fit_before_last"]
            if ln and fb and ln[0] == now_et.date():           # today's open is in the data (from about 9:50)
                chip_gap = s.get("last_night_chip")
                called = said(fb, ln[1], chip_gap)
                row["today"] = {"date": str(ln[0]), "coin_pct": round(ln[1], 2), "btc_pct": round(ln[1], 2),
                                "said_gap_pct": round(called, 2), "actual_gap_pct": round(ln[2], 2),
                                "miss": round(ln[2] - called, 2)}
                if chip_gap is not None and fb.get("chip_ratio"):
                    row["today"]["chip_pct"] = round(chip_gap, 2)
        elif closes.get(sym):
            close = closes[sym]
            model = None
            if move is not None:
                band = widened(base_range(f, chip), hours, per_hour)
                model = {**estimate(f, move, close, chip, band), "band": round(band, 2)}
            own = ext.get(sym) if own_hours else None
            if (own and own[1] >= now_et - FEED_DELAY - OWN_FRESH
                    and abs(own[0] / close - 1) * 100 <= OWN_SANITY):
                # its range from the hours between that trade and the open
                band = own_range(f["range_miss"], (nxt[1] - own[1]).total_seconds() / 3600)
                row.update(estimate_from_price(own[0], close, band), band=round(band, 2), method="own",
                           own_price=round(own[0], price_digits(close)), own_at=own[1].isoformat(timespec="minutes"))
                if model:
                    row["model_gap_pct"] = model["gap_pct"]    # what the coin and the chips say, beside it
            elif model:
                row.update(model, method="model")
            if "method" in row:
                row["last_close"] = round(close, price_digits(close))
                if move is not None:                           # the fit's two parts (the driver alone without the chips' move)
                    row["coin_part"] = round((row["coin_weight"] if chip is not None else row["ratio"]) * move, 2)
                    # none for a stock that does not follow the chips (not "-0.0")
                    row["chip_part"] = (None if chip is None or not row["chip_ratio"]
                                        else round(row["chip_ratio"] * chip, 2))
        rows.append(row)
    return {
        "ok": True, "phase": "session" if in_session else "before_open",
        "last_close_at": last_close.isoformat(timespec="minutes"),
        "next_open_at": nxt[1].isoformat(timespec="minutes") if nxt else None,
        # the delayed daily close becomes the official one about 20 minutes after the close
        "closes_final": in_session or now_et >= last_close + CLOSE_SETTLES,
        "built_at": built.get("built_at"),                 # when the fits and records were made
        "coins": coins_out,
        "btc": {k: v for k, v in coins_out.get(BTC, {"at_close": None, "now": None, "move_pct": None}).items()
                if k != "name"},
        "chip": chip_out,                                  # the chip ETF since its close; None in the session
        "markets": markets_out,                            # the ETF drivers since their close; none in the session
        "own_from": OWN_FROM.strftime("%H:%M"),
        "stocks": rows,
        "note": ("Each stock's open from its coin's move since the last close and the chip stocks' "
                 f"({CHIP}, its latest trade outside the session, 15 minutes late), at its own ratios over the last "
                 f"{FIT_SESSIONS} sessions. From {OWN_FROM.strftime('%H:%M')} New York time on the morning of the open, "
                 "a stock that traded in the last hour is estimated from its own price instead. The range is as wide "
                 "as nine of its misses in ten at 9:30, wider the more hours are left to the open. The record replays "
                 f"the last {RECORD_SESSIONS} sessions at 9:30, each from the sessions before it, and counts how often "
                 "the open fell inside that morning's range. The space stocks are estimated the same way from the "
                 f"market's move ({MARKET}), without the chip stocks. Past behaviour, not a forecast."),
    }
