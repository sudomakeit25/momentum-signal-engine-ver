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
COIN_TIMEOUT = 30                       # seconds for one request for them: the library sets no limit of its own
_TTL = 30 * 60                          # a good answer is kept this long (it changes once a session)
_FAILED_TTL = 90                        # a failed one this long, so a retry can help soon
BUILD_WAIT = 25                         # seconds a request waits for another request's build, or another heavy step
BUSY = "Still being worked out; try again in a moment."

_cache: dict[str, tuple[float, dict]] = {}
_build_lock = threading.Lock()
# What every stock of one coin shares, read once per completed session: the
# exchange's closes, and the coin's price at each of them. (Read per stock,
# five years of hourly bars were downloaded again for each of the fourteen
# bitcoin stocks.)
_calendar: dict = {}                    # {"last": date, "closes": {date: close}}
_coin_prices: dict[str, tuple[date, dict[date, float]]] = {}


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


# --- the data (Alpaca) ------------------------------------------------------

def driver_of(symbol: str) -> str | None:
    """The coin a stock follows on the crypto-open page, or None: the card is
    for those stocks only."""
    from src.scanner import btc_open
    coin = btc_open.DRIVER_OF.get(symbol)
    return coin if coin in btc_open.COINS else None


def _session_closes(start: date, end: date) -> dict[date, datetime]:
    """Each session's close, New York time, from the exchange calendar (13:00 on an early close)."""
    from src.scanner import btc_open
    return {day: close for day, _open, close in btc_open._sessions(start, end)}


def _limited(client, seconds: float):
    """Give an Alpaca client's requests a time limit. The library sends with
    none, so a request that is accepted and never answered would hold this
    module's build lock, and the heavy-step guard, for good."""
    session = getattr(client, "_session", None)
    if session is not None:
        send = session.request
        session.request = lambda method, url, **opts: send(method, url, **{"timeout": seconds, **opts})
    return client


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


def _closes_until(last: date) -> dict[date, datetime]:
    """Every session's close in the window that ends at `last`; read once per session."""
    if _calendar.get("last") == last:
        return _calendar["closes"]
    closes = _session_closes(last - timedelta(days=HISTORY_DAYS + 10), last)
    if not closes:
        raise ValueError("the exchange calendar gave no sessions")
    _calendar.update(last=last, closes=closes)
    return closes


def _coin_closes(coin: str, last: date, closes_at: dict[date, datetime]) -> dict[date, float]:
    """The coin's price at every close in the window, read once per coin and
    session and shared by all its stocks. A year of hourly bars at a time,
    each reduced to the prices wanted before the next is read."""
    hit = _coin_prices.get(coin)
    if hit and hit[0] == last:
        return hit[1]
    days = sorted(closes_at)
    prices: dict[date, float] = {}
    i = 0
    while i < len(days):
        j = i
        while j + 1 < len(days) and (days[j + 1] - days[i]).days < COIN_CHUNK_DAYS:
            j += 1
        chunk = {day: closes_at[day] for day in days[i:j + 1]}
        raw = _coin_raw(coin, min(chunk.values()) - timedelta(hours=2), max(chunk.values()) + timedelta(hours=1))
        prices.update(coin_prices_at(raw, chunk))
        i = j + 1
    _coin_prices[coin] = (last, prices)
    return prices


def _fetch(symbol: str, coin: str, now: datetime | None) -> tuple[pd.Series, dict[date, float]]:
    """The stock's completed sessions' closes and the coin's price at each close."""
    from src.data import client
    from src.scanner import recent_performance as rp
    d = rp._clean(client.get_bars(symbol, days=HISTORY_DAYS))
    if len(d) and rp._in_progress(d.index[-1], now):
        d = d.iloc[:-1]                          # a session still under way has no close yet
    if d.empty:
        raise ValueError(f"no daily bars for {symbol}")
    last = d.index[-1]
    prices = _coin_closes(coin, last, _closes_until(last))
    return d["close"], {day: prices[day] for day in d.index if day in prices}


def what_followed(symbol: str, now: datetime | None = None) -> dict:
    """The card for one symbol. Never raises. A symbol the card does not cover
    answers `covered: False` at once, without a request to anyone."""
    sym = (symbol or "").strip().upper()
    coin = driver_of(sym)
    if coin is None:
        return {"symbol": sym, "covered": False}
    from src.scanner import btc_open
    base = {"symbol": sym, "covered": True, "coin": coin, "coin_name": btc_open.COIN_NAMES.get(coin, coin)}

    hit = _cache.get(sym)
    if hit and time.time() < hit[0]:
        return hit[1]
    if not _build_lock.acquire(timeout=BUILD_WAIT):
        return {**base, "ok": False, "retry": True, "note": BUSY}
    try:
        hit = _cache.get(sym)                    # another request may have built it while this one waited
        if hit and time.time() < hit[0]:
            return hit[1]
        from src import heavy
        try:
            # One heavy step at a time on this server: the read peaks at tens
            # of megabytes, and stacked peaks have had the process killed.
            closes, coin_px = heavy.try_run("what followed", BUILD_WAIT, _fetch, sym, coin, now)
            out = {**base, **build(closes, coin_px)}
            ttl = _TTL
        except heavy.Busy:
            return {**base, "ok": False, "retry": True, "note": BUSY}        # not kept: the next request tries again
        except Exception as e:
            logger.warning("What followed: %s could not be built: %s", sym, str(e)[:160])
            out = {**base, "ok": False, "retry": True, "note": "The price history could not be loaded just now."}
            ttl = _FAILED_TTL
        _cache[sym] = (time.time() + ttl, out)
        return out
    finally:
        _build_lock.release()
