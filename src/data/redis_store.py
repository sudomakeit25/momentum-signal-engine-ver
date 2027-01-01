"""Redis storage helpers for persistent data (trades, alerts, watchlist).

Uses Upstash Redis for data that must survive Render restarts.
Falls back gracefully if Redis is not configured.
"""

import base64
import json
import logging
import re
import threading
import zlib
from datetime import datetime, timezone

logger = logging.getLogger("mse.redis_store")

_TRADES_KEY = "mse:trades"
_ALERT_HISTORY_KEY = "mse:alert_history"
_WATCHLIST_KEY = "mse:watchlist"
_LEADERBOARD_KEY = "mse:leaderboard"
_SEEN_SIGNALS_KEY = "mse:seen_signals"  # daily-rolled set of dispatched keys
_SEEN_SIGNALS_DATE_KEY = "mse:seen_signals_date"
_PUSH_TOKENS_KEY = "mse:push_tokens"  # { expo_token: {added_at, platform} }


# upstash_redis (checked in 1.7 and 1.10) sends every request with no time
# limit. A request that Upstash accepts and never answers would hang its
# thread for good: a request handler, the intraday loop, or the auto-trader's
# end-of-day close, which holds a lock across the call. These limit each
# attempt. The library retries once after 3 seconds, so at the very worst one
# command gives up after about 2 x (5 + 10) + 3 seconds.
REDIS_CONNECT_SECONDS = 5.0
REDIS_READ_SECONDS = 10.0      # the longest gap between bytes, not the whole transfer
_warned_no_limit = False

# What the requests have moved since the start, for /health/memory. The free
# plan allows 10 GB a month, and when 7 were gone by 2026-12-29 nothing here
# could say what had used them. By the first two parts of the key only: the
# page is public, and the rest can be a person's email address.
_KIND = re.compile(rb'\["\w+", ?"(mse:[a-z0-9_]+)[:"]')      # ["SET","mse:scorecard:packed","eJy...
_started = datetime.now(timezone.utc).isoformat(timespec="minutes")
_moved: dict[str, list[int]] = {}      # "mse:scorecard": [requests, bytes sent, bytes received]
_moved_lock = threading.Lock()


def _count(response) -> None:
    """httpx calls this with every answer, before its body has been read."""
    response.read()
    try:
        sent = response.request.content
        kind = _KIND.match(sent)
        with _moved_lock:
            row = _moved.setdefault(kind[1].decode() if kind else "other", [0, 0, 0])
            for i, n in enumerate((1, len(sent), response.num_bytes_downloaded)):
                row[i] += n
    except Exception as e:                                                # counting must not cost a request
        logger.debug("Redis request not counted: %s", e)


def traffic() -> dict:
    """The answered requests to Redis since the start, the MB they sent and
    received (their headers, about half a KB each, left out), and the five
    kinds of key that moved most."""
    with _moved_lock:
        rows = sorted(([k, *v] for k, v in _moved.items()), key=lambda r: -(r[2] + r[3]))

    def total(some: list) -> dict:
        requests, sent, received = (sum(r[i] for r in some) for i in (1, 2, 3))
        return {"requests": requests, "sent_mb": round(sent / 1e6, 2), "received_mb": round(received / 1e6, 2)}
    return {"since": _started, **total(rows), "most": {r[0]: total([r]) for r in rows[:5]}}


def _limit(client):
    """Put the time limit on a new client's requests, count what they move
    (traffic), and return the client. If a later version of the library is
    built differently, say so once and carry on without either, as before."""
    global _warned_no_limit
    try:
        import httpx
        http = client._http._client
        if not isinstance(http, httpx.Client):
            raise TypeError(f"unexpected HTTP client {type(http).__name__}")
        http.timeout = httpx.Timeout(REDIS_READ_SECONDS, connect=REDIS_CONNECT_SECONDS)
        http.event_hooks = {"response": [_count]}
    except Exception as e:
        if not _warned_no_limit:
            _warned_no_limit = True
            logger.warning("Redis requests have no time limit (%s: %s)", type(e).__name__, e)
    return client


def _get_redis():
    """Get Upstash Redis client, or None if not configured."""
    from config.settings import settings
    if settings.upstash_redis_rest_url and settings.upstash_redis_rest_token:
        try:
            from upstash_redis import Redis
            return _limit(Redis(
                url=settings.upstash_redis_rest_url,
                token=settings.upstash_redis_rest_token,
            ))
        except Exception as e:
            logger.warning("Redis connection failed: %s", e)
    return None


class ReadFailed(Exception):
    """A stored value could not be read. Raised to code that is about to
    change the value and write it back."""


def _read_for_update(redis, key: str, default, heal: bool = False):
    """The stored JSON value under `key`, for code that will change it and
    write it back; `default` when nothing is stored. Raises ReadFailed when
    the read or its decoding fails, or the value is not of `default`'s kind.

    The forgiving readers below answer a failed read with "nothing stored"
    (an empty list), which is right for showing a page. Writers used them
    too, and wrote that emptiness back with their one change: a single
    failed read during a delete emptied the journal, and one during a
    registration left a single user.

    A stored value that cannot be decoded will not decode next time either.
    For what people entered (the journal, the accounts, the watchlist) the
    read is still refused: nothing is written over it. For data the server
    makes for itself, pass `heal`: the value is logged as an error and read
    as `default`, so the next write replaces it. Refusing it would stop its
    writer for good. A read that FAILED raises either way."""
    try:
        raw = redis.get(key)
    except Exception as e:
        raise ReadFailed(f"{key}: {type(e).__name__}: {str(e)[:120]}") from e
    if raw is None or raw == "":
        return default
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(data, type(default)):
            raise ValueError(f"holds a {type(data).__name__}, not a {type(default).__name__}")
    except Exception as e:
        if heal:
            logger.error("Stored %s cannot be decoded (%s); starting it again", key, str(e)[:120])
            return default
        raise ReadFailed(f"{key}: {str(e)[:120]}") from e
    return data


# A list that goes back and forth whole is kept packed, about a sixth of the
# size, under its own key: the name of the plain one it replaces, and this.
PACKED = ":packed"


def pack(records: list[dict]) -> str:
    text = json.dumps(records, separators=(",", ":"))
    return base64.b64encode(zlib.compress(text.encode())).decode()


def unpack(packed: str) -> list[dict]:
    """What pack was given. ValueError when it cannot be decoded, as from json."""
    try:
        return json.loads(zlib.decompress(base64.b64decode(packed)))
    except zlib.error as e:
        raise ValueError(str(e)) from e


# --- Trade Journal ---

def save_trade(trade: dict) -> bool:
    """Append a trade to the journal."""
    redis = _get_redis()
    if not redis:
        return False
    try:
        trade["id"] = f"t_{datetime.now().strftime('%Y%m%d%H%M%S%f')}"
        trade["created_at"] = datetime.now().isoformat()
        trades = _read_for_update(redis, _TRADES_KEY, [])
        trades.append(trade)
        redis.set(_TRADES_KEY, json.dumps(trades))
        return True
    except Exception as e:
        logger.warning("Failed to save trade: %s", e)
        return False


def read_trades_strict() -> list[dict]:
    """The journal, for code that has to tell "no such trade" from "the
    journal could not be read": raises ReadFailed instead of answering an
    empty list."""
    redis = _get_redis()
    if not redis:
        raise ReadFailed("no store")
    return _read_for_update(redis, _TRADES_KEY, [])


def get_trades() -> list[dict]:
    """Get all trades from the journal."""
    redis = _get_redis()
    if not redis:
        return []
    try:
        data = redis.get(_TRADES_KEY)
        if data:
            if isinstance(data, str):
                return json.loads(data)
            return data
        return []
    except Exception as e:
        logger.warning("Failed to load trades: %s", e)
        return []


def delete_trade(trade_id: str) -> bool:
    """Delete a trade by ID."""
    redis = _get_redis()
    if not redis:
        return False
    try:
        trades = _read_for_update(redis, _TRADES_KEY, [])      # never get_trades(): see _read_for_update
        trades = [t for t in trades if not (isinstance(t, dict) and t.get("id") == trade_id)]
        redis.set(_TRADES_KEY, json.dumps(trades))
        return True
    except Exception as e:
        logger.warning("Failed to delete trade: %s", e)
        return False


def update_trade(trade_id: str, updates: dict) -> bool:
    """Update a trade by ID."""
    redis = _get_redis()
    if not redis:
        return False
    try:
        trades = _read_for_update(redis, _TRADES_KEY, [])
        for t in trades:
            # (an entry that is not a trade, from a corrupt write, used to
            # raise here and make every close answer "could not be saved")
            if isinstance(t, dict) and t.get("id") == trade_id:
                t.update(updates)
                break
        redis.set(_TRADES_KEY, json.dumps(trades))
        return True
    except Exception as e:
        logger.warning("Failed to update trade: %s", e)
        return False


# --- Alert History ---

def log_alert(alert: dict) -> bool:
    """Log a dispatched alert."""
    redis = _get_redis()
    if not redis:
        return False
    try:
        # With its zone. It was written without one (the server's clock,
        # UTC), and a browser reads a time without a zone as its own local
        # time: an alert sent at 09:35 in New York showed as "02:35 PM".
        alert["timestamp"] = datetime.now(timezone.utc).isoformat()
        existing = redis.get(_ALERT_HISTORY_KEY)
        history = json.loads(existing) if existing else []
        history.append(alert)
        # Keep last 500 alerts
        if len(history) > 500:
            history = history[-500:]
        redis.set(_ALERT_HISTORY_KEY, json.dumps(history))
        return True
    except Exception as e:
        logger.warning("Failed to log alert: %s", e)
        return False


def _with_zone(stamp):
    """A stored alert time with its zone. Entries written before the zone was
    kept have none: they are the server's clock, which is UTC."""
    if not isinstance(stamp, str) or not stamp:
        return stamp
    try:
        when = datetime.fromisoformat(stamp)
    except ValueError:
        return stamp
    return stamp if when.tzinfo is not None else when.replace(tzinfo=timezone.utc).isoformat()


def get_alert_history(limit: int = 100) -> list[dict]:
    """Get alert history, most recent first. Every time carries its zone
    (_with_zone), so the web and the phone show the right hour."""
    redis = _get_redis()
    if not redis:
        return []
    try:
        data = redis.get(_ALERT_HISTORY_KEY)
        if data:
            history = json.loads(data) if isinstance(data, str) else data
            history.reverse()
            history = history[:limit]
            for alert in history:
                if isinstance(alert, dict) and "timestamp" in alert:
                    alert["timestamp"] = _with_zone(alert["timestamp"])
            return history
        return []
    except Exception as e:
        logger.warning("Failed to load alert history: %s", e)
        return []


# --- Server-side Watchlist ---

# The watchlist goes straight into both scan universes, and it is saved by an
# endpoint anyone can call. It used to take any text, of any length: one name
# the data API refuses stopped every scan, and a list of thousands would have
# been scanned every five minutes on a 512 MB host.
WATCHLIST_MAX = 200
_WATCHLIST_SYMBOL = re.compile(r"[A-Z0-9^][A-Z0-9.\-/=^]{0,14}\Z")    # AAPL, BRK.B, BTC/USD, ^GSPC, GC=F


def clean_watchlist(symbols, limit: int | None = None) -> list[str]:
    """The list as the watchlist keeps it: upper-case, ticker-shaped names
    only, no repeats, the first `limit` (WATCHLIST_MAX unless given; 0 for
    no limit, to see what a cut would lose). Applied when it is saved and
    again when it is read, so a list saved before this check cannot hurt."""
    limit = WATCHLIST_MAX if limit is None else limit
    if not isinstance(symbols, (list, tuple)):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for s in symbols:
        if not isinstance(s, str):
            continue
        s = s.strip().upper()
        if s in seen or not _WATCHLIST_SYMBOL.match(s):
            continue
        seen.add(s)
        out.append(s)
        if limit and len(out) >= limit:
            break
    return out


def get_watchlist() -> list[str]:
    """Get the watchlist from Redis."""
    redis = _get_redis()
    if not redis:
        return []
    try:
        data = redis.get(_WATCHLIST_KEY)
        if data:
            return clean_watchlist(json.loads(data) if isinstance(data, str) else data)
        return []
    except Exception as e:
        logger.warning("Failed to load watchlist: %s", e)
        return []


def watchlist_for_update() -> list[str]:
    """The stored watchlist for code that will change it and save it back.
    Raises ReadFailed when it cannot be read (get_watchlist answers that
    with an empty list)."""
    redis = _get_redis()
    if not redis:
        return []
    return clean_watchlist(_read_for_update(redis, _WATCHLIST_KEY, []))


def save_watchlist(symbols: list[str]) -> bool:
    """Save the watchlist to Redis (cleaned: see clean_watchlist)."""
    redis = _get_redis()
    if not redis:
        return False
    try:
        redis.set(_WATCHLIST_KEY, json.dumps(clean_watchlist(symbols)))
        return True
    except Exception as e:
        logger.warning("Failed to save watchlist: %s", e)
        return False


# --- Per-user Storage ---

def get_user_data(user_id: str, key: str) -> list | dict | None:
    """Get user-scoped data from Redis."""
    redis = _get_redis()
    if not redis:
        return None
    try:
        data = redis.get(f"mse:user:{user_id}:{key}")
        if data:
            return json.loads(data) if isinstance(data, str) else data
        return None
    except Exception as e:
        logger.warning("Failed to load user data %s/%s: %s", user_id, key, e)
        return None


def user_list_for_update(user_id: str, key: str) -> list:
    """A user's stored list for code that will change it and write it back.
    Raises ReadFailed when it cannot be read (get_user_data answers that
    with None, which callers took for an empty list)."""
    redis = _get_redis()
    if not redis:
        return []
    return _read_for_update(redis, f"mse:user:{user_id}:{key}", [])


def set_user_data(user_id: str, key: str, data) -> bool:
    """Set user-scoped data in Redis."""
    redis = _get_redis()
    if not redis:
        return False
    try:
        redis.set(f"mse:user:{user_id}:{key}", json.dumps(data))
        return True
    except Exception as e:
        logger.warning("Failed to save user data %s/%s: %s", user_id, key, e)
        return False


# --- Signal Leaderboard ---

# The whole list, 0.6 MB as plain JSON, moves with every read and every write.
# Until 2027-01-01 each new signal took one of both: with the outcome checks
# some 40 MB on an ordinary day of 20 signals, and one week had 695. So a
# round's signals go in together, and the list is packed: some 4 MB. The plain
# list from before stays as it was, for a return to the code before this;
# src/scanner/scorecard.py says what to do before coming forward again.
# One thread adds and grades signals: the ten-minute loop.
LEADERBOARD_MAX = 2000
_unsaved: list[dict] = []       # signals a failed read or write left over: they go in with the next round


def _read_signals(redis) -> list[dict]:
    """The stored signals, oldest first. Raises when they cannot be read.

    Where nothing is packed yet the plain list is packed first, and only if
    there is still nothing then: a wrong "nothing there" must not put that
    older list, or an empty one, over the packed one. So once this has
    answered there is a packed list, and it may be written over."""
    key = _LEADERBOARD_KEY + PACKED
    packed = redis.get(key)
    if packed is None:
        plain = []
        for _ in range(2):              # an empty answer is asked for twice: once packed, it would stand for good
            plain = plain or _read_for_update(redis, _LEADERBOARD_KEY, [], heal=True)
        if redis.set(key, pack(plain), nx=True):
            logger.info("Leaderboard: no packed list, packed the plain one (%d signals)", len(plain))
            return plain
        packed = redis.get(key)         # another thread has just packed it, or it was there all along
        if packed is None:
            raise ReadFailed(f"{key}: neither there nor to be made")
    try:
        signals = unpack(packed)
        if not isinstance(signals, list):
            raise ValueError(f"holds a {type(signals).__name__}, not a list")
        return signals
    except ValueError as e:             # as with `heal` in _read_for_update
        logger.error("Stored %s cannot be decoded (%s); starting it again", key, str(e)[:120])
        return []


def record_signals(new: list[dict]) -> int:
    """Add a round's signals to the Leaderboard, with one read and one write
    however many they are. Returns how many of them are stored now: all, or
    none when the store failed. Then they wait (signals_waiting), and go in
    with the next round, also one that has no new signals of its own."""
    global _unsaved
    redis = _get_redis()
    if not redis:
        return 0
    good = []
    for s in new:
        try:                            # by itself: one that cannot be stored must not hold up the others, now and in every later round
            json.dumps(s)
            good.append(s)
        except (TypeError, ValueError) as e:
            logger.warning("Signal not recorded: %s", str(e)[:120])
    waiting = _unsaved + good
    if not waiting:
        return 0
    try:
        signals = _read_signals(redis)
        if _unsaved:                    # a write can arrive although its answer does not
            have = {_which(s) for s in signals}
            waiting = [s for s in waiting if _which(s) not in have]
        redis.set(_LEADERBOARD_KEY + PACKED, pack((signals + waiting)[-LEADERBOARD_MAX:]))
    except Exception as e:
        _unsaved = waiting[-LEADERBOARD_MAX:]
        logger.warning("Leaderboard: %d signals not saved, kept for the next round: %s", len(_unsaved), str(e)[:120])
        return 0
    if _unsaved:
        logger.info("Leaderboard: the signals kept from earlier rounds are saved")
    _unsaved = []
    return len(good)


def signals_waiting() -> bool:
    """Whether record_signals has some left over from a round it could not save."""
    return bool(_unsaved)


def _which(signal: dict) -> tuple:
    return tuple(signal.get(k) for k in ("recorded_at", "symbol", "action", "setup_type"))


def get_leaderboard_signals() -> list[dict]:
    """Get all tracked signals for leaderboard."""
    redis = _get_redis()
    if not redis:
        return []
    try:
        return _read_signals(redis)
    except Exception as e:
        logger.warning("Failed to load leaderboard: %s", e)
        return []


def update_leaderboard_signals(signals: list[dict]) -> bool:
    """Write back what get_leaderboard_signals returned, with new outcomes."""
    redis = _get_redis()
    if not redis:
        return False
    try:
        redis.set(_LEADERBOARD_KEY + PACKED, pack(signals))
        return True
    except Exception as e:
        logger.warning("Failed to update leaderboard: %s", e)
        return False


# --- Seen-signal tracking (dedup for auto-dispatch) ---

def _load_seen(key: str, date_key: str, what: str) -> tuple[set[str], str] | None:
    """(keys, stored date); (empty, "") when Redis is absent or holds none;
    None when the read FAILED. The loops must tell those apart: a failed
    read used to look like "nothing was sent today", and the loop then
    saved that empty set over the stored one and sent everything again.

    Only a request that failed is None. A stored value that cannot be
    decoded will not decode next time either: it reads as an empty list (and
    is logged), so the loop goes on and writes a good one over it. Waiting
    for it would stop the loop for good."""
    redis = _get_redis()
    if not redis:
        return set(), ""
    try:
        raw = redis.get(key)
        date = redis.get(date_key) or ""
    except Exception as e:
        logger.warning("Failed to load %s: %s", what, str(e)[:160])
        return None
    if not raw:
        return set(), str(date)
    try:
        keys = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(keys, (list, tuple, set)):
            raise ValueError(f"a {type(keys).__name__}, not a list")
        return {str(k) for k in keys}, str(date)
    except Exception as e:
        logger.error("Stored %s cannot be decoded (%s); starting it again", what, str(e)[:120])
        return set(), str(date)


def load_seen_signals() -> tuple[set[str], str] | None:
    """The daily scan's sent keys and their day; None when the read failed
    (see _load_seen)."""
    return _load_seen(_SEEN_SIGNALS_KEY, _SEEN_SIGNALS_DATE_KEY, "seen signals")


def save_seen_signals(keys: set[str], date_str: str) -> bool:
    """Persist the current seen-signal set + its day stamp."""
    redis = _get_redis()
    if not redis:
        return False
    try:
        redis.set(_SEEN_SIGNALS_KEY, json.dumps(sorted(keys)))
        redis.set(_SEEN_SIGNALS_DATE_KEY, date_str)
        return True
    except Exception as e:
        logger.warning("Failed to save seen signals: %s", e)
        return False


# --- Intraday-pattern session dedup ---
# Distinct from the daily _SEEN_SIGNALS_KEY because the dedup grain
# differs: intraday keys include pattern_type (V-reversal vs breakdown
# on the same symbol can both fire) and reset every trading day.

_INTRADAY_SEEN_KEY = "mse:intraday_seen"
_INTRADAY_SEEN_DATE_KEY = "mse:intraday_seen_date"
_INTRADAY_LATEST_KEY = "mse:intraday_latest"


def load_intraday_seen() -> tuple[set[str], str] | None:
    """The intraday loop's sent keys and their day; None when the read
    failed (see _load_seen)."""
    return _load_seen(_INTRADAY_SEEN_KEY, _INTRADAY_SEEN_DATE_KEY, "intraday seen")


def save_intraday_seen(keys: set[str], date_str: str) -> bool:
    redis = _get_redis()
    if not redis:
        return False
    try:
        redis.set(_INTRADAY_SEEN_KEY, json.dumps(sorted(keys)))
        redis.set(_INTRADAY_SEEN_DATE_KEY, date_str)
        return True
    except Exception as e:
        logger.warning("Failed to save intraday seen: %s", e)
        return False


def save_intraday_latest(patterns: list[dict]) -> bool:
    """Cache the most recent batch of detections for the REST endpoint."""
    redis = _get_redis()
    if not redis:
        return False
    try:
        redis.set(_INTRADAY_LATEST_KEY, json.dumps(patterns))
        return True
    except Exception as e:
        logger.warning("Failed to save intraday latest: %s", e)
        return False


def load_intraday_latest() -> list[dict]:
    redis = _get_redis()
    if not redis:
        return []
    try:
        raw = redis.get(_INTRADAY_LATEST_KEY)
        if not raw:
            return []
        data = json.loads(raw) if isinstance(raw, str) else raw
        return data or []
    except Exception as e:
        logger.warning("Failed to load intraday latest: %s", e)
        return []


# --- Expo push tokens (mobile app) ---

def get_push_tokens() -> dict[str, dict]:
    """Return a dict mapping Expo token -> metadata ({added_at, platform,
    ok}). Only tokens of a real token's shape: ones stored before that was
    checked are left out, so they are no longer sent to."""
    redis = _get_redis()
    if not redis:
        return {}
    try:
        raw = redis.get(_PUSH_TOKENS_KEY)
        if not raw:
            return {}
        data = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(data, dict):
            return {}
        return {t: (info if isinstance(info, dict) else {}) for t, info in data.items() if push_token_ok(t)}
    except Exception as e:
        logger.warning("Failed to load push tokens: %s", e)
        return {}


# Registration is an open endpoint (the phone app has no secret to send), and
# every alert is pushed to every stored token. Any text starting with
# "ExponentPushToken" used to be stored, without limit: past 100 tokens Expo
# refuses the whole request, so a few hundred made-up registrations silenced
# the owner's phone. Only the shape of a real token is stored now, and only
# the newest MAX_PUSH_TOKENS; a phone registers again each time the app
# opens, which puts it back at the front.
#
# A token Expo has accepted a message for is marked "ok" (confirm_push_tokens)
# and is never pushed out by a newer registration: with newest-wins alone,
# ten made-up tokens removed the owner's phone, which registers only when the
# app starts and so stayed out, silently. Made-up tokens are never marked:
# Expo answers DeviceNotRegistered for them and they are removed at the next
# alert (dispatcher._post_expo).
MAX_PUSH_TOKENS = 10


class PushTokensFull(Exception):
    """Every slot holds a device Expo delivers to: a new one cannot register."""


# Registering, marking and removing each read the whole record, change it and
# write it back, from request threads and from the scan thread: one at a time,
# or a registration between another's read and write was lost while the app
# said "registered".
_push_lock = threading.Lock()
_MARK_WAIT_SECONDS = 5.0      # how long marking waits for the lock before skipping this time
_PUSH_TOKEN = re.compile(r"ExponentPushToken\[[A-Za-z0-9_\-]{10,80}\]\Z")


def push_token_ok(token) -> bool:
    return isinstance(token, str) and bool(_PUSH_TOKEN.match(token))


def _proven(info) -> bool:
    """Whether Expo has accepted a message for this token (confirm_push_tokens)."""
    return isinstance(info, dict) and info.get("ok") is True


def add_push_token(token: str, platform: str = "unknown") -> bool:
    """Register (or refresh) an Expo push token. False when it is not a
    token or the store failed; raises PushTokensFull when every slot holds a
    device Expo delivers to."""
    if not push_token_ok(token):
        return False
    redis = _get_redis()
    if not redis:
        return False
    try:
        with _push_lock:
            tokens = _read_for_update(redis, _PUSH_TOKENS_KEY, {}, heal=True)    # devices register again at each launch
            tokens = {t: info for t, info in tokens.items() if push_token_ok(t)}
            before = tokens.pop(token, None)              # registering again makes it the newest
            tokens[token] = {
                "added_at": datetime.now().isoformat(),
                "platform": str(platform or "unknown")[:20],
                **({"ok": True} if _proven(before) else {}),
            }
            while len(tokens) > MAX_PUSH_TOKENS:
                # the oldest registration Expo has not accepted a message for makes room
                unproven = [t for t, info in tokens.items() if t != token and not _proven(info)]
                if not unproven:
                    raise PushTokensFull()
                tokens.pop(unproven[0])
            redis.set(_PUSH_TOKENS_KEY, json.dumps(tokens))
        return True
    except PushTokensFull:
        logger.warning("Push token not registered: all %d slots hold devices that receive alerts", MAX_PUSH_TOKENS)
        raise
    except Exception as e:
        logger.warning("Failed to add push token: %s", e)
        return False


def confirm_push_tokens(accepted: list[str]) -> bool:
    """Mark tokens Expo has just accepted a message for, so a newer
    registration cannot push them out (see MAX_PUSH_TOKENS). One write, and
    only when a mark is new. True when the marks are stored (or were already)."""
    redis = _get_redis()
    if not redis or not accepted:
        return False
    # Called on the scan thread after a push. When the store is slow the lock
    # can be held by a queue of registrations, each waiting on the store: the
    # mark is skipped this time (the next alert tries again) instead of
    # holding the scan up behind them.
    if not _push_lock.acquire(timeout=_MARK_WAIT_SECONDS):
        return False
    try:
        tokens = _read_for_update(redis, _PUSH_TOKENS_KEY, {}, heal=True)
        new = [t for t in accepted if isinstance(tokens.get(t), dict) and not _proven(tokens[t])]
        for t in new:
            tokens[t]["ok"] = True
        if new:
            redis.set(_PUSH_TOKENS_KEY, json.dumps(tokens))
        return True
    except Exception as e:
        logger.debug("Push tokens not marked as delivered to: %s", e)
        return False
    finally:
        _push_lock.release()


def remove_push_token(token: str) -> bool:
    redis = _get_redis()
    if not redis:
        return False
    try:
        with _push_lock:
            tokens = _read_for_update(redis, _PUSH_TOKENS_KEY, {}, heal=True)    # devices register again at each launch
            if token in tokens:
                del tokens[token]
                redis.set(_PUSH_TOKENS_KEY, json.dumps(tokens))
                return True
        return False
    except Exception as e:
        logger.warning("Failed to remove push token: %s", e)
        return False
