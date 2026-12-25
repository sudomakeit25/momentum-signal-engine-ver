"""What a crypto stock did after days like its last one, with its coin's move
over the same days as a second condition.

The owner's question (2026-12-24): can CLSK's history, such as how many red
days it runs before a green one, make its next move more predictable? Counted
on 687 sessions, the number of red days in a row said nothing the stock's
usual share of green days did not already say. What looked like a lead was
the SIZE of the fall (after a three-session fall of 15% or more the next days
averaged up), and whether bitcoin fell with it. This module measures that,
and checks itself on days it had not seen.

For each completed session it takes
- the stock's change over the last WINDOW sessions, sorted into five groups
  by the stock's own history (its deepest tenth of falls, the next fifth, the
  middle, and the same two on the way up), and
- its coin's change over the same hours, from the close WINDOW sessions ago
  to this close (the exchange calendar's close: 13:00 on an early one): down
  COIN_MOVE% or more, up as much, or neither. The coin's price is read at the
  stock's close and not from the coin's own daily bar, which ends three or
  four hours later: those hours would be tomorrow's news counted as today's.

and reports what followed each group in the past: how often the next session
closed up, by how much on average, and the same over the next five sessions.

The check ("walk-forward"): for each of the last CHECK_SESSIONS sessions the
same odds are worked out from the sessions before it only, and set against
what happened and against the stock's plain share of green days up to then
(Brier score: the average squared miss, lower is better). When the groups do
no better than the plain share, the answer says so in those words. That
verdict is over all sessions together, and one group is a tenth of them: an
effect in the deep falls alone cannot move it. So the check also gives each
group's own record: of the checked sessions that fell in it (as it was cut
at the time), how many were followed by a green day, against the plain share
on those days.

Describes past frequencies. Five-session results overlap (one fall is counted
on each of its days), and none of it knows about news or earnings.
"""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd

logger = logging.getLogger("mse.what_followed")

WINDOW = 3                              # sessions a move is measured over
QUANTILES = (0.10, 0.30, 0.70, 0.90)    # the cuts between the five groups, from the stock's own history
BUCKETS = ("deep_fall", "fall", "middle", "rise", "sharp_rise")
COIN_MOVE = 3.0                         # % over the window: at least this and the coin "fell" or "rose"
COIN_LABELS = ("down", "flat", "up")
HORIZON_LONG = 5                        # sessions of the longer result
MIN_CASES = 15                          # a row with fewer past cases gives the count and no odds
MIN_HISTORY = 250                       # sessions needed before the groups are cut at all
CHECK_SESSIONS = 500                    # sessions in the walk-forward check
MIN_CHECK = 100                         # fewer checked sessions than this: no verdict
LEAN = 5.0                              # points from the usual share of green days at which the odds "leaned"
SKILL_MARGIN = 0.02                     # a Brier score this much better (or worse) than the plain share's counts
MIN_GROUP_CHECK = 20                    # checked sessions a group needs before its own record is judged
HISTORY_DAYS = 1830                     # calendar days of daily bars asked for: five years
COIN_CHUNK_DAYS = 365                   # the coin's hourly bars are read a year at a time (about 8,800 bars)
READ_GAP_DAYS = 10                      # sessions further apart than this are read separately, not the days between them
SMALL_READ_DAYS = 45                    # a read of this many days of hourly bars or fewer (about 1,100 bars, under a
                                        # megabyte) is not a heavy step: a new session, a short gap
SMALL_READS = 3                         # in this many separate requests or fewer (a damaged store with scattered days
                                        # missing would otherwise make dozens of them with the build lock held)
COIN_TIMEOUT = 30                       # seconds for one request for them: the library sets no limit of its own
CALENDAR_TIMEOUT = 20                   # and for the exchange calendar
RETRY_GAP_DAYS = 7                      # a session with no coin price is asked for again for this many days, then left
KEEP_WINDOWS = 3                        # windows kept in memory: stocks whose last session differs do not push each other out
STORE_KEY = "mse:what_followed:coin:"   # + the coin: its price at each close, kept in Redis
_TTL = 30 * 60                          # a card is looked at again this often; it is rebuilt only if a newer session has finished
_FAILED_TTL = 90                        # a failed one is kept this long, so a retry can help soon
BUILD_WAIT = 25                         # seconds a request waits for another request's build, or another heavy step
BACKGROUND_WAIT = 600                   # the warm-up's wait for another build, which nobody is waiting on
WARM_HEAVY_WAIT = 5                     # and for another heavy step: it holds the build lock meanwhile, so it gives up
                                        # soon and comes back on the next cycle (people got "try again" for minutes)
WARM_RETRY = 1800                       # after a warm-up that built nothing, no other for this long
WARM_TRIES = 6                          # cycles a session is tried for when its bars never come: then it is left
BUSY = "Still being worked out; try again in a moment."

_cache: dict[str, tuple[float, dict, float]] = {}       # symbol -> (kept until, the answer, when it was built)
_build_lock = threading.Lock()
# What every stock of one coin shares. The exchange's closes, by the window's
# last session; the coin's price at each close of a window, by coin and last
# session; and every price read so far (None: asked for, and the coin had no
# bar at that hour), loaded once from Redis and added to as sessions finish.
# Read per stock and per restart, five years of hourly bars were downloaded
# for each of the fourteen bitcoin stocks: about two minutes on this server.
_calendar: dict[date, dict[date, datetime]] = {}
_coin_prices: dict[tuple[str, date], dict[date, float]] = {}
_known: dict[str, dict[date, float | None]] = {}
_warm: dict = {"session": None, "failed_at": 0.0, "running": False, "trying": None, "tries": 0}


# --- the arithmetic (no network) --------------------------------------------

def study_frame(closes, coin_at_close) -> pd.DataFrame:
    """One row per session, oldest first: the close, the stock's change over
    the last WINDOW sessions (`chg`), the coin's over the same hours (`coin`)
    and what came next: the next session's change (`next1`) and the next
    HORIZON_LONG sessions' (`next5`), all in percent. NaN where not known.

    `closes`: closing prices by session date, in any order. `coin_at_close`:
    the coin's price at each session's close, by the same dates (a missing
    date leaves that row's `coin` unknown; nothing is filled in)."""
    s = pd.Series(closes, dtype=float)
    s = s[~s.index.duplicated(keep="last")].sort_index()
    s = s[np.isfinite(s) & (s > 0)]
    df = pd.DataFrame({"close": s})
    df["chg"] = (s / s.shift(WINDOW) - 1) * 100
    coin = pd.Series([_price(coin_at_close.get(d)) for d in s.index], index=s.index, dtype=float)
    df["coin"] = (coin / coin.shift(WINDOW) - 1) * 100
    df["next1"] = (s.shift(-1) / s - 1) * 100
    df["next5"] = (s.shift(-HORIZON_LONG) / s - 1) * 100
    return df


def _price(v) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return float("nan")
    return f if math.isfinite(f) and f > 0 else float("nan")


def cut_points(chg: np.ndarray) -> tuple[float, float, float, float] | None:
    """The four cuts between the five groups, from the changes given. None
    with fewer than MIN_HISTORY of them."""
    v = np.asarray(chg, dtype=float)
    v = v[np.isfinite(v)]
    if len(v) < MIN_HISTORY:
        return None
    a, b, c, d = (float(x) for x in np.quantile(v, QUANTILES))
    return a, b, c, d


def bucket_codes(chg: np.ndarray, cuts) -> np.ndarray:
    """Each change's group as its place in BUCKETS (-1 for an unknown change).
    A change equal to a cut on the way down belongs to the deeper group, on
    the way up to the higher one, so the middle is strictly between."""
    v = np.asarray(chg, dtype=float)
    a, b, c, d = cuts
    codes = np.where(v <= a, 0, np.where(v <= b, 1, np.where(v < c, 2, np.where(v < d, 3, 4))))
    return np.where(np.isfinite(v), codes, -1)


def bucket_of(chg: float, cuts) -> str | None:
    code = int(bucket_codes(np.array([chg], dtype=float), cuts)[0])
    return BUCKETS[code] if code >= 0 else None


def coin_label(coin) -> str | None:
    """"down", "flat" or "up" for the coin's change over the window; None when it is not known."""
    try:
        f = float(coin)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f):
        return None
    return "down" if f <= -COIN_MOVE else "up" if f >= COIN_MOVE else "flat"


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """The range a share of k in n plausibly lies in (95%), in percent."""
    if n <= 0:
        return 0.0, 100.0
    p = k / n
    den = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return max(0.0, (mid - half) * 100), min(100.0, (mid + half) * 100)


def outcome(next1, next5) -> dict:
    """What followed a set of sessions. With fewer than MIN_CASES of them,
    only the count: a share of six cases is not odds."""
    a = np.asarray(next1, dtype=float)
    a = a[np.isfinite(a)]
    b = np.asarray(next5, dtype=float)
    b = b[np.isfinite(b)]
    n = int(len(a))
    if n < MIN_CASES:
        return {"cases": n, "enough": False}
    up = int((a > 0).sum())
    low, high = wilson(up, n)
    out = {
        "cases": n, "enough": True,
        "green_pct": round(up / n * 100, 1), "green_low": round(low, 1), "green_high": round(high, 1),
        "avg_next": round(float(a.mean()), 2), "median_next": round(float(np.median(a)), 2),
        "cases_5": int(len(b)), "avg_5": None, "green_5_pct": None,
    }
    if len(b) >= MIN_CASES:
        out["avg_5"] = round(float(b.mean()), 2)
        out["green_5_pct"] = round(float((b > 0).sum()) / len(b) * 100, 1)
    return out


def table(df: pd.DataFrame) -> dict | None:
    """The five groups, each with what followed it and the same split by the
    coin's move. None when the history is too short to cut the groups."""
    known = df[np.isfinite(df["chg"])]
    cuts = cut_points(known["chg"].to_numpy())
    if cuts is None:
        return None
    codes = bucket_codes(known["chg"].to_numpy(), cuts)
    labels = np.array([coin_label(v) for v in known["coin"].to_numpy()], dtype=object)
    n1, n5 = known["next1"].to_numpy(), known["next5"].to_numpy()
    rows = []
    for i, name in enumerate(BUCKETS):
        sel = codes == i
        row = {"bucket": name, "sessions": int(sel.sum()), **outcome(n1[sel], n5[sel]), "by_coin": []}
        for lab in COIN_LABELS:
            sub = sel & (labels == lab)
            row["by_coin"].append({"coin": lab, "sessions": int(sub.sum()), **outcome(n1[sub], n5[sub])})
        rows.append(row)
    return {
        "cuts": {"deep_fall": round(cuts[0], 2), "fall": round(cuts[1], 2),
                 "rise": round(cuts[2], 2), "sharp_rise": round(cuts[3], 2)},
        "usual": outcome(n1, n5),
        "rows": rows,
    }


def _verdict(skill: float | None) -> str | None:
    if skill is None:
        return None
    if skill > SKILL_MARGIN:
        return "better"
    if skill < -SKILL_MARGIN:
        return "worse"
    return "no better"


def walk(df: pd.DataFrame) -> dict:
    """The odds of a green next day for every session that has enough history
    before it, each worked out from the sessions BEFORE it only (their cuts,
    their groups, their outcomes), three ways: the plain share of green days
    (`usual`), the group's share (`groups`) and the group's share among days
    with the same coin move (`with_coin`). `green` is what happened.

    Only what was known at a session's close is used: the outcomes of the
    sessions before it (the latest of those is that session's own change)."""
    known = df[np.isfinite(df["chg"])]
    chg = known["chg"].to_numpy()
    nxt = known["next1"].to_numpy()
    dates = list(known.index)
    labels = np.array([coin_label(v) for v in known["coin"].to_numpy()], dtype=object)
    green = (nxt > 0).astype(float)

    out = {"dates": [], "usual": [], "groups": [], "with_coin": [], "green": [], "bucket": []}
    for t in range(MIN_HISTORY, len(chg)):
        if not np.isfinite(nxt[t]):
            continue                              # the latest session: its next day has not happened
        past_chg, past_green, past_labels = chg[:t], green[:t], labels[:t]
        usual = float(past_green.mean())
        cuts = tuple(float(x) for x in np.quantile(past_chg, QUANTILES))
        code = int(bucket_codes(chg[t:t + 1], cuts)[0])      # the session's group as it was cut at the time
        same = bucket_codes(past_chg, cuts) == code
        p_group = float(past_green[same].mean()) if int(same.sum()) >= MIN_CASES else usual
        p_coin = p_group
        if labels[t] is not None:
            both = same & (past_labels == labels[t])
            if int(both.sum()) >= MIN_CASES:
                p_coin = float(past_green[both].mean())
        out["bucket"].append(BUCKETS[code])
        out["dates"].append(dates[t])
        out["usual"].append(usual)
        out["groups"].append(p_group)
        out["with_coin"].append(p_coin)
        out["green"].append(float(green[t]))
    return out


def check(df: pd.DataFrame, sessions: int = CHECK_SESSIONS) -> dict | None:
    """The walk-forward check over the last `sessions` sessions that can be
    scored: how the odds from `walk` did against what happened and against
    the plain share of green days. None with fewer than MIN_CHECK of them."""
    w = walk(df)
    keep = slice(-max(1, int(sessions)), None)
    dates = w["dates"][keep]
    if len(dates) < MIN_CHECK:
        return None
    usual, groups, with_coin, hit = (np.array(w[k][keep], dtype=float) for k in ("usual", "groups", "with_coin", "green"))

    def brier(p: np.ndarray) -> float:
        return float(((p - hit) ** 2).mean())

    b_usual, b_groups, b_coin = brier(usual), brier(groups), brier(with_coin)

    def skill(b: float) -> float | None:
        return round(1 - b / b_usual, 4) if b_usual > 0 else None

    def leaned(mask: np.ndarray) -> dict:
        n = int(mask.sum())
        return {"sessions": n, "green_pct": round(float(hit[mask].mean()) * 100, 1) if n else None}

    # Each group's own record. The verdicts above are over all sessions
    # together: a real effect in one group (a tenth of the days) cannot move
    # them past the margin, so "no better" there does not say the deep falls
    # showed nothing. Here: of the checked sessions that were in a group as
    # it was cut at the time, how many were followed by a green day, against
    # the plain share on those same days.
    buckets = np.array(w["bucket"][keep], dtype=object)
    by_group = []
    for name in BUCKETS:
        mask = buckets == name
        n = int(mask.sum())
        row = {"bucket": name, "sessions": n, "green_pct": None, "green_low": None, "green_high": None,
               "usual_pct": None, "against_usual": None}
        if n:
            k = int(hit[mask].sum())
            low, high = wilson(k, n)
            usual_pct = float(usual[mask].mean()) * 100
            row.update(green_pct=round(k / n * 100, 1), green_low=round(low, 1), green_high=round(high, 1),
                       usual_pct=round(usual_pct, 1))
            if n >= MIN_GROUP_CHECK:
                row["against_usual"] = "above" if low > usual_pct else "below" if high < usual_pct else "within"
        by_group.append(row)

    lean = (with_coin - usual) * 100
    return {
        "sessions": len(dates),
        "from": dates[0].isoformat(), "to": dates[-1].isoformat(),
        "green_pct": round(float(hit.mean()) * 100, 1),
        "brier_usual": round(b_usual, 4), "brier_groups": round(b_groups, 4), "brier_with_coin": round(b_coin, 4),
        "skill_groups": skill(b_groups), "skill_with_coin": skill(b_coin),
        "verdict_groups": _verdict(skill(b_groups)), "verdict_with_coin": _verdict(skill(b_coin)),
        "leaned_up": leaned(lean >= LEAN), "leaned_down": leaned(lean <= -LEAN),
        "no_lean": leaned(np.abs(lean) < LEAN),
        "lean_points": LEAN,
        "by_group": by_group, "min_group_sessions": MIN_GROUP_CHECK,
    }


def build(closes, coin_at_close) -> dict:
    """The card for one stock from its closes and its coin's price at each close."""
    df = study_frame(closes, coin_at_close)
    known = df[np.isfinite(df["chg"])]
    t = table(df)
    if t is None:
        # `retry` False: asking again will not lengthen the history
        return {"ok": False, "retry": False,
                "note": f"Not enough history: {len(known)} sessions, and the groups need {MIN_HISTORY}."}
    last = known.iloc[-1]
    cuts = cut_points(known["chg"].to_numpy())           # unrounded: the group is decided on these
    coin_change = float(last["coin"]) if np.isfinite(last["coin"]) else None
    return {
        "ok": True, "note": None,
        "window": WINDOW, "horizon_long": HORIZON_LONG, "coin_move": COIN_MOVE, "min_cases": MIN_CASES,
        "sessions": int(len(known)),
        "first_date": known.index[0].isoformat(), "last_date": known.index[-1].isoformat(),
        "coin_sessions": int(np.isfinite(known["coin"]).sum()),
        # the latest completed session: the state the table is read for
        "latest": {
            "date": known.index[-1].isoformat(),
            "close": round(float(last["close"]), 2),
            "change_pct": round(float(last["chg"]), 2),
            "bucket": bucket_of(float(last["chg"]), cuts),
            "coin_change_pct": round(coin_change, 2) if coin_change is not None else None,
            "coin": coin_label(coin_change),
        },
        "cuts": t["cuts"],
        "usual": t["usual"],
        "rows": t["rows"],
        "check": check(df),
    }


# --- the data (Alpaca, Redis) -----------------------------------------------

def driver_of(symbol: str) -> str | None:
    """The coin a stock follows on the crypto-open page, or None: the card is
    for those stocks only."""
    from src.scanner import btc_open
    coin = btc_open.DRIVER_OF.get(symbol)
    return coin if coin in btc_open.COINS else None


def covered_symbols() -> list[str]:
    from src.scanner import btc_open
    return [s for s in btc_open.SYMBOLS if driver_of(s) is not None]


def _limited(client, seconds: float):
    """Give an Alpaca client's requests a time limit. The library sends with
    none, so a request that is accepted and never answered would hold this
    module's build lock, and the heavy-step guard, for good."""
    session = getattr(client, "_session", None)
    if session is not None:
        send = session.request
        session.request = lambda method, url, **opts: send(method, url, **{"timeout": seconds, **opts})
    return client


def _session_closes(start: date, end: date) -> dict[date, datetime]:
    """Each session's close, New York time, from the exchange calendar (13:00
    on an early close). Alpaca gives naive New York times."""
    from alpaca.trading.requests import GetCalendarRequest
    from src.data.client import _get_trading_client
    from src.scanner import btc_open
    et = btc_open._et()
    client = _limited(_get_trading_client(), CALENDAR_TIMEOUT)
    out = {}
    for d in client.get_calendar(GetCalendarRequest(start=start, end=end)):
        close = d.close
        out[d.date] = close.replace(tzinfo=et) if close.tzinfo is None else close.astimezone(et)
    return out


def _coin_raw(coin: str, start: datetime, end: datetime) -> list[dict]:
    """The coin's hourly bars as Alpaca sends them: {"t": the hour's start,
    UTC, "o": open, "c": close, ...}. Raw on purpose: wrapped into the
    library's bar objects and a frame, five years of them peaked at about
    105 MB on a 512 MB server; as plain rows, a year at a time, a few MB."""
    from alpaca.data.historical import CryptoHistoricalDataClient
    from alpaca.data.requests import CryptoBarsRequest
    from alpaca.data.timeframe import TimeFrame
    client = _limited(CryptoHistoricalDataClient(raw_data=True), COIN_TIMEOUT)
    raw = client.get_crypto_bars(CryptoBarsRequest(
        symbol_or_symbols=[coin], timeframe=TimeFrame.Hour, start=start, end=end))
    rows = raw.get(coin) if isinstance(raw, dict) else None
    return list(rows or [])


def _hour(when) -> str | None:
    """A moment as the hour it names, in UTC, for matching a bar to a close."""
    try:
        if isinstance(when, str):
            when = datetime.fromisoformat(when.replace("Z", "+00:00"))
        if when.tzinfo is None:
            return None                          # a time with no zone cannot be placed
        return when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M")
    except (AttributeError, TypeError, ValueError):
        return None


def coin_prices_at(raw_bars, closes_at: dict[date, datetime]) -> dict[date, float]:
    """The coin's price at each session's close, from its hourly bars: the
    open of the hour that starts at the close, else the close of the hour
    that ends then. A session with neither is left out. A later hour is never
    used in its place: that would be news from after the close."""
    opens_wanted, closes_wanted = {}, {}
    for day, close in closes_at.items():
        at, before = _hour(close), _hour(close - timedelta(hours=1)) if close is not None else None
        if at is not None and before is not None:
            opens_wanted[at] = day
            closes_wanted[before] = day
    opens, closes = {}, {}
    for bar in raw_bars or ():
        if not isinstance(bar, dict):
            continue
        hour = _hour(bar.get("t"))
        if hour in opens_wanted:
            opens[opens_wanted[hour]] = _usable(bar.get("o"))
        if hour in closes_wanted:
            closes[closes_wanted[hour]] = _usable(bar.get("c"))
    out = {}
    for day in closes_at:
        price = opens.get(day)
        if price is None:
            price = closes.get(day)
        if price is not None:
            out[day] = price
    return out


def _usable(v) -> float | None:
    f = _price(v)
    return f if math.isfinite(f) else None


def _newest(cache: dict, session_of) -> None:
    """Keep only the entries of the newest KEEP_WINDOWS sessions."""
    sessions = sorted({session_of(k) for k in cache}, reverse=True)[:KEEP_WINDOWS]
    for key in [k for k in cache if session_of(k) not in sessions]:
        cache.pop(key, None)


def _closes_until(last: date) -> dict[date, datetime]:
    """Every session's close in the window that ends at `last`; read once per window."""
    hit = _calendar.get(last)
    if hit is not None:
        return hit
    closes = _session_closes(last - timedelta(days=HISTORY_DAYS + 10), last)
    if not closes:
        raise ValueError("the exchange calendar gave no sessions")
    _calendar[last] = closes
    _newest(_calendar, lambda k: k)
    return closes


def _load_known(coin: str) -> dict[date, float | None]:
    """Every price of the coin read so far: from memory, the first time from
    Redis. Nothing stored, or a store that cannot be read, is an empty start:
    the prices are then read from the bars again, which only costs time."""
    if coin in _known:
        return _known[coin]
    known: dict[date, float | None] = {}
    try:
        from src.scanner import btc_open
        raw = btc_open._redis_call(lambda r: r.get(STORE_KEY + coin))
        stored = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
        if isinstance(stored, dict):
            for day, price in stored.items():
                try:
                    known[date.fromisoformat(day)] = None if price is None else _usable(price)
                except (TypeError, ValueError):
                    continue
    except Exception as e:
        logger.warning("What followed: the stored prices of %s could not be read: %s", coin, str(e)[:120])
        known = {}
    _known[coin] = known
    return known


def _save_known(coin: str, known: dict[date, float | None], oldest: date) -> None:
    """Store what has been read, without the days older than the window. Best
    effort: unsaved, it is read from the bars again after a restart."""
    try:
        from src.scanner import btc_open
        raw = json.dumps({d.isoformat(): p for d, p in sorted(known.items()) if d >= oldest}, separators=(",", ":"))
        btc_open._redis_call(lambda r: r.set(STORE_KEY + coin, raw))
    except Exception as e:
        logger.warning("What followed: the prices of %s could not be stored: %s", coin, str(e)[:120])


def _wanted(coin: str, last: date, closes_at: dict[date, datetime]) -> list[date]:
    """The window's sessions whose coin price has to be read from the bars:
    those never read, and those the coin had no bar for while they are recent."""
    known = _load_known(coin)
    return [d for d in sorted(closes_at)
            if d not in known or (known[d] is None and (last - d).days <= RETRY_GAP_DAYS)]


def _reads(wanted: list[date]) -> list[list[date]]:
    """The sessions to read, split into reads: a new read where the next
    session is more than READ_GAP_DAYS on (the days between two far-apart
    sessions are not downloaded) or the read would pass COIN_CHUNK_DAYS."""
    reads: list[list[date]] = []
    for day in wanted:
        if reads and (day - reads[-1][-1]).days <= READ_GAP_DAYS and (day - reads[-1][0]).days < COIN_CHUNK_DAYS:
            reads[-1].append(day)
        else:
            reads.append([day])
    return reads


def _read_days(reads: list[list[date]]) -> int:
    """How many days of hourly bars the reads cover in all."""
    return sum((r[-1] - r[0]).days + 1 for r in reads)


def _coin_closes(coin: str, last: date, closes_at: dict[date, datetime]) -> dict[date, float]:
    """The coin's price at every close of the window that ends at `last`.

    Only the sessions not read before are asked for: once the five years are
    in the store, a new session costs a few days of hourly bars. A long read
    goes a year at a time, each year reduced to the prices wanted before the
    next. A session the coin had no bar for is remembered as such and asked
    for again only while it is recent."""
    key = (coin, last)
    hit = _coin_prices.get(key)
    if hit is not None:
        return hit
    known = _load_known(coin)
    wanted = _wanted(coin, last, closes_at)
    for days in _reads(wanted):
        chunk = {day: closes_at[day] for day in days}
        raw = _coin_raw(coin, min(chunk.values()) - timedelta(hours=2), max(chunk.values()) + timedelta(hours=1))
        found = coin_prices_at(raw, chunk)
        for day in chunk:
            known[day] = found.get(day)
    if wanted:
        _save_known(coin, known, min(closes_at))
    prices = {d: known[d] for d in closes_at if known.get(d) is not None}
    _coin_prices[key] = prices
    _newest(_coin_prices, lambda k: k[1])
    return prices


def _shared(coin: str, last: date, wait: float) -> dict[date, float]:
    """The coin's prices for the window ending at `last`: from memory, else
    from the store and the bars.

    Only a big read of bars is a heavy step (one at a time on this server:
    stacked peaks have had the process killed); the caller waits `wait`
    seconds for the guard and then gives up (heavy.Busy). The calendar, the
    stored prices and a short read (a new session, a short gap) are light
    and take no guard: after a restart the startup's own heavy steps hold it
    for about four minutes, and with every price already stored the cards
    still answered "try again" all that time."""
    hit = _coin_prices.get((coin, last))
    if hit is not None:
        return hit
    closes_at = _closes_until(last)
    reads = _reads(_wanted(coin, last, closes_at))
    if len(reads) <= SMALL_READS and _read_days(reads) <= SMALL_READ_DAYS:
        return _coin_closes(coin, last, closes_at)
    from src import heavy
    return heavy.try_run("what followed", wait, _coin_closes, coin, last, closes_at)


def _fetch(symbol: str, coin: str, now: datetime | None, wait: float = BUILD_WAIT):
    """The stock's completed sessions' closes and the coin's price at each close."""
    from src.data import client
    from src.scanner import recent_performance as rp
    # outside the heavy-step guard: the same light, cached read every chart panel makes
    d = rp._clean(client.get_bars(symbol, days=HISTORY_DAYS))
    if len(d) and rp._in_progress(d.index[-1], now):
        d = d.iloc[:-1]                          # a session still under way has no close yet
    if d.empty:
        raise ValueError(f"no daily bars for {symbol}")
    prices = _shared(coin, d.index[-1], wait)
    return d["close"], {day: prices[day] for day in d.index if day in prices}


def _finished_since(last: date, now_et: datetime) -> tuple[bool, datetime | None]:
    """Whether a session after `last` has finished (its daily bar is final),
    which is the only thing that changes a card, and when the latest of them
    became final. (True, None) when it cannot be told (the calendar could not
    be read, or `last` is long ago): the card is then looked at again every
    _TTL, which is only slower."""
    from src.data import sessions
    from src.scanner import recent_performance as rp
    if (now_et.date() - last).days > 10:
        return True, None
    latest = None
    day = last + timedelta(days=1)
    while day <= now_et.date():
        if day.weekday() < 5:
            try:
                if sessions.close_of(day) is not None:
                    final = rp.close_is_final_at(day)
                    if now_et >= final:
                        latest = final
            except Exception:
                return True, None
        day += timedelta(days=1)
    return latest is not None, latest


def _usable_card(entry, now: datetime | None) -> dict | None:
    """A kept answer that can still be given, or None when it must be built again.

    A good card lasts until a session after its last one has finished. If
    that session became final after the card was built, the card is a session
    behind and is built again at once (it used to be trusted for its full 30
    minutes: a card looked at just before the close stayed a session behind
    for up to half an hour after it). If the card was built since (the
    stock's own bars lag: a halt), or the time cannot be told, it is looked
    at again every _TTL. A failed answer lasts its own short time."""
    expires, out, built_at = entry
    fresh = time.time() < expires
    if not out.get("ok") or not out.get("last_date"):
        return out if fresh else None
    try:
        from src.scanner import btc_open
        now_et = (now or datetime.now(tz=btc_open._et())).astimezone(btc_open._et())
        newer, when = _finished_since(date.fromisoformat(out["last_date"]), now_et)
    except Exception:
        return out if fresh else None
    if not newer:
        return out
    if when is not None and built_at < when.timestamp():
        return None
    return out if fresh else None


def what_followed(symbol: str, now: datetime | None = None, background: bool = False) -> dict:
    """The card for one symbol. Never raises. A symbol the card does not cover
    answers `covered: False` at once, without a request to anyone.

    A card changes once a session, so it is kept until a newer session has
    finished (it used to be built again every 30 minutes). `background` is
    the warm-up: it waits longer for another build and less for another
    heavy step, and its answer is not for a person."""
    sym = (symbol or "").strip().upper()
    coin = driver_of(sym)
    if coin is None:
        return {"symbol": sym, "covered": False}
    from src.scanner import btc_open
    base = {"symbol": sym, "covered": True, "coin": coin, "coin_name": btc_open.COIN_NAMES.get(coin, coin)}

    def kept() -> dict | None:
        hit = _cache.get(sym)
        return _usable_card(hit, now) if hit else None

    out = kept()
    if out is not None:
        return out
    if not _build_lock.acquire(timeout=BACKGROUND_WAIT if background else BUILD_WAIT):
        return {**base, "ok": False, "retry": True, "note": BUSY}
    try:
        out = kept()                             # another request may have built it while this one waited
        if out is not None:
            return out
        from src import heavy
        # When the data was judged. A build that starts just before a session's
        # bars become final and ends just after shows the session before, and
        # must count as built before that moment (it was kept for 30 minutes).
        judged = time.time()
        try:
            closes, coin_px = _fetch(sym, coin, now, WARM_HEAVY_WAIT if background else BUILD_WAIT)
            out = {**base, **build(closes, coin_px)}
            ttl = _TTL
        except heavy.Busy:
            return {**base, "ok": False, "retry": True, "note": BUSY}        # not kept: the next request tries again
        except Exception as e:
            logger.warning("What followed: %s could not be built: %s", sym, str(e)[:160])
            out = {**base, "ok": False, "retry": True, "note": "The price history could not be loaded just now."}
            ttl = _FAILED_TTL
        _cache[sym] = (time.time() + ttl, out, judged)
        return out
    finally:
        _build_lock.release()


# --- from the background loop -------------------------------------------------

def maybe_warm(now: datetime | None = None) -> bool:
    """Once a session's daily bars are final, at a quiet time, prepare every
    covered stock's card in a thread, so a page view is answered from memory
    (on this server a first build took from ten seconds to two minutes).
    Never raises; True when a warm-up was started."""
    try:
        from src.scanner import btc_open, recent_performance as rp, v_bottoms
        now_et = (now or datetime.now(tz=btc_open._et())).astimezone(btc_open._et())
        if _warm["running"] or time.time() - _warm["failed_at"] < WARM_RETRY or v_bottoms.is_busy(now_et):
            return False
        session = v_bottoms.last_session(now_et)
        if session is None or _warm["session"] == session:
            return False
        # The fetch takes a session's bar as final a minute later than the V
        # bottoms' calendar does. Started in that minute, the warm-up built
        # every card for the session before and marked this one done.
        if now_et < rp.close_is_final_at(session):
            return False
        _warm["running"] = True
        try:
            threading.Thread(target=_warm_all, args=(session, now), name="what-followed", daemon=True).start()
        except Exception:
            _warm["running"] = False
            raise
        return True
    except Exception as e:
        logger.warning("What followed: warm-up check failed: %s", str(e)[:120])
        return False


def _warm_all(session: date, now: datetime | None) -> None:
    """Build every covered stock's card. The session counts as prepared only
    when a card for it was built; while its bars have not come, the next
    cycles try again, WARM_TRIES times."""
    built = current = 0
    busy = False
    try:
        from src import heavy
        if heavy.should_skip("what followed"):
            return                               # memory is high: looked at again on the next cycle
        if _warm["trying"] != session:
            _warm.update(trying=session, tries=0)
        for sym in covered_symbols():
            try:
                out = what_followed(sym, now, background=True)
            except Exception as e:               # one stock going wrong does not stop the rest
                logger.warning("What followed: warm-up of %s failed: %s", sym, str(e)[:120])
                continue
            if out.get("ok"):
                built += 1
                current += out.get("last_date") == session.isoformat()
            elif out.get("note") == BUSY:
                busy = True                      # another heavy step is running: this cycle is over, the next comes back
                break
        if not busy:
            _warm["tries"] += 1                  # a cycle cut short by another heavy step is not a try
        if current or _warm["tries"] >= WARM_TRIES:
            _warm["session"] = session
            logger.info("What followed: %d cards ready for %s (%d of them at that session)", built, session, current)
        elif not built and not busy:
            _warm["failed_at"] = time.time()
    except Exception as e:
        _warm["failed_at"] = time.time()
        logger.warning("What followed: warm-up failed: %s", str(e)[:160])
    finally:
        _warm["running"] = False
