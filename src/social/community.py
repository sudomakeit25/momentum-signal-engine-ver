"""Community Feed and Signal Sharing.

Stores shared signals and community posts in Redis.
"""

import json
import logging
import hashlib
from datetime import datetime, timezone

from src.data.redis_store import _get_redis

logger = logging.getLogger("mse.community")

_SHARED_SIGNALS_KEY = "mse:shared_signals"
_COMMUNITY_FEED_KEY = "mse:community_feed"

# Why something was not done, beside the "error" text. The routes choose the
# HTTP status by this, never by the words of an error (the store's own error
# text can say anything).
NOT_FOUND = "not_found"
TOO_LONG = "too_long"
EMPTY = "empty"
UNAVAILABLE = "unavailable"


class StoreUnavailable(Exception):
    """The store could not be read, as distinct from holding nothing."""


# --- Share Signals ---

def share_signal(signal_data: dict, user_id: str = "", user_name: str = "") -> dict:
    """Create a shareable signal. Returns the share ID."""
    share_id = hashlib.md5(
        f"{signal_data.get('symbol', '')}{datetime.now().isoformat()}{user_id}".encode()
    ).hexdigest()[:12]

    shared = {
        "id": share_id,
        "signal": signal_data,
        "user_id": user_id,
        "user_name": user_name or "Anonymous",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "views": 0,
    }

    redis = _get_redis()
    if not redis:
        return {"error": "Redis not available", "code": UNAVAILABLE}

    try:
        # Store individual shared signal
        redis.set(f"mse:share:{share_id}", json.dumps(shared))
    except Exception as e:
        logger.warning("Failed to share signal: %s", e)
        return {"error": str(e), "code": UNAVAILABLE}

    # Add to shared signals list. The signal is stored and its link works: a
    # list that could not be updated is not a failed share. (It answered an
    # error, and a caller that tried again made a second share.)
    try:
        existing = redis.get(_SHARED_SIGNALS_KEY)
        signals = json.loads(existing) if existing else []
        signals.append({"id": share_id, "symbol": signal_data.get("symbol", ""), "created_at": shared["created_at"]})
        if len(signals) > 500:
            signals = signals[-500:]
        redis.set(_SHARED_SIGNALS_KEY, json.dumps(signals))
    except Exception as e:
        logger.warning("Shared signal %s stored, but the list of recent shares was not updated: %s", share_id, e)

    return {"share_id": share_id, "url": f"/shared/{share_id}"}


def get_shared_signal(share_id: str) -> dict | None:
    """Get a shared signal by ID: None when there is none by that id.

    Raises StoreUnavailable when the store cannot be read. (That used to
    answer None as well, so during an outage every shared link read "Signal
    not found or has been removed".)
    """
    redis = _get_redis()
    if not redis:
        raise StoreUnavailable("no store")

    try:
        data = redis.get(f"mse:share:{share_id}")
        if not data:
            return None
        shared = json.loads(data) if isinstance(data, str) else data
    except Exception as e:
        logger.warning("Failed to get shared signal: %s", e)
        raise StoreUnavailable(str(e)) from e
    if not isinstance(shared, dict):
        raise StoreUnavailable("the stored signal is not readable")

    # Increment view count. The signal was read: a count that could not be
    # written is not a reason to refuse it.
    views = shared.get("views")
    if isinstance(views, bool) or not isinstance(views, (int, float)):
        views = 0                       # (a count that is not a number answered 500)
    shared["views"] = int(views) + 1
    try:
        redis.set(f"mse:share:{share_id}", json.dumps(shared))
    except Exception as e:
        logger.warning("Failed to count a view of a shared signal: %s", e)
    return shared


def get_recent_shares(limit: int = 20) -> list[dict]:
    """Get recently shared signals."""
    redis = _get_redis()
    if not redis:
        return []

    try:
        data = redis.get(_SHARED_SIGNALS_KEY)
        if not data:
            return []
        signals = json.loads(data) if isinstance(data, str) else data
        return list(reversed(signals[-limit:]))
    except Exception:
        return []


# --- Community Feed ---

MAX_POST_CHARS = 500        # the one place the limit is written; the route checks it too
MAX_COMMENT_CHARS = 300


def create_post(
    user_id: str,
    user_name: str,
    content: str,
    symbol: str = "",
    trade_data: dict | None = None,
) -> dict:
    """Create a community feed post."""
    if not content.strip():
        return {"error": "The post is empty", "code": EMPTY}
    if len(content) > MAX_POST_CHARS:
        return {"error": f"Post too long (max {MAX_POST_CHARS} characters)"}

    post_id = hashlib.md5(
        f"{user_id}{datetime.now().isoformat()}".encode()
    ).hexdigest()[:12]

    post = {
        "id": post_id,
        "user_id": user_id,
        "user_name": user_name,
        "content": content,
        "symbol": symbol.upper() if symbol else "",
        "trade_data": trade_data,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "likes": 0,
        "comments": [],
    }

    redis = _get_redis()
    if not redis:
        return {"error": "Redis not available"}

    try:
        existing = redis.get(_COMMUNITY_FEED_KEY)
        feed = json.loads(existing) if existing else []
        feed.append(post)
        if len(feed) > 1000:
            feed = feed[-1000:]
        redis.set(_COMMUNITY_FEED_KEY, json.dumps(feed))
        return {"post_id": post_id}
    except Exception as e:
        logger.warning("Failed to create post: %s", e)
        return {"error": str(e)}


def get_feed(limit: int = 50, symbol: str = "") -> list[dict]:
    """Get community feed posts."""
    redis = _get_redis()
    if not redis:
        return []

    try:
        data = redis.get(_COMMUNITY_FEED_KEY)
        if not data:
            return []
        feed = json.loads(data) if isinstance(data, str) else data

        if symbol:
            feed = [p for p in feed if p.get("symbol") == symbol.upper()]

        return list(reversed(feed[-limit:]))
    except Exception:
        return []


def add_comment(post_id: str, user_id: str, user_name: str, content: str) -> dict:
    """Add a comment to a post."""
    if not content.strip():
        return {"error": "The comment is empty", "code": EMPTY}
    if len(content) > MAX_COMMENT_CHARS:
        return {"error": f"Comment too long (max {MAX_COMMENT_CHARS} characters)", "code": TOO_LONG}

    redis = _get_redis()
    if not redis:
        return {"error": "Redis not available", "code": UNAVAILABLE}

    try:
        existing = redis.get(_COMMUNITY_FEED_KEY)
        feed = json.loads(existing) if existing else []

        for post in feed:
            if post["id"] == post_id:
                comment = {
                    "user_id": user_id,
                    "user_name": user_name,
                    "content": content,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }
                post.setdefault("comments", []).append(comment)
                redis.set(_COMMUNITY_FEED_KEY, json.dumps(feed))
                return {"status": "ok"}

        # (a comment on a post that is not there used to answer "ok" after
        # writing the whole feed back unchanged)
        return {"error": "Post not found", "code": NOT_FOUND}
    except Exception as e:
        logger.warning("Failed to add a comment: %s", e)
        return {"error": str(e), "code": UNAVAILABLE}


def like_post(post_id: str) -> dict:
    """Like a post."""
    redis = _get_redis()
    if not redis:
        return {"error": "Redis not available", "code": UNAVAILABLE}

    try:
        existing = redis.get(_COMMUNITY_FEED_KEY)
        feed = json.loads(existing) if existing else []

        for post in feed:
            if post["id"] == post_id:
                post["likes"] = post.get("likes", 0) + 1
                redis.set(_COMMUNITY_FEED_KEY, json.dumps(feed))
                return {"likes": post["likes"]}

        return {"error": "Post not found", "code": NOT_FOUND}
    except Exception as e:
        logger.warning("Failed to like a post: %s", e)
        return {"error": str(e), "code": UNAVAILABLE}
