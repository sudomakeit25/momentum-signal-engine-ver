"""GET /v-reversals: everything about V formations on one page.

- the latest session's intraday Vs, from the 5-minute scan (kind v_reversal)
  and the whole-market scan (v_reversal_wide, src/scanner/wide_v.py), each
  with its trade plan and its results so far (the scorecard's outcomes);
- the latest daily V bottoms (src/scanner/v_bottoms.py);
- the record of each over the last `days` days (scorecard.summarize, with
  the results against the market);
- whether the Notifications page's "only V alerts" switch is on.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

INTRADAY = ("v_reversal", "v_reversal_wide")
KINDS = INTRADAY + ("v_bottom",)
SHOWN_OUTCOMES = ("m15", "h1", "eod", "d1", "d5", "night", "r", "first_touch")
MAX_ROWS = 300


def _row(r: dict) -> dict:
    out = r.get("outcome") or {}
    # a delayed-price V is graded from the first trade after it (scorecard.real_entry)
    entry = out.get("entry") or {}
    return {"ts": r.get("ts"), "symbol": r.get("symbol"), "kind": r.get("kind"),
            "wide": r.get("kind") == "v_reversal_wide", "price": r.get("price"), "stop": r.get("stop"),
            "target": r.get("target"), "choppy": r.get("choppy"),
            "graded_from": entry.get("price") if entry else r.get("price"),
            "no_trade_after": bool(entry) and entry.get("price") is None,
            "outcome": {k: out[k] for k in SHOWN_OUTCOMES if k in out}}


def view(days: int = 30) -> dict:
    """Never raises."""
    from src.notifications.dispatcher import load_config
    from src.scanner import scorecard, v_bottoms
    try:
        cutoff = (datetime.now(tz=scorecard.ET).date() - timedelta(days=days)).isoformat()
        records = [r for r in scorecard._load() if r.get("kind") in KINDS and r.get("date", "") >= cutoff]
        intraday = [r for r in records if r["kind"] in INTRADAY]
        day = max((r["date"] for r in intraday), default=None)
        latest = sorted((r for r in intraday if r["date"] == day), key=lambda r: r.get("ts", ""), reverse=True)
        record = {row["kind"]: row for row in scorecard.summarize(records)}
    except Exception as e:
        logger.warning("V page: scorecard unreadable: %s", str(e)[:120])
        day, latest, record = None, [], {}
    try:
        bottoms = v_bottoms.view()
    except Exception as e:
        logger.warning("V page: bottoms unreadable: %s", str(e)[:120])
        bottoms = {"ok": False, "rows": []}
    try:
        v_only = bool(load_config().v_only)
    except Exception:
        v_only = False
    return {
        "ok": True, "days": days, "day": day, "v_only": v_only,
        "latest": [_row(r) for r in latest[:MAX_ROWS]], "latest_count": len(latest),
        "record": {k: record.get(k) for k in KINDS},
        "bottoms": {k: bottoms.get(k) for k in ("ok", "date", "built_at", "scanned", "rule", "note")}
                   | {"rows": (bottoms.get("rows") or [])[:MAX_ROWS], "count": len(bottoms.get("rows") or [])},
    }
