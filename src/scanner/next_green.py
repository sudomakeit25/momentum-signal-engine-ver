"""When is a stock likely to close green next, and up 5% and 10%?

For each of these the chance for the next session, the chance that such a
day has come by each session after it, and the first session by which it is
more likely than not. next_green_record.py saves what was said before every
session and marks it after the close.

How the chances are made
- The size of a stock's days at the moment (day_size): half its average move
  with a half-life of 160 sessions, a quarter with 10 and a quarter from the
  days' ranges with 3.
- What days do in units of that size is much the same for every stock: one
  pool of the last WINDOW sessions of all TRACKED stocks. The chance of +5%
  is the share of the pool that was at least 5% / size.
- The session that trades first on a company's results has a jump of its own
  on top (RESULTS_JUMP), about 7% for calm and wild stocks alike.
- From 4:00 on the day itself the stock's own price before the open counts:
  the pool is then of the part of a day after its open, starting from there,
  wider after a large gap.

What was measured (scripts/next_green_check.py on the 22 stocks; the squared
misses against those of the stock's own usual share, 2025 and 2026; the
settings were chosen on earlier years)
- The evening before, nothing tells whether the next day is green: 58 things
  were tried (streaks, weekday, VIX, volume, averages, other stocks). Its
  chance is the stock's own usual share, and the page says so.
- At 9:15 with the price of 9:00 it is another matter: green 13 and 20%
  better than the usual share, +5% 13 and 20%, +10% 9 and 17%. Said 60 to
  70%, came 64%; said 30 to 40%, came 32%.
- The evening before, +5% and +10% are 1 to 3% better: little, but right on
  average (+5%: said 15.0%, came 14.7%; +10%: 4.4% and 3.8%).
- The dates: green said 64%, came 64%; +5% 54% and 53%; +10% 51% and 47%, a
  little early because large days come in clusters. Those of 80%: 87, 80 and
  76% came.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

COINS = ("CLSK", "MSTR", "COIN", "MARA", "RIOT", "HUT", "IREN", "CIFR", "WULF", "CORZ", "BTDR", "BTBT", "GLXY", "HOOD", "BMNR", "SBET")
TRACKED = COINS + ("NVDA", "TSLA", "AVGO", "PLTR", "SMCI", "AMD")
# the first session of the company as it is now (listed, merged, back from bankruptcy, another business):
# the days before are not its days
FIRST_DAY = {"CIFR": "2021-08-30", "WULF": "2021-12-14", "BTDR": "2023-04-17", "CORZ": "2024-01-24", "GLXY": "2025-05-16", "SBET": "2025-05-28",
             "BMNR": "2025-06-05"}
# these reported before the open at least two of the last three times (the hours of their filings with the SEC, up to
# November 2026), so the day itself is the first to trade on their results; for the others it is the session after.
# Whoever changes the hour has the wilder day one session off until this list follows
EARLY = ("HUT", "CIFR", "WULF", "CORZ", "BTDR", "BTBT", "GLXY", "SBET")

EVENTS = {"green": 0.0, "up5": 5.0, "up10": 10.0, "down5": -5.0, "down10": -10.0}        # percent, close to close
WINDOW = 1515                   # sessions of the pool, six years
MIN_SESSIONS = 250              # fewer days of its own: nothing is said about a stock
SHORT, LONG, RANGE = 10, 160, 3                 # half-lives in sessions
SHORT_PART, RANGE_PART, LONG_PART = 0.25, 0.25, 0.5
SMALLEST = 0.0016               # an average move under this is no stock that trades
RESULTS_JUMP = 0.07
GAP_WIDENS, GAP_MOST = 0.5, 4.0
POINTS = 401                    # the pool is kept as this many quantiles, at the shares of a bell curve from -4 to 4:
SHARES = np.array([math.erfc(-z / math.sqrt(2)) / 2 for z in np.linspace(-4, 4, POINTS)])       # its far ends too are finely kept
LEAST = 0.0001                  # no chance is said to be none, or certain


def happened(event: str, move_pct):
    """Whether a session of that change in % was one of these days (one change,
    or an array of them). Unchanged is not green."""
    line = EVENTS[event]
    if event == "green":
        return move_pct > 1e-9
    return move_pct >= line - 1e-9 if line > 0 else move_pct <= line + 1e-9


def _average(x: np.ndarray, half: float) -> np.ndarray:
    return pd.Series(x).ewm(halflife=half, min_periods=20).mean().to_numpy()


def day_size(d: pd.DataFrame) -> np.ndarray:
    """How large the stock's days are, as a standard deviation of log moves,
    known at each session's close. d: open, high, low, close, oldest first."""
    o, h, l, c = (d[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    before = np.r_[np.nan, c[:-1]]
    o = np.where(o > 0, o, before)
    h, l = np.fmax(np.fmax(h, c), o), np.fmin(np.fmin(l, c), o)
    with np.errstate(divide="ignore", invalid="ignore"):
        move = np.abs(np.log(c / before))
        # the day's size from its gap, its range and its open to close (Garman and Klass)
        span = np.sqrt(np.maximum(np.log(o / before) ** 2 + 0.5 * np.log(h / l) ** 2 - (2 * math.log(2) - 1) * np.log(c / o) ** 2, 0))
    long = _average(move, LONG)
    ranges = _average(span, RANGE) * long / np.maximum(_average(span, LONG), 1e-6)      # in units of moves
    return math.sqrt(math.pi / 2) * np.maximum(SHORT_PART * _average(move, SHORT) + RANGE_PART * ranges + LONG_PART * long, SMALLEST)


def rest_size(size, gap):
    """The size of the part of a day after its open: wider after a large gap."""
    return size * np.sqrt(1 + GAP_WIDENS * np.minimum(np.abs(gap) / size, GAP_MOST) ** 2)


def past(d: pd.DataFrame) -> dict:
    """A stock's sessions: "size" at each close, the "move" in %, and in units
    of the size known the evening before the "day" (close to close) and the
    "rest" of it (open to close)."""
    size = day_size(d)
    o, c = d["open"].to_numpy(dtype=float), d["close"].to_numpy(dtype=float)
    before, known = np.r_[np.nan, c[:-1]], np.r_[np.nan, size[:-1]]
    with np.errstate(divide="ignore", invalid="ignore"):
        o = np.where(o > 0, o, np.nan)
        return {"size": size, "move": (c / before - 1) * 100, "day": np.log(c / before) / known,
                "rest": np.log(c / o) / rest_size(known, np.log(o / before))}


def pool(parts) -> list[float]:
    """What the days of many stocks did, as POINTS quantiles."""
    x = np.concatenate([p[-WINDOW:] for p in parts])
    return [round(float(q), 4) for q in np.quantile(x[np.isfinite(x)], SHARES)]


def _chance(event: str, quantiles, size: float, start: float = 0.0) -> float:
    """The share of the pool that would have made it from `start` (a log move)."""
    line = math.log1p(EVENTS[event] / 100)
    under = float(np.interp((line - start) / size, quantiles, SHARES))
    return min(max(1 - under if EVENTS[event] >= 0 else under, LEAST), 1 - LEAST)


def usual(moves_pct: np.ndarray) -> dict[str, float]:
    """How often the stock's own days did it, over the last WINDOW sessions."""
    m = moves_pct[np.isfinite(moves_pct)][-WINDOW:]
    return {e: float((happened(e, m).sum() + 0.5) / (len(m) + 1)) for e in EVENTS}


def next_session(size: float, own: dict[str, float], days, results: bool = False) -> dict[str, float]:
    """The chances of one session, the evening before (or earlier). `own`:
    usual(); `days`: the pool of whole days; `results`: it is the first to
    trade on the company's results."""
    size = math.hypot(size, RESULTS_JUMP) if results else size
    return {e: own[e] if e == "green" else _chance(e, days, size) for e in EVENTS}


def this_morning(size: float, gap: float, rests) -> dict[str, float]:
    """The chances of the session about to open. `gap`: the log move from the
    last close to the stock's latest price; `rests`: the pool of the days'
    parts after the open."""
    return {e: _chance(e, rests, rest_size(size, gap), gap) for e in EVENTS}


def come_by(chances: list[float]) -> list[float]:
    """From each session's own chance, the chance that such a day has come by
    then, each day on its own."""
    return [float(x) for x in 1 - np.cumprod(1 - np.asarray(chances, dtype=float))]


def first_by(by: list[float], sure: float = 0.5) -> int | None:
    """The first session (counted from 1) by which it is that likely, or None."""
    return next((i for i, p in enumerate(by, 1) if p >= sure), None)
