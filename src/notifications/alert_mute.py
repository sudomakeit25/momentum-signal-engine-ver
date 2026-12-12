"""Alert types that are still scored but no longer sent.

Two kinds of mute:
- MANUAL: switched off by hand, with the reason. Gap recovery (BUY) is here:
  all six it sent on 2026-12-10, its first live day, were lower 15 minutes
  and an hour later (about -6% on average), against 13 of 20 holding in the
  replay it was tuned on. It stays muted until that is explained.
- Automatic: from the scorecard (src/scanner/scorecard.py), an alert type
  (kind and direction) is muted when, over the last LOOKBACK_DAYS, at least
  MIN_SCORED of its alerts have a result at the close and we are 90% sure
  (one-sided Wilson bound) that fewer than half went the alert's way. The
  bound keeps a type that is merely unlucky: over all alerts on 2026-12-12,
  inverted V (right at the close 15 times in 41, 37%) qualified and
  breakdown (46 in 98, 47%) did not. A muted type keeps being scored, so it
  is sent again once its record no longer qualifies.

  Only alerts that could have been sent count: with ALERTS_SKIP_CHOPPY on,
  alerts on Choppy tapes are never sent, so they are left out (otherwise a
  type that works on clean tapes could be muted for its choppy ones). Only
  the types these two paths send are judged (SENT_KINDS): the scorecard
  also tracks spike-watch kinds, peer-group moves and deep dips, which are
  either not sent or sent elsewhere.

The close is the horizon because these are same-day alerts: the paper
auto-trader closes everything by the end of the day.

Muting only withholds the message. The scorecard, the seen-keys that stop
repeats, and the paper auto-trader (which acts on movers setups before any
alert filter) are unchanged. Muted alerts do not claim the hour in
alert_rules, so they never hold back an opposite alert.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from datetime import datetime, timedelta

logger = logging.getLogger("mse.alert_mute")

MANUAL: dict[str, str] = {
    "gap_recovery": "muted by hand: all 6 alerts on 2026-12-10 fell straight away; under investigation",
}
# The intraday pattern types and the movers-screen setup types, the two paths
# alert_mute.split() is wired into in the intraday loop.
SENT_KINDS = frozenset({
    "v_reversal", "inverted_v", "breakout", "breakdown", "gap_recovery",
    "range_breakout", "vwap_reclaim", "vwap_rejection", "higher_low",
})
HORIZON = "eod"
LOOKBACK_DAYS = 30
MIN_SCORED = 30
Z = 1.2816                 # one-sided 90%
REFRESH_SECONDS = 3600     # the scorecard changes slowly; read it at most hourly

_lock = threading.Lock()
_cache: dict = {"at": 0.0, "auto": {}}


def _wilson_upper(wins: int, n: int, z: float = Z) -> float:
    """Upper end of the Wilson interval for a share of wins out of n."""
    p = wins / n
    centre = p + z * z / (2 * n)
    spread = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (centre + spread) / (1 + z * z / n)


def auto_mutes(records: list[dict], today=None, skip_choppy: bool | None = None) -> dict[tuple[str, str], str]:
    """{(kind, direction): reason} for the sent types the scorecard says lose
    at the close. Pure apart from reading ALERTS_SKIP_CHOPPY when
    `skip_choppy` is not given."""
    from src.scanner.scorecard import ET
    if skip_choppy is None:
        from config.settings import settings
        skip_choppy = bool(settings.alerts_skip_choppy)
    today = today or datetime.now(tz=ET).date()
    cutoff = (today - timedelta(days=LOOKBACK_DAYS)).isoformat()
    groups: dict[tuple[str, str], list[float]] = {}
    for r in records:
        value = (r.get("outcome") or {}).get(HORIZON)
        if (str(r.get("date") or "") < cutoff or not isinstance(value, (int, float))
                or r.get("kind") not in SENT_KINDS or (skip_choppy and r.get("choppy") is True)):
            continue
        groups.setdefault((r.get("kind"), r.get("direction")), []).append(float(value))
    out = {}
    for key, values in groups.items():
        n = len(values)
        wins = sum(v > 0 for v in values)
        if n >= MIN_SCORED and _wilson_upper(wins, n) < 0.5:
            out[key] = (f"right at the close {wins} times in {n} ({wins / n:.0%}) "
                        f"over {LOOKBACK_DAYS} days{', tapes not Choppy' if skip_choppy else ''}")
    return out


def muted(now: float | None = None) -> dict[tuple[str, str], str]:
    """{(kind, direction): reason} for automatic mutes, refreshed at most
    hourly. If the scorecard cannot be read, or reads empty (scorecard._load
    returns [] when Redis is down at a cold start), the last list is kept;
    after a restart that is an empty list, so nothing is muted automatically
    until the scorecard can be read (it fails open, like split()). Manual
    mutes are applied in reason_for() and cover both directions."""
    now = time.time() if now is None else now
    with _lock:
        if _cache["at"] and now - _cache["at"] < REFRESH_SECONDS:
            return dict(_cache["auto"])
    try:
        from src.scanner import scorecard
        records = scorecard._load()
        if not records:
            raise LookupError("the scorecard read empty")
        auto = auto_mutes(records)
    except Exception as e:
        logger.warning("Alert mutes not refreshed (%s); keeping %d", str(e)[:120], len(_cache["auto"]))
        with _lock:
            _cache["at"] = now
            return dict(_cache["auto"])
    with _lock:
        before = set(_cache["auto"])
        _cache.update(at=now, auto=auto)
    for key in sorted(set(auto) - before):
        logger.info("Alert type muted: %s %s, %s", key[0], key[1], auto[key])
    for key in sorted(before - set(auto)):
        logger.info("Alert type sent again: %s %s", key[0], key[1])
    return dict(auto)


def reason_for(kind: str, direction: str, auto: dict | None = None) -> str | None:
    """Why alerts of this type are muted, or None if they are sent."""
    if kind in MANUAL:
        return MANUAL[kind]
    return (muted() if auto is None else auto).get((kind, direction))


def split(items: list, type_of) -> tuple[list, list]:
    """(to send, muted), keeping order. `type_of(item)` gives (kind,
    direction). Never raises: if the check itself fails, everything is sent."""
    if not items:
        return [], []
    try:
        auto = muted()
        send, held = [], []
        for it in items:
            kind, direction = type_of(it)
            (held if reason_for(kind, direction, auto) else send).append(it)
    except Exception as e:
        logger.warning("Alert mute check failed (%s); sending all", str(e)[:120])
        return list(items), []
    if held:
        names = []
        for it in held:
            kind, direction = type_of(it)
            names.append(f"{getattr(it, 'symbol', '?')} {kind} {direction}")
        logger.info("Muted %d alerts (scored, not sent): %s", len(held), ", ".join(names))
    return send, held


def describe() -> list[dict]:
    """Every muted type with its reason, for the API."""
    auto = muted()
    rows = [{"kind": k, "direction": "both", "reason": r, "how": "manual"} for k, r in MANUAL.items()]
    rows += [{"kind": k, "direction": d, "reason": r, "how": "automatic"}
             for (k, d), r in sorted(auto.items()) if k not in MANUAL]
    return rows
