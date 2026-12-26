"""What bitcoin mining earns: the hash price, and the next difficulty change.

The hash price is what a unit of mining work is paid: US dollars a day for one
PH/s (a thousand trillion hashes a second). In coins it is

    86,400 s x 1e15 hashes / (difficulty x 2^32) x (block subsidy + fees)

since a block takes difficulty x 2^32 hashes on average; times bitcoin's price
it is dollars. Checked against CleanSpark's own figures: for its average of
38.3 EH/s in August 2026 this says 19.15 coins a day and it mined 19.12, for
36.0 EH/s in September 17.63 and it mined 17.64.

Difficulty is set anew every 2,016 blocks, about two weeks. The change is an
estimate until then, from how fast blocks have come since the last one.

A fact about the business, not a signal. Tested on CLSK's and six other
miners' 688 sessions from 2024-04 to 2026-12, in two halves: the hash price,
its change over 1, 5 and 20 days and its distance from its 60-day average,
against the next 1, 5 and 20 sessions. No relation held in both halves. The
largest, a high hash price before 20 good sessions in the second half (a
correlation of 0.47 for IREN, 0.49 for CIFR, 0.30 for CLSK), had the opposite
sign in the first. After the 27 falls and 43 rises in difficulty the five and
ten sessions that followed mostly changed sign between the halves too; the first
session after a fall was a weak one in both (CLSK 1.7% lower on average), which
27 falls cannot tell from chance. So nothing is alerted from it and no score
uses it.

Source: mempool.space's public figures (free, no key). Read at most every
READ_EVERY for the figures now and every HISTORY_EVERY for the year. Days are
UTC days, each one's figure its last reading.
"""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from datetime import datetime, timedelta, timezone

from src.data.public_feeds import FeedError, get_bytes

logger = logging.getLogger("mse.mining")

BASE = "https://mempool.space/api/v1/"
NOW_URL, PRICE_URL = BASE + "difficulty-adjustment", BASE + "prices"
CHANGES_URL, FEES_URL = BASE + "mining/difficulty-adjustments/1y", BASE + "mining/blocks/fees/1y"
MAX_BYTES = 2 * 1024 * 1024
READ_EVERY = 10 * 60
HISTORY_EVERY = 6 * 3600
HISTORY_KEPT = 48 * 3600        # the year as last read does this long when only it cannot be read again, or comes back short
FAILED_AGAIN = 2 * 60
KEEP_FAILING = 12 * 3600        # figures older than this are not shown when they cannot be read again
PRICE_OLDEST = 2 * 3600         # an older bitcoin price is not the price now
CHANGES_SHOWN = 8
FIRST_BLOCK, FAR_OFF = 1_230_768_000, 4e9       # seconds: a time outside of these is no time
HALVING_BLOCKS, HALVINGS = 210_000, 64          # after the 64th no new coins come: a height beyond it is no height
RETARGET_BLOCKS = 2016
COMPARE_DAYS, COMPARE_WITHIN = 30, 3        # "a month ago" is the last day known from 33 to 30 days back
EARLY_BLOCKS = 500              # until this many the estimate of the next change misses it by about 4 points (one
                                # standard deviation, simulated at a steady hash rate); halfway through by 2

FLEET = {"company": "CleanSpark", "symbol": "CLSK", "hashrate_eh": 36.0, "joules_per_th": 16.07, "as_of": "September 2026",
         "source": "https://investors.cleanspark.com/news/news-details/2026/CleanSpark-Releases-September-2026-Operational-Update"}

_lock = threading.Lock()
_mem: dict = {"now": None, "now_at": None, "history": None, "history_at": None, "failed_at": None}


def subsidy(height: int) -> float:
    """New coins in a block at this height."""
    return 50.0 / 2 ** min(height // HALVING_BLOCKS, HALVINGS)      # (an absurd height would fill the memory)


def coins_a_day(difficulty: float, coins_a_block: float) -> float:
    """Coins a day for one PH/s."""
    return 86_400 * 1e15 / (difficulty * 2 ** 32) * coins_a_block


def _json(url: str):
    try:
        return json.loads(get_bytes(url, MAX_BYTES))
    except ValueError:
        raise FeedError("not JSON") from None


def _positive(value) -> float:
    """A finite number above zero, or FeedError."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise FeedError(f"a number was expected, not {str(value)[:40]!r}")
    return float(value)


def changes(raw) -> list[dict]:
    """Difficulty's changes, oldest first, from [[time, height, difficulty,
    new / old], ...] in any order."""
    if not isinstance(raw, list) or not raw:
        raise FeedError("no difficulty changes")
    out = []
    for row in raw:
        if not isinstance(row, list) or len(row) < 4:
            raise FeedError("a difficulty change with parts missing")
        at, height, difficulty, ratio = (_positive(v) for v in row[:4])
        out.append({"at": int(at), "height": int(height), "difficulty": difficulty, "ratio": ratio})
    return sorted(out, key=lambda c: c["at"])


def difficulty_at(when: int, steps: list[dict]) -> float:
    """The difficulty in force at a time. Before the first change known it is
    the one that change replaced."""
    current = steps[0]["difficulty"] / steps[0]["ratio"]
    for c in steps:
        if c["at"] > when:
            break
        current = c["difficulty"]
    return current


def daily(fees, steps: list[dict]) -> list[dict]:
    """[{"day", "usd", "fee_share"}], one row a UTC day (its last reading),
    oldest first, from mempool.space's fee history, which carries the bitcoin
    price of the time. A row without a price, a height or a fee is left out."""
    if not isinstance(fees, list):
        raise FeedError("no fee history")
    days: dict[str, dict] = {}
    timed = (r for r in fees if isinstance(r, dict) and isinstance(r.get("timestamp"), (int, float)) and FIRST_BLOCK < r["timestamp"] < FAR_OFF)
    for row in sorted(timed, key=lambda r: r["timestamp"]):
        try:
            price, height = _positive(row.get("USD")), int(_positive(row.get("avgHeight")))
            fee = float(row["avgFees"]) / 1e8
        except (FeedError, KeyError, TypeError, ValueError, OverflowError):
            continue
        if not math.isfinite(fee) or fee < 0 or height > HALVINGS * HALVING_BLOCKS:
            continue
        block = subsidy(height) + fee
        day = datetime.fromtimestamp(row["timestamp"], tz=timezone.utc).date().isoformat()
        days[day] = {"day": day, "usd": round(coins_a_day(difficulty_at(row["timestamp"], steps), block) * price, 2),
                     "fee_share": round(fee / block * 100, 2), "fee": fee}
    return [days[d] for d in sorted(days)]


def next_change(raw) -> dict:
    """The change under way: {"pct", "at", "blocks_left", "height"}."""
    if not isinstance(raw, dict):
        raise FeedError("no estimate of the next difficulty change")
    pct, left = raw.get("difficultyChange"), raw.get("remainingBlocks")
    if isinstance(pct, bool) or not isinstance(pct, (int, float)) or not math.isfinite(pct) or not -100 < pct < 1000:
        raise FeedError("no estimate of the next difficulty change")
    if isinstance(left, bool) or not isinstance(left, int) or not 0 <= left <= RETARGET_BLOCKS:
        raise FeedError("no count of the blocks left")
    at = _positive(raw.get("estimatedRetargetDate")) / 1000
    retarget = int(_positive(raw.get("nextRetargetHeight")))
    return {"pct": round(pct, 2), "at": int(at), "blocks_left": left, "height": retarget - left, "since": retarget - RETARGET_BLOCKS}


def build(now_raw, price_raw, steps: list[dict], days: list[dict], now: datetime) -> dict:
    """The page's figures from the four answers."""
    price_raw = price_raw if isinstance(price_raw, dict) else {}
    price = _positive(price_raw.get("USD"))
    if now.timestamp() - _positive(price_raw.get("time")) > PRICE_OLDEST:
        raise FeedError("the bitcoin price is an old one")
    coming = next_change(now_raw)
    last = steps[-1]
    fee = sum(d["fee"] for d in days[-7:]) / len(days[-7:])         # a week's average: one block's fees jump about
    new = subsidy(coming["height"])
    coins = coins_a_day(last["difficulty"], new + fee)
    usd = coins * price
    day = now.astimezone(timezone.utc).date()
    series = [d for d in days if d["day"] < day.isoformat()] + [{"day": day.isoformat(), "usd": round(usd, 2)}]
    low, high = min(series, key=lambda d: d["usd"]), max(series, key=lambda d: d["usd"])
    then = day - timedelta(days=COMPARE_DAYS)
    before = [d for d in series if (then - timedelta(days=COMPARE_WITHIN)).isoformat() <= d["day"] <= then.isoformat()]
    return {
        "hash_price": {"usd": round(usd, 2), "coins": round(coins, 8), "low": low["usd"], "low_on": low["day"], "high": high["usd"],
                       "high_on": high["day"],
                       "month_ago": before[-1]["usd"] if before else None, "month_on": before[-1]["day"] if before else None,
                       "month_pct": round((usd / before[-1]["usd"] - 1) * 100, 1) if before else None,
                       "days_lower_pct": round(100 * sum(d["usd"] < series[-1]["usd"] for d in series[:-1]) / max(len(series) - 1, 1))},
        "price": round(price, 2), "subsidy": new, "fee_share_pct": round(fee / (new + fee) * 100, 1),
        "difficulty": {
            "last_pct": round((last["ratio"] - 1) * 100, 2), "last_at": last["at"],
            "next_pct": coming["pct"], "next_at": coming["at"], "blocks_left": coming["blocks_left"],
            "early": RETARGET_BLOCKS - coming["blocks_left"] < EARLY_BLOCKS,
            # the same work earns this much more or less after it, with the price and fees as they are
            "earnings_pct": round((1 / (1 + coming["pct"] / 100) - 1) * 100, 1),
            "changes": [{"at": c["at"], "pct": round((c["ratio"] - 1) * 100, 2)} for c in steps[::-1][:CHANGES_SHOWN]]},
        "series": [[d["day"], d["usd"]] for d in series],
    }


def _due(at: float | None, every: float, mono: float) -> bool:
    return at is None or mono - at >= every


def _history(since: int, mono: float) -> tuple[list[dict], list[dict]]:
    """The last year: its difficulty changes and its days. Read again every
    HISTORY_EVERY, and when the difficulty has changed since. Where that fails
    the year as last read does for HISTORY_KEPT while its difficulty is still
    the one in force: the price now matters far more than its last two days.
    So with one that comes back with less than half its days."""
    known = _mem["history"]
    same = known is not None and known[0][-1]["height"] == since
    if same and not _due(_mem["history_at"], HISTORY_EVERY, mono):
        return known
    try:
        steps = changes(_json(CHANGES_URL))
        if steps[-1]["height"] != since:                        # the old difficulty would be several percent off
            raise FeedError("the last difficulty change is not listed yet")
        days = daily(_json(FEES_URL), steps)
        if not days:
            raise FeedError("no day of the last year could be worked out")
        if same and 2 * len(days) < len(known[1]) and not _due(_mem["history_at"], HISTORY_KEPT, mono):
            raise FeedError(f"only {len(days)} days of the last year came")
    except Exception as e:
        if not same or _due(_mem["history_at"], HISTORY_KEPT, mono):
            raise
        logger.warning("The last year of mining earnings was not read again: %s", e)
        return known
    _mem.update(history=(steps, days), history_at=mono)
    return steps, days


def _read(now: datetime, mono: float) -> None:
    try:
        now_raw = _json(NOW_URL)
        steps, days = _history(next_change(now_raw)["since"], mono)
        figures = build(now_raw, _json(PRICE_URL), steps, days, now)
        _mem.update(now={**figures, "read_at": now.astimezone(timezone.utc).isoformat(timespec="seconds")}, now_at=mono, failed_at=None)
    except Exception as e:
        logger.warning("Mining earnings not read: %s: %s", type(e).__name__, str(e)[:160])
        _mem["failed_at"] = mono


def view(now: datetime | None = None) -> dict:
    """GET /mining-earnings. After a failed reading the last figures are shown
    with their time and "stale", for up to KEEP_FAILING. While one caller
    reads, the others get those too, "stale" when they are old: a slow source
    must not hold every thread of the server. Never raises."""
    now = now or datetime.now(tz=timezone.utc)

    def usable() -> bool:
        return _mem["now"] is not None and time.monotonic() - _mem["now_at"] <= KEEP_FAILING

    if _lock.acquire(blocking=not usable()):
        try:
            mono = time.monotonic()
            if _due(_mem["now_at"], READ_EVERY, mono) and _due(_mem["failed_at"], FAILED_AGAIN, mono):
                _read(now, mono)
        finally:
            _lock.release()
    if not usable():
        return {"ok": False, "note": "The mining figures could not be read just now."}
    old = time.monotonic() - _mem["now_at"] > 2 * READ_EVERY
    return {"ok": True, "stale": _mem["failed_at"] is not None or old, "fleet": FLEET, **_mem["now"]}

