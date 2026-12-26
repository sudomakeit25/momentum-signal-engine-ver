"""Index outlook: where an index stands, read the way a daily market recap
reads it, from the daily bars of the ETF that tracks it.

For each index:
* its long averages (200-day, 55-day, 20-week), which side of each the
  close is on, and since when;
* the chart pattern in play: the level that confirms it, whether a close
  has confirmed it, and its measured target;
* RSI against price: a higher RSI low on an equal or lower price low
  (bullish divergence), or the mirror at the highs;
* the nearest levels above and below the close.

The patterns, the lines and the levels come from the chart page's own
analysis (handed in as `analysis`), so the two pages say the same thing.
What is added here: the simple averages and their crossings, the
divergence, and dropping a pattern whose target has already been met.

While the last session's close is not final the last price is the price so
far, and the card says so wherever it would otherwise speak of a close.

Not here, because the data is not: a breadth thrust needs the advance and
decline of every exchange issue each day, and the app's breadth is a
snapshot of a fixed list.
"""

from __future__ import annotations

import logging
import math
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd

from config.settings import settings
from src.scanner import recent_performance
from src.signals import chart_patterns
from src.signals.indicators import rsi as _rsi
from src.signals.support_resistance import find_pivot_highs, find_pivot_lows

logger = logging.getLogger("mse.index_outlook")

ET = ZoneInfo("America/New_York")

INDEXES = (("SPY", "S&P 500"), ("QQQ", "Nasdaq 100"), ("IWM", "Russell 2000"))
HISTORY_DAYS = 700        # calendar days of bars asked for: about 480 sessions, so the 200-day has a year of values
ANALYSIS_DAYS = 200       # calendar days handed to the chart's analysis: the chart page's default view
DAILY_AVERAGES = ((200, "200-day"), (55, "55-day"))
WEEKS = 20

PIVOT_WINDOW = 5          # as the pattern detector: a low or high is known 5 sessions after it
LOOKBACK = 60             # sessions searched for the two lows or highs
MIN_APART = 10            # sessions between the two, as a double bottom's lows
FRESH = 30                # the later one must be this recent
EQUAL_WITHIN = 0.01       # a second low up to 1% above the first still counts as an equal low
RSI_GAP = 3.0             # RSI points the second reading must differ by
RSI_NEAR = 2              # RSI is read within this many sessions of the low or high

MAX_PATTERNS = 3
MAX_LEVELS = 3            # each side of the close

MISSING = [
    "Breadth thrust (Zweig): it needs every exchange issue's advance and decline each day; "
    "the app's breadth is a snapshot of a fixed list of stocks.",
    "The index's average path over many years: the app has monthly seasonality per ticker, not a daily path.",
]


def clean(df) -> pd.DataFrame | None:
    """The bars oldest first, one per session, with usable prices (other
    columns are kept); None when there is nothing to read: not a frame, not
    indexed by time, a price column missing, or under 2 bars."""
    columns = ["open", "high", "low", "close"]
    if not isinstance(df, pd.DataFrame) or df.empty or any(col not in df.columns for col in columns):
        return None
    if not isinstance(df.index, pd.DatetimeIndex):
        return None
    prices = df[columns].apply(pd.to_numeric, errors="coerce")
    # above zero and finite in every column (a missing price fails both comparisons), and dated
    good = ((prices > 0).all(axis=1) & (prices < math.inf).all(axis=1)
            & pd.Series(df.index.notna(), index=df.index))
    out = df[good].copy()
    out[columns] = prices[good]
    out = out[~out.index.duplicated(keep="last")].sort_index()
    return out if len(out) >= 2 else None


def _day(stamp) -> str:
    """The day a time falls on in New York, as the Recent performance card
    dates a bar (a time with no zone is taken as it is)."""
    stamp = pd.Timestamp(stamp)
    return (stamp.tz_convert(ET) if stamp.tzinfo is not None else stamp).strftime("%Y-%m-%d")


def _new_york(now=None) -> datetime:
    return (now or datetime.now(ET)).astimezone(ET)


def still_open(df: pd.DataFrame, now=None) -> bool:
    """Whether the newest bar is today's session with its close not final
    yet, by the Recent performance card's own rule: the last price is then
    the price so far, and everything read from it can change by the close."""
    now = _new_york(now)
    last = pd.Timestamp(_day(df.index[-1])).date()
    return last == now.date() and now < recent_performance.close_is_final_at(last)


def price_age(kept_minutes: float = 0) -> int:
    """How old, in minutes, the price so far can be when it is read: the
    feed's delay, the time a fetched frame of bars is kept, and the time
    the answer itself is kept (`kept_minutes`)."""
    return int(round(recent_performance.FEED_DELAY_MINUTES + settings.cache_ttl_minutes + kept_minutes))


def _number(value) -> float | None:
    """A usable price: a finite number above zero. (A NaN in the answer
    would make the route fail: JSON has no NaN.)"""
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and value > 0 else None


def side_of(close: pd.Series, average: pd.Series, name: str, unit: str) -> dict | None:
    """Which side of `average` the last close is on, and since when: the
    first `unit` of the unbroken run on that side. `whole_history` says the
    run is as long as the average's own history, so it began earlier still."""
    both = pd.concat([close, average], axis=1, keys=["close", "avg"]).dropna()
    if both.empty:
        return None                              # too little history for one value
    above = both["close"] > both["avg"]
    now = bool(above.iloc[-1])
    run = 0
    for value in reversed(above.tolist()):
        if value != now:
            break
        run += 1
    value = float(both["avg"].iloc[-1])
    last = float(both["close"].iloc[-1])
    return {
        "name": name, "unit": unit, "value": round(value, 2), "above": now,
        "distance_pct": round((last - value) / value * 100, 2),
        "since": _day(both.index[-run]), "periods": run, "whole_history": run == len(both),
    }


def averages(df: pd.DataFrame, now=None) -> list[dict]:
    """The 200-day and 55-day simple averages of the close, and the 20-week
    simple average of each week's last close (the current week included).

    `under_way` marks a run that began in the session still open at `now`,
    or in the week `now` falls in: it is told as "so far today" or "this
    week", not dated as if a close had already held that side."""
    now = _new_york(now)
    close = df["close"]
    session_open = still_open(df, now)
    out = []
    for sessions, name in DAILY_AVERAGES:
        state = side_of(close, close.rolling(sessions).mean(), name, "session")
        if state:
            state["under_way"] = bool(session_open and state["periods"] == 1)
            out.append(state)
    stamps = pd.DatetimeIndex(close.index)
    weeks = (stamps.tz_convert(ET).tz_localize(None) if stamps.tz is not None else stamps).to_period("W-FRI")
    weekly = close.groupby(weeks).last()
    weekly.index = pd.Series(stamps, index=weeks).groupby(level=0).last().tolist()    # each week under its last session
    state = side_of(weekly, weekly.rolling(WEEKS).mean(), f"{WEEKS}-week", "week")
    if state:
        this_week = pd.Timestamp(now.date()).to_period("W-FRI") == weeks[-1]
        state["under_way"] = bool(this_week and state["periods"] == 1)
        out.append(state)
    return out


def _trough(pivots: list[dict], at: int, lows: bool) -> int:
    """The low (or high) of the move that pivot `at` belongs to, as a
    position in `pivots`. A low a few sessions after a lower one is that
    low's retest, not a new low: step back to the lowest pivot under
    MIN_APART sessions before, while it is lower.

    (Comparing a retest with an older low once told "a lower low" of a low
    that was 5% above the one nine sessions before it: SPY, April 2025.)"""
    while True:
        near = [i for i in range(at) if pivots[at]["index"] - pivots[i]["index"] < MIN_APART]
        if not near:
            return at
        if lows:
            best = min(near, key=lambda i: (pivots[i]["price"], -i))          # of equal ones, the later
            further = pivots[best]["price"] < pivots[at]["price"]
        else:
            best = max(near, key=lambda i: (pivots[i]["price"], i))
            further = pivots[best]["price"] > pivots[at]["price"]
        if not further:
            return at
        at = best


def _pair(pivots: list[dict], total: int, lows: bool) -> tuple[dict, dict] | None:
    """The last two separate lows (or highs): the low of the latest move,
    and the low of the move before it, which ended at least MIN_APART
    sessions earlier. None unless both are recent enough."""
    if not pivots:
        return None
    at = _trough(pivots, len(pivots) - 1, lows)
    second = pivots[at]
    if second["index"] < total - FRESH:
        return None
    for i in range(at - 1, -1, -1):
        if second["index"] - pivots[i]["index"] >= MIN_APART:
            first = pivots[_trough(pivots, i, lows)]
            return (first, second) if first["index"] >= total - LOOKBACK else None
    return None


def _rsi_near(rsi: pd.Series, index: int, lowest: bool):
    """RSI's lowest (or highest) reading within RSI_NEAR sessions of a low
    (or high), and the session it was read on: (value, timestamp)."""
    near = rsi.iloc[max(0, index - RSI_NEAR):index + RSI_NEAR + 1].dropna()
    if near.empty:
        return None
    at = near.idxmin() if lowest else near.idxmax()
    return float(near.loc[at]), at


def _diverges(df: pd.DataFrame, rsi: pd.Series, lows: bool) -> dict | None:
    """The divergence at the last two lows (`lows`) or the last two highs,
    or None."""
    pair = _pair((find_pivot_lows if lows else find_pivot_highs)(df, PIVOT_WINDOW), len(df), lows)
    if pair is None:
        return None
    first, second = pair
    beyond = second["price"] < first["price"] if lows else second["price"] > first["price"]
    equal = abs(second["price"] - first["price"]) <= first["price"] * EQUAL_WITHIN
    if not (beyond or equal):
        return None                              # a clearly higher low (or lower high): no divergence to speak of
    r1, r2 = _rsi_near(rsi, first["index"], lows), _rsi_near(rsi, second["index"], lows)
    if r1 is None or r2 is None:
        return None
    if (r2[0] - r1[0] if lows else r1[0] - r2[0]) < RSI_GAP:
        return None
    after = df["close"].iloc[second["index"] + 1:]
    if ((after < second["price"]) if lows else (after > second["price"])).any():
        return None                              # closed beyond it since: it no longer stands

    def point(pivot, reading):
        return {"day": _day(pivot["timestamp"]), "price": round(pivot["price"], 2),
                "rsi": round(reading[0], 1), "rsi_day": _day(reading[1])}

    return {
        "kind": "bullish" if lows else "bearish",
        "price": "equal" if equal else ("lower" if lows else "higher"),
        "first": point(first, r1), "second": point(second, r2),
        "_at": second["index"],
    }


def divergence(df: pd.DataFrame, rsi: pd.Series) -> dict | None:
    """RSI against price at the last two separate lows, or the last two
    separate highs (see _pair: a retest a few sessions after a low is the
    same low).

    Bullish: the second low is lower than the first or equal to it (within
    EQUAL_WITHIN) and RSI near it is at least RSI_GAP higher. Bearish: the
    mirror at the highs. Each RSI reading is the lowest (or highest) within
    RSI_NEAR sessions of its low (or high) and carries its own day. It
    stands only while no close has gone beyond the second low (or high).
    When both are found, the later one is returned."""
    found = [d for d in (_diverges(df, rsi, True), _diverges(df, rsi, False)) if d]
    if not found:
        return None
    best = max(found, key=lambda d: d["_at"])
    best.pop("_at")
    return best


def _met_since(df: pd.DataFrame, pattern: dict) -> bool:
    """Whether the price has traded at the pattern's target since its last
    point. The chart's own `target_reached` looks at the last close only, so
    a move that reached its target and came back still counts as open there
    (SPY, 2026-12-24: a double top "target" of $719.74 after a low of $684.52)."""
    target, bias = _number(pattern.get("target_price")), pattern.get("bias")
    times = [pd.Timestamp(p.get("time")) for p in pattern.get("boundary_points") or [] if p.get("time")]
    if target is None or bias not in ("bullish", "bearish") or not times:
        return False
    index = pd.DatetimeIndex(df.index)
    last = max(t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC") for t in times)
    index = index.tz_localize("UTC") if index.tz is None else index.tz_convert("UTC")
    after = df[index > last]
    if after.empty:
        return False
    return bool((after["high"] >= target).any() if bias == "bullish" else (after["low"] <= target).any())


def _spent(df: pd.DataFrame, pattern: dict) -> bool:
    return bool(pattern.get("target_reached") or _met_since(df, pattern))


def _name(pattern: dict) -> str:
    """A pattern's name as the chart's levels write it."""
    return str(pattern.get("pattern_type", "")).replace("_", " ").title()


def live_patterns(df: pd.DataFrame, patterns: list[dict], in_progress: bool = False) -> list[dict]:
    """The patterns still in play: a direction, a level and a target that has
    not been met. Confirmed ones first, then the surer.

    `so_far` marks one that only the price of a session still open
    (`in_progress`) has taken beyond its level: no close has confirmed it."""
    last = float(df["close"].iloc[-1])
    before = float(df["close"].iloc[-2]) if len(df) > 1 else None
    out = []
    for p in patterns or []:
        target, level, bias = _number(p.get("target_price")), _number(p.get("trigger_price")), p.get("bias")
        if bias not in ("bullish", "bearish") or target is None or level is None:
            continue
        if _spent(df, p):
            continue
        confirmed = bool(p.get("confirmed"))
        held = before is not None and bool(chart_patterns.confirmed(bias, level, before))
        out.append({
            "type": p.get("pattern_type", ""), "name": _name(p),
            "bias": bias, "level": round(level, 2), "confirmed": confirmed,
            "so_far": bool(in_progress and confirmed and not held),
            "target": round(target, 2), "to_target_pct": round((target - last) / last * 100, 1),
            "_sure": float(p.get("confidence") or 0),
        })
    out.sort(key=lambda p: (not p["confirmed"], -p["_sure"]))
    for p in out:
        p.pop("_sure")
    return out[:MAX_PATTERNS]


def spent_watch_levels(df: pd.DataFrame, patterns: list[dict]) -> set:
    """The chart's watch levels that belong to patterns whose target has been
    met, as (label, price): the chart lists "<Pattern> (unconfirmed)" at the
    level of every unconfirmed pattern (src/signals/price_projection.py),
    spent ones included, and a spent pattern is not a level to watch."""
    spent, live = set(), set()
    for p in patterns or []:
        level = _number(p.get("trigger_price"))
        if level is not None:
            (spent if _spent(df, p) else live).add((f"{_name(p)} (unconfirmed)", round(level, 2)))
    return spent - live                          # a live pattern of the same name at the same level keeps it


def _touches(count) -> str:
    """" (4 touches)", " (1 touch)", or nothing when the count is unknown."""
    try:
        count = int(count)
    except (TypeError, ValueError):
        return ""
    return f" ({count} touch{'' if count == 1 else 'es'})" if count > 0 else ""


def levels(last: float, analysis: dict, avgs: list[dict], spent=()) -> dict:
    """The nearest levels each side of the close: the chart's lines and
    levels (not its targets, and not the watch levels in `spent`) and the
    averages. Every distance here is how far the close would have to move
    to reach the level, as a share of the close, an average's too: of two
    levels on one side, the one further away never shows the smaller
    figure. (An average's own row says how far the close is from the
    average, as a share of the average: the same gap on the other base.
    The two agree to a hundredth near the average and part far from it.)"""
    spent = set(spent)
    found = []
    for p in analysis.get("projections") or []:
        price = _number(p.get("price"))
        if p.get("kind") not in ("resistance", "support") or price is None:
            continue
        label = p.get("label") or p["kind"].title()
        if (label, round(price, 2)) in spent:
            continue
        found.append((price, label, p.get("reason") or ""))
    for kind in ("support_levels", "resistance_levels"):
        for s in analysis.get(kind) or []:
            price = _number(s.get("price"))
            if price is not None:
                name = "Support" if kind == "support_levels" else "Resistance"
                found.append((price, f"{name} level{_touches(s.get('touches'))}", ""))
    for a in avgs:
        found.append((a["value"], f"{a['name']} average", ""))

    def row(price, label, reason):
        return {"price": round(price, 2), "label": label, "reason": reason,
                "distance_pct": round((price - last) / last * 100, 2) + 0.0}       # + 0.0: never "-0.0"

    seen, once = set(), []
    for f in found:                              # the same price twice (a line and a level): the first, which says more
        if round(f[0], 2) not in seen:
            seen.add(round(f[0], 2))
            once.append(f)
    above = sorted((f for f in once if f[0] > last), key=lambda f: f[0])
    below = sorted((f for f in once if f[0] <= last), key=lambda f: -f[0])
    return {"above": [row(*f) for f in above[:MAX_LEVELS]], "below": [row(*f) for f in below[:MAX_LEVELS]]}


def _when(day: str) -> str:
    """"Dec 5" from "2026-12-05"."""
    stamp = pd.Timestamp(day)
    return f"{stamp:%b} {stamp.day}"


def since_text(a: dict) -> str:
    """"since Dec 23", "since the week ending Oct 30"; "so far today" or
    "this week" for a run that began in a session or week not yet over;
    nothing when the run is as long as the history read (it began before it)."""
    if a["whole_history"]:
        return ""
    if a["unit"] == "session":
        return "so far today" if a.get("under_way") else f"since {_when(a['since'])}"
    return "this week" if a.get("under_way") else f"since the week ending {_when(a['since'])}"


def _pattern_state(p: dict) -> str:
    if p.get("so_far"):
        return "beyond its level so far today"
    return "confirmed" if p["confirmed"] else "not confirmed"


def reading(entry: dict, age: int | None = None) -> list[str]:
    """The card in plain sentences. `age`: how many minutes old the price so
    far can be, said when the session's close is not final."""
    lines = []
    parts = []
    for a in entry["averages"]:
        since = since_text(a)
        parts.append(f"{'above' if a['above'] else 'below'} its {a['name']} average (${a['value']:.2f})"
                     + (f" {since}" if since else ""))
    if entry["in_progress"]:
        start = f"At ${entry['price']:.2f} so far on {_when(entry['day'])} (its close is not final yet)"
    else:
        start = f"Closed at ${entry['price']:.2f} on {_when(entry['day'])}"
    if parts:
        lines.append(f"{start}: " + ", ".join(parts) + ".")
    else:
        lines.append(f"{start}. Too little history for the averages.")
    if entry["in_progress"]:
        old = f", which can be up to about {age} minutes old," if age else ""
        lines.append(f"Everything here uses that price{old} and can change by the close.")
    price = "the price so far" if entry["in_progress"] else "the close"

    if not entry["analysis"]:
        lines.append("Patterns and lines could not be worked out for it.")
    elif entry["patterns"]:
        p = entry["patterns"][0]
        beyond = "above" if p["bias"] == "bullish" else "below"
        target = f"${p['target']:.2f}, {abs(p['to_target_pct']):.1f}% {beyond} {price}"
        if p.get("so_far"):
            lines.append(f"{p['name']}: {beyond} ${p['level']:.2f} so far today. A close {beyond} it would confirm "
                         f"the pattern; its measured target is {target}.")
        elif p["confirmed"]:
            lines.append(f"{p['name']}: confirmed by a close {beyond} ${p['level']:.2f}. Its measured target is {target}.")
        else:
            lines.append(f"{p['name']}: not confirmed. A close {beyond} ${p['level']:.2f} would confirm it; "
                         f"the target would then be ${p['target']:.2f}.")
        opposite = [q for q in entry["patterns"][1:] if q["bias"] != p["bias"]]
        if opposite:
            q = opposite[0]
            lines.append(f"Against it: {q['name']} ({q['bias']}, {_pattern_state(q)}), target ${q['target']:.2f}.")
    else:
        lines.append("No chart pattern with an open target.")

    r = entry["rsi"]
    if r.get("value") is not None:
        text = f"RSI is {r['value']:.1f}."
        d = r.get("divergence")
        if d:
            a, b = d["first"], d["second"]
            low = d["kind"] == "bullish"
            made = {"equal": "an equal", "lower": "a lower", "higher": "a higher"}[d["price"]]
            text += (f" It made a {'higher low' if low else 'lower high'} ({a['rsi']:.1f} on {_when(a['rsi_day'])}, "
                     f"then {b['rsi']:.1f} on {_when(b['rsi_day'])}) while the price made {made} "
                     f"{'low' if low else 'high'} (${a['price']:.2f} on {_when(a['day'])}, then ${b['price']:.2f} on "
                     f"{_when(b['day'])}): a {d['kind']} divergence.")
        lines.append(text)

    up, down = entry["levels"]["above"], entry["levels"]["below"]
    if up or down:          # the lists' own figures as they are: rounded once more, 3.155% was said as 3.1%
        text = ""
        if up:
            text += f"Nearest level above: {up[0]['label']} at ${up[0]['price']:.2f} ({abs(up[0]['distance_pct']):.2f}% away)."
        if down:
            text += (" " if text else "") + (f"Nearest below: {down[0]['label']} at ${down[0]['price']:.2f} "
                                             f"({abs(down[0]['distance_pct']):.2f}% away).")
        lines.append(text)
    return lines


def _unreadable(symbol: str, name: str) -> dict:
    return {"symbol": symbol, "name": name, "ok": False, "note": "Its daily bars could not be read."}


def _card(symbol: str, name: str, df: pd.DataFrame, analysis: dict | None, now, kept_minutes: float) -> dict:
    """One index's card from its cleaned bars."""
    now = _new_york(now)
    analysed = analysis is not None
    analysis = analysis or {}
    patterns = analysis.get("patterns") or []
    last = float(df["close"].iloc[-1])
    rsi = _rsi(df["close"])
    value = rsi.dropna()
    in_progress = still_open(df, now)
    avgs = averages(df, now)
    entry = {
        "symbol": symbol, "name": name, "ok": True,
        "price": round(last, 2), "day": _day(df.index[-1]), "sessions": len(df),
        "in_progress": in_progress,  # the last price is the price so far, not a close
        "analysis": analysed,        # False: no patterns or lines to show, which is not "none found"
        "averages": avgs,
        "patterns": live_patterns(df, patterns, in_progress),
        "rsi": {"value": round(float(value.iloc[-1]), 1) if len(value) else None,
                "divergence": divergence(df, rsi)},
        "levels": levels(last, analysis, avgs, spent_watch_levels(df, patterns)),
    }
    entry["reading"] = reading(entry, price_age(kept_minutes) if in_progress else None)
    return entry


def outlook(symbol: str, name: str, bars, analysis: dict | None, now=None, kept_minutes: float = 0) -> dict:
    """One index's card. `bars` are its daily bars; `analysis` is the chart
    analysis of them as a dict (patterns, projections, support_levels,
    resistance_levels), or None when there were too few bars for it. `now`
    is for tests: the time used to tell whether the last session is over.
    `kept_minutes`: how long the answer is kept after it is made, by the
    caller and by a page that goes on showing it."""
    df = clean(bars)
    if df is None:
        return _unreadable(symbol, name)
    return _card(symbol, name, df, analysis, now, kept_minutes)


def build(read_bars, analyse, indexes=INDEXES, now=None, kept_minutes: float = 0) -> dict:
    """Every index's card. `read_bars(symbol)` returns its daily bars;
    `analyse(bars)` returns the chart analysis as a dict, or None. One index
    that cannot be read does not lose the others. Never raises."""
    cards = []
    for symbol, name in indexes:
        try:
            df = clean(read_bars(symbol))
            if df is None:
                cards.append(_unreadable(symbol, name))
                continue
            analysis = None
            try:
                analysis = analyse(df)
            except Exception as e:               # the averages and RSI still stand without it
                logger.warning("Index outlook: %s chart analysis failed (%s): %s",
                               symbol, type(e).__name__, str(e)[:120])
            cards.append(_card(symbol, name, df, analysis, now, kept_minutes))
        except Exception as e:
            logger.warning("Index outlook: %s failed (%s): %s", symbol, type(e).__name__, str(e)[:120])
            cards.append({"symbol": symbol, "name": name, "ok": False, "note": "Its outlook could not be worked out."})
    return {
        "ok": any(c.get("ok") for c in cards),
        "indexes": cards,
        "missing": MISSING,
        "note": ("Worked out from the daily bars of the ETF that tracks each index, so levels are the ETF's, "
                 "not the index's. The averages are simple ones (the chart page draws exponential averages, so "
                 "its lines sit a little elsewhere). Patterns, lines and levels are the chart page's own analysis. "
                 f"A low or high is known {PIVOT_WINDOW} sessions after it, so a pattern or divergence appears that "
                 f"much later. A low fewer than {MIN_APART} sessions after a lower one, or a high after a higher one, "
                 "counts as the same low or high. A reading of the chart, not a forecast."),
    }
