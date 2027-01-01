import logging
import os
import threading
import time

from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from config.settings import settings
from src import heavy
from src.api.routes import router, _scan_cache, _SCAN_CACHE_TTL

# Before any background thread starts: make the allocator return freed memory
# (see src/heavy.py; the host has 512 MB and kept running out).
_ALLOCATOR = heavy.configure_allocator()

PORT = int(os.environ.get("PORT", 8000))

# Configure logging — uvicorn overrides basicConfig, so set levels explicitly
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
logger = logging.getLogger("mse")
logger.setLevel(logging.INFO)
logging.getLogger("mse.notifications").setLevel(logging.INFO)

# Ensure our loggers have a handler if basicConfig was overridden
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(asctime)s %(name)s %(levelname)s %(message)s"))
    logger.addHandler(_handler)
    logging.getLogger("mse.notifications").addHandler(_handler)

# Stop our handler from propagating to root — otherwise basicConfig's root
# handler prints each mse.* record a second time and every line appears
# twice in Render logs.
logger.propagate = False
logging.getLogger("mse.notifications").propagate = False

# Yahoo Finance blocks cloud IPs with anti-bot challenges ("Invalid Crumb",
# "User is unable to access this feature"). The errors are harmless — the
# Stock Screener page degrades gracefully — but they flood the log. Silence
# them in production; locally these loggers stay at default.
logging.getLogger("yfinance").setLevel(logging.CRITICAL)
logging.getLogger("curl_cffi").setLevel(logging.CRITICAL)
logging.getLogger("peewee").setLevel(logging.CRITICAL)

_REFRESH_INTERVAL = 600  # 10 min — dynamic universe is ~2k stocks, gives scan time to finish
_BARS_MAX_AGE = 60      # the daily scan takes no bars older than this: /scan gives its ranking out for another quarter of an hour

# Intraday-pattern scan runs on its own faster cadence and only during
# regular US market hours. Universe is capped — see _intraday_universe().
_INTRADAY_INTERVAL = 300  # 5 min
_SEEN_RETRY_SECONDS = 60  # how soon the intraday loop asks again for a sent-list it could not read
_stop_event = threading.Event()


def _is_market_hours_et(now_utc: "datetime | None" = None) -> bool:
    """True from 9:35 ET until 15 minutes before the session's close, on
    trading days: 15:45, or 12:45 on a half-day; never on a holiday.

    Skips the first 5 min after open (huge gaps look like Vs) and the
    last 15 min before close (close-out volatility distorts the window).
    The close comes from the exchange calendar (src.data.sessions): with a
    fixed 15:45 the loop ran on through the afternoon of a 13:00 close and
    alerted from the thin trades after it.

    Uses zoneinfo so the gate stays correct across DST transitions. The
    `now_utc` argument is for tests; production calls leave it None.
    """
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo
    from src.data import sessions
    if now_utc is None:
        now_utc = datetime.now(timezone.utc)
    et = now_utc.astimezone(ZoneInfo("America/New_York"))
    close = sessions.close_of(et.date())
    if close is None:
        return False
    minutes = et.hour * 60 + et.minute
    return 9 * 60 + 35 <= minutes <= close.hour * 60 + close.minute - 15


def _intraday_universe(top_n: int = 100) -> list[str]:
    """Universe for the intraday scan: watchlist + top movers from the
    most recent daily scan, deduped and capped."""
    from src.data.redis_store import get_watchlist
    universe: list[str] = []
    try:
        universe.extend(get_watchlist() or [])
    except Exception:
        pass
    cached = _scan_cache.get("scan_full")
    if cached:
        results = cached[1] or []
        # Sort by dollar volume, keep the top N.
        try:
            ranked = sorted(
                results,
                key=lambda r: (r.volume or 0) * (r.price or 0),
                reverse=True,
            )[:top_n]
            universe.extend(r.symbol for r in ranked)
        except Exception:
            pass
    # Dedupe preserving order so the watchlist appears first.
    seen = set()
    deduped = []
    for s in universe:
        if s not in seen:
            seen.add(s)
            deduped.append(s)
    return deduped


def signal_key(s) -> str:
    """Stable dedup key — symbol + action only.

    Price was dropped first because micro-drift re-fired the same alert.
    setup_type was dropped next: the generator emits the same symbol/action
    across multiple setup types (EMA_CROSSOVER, BREAKOUT, RSI_PULLBACK,
    VWAP_RECLAIM) on successive cycles as price drifts through trigger
    conditions, and the SMS body for each variant is identical to the
    user. A single BUY or SELL per symbol per day is the user-facing
    contract.
    """
    return f"{s.symbol}:{s.action.value}"


def _seen_record(load) -> tuple[bool, set[str], str]:
    """(known, keys, day) from one of redis_store's sent-list loaders. known
    is False when the read failed: the loop then asks again next cycle, and
    meanwhile sends nothing and saves nothing, because saving would put an
    empty list over the stored one."""
    try:
        loaded = load()
    except Exception as e:
        logger.warning("Sent-list read failed: %s", str(e)[:160])
        loaded = None
    if loaded is None:
        return False, set(), ""
    keys, day = loaded
    return True, set(keys), str(day or "")


WEAK_KEY = "weak:"       # prefix of the key a signal under the minimum confidence is recorded with


def _min_confidence() -> float:
    """The owner's minimum confidence for an alert (Notifications page): a
    number from 0 to 1. The default when the stored value cannot be read or
    is anything else. This figure is what the dispatcher now filters by, so
    falling back to 0 sent every signal whatever its confidence."""
    from src.notifications.dispatcher import NotificationConfig, load_config
    default = NotificationConfig().min_confidence
    try:
        value = float(load_config().min_confidence)
    except Exception:
        return default
    return value if 0.0 <= value <= 1.0 else default          # NaN fails both comparisons


def _sendable(signal, floor: float) -> bool:
    """Whether the dispatcher would send it: its confidence against the floor,
    compared exactly as dispatch_alerts does."""
    return (getattr(signal, "confidence", 0) or 0) >= floor


def _daily_keys(signals: list, floor: float = 0.0) -> set[str]:
    """The keys a scan's signals are recorded under: its own key for a signal
    the minimum confidence lets through, "weak:" + key for a weaker one.

    One alert per stock and direction a day is the rule, and a signal too
    weak to be sent used to use that key up: a 0.45 BUY on AMD at 10:05 was
    not sent, and a 0.80 BUY at 13:00 was then "already seen". The weak one
    is recorded apart, so it is tracked once and the stronger one still goes."""
    return {signal_key(s) if _sendable(s, floor) else WEAK_KEY + signal_key(s) for s in signals}


def _new_daily_signals(all_signals: list, seen: set[str], known: bool = True, floor: float = 0.0) -> list:
    """The daily scan's signals that have not been sent or recorded yet.

    * The stored record could not be read (known False): none. Nothing is
      sent, and nothing recorded, until it can be.
    * No record at all (first start, or an empty one): none. Every live
      signal is recorded without sending, so a first start does not send
      them all.
    * Otherwise: the signals whose key the record does not hold. That is
      also the rule on the first scan of a new day. On an ordinary rollover
      (the evening, UTC midnight) the record holds the whole day, so nothing
      is new; after a night with the server down it is this morning's
      signals, which used to be recorded as seen without ever being sent.
    * A signal under the minimum confidence (floor) is new once, under its
      "weak:" key; one that has since become strong enough is new again,
      because it was never sent (see _daily_keys).
    """
    if not known or not seen:
        return []
    out = []
    for s in all_signals:
        key = signal_key(s)
        if key in seen:
            continue                                   # sent, or held back on purpose, today
        if not _sendable(s, floor) and WEAK_KEY + key in seen:
            continue                                   # recorded while too weak, and still too weak
        out.append(s)
    return out


MAX_MISSED_WEEKDAYS = 1     # weekdays that may lie between a stored record's day and today (_record_recent)


class _SeenRecord:
    """A scan loop's record of what it has sent, as stored in Redis: the keys
    and the day they are for.

    `known` is False while the stored record could not be read. The loop then
    asks again each cycle (ensure) and meanwhile sends nothing and saves
    nothing: saving would put an empty list over the stored one."""

    def __init__(self, load):
        self._load = load
        self.known, self.keys, self.date = _seen_record(load)

    def ensure(self) -> bool:
        if not self.known:
            self.known, self.keys, self.date = _seen_record(self._load)
        return self.known


def _record_recent(record_day: str, today: str) -> bool:
    """Whether a stored record is recent enough to catch up from: it is the
    last trading day's, give or take one. At most MAX_MISSED_WEEKDAYS
    weekdays lie strictly between its day and today: Friday's record on
    Monday, or on Tuesday after a holiday Monday; Monday's on Wednesday.
    Weekdays are counted, not sessions, so the rule needs no calendar read."""
    from datetime import date, timedelta
    try:
        first, last = date.fromisoformat(record_day), date.fromisoformat(today)
    except (TypeError, ValueError):
        return False
    gap = (last - first).days
    if not 0 <= gap <= 7 * (MAX_MISSED_WEEKDAYS + 1):
        return False
    between = sum(1 for i in range(1, gap) if (first + timedelta(days=i)).weekday() < 5)
    return between <= MAX_MISSED_WEEKDAYS


def _daily_alerts(all_signals: list, seen: _SeenRecord, today: str) -> list:
    """Record the daily scan's signals and send the new ones. Returns the
    signals handed to the dispatcher.

    New is judged against the stored record (_new_daily_signals). On the first
    scan of a new day that is the last day's record, provided it is recent
    (_record_recent): after a night with the server down, the morning's
    signals are sent instead of being recorded as seen. A record from days ago
    is not caught up from (several days of changes would go out at once); the day
    then starts from the live keys, as on a first start. While the record
    cannot be read nothing is sent and nothing is saved."""
    from src.data.redis_store import save_seen_signals, signals_waiting
    from src.notifications import alert_rules
    from src.notifications.dispatcher import dispatch_alerts

    floor = _min_confidence()
    current_keys = _daily_keys(all_signals, floor)
    known = seen.ensure()
    new_day = known and today != seen.date
    judge = known and (not new_day or _record_recent(seen.date, today))
    new_signals = _new_daily_signals(all_signals, seen.keys, judge, floor)
    # For the leaderboard, once each: not again when a signal recorded while
    # weak becomes strong enough to send. (Worked out here, before a new day
    # replaces the record below.)
    to_track = [s for s in new_signals if WEAK_KEY + signal_key(s) not in seen.keys]
    if not known:
        logger.warning(
            "The record of sent signals is unreadable: %d live signals neither sent nor recorded this cycle",
            len(current_keys),
        )
    elif new_day:
        logger.info(
            "Daily rollover: clearing %d seen keys (was %s -> %s), %d signals new since then",
            len(seen.keys), seen.date or "none", today, len(new_signals),
        )
        seen.keys = set(current_keys)
        seen.date = today
        save_seen_signals(seen.keys, seen.date)
    elif not seen.keys:
        # Cold start with no persisted state: seed, don't re-fire.
        logger.info(
            "Cold-start seed: recording %d current keys without dispatching",
            len(current_keys),
        )
        seen.keys = set(current_keys)
        save_seen_signals(seen.keys, today)

    # --- Track signals for leaderboard ---
    if to_track or signals_waiting():
        try:
            from src.scanner.leaderboard import track_signals, check_outcomes
            tracked = track_signals(to_track)
            if tracked:
                logger.info("Leaderboard: tracked %d new signals", tracked)
            # Check outcomes for older signals every cycle
            check_outcomes(lookback_days=10)
        except Exception as e:
            logger.debug("Leaderboard tracking failed: %s", e)

    # Alerts only while the market is open, and none that contradict an alert
    # on the same stock from the last hour (src/notifications/alert_rules.py).
    # Signals outside market hours are still tracked above and marked seen
    # below; they are just not sent.
    # Under the minimum confidence: tracked above, never sent, and out before
    # the claim so they cannot hold back an opposite alert.
    to_send, too_weak = _above_floor(new_signals, floor)
    if too_weak:
        logger.info("Under the minimum confidence (%.0f%%), not sent: %d signals", floor * 100, len(too_weak))
    if to_send and not alert_rules.market_open():
        logger.info(
            "Market closed: %d new signals recorded, not sent "
            "(alerts go out 09:30-16:00 New York time on trading days)",
            len(to_send),
        )
        to_send = []
    if to_send and _v_only():                 # "Only V alerts" (Notifications page)
        logger.info("Only V alerts: %d daily-scan signals not sent", len(to_send))
        to_send = []
    if to_send:
        to_send, held = alert_rules.claim(to_send)
        if held:
            logger.info("Held back %d signals that contradict an alert within the hour: %s",
                        len(held), alert_rules.describe(held))
    if to_send:
        logger.info("Dispatching %d new signals...", len(to_send))
        try:
            dispatch_results = dispatch_alerts(to_send, floor)
            logger.info(
                "Auto-dispatch result: telegram=%s, webhook=%s, sms=%s",
                dispatch_results.get("telegram"),
                dispatch_results["webhook"], dispatch_results["sms"],
            )
        except Exception as e:
            logger.warning("Auto-dispatch failed: %s", e)
    elif not new_signals:
        logger.info("No new signals to dispatch")

    # Record every currently-live key as seen and persist, so the next cycle's
    # dedup sees them even after a restart mid-day. Not while the stored
    # record is unreadable: it would be replaced.
    if known:
        seen.keys.update(current_keys)
        save_seen_signals(seen.keys, today)
    return to_send


def _movers_alerts(new_setups: list, row_chop: dict, v_only: bool, delay_suffix: str = "") -> list:
    """Send the alerts for the movers screen's new setups. Returns the setups
    handed to the dispatcher.

    The alert, not the paper trade, is held back when it contradicts an alert
    on the same stock within the hour. Setups on a Choppy tape, of a muted
    kind, under "Only V alerts" or under the minimum confidence are dropped
    first, before alert_rules.claim: an alert that is not sent must not hold
    back another one."""
    from src.notifications import alert_mute, alert_rules
    from src.notifications.dispatcher import alert_label, dispatch_alerts

    to_alert, _ = _drop_choppy(
        new_setups, lambda s: row_chop.get(s.symbol),
        lambda s: {"symbol": s.symbol, "setup": s.setup_type.value,
                   "direction": "up" if s.action.value == "BUY" else "down"})
    to_alert, _ = alert_mute.split(
        to_alert, lambda s: (s.setup_type.value, "up" if s.action.value == "BUY" else "down"))
    # "Only V alerts": movers setups are not Vs (scored by the caller, not sent)
    if v_only and to_alert:
        logger.info("Only V alerts: %d movers setups not sent", len(to_alert))
        to_alert = []
    # under the minimum confidence the dispatcher sends nothing
    floor = _min_confidence()
    to_alert, _ = _above_floor(to_alert, floor)
    to_alert, held = alert_rules.claim(to_alert)
    if held:
        logger.info(
            "Held back %d setups that contradict an alert within the hour: %s",
            len(held), alert_rules.describe(held),
        )
    try:
        if to_alert:
            with alert_label(delay_suffix):
                result = dispatch_alerts(to_alert, floor)
            logger.info(
                "Movers dispatch result: telegram=%s webhook=%s sms=%s",
                result.get("telegram"), result.get("webhook"), result.get("sms"),
            )
    except Exception as e:
        logger.warning("Movers dispatch failed: %s", e)
    return to_alert


def _above_floor(signals: list, floor: float) -> tuple[list, list]:
    """(signals the dispatcher will send, signals under the minimum
    confidence). The dispatcher drops the weak ones anyway; taken out before
    alert_rules.claim, an unsent signal no longer holds back an opposite
    alert on the same stock for an hour."""
    keep = [s for s in signals if _sendable(s, floor)]
    return keep, [s for s in signals if not _sendable(s, floor)]


def _local_day() -> str:
    """The host's own date: the day the daily loop keeps its sent record for."""
    from datetime import datetime
    return datetime.now().strftime("%Y-%m-%d")


def _new_york_now():
    """The time in New York, for the daily loop's pre-market step."""
    from datetime import datetime
    from src.scanner import premarket
    return datetime.now(tz=premarket.ET)


def _build_scan_universe() -> list[str]:
    """Build the scan universe from FMP screener + user watchlist, with fallback."""
    from src.data import fmp_client
    from src.data.redis_store import get_watchlist
    from src.scanner.screener import get_default_universe

    liquid = fmp_client.get_liquid_universe()
    if not liquid:
        liquid = get_default_universe()
        logger.info("Using hardcoded default universe fallback: %d symbols", len(liquid))
    try:
        watchlist = get_watchlist()
    except Exception:
        watchlist = []
    merged = sorted(set(liquid) | set(watchlist))
    logger.info(
        "Scan universe built: %d symbols (liquid=%d, watchlist=%d)",
        len(merged), len(liquid), len(watchlist),
    )
    return merged


def _refresh_loop():
    """Continuously refresh market data and scan results in the background."""
    from src.data import client
    from src.scanner.screener import scan_universe
    from src.signals.generator import generate_signals
    from src.signals.patterns import detect_patterns
    from src.data.models import ScanResult
    from concurrent.futures import ThreadPoolExecutor

    from src.data.redis_store import load_seen_signals

    # Load persisted dedup state on boot so a Render restart doesn't mass-refire.
    # None means the read failed: it is asked again every cycle, and until it
    # answers no signal is sent or recorded. (A failed read used to count as
    # "nothing recorded": every live signal was then recorded as seen, unsent.)
    seen = _SeenRecord(load_seen_signals)
    logger.info(
        "Auto-dispatch boot: loaded %d seen keys (date=%s)%s",
        len(seen.keys), seen.date or "none", "" if seen.known else " [record unreadable]",
    )

    # `signal_key` is defined at module scope so it's importable by tests.

    while not _stop_event.is_set():
        try:
            # Rebuild universe each cycle so watchlist changes take effect
            symbols = _build_scan_universe()

            # Refresh Alpaca bar data and run the scan, one heavy step at a
            # time (src/heavy.py) so peaks do not stack past the host's memory.
            # top_n covers all symbols so every qualifying signal can dispatch;
            # max_price lifted so high-priced names like AVGO aren't excluded.
            # The bars are kept 15 minutes and this loop comes round every
            # ten, so every second "refresh" read the previous cycle's bars
            # and worked out the same answer again: a new daily signal could
            # be seen 22 minutes late. Each cycle now fetches its own.
            with heavy.heavy("daily scan"):
                client.get_bars("SPY", days=200, max_age=_BARS_MAX_AGE)
                bars_map = client.get_multi_bars(symbols, days=200, max_age=_BARS_MAX_AGE)
                results, bars_map = scan_universe(
                    symbols, top_n=len(symbols), min_price=5.0, max_price=10_000.0,
                    min_volume=500_000, return_bars=True,
                )

            def _enrich(result: ScanResult) -> None:
                try:
                    df = bars_map.get(result.symbol)
                    if df is None or len(df) < 50:
                        return
                    result.signals = generate_signals(df, result.symbol)
                    result.setup_types.extend(detect_patterns(df))
                    result.setup_types = list(set(result.setup_types))
                except Exception:
                    pass

            with ThreadPoolExecutor(max_workers=8) as executor:
                executor.map(_enrich, results)

            # --- Auto-dispatch new signals ---
            all_signals = []
            for r in results:
                all_signals.extend(r.signals)

            logger.info("Signal check: %d total signals from %d results", len(all_signals), len(results))

            # Record them and send the new ones (_daily_alerts). Its own guard,
            # as each warm-up below has: a failure here used to end the cycle,
            # so the Scanner page kept old results and no step below ran.
            today_str = _local_day()
            try:
                _daily_alerts(all_signals, seen, today_str)
            except Exception as e:
                logger.error("Daily alerts failed (%s): %s", type(e).__name__, str(e)[:200])

            # (The previous 'watchlist alerts' block here double-dispatched
            # the same signals that had just gone out in the main block above.
            # Removed — a watchlist symbol already fires through the main
            # dispatch when a new signal appears on it.)

            # Preserve the legacy cache slot the /scan endpoint reads with defaults
            legacy_top20 = [r for r in results if r.price <= 500.0][:20]
            _scan_cache["scan_20_5.0_500.0_500000"] = (time.time(), legacy_top20)
            _scan_cache["scan_full"] = (time.time(), results)
            logger.info(
                "Background refresh complete: %d total results, %d in legacy top-20 cache",
                len(results), len(legacy_top20),
            )

            # Warm the profile-screener (yfinance) cache for hot sectors so the
            # user never hits a cold load on the Stock Screener page. Off by
            # default (PROFILE_WARMUP_ENABLED): it held ~110 MB on the host.
            try:
                if settings.profile_warmup_enabled:
                    from src.scanner.profile_screener import warm_cache
                    warmed = 0 if heavy.should_skip("profile warmup") else heavy.run(
                        "profile warmup", warm_cache)
                    if warmed:
                        logger.info("Profile screener cache warmed: %d rows", warmed)
            except Exception as e:
                logger.debug("Profile screener warmup failed: %s", e)

            # Cyclical / mean-reversion scan, hourly. Two parallel scans
            # at different time horizons, merged into one cache:
            #   FAST: hourly bars / 7 days, on watchlist + top 300 by
            #         momentum score. Catches active oscillators like
            #         CLSK, RIVN.
            #   SLOW: daily bars / 60 days, on a curated list of sector
            #         ETFs, utilities, staples, REITs, bond proxies.
            #         These rarely show up in momentum scans but
            #         oscillate cleanly on the larger timeframe.
            # Same detector + thresholds — only the bar timeframe and
            # lookback differ.
            try:
                prev = _scan_cache.get("cyclicals")
                stale = (not prev) or (time.time() - prev[0] >= 60 * 60)
                if stale and not heavy.should_skip("cyclical scan"):
                    from src.scanner.cyclical import scan_cyclicals, CYCLICAL_CANDIDATES_EXTRA
                    from src.data.redis_store import get_watchlist
                    from alpaca.data.timeframe import TimeFrame as _TF

                    top_by_score = sorted(
                        results, key=lambda r: r.score or 0, reverse=True
                    )[:300]
                    fast_universe = list(
                        {s for s in (get_watchlist() or [])}
                        | {r.symbol for r in top_by_score}
                    )

                    cyc_fast = []
                    if fast_universe:
                        cyc_fast = heavy.run("cyclical scan", scan_cyclicals, fast_universe)
                        logger.info(
                            "Cyclical fast scan: %d cyclicals from %d symbols",
                            len(cyc_fast), len(fast_universe),
                        )

                    cyc_slow = heavy.run(
                        "cyclical scan (daily)", scan_cyclicals,
                        list(CYCLICAL_CANDIDATES_EXTRA),
                        timeframe=_TF.Day,
                        lookback_days=60,
                    )
                    logger.info(
                        "Cyclical slow scan: %d cyclicals from %d symbols",
                        len(cyc_slow), len(CYCLICAL_CANDIDATES_EXTRA),
                    )

                    # Dedup by symbol — fast wins on conflict (more
                    # actionable, shorter horizon).
                    # (Not named `seen`: that is this loop's sent record.
                    # Under that name the next cycle handed the alerts step
                    # a set of symbols and every cycle after it failed.)
                    fast_symbols = {c.symbol for c in cyc_fast}
                    merged = list(cyc_fast) + [c for c in cyc_slow if c.symbol not in fast_symbols]
                    merged.sort(key=lambda c: c.cyclical_score, reverse=True)
                    _scan_cache["cyclicals"] = (
                        time.time(),
                        [c.to_dict() for c in merged],
                    )
                    logger.info(
                        "Cyclical merged: %d total (%d fast + %d slow)",
                        len(merged), len(cyc_fast), len(cyc_slow),
                    )
            except Exception as e:
                logger.warning("Cyclical scan failed: %s", e)

            # Warm the short-squeeze scan so the web/mobile widgets get an
            # instant cache hit. scan_short_squeeze has its own internal
            # file cache, so this is cheap once warm (it recomputes only
            # after that cache's TTL expires).
            try:
                from src.scanner.advanced_signals import scan_short_squeeze
                if not heavy.should_skip("short squeeze"):
                    squeeze = heavy.run("short squeeze", scan_short_squeeze)
                    logger.info("Short squeeze scan: %d candidates", len(squeeze))
            except Exception as e:
                logger.warning("Short squeeze scan failed: %s", e)

            # Warm the catalyst watch too: uncached it takes about half a
            # minute, too long for a page load. It keeps its own 30-minute
            # cache, so most cycles this returns immediately.
            try:
                from src.scanner.catalyst_watch import scan_catalyst_watch
                if not heavy.should_skip("catalyst watch"):
                    watch = heavy.run("catalyst watch", scan_catalyst_watch)
                    logger.info(
                        "Catalyst watch: %d upcoming, %d reacting",
                        len(watch["upcoming"]), len(watch["reacting"]),
                    )
            except Exception as e:
                logger.warning("Catalyst watch scan failed: %s", e)

            # Pre-market gap list: keep it warm, and from 9:00 ET log the gaps
            # to the scorecard so we learn whether such gaps continue or fade.
            try:
                from src.scanner import premarket, scorecard as _sc
                et_now = _new_york_now()
                # to the day's own close (13:00 on a half-day), and not on a holiday
                if premarket.in_scan_hours(et_now):
                    gaps = heavy.run("pre-market gaps", premarket.scan_premarket_gaps)
                    if et_now.hour >= 9 and gaps.get("gaps"):
                        _score(_sc, premarket.scorecard_alerts(gaps))
            except Exception as e:
                logger.warning("Pre-market scan failed: %s", e)

            # Fill in what happened after each logged alert (throttled inside).
            try:
                from src.scanner import scorecard
                updated = 0 if heavy.should_skip("scorecard outcomes") else heavy.run(
                    "scorecard outcomes", scorecard.refresh_outcomes)
                if updated:
                    logger.info("Scorecard: %d outcomes updated", updated)
            except Exception as e:
                logger.warning("Scorecard refresh failed: %s", e)
            # The Buy now? verdicts scored on every stock (src/scanner/buy_check_shadow.py).
            try:
                from src.scanner import buy_check_shadow
                if buy_check_shadow.refresh_due() and not heavy.should_skip("buy now record"):
                    updated = heavy.run("buy now record", buy_check_shadow.refresh)
                    if updated:
                        logger.info("Buy now? record: %d outcomes updated", updated)
            except Exception as e:
                logger.warning("Buy now? record refresh failed: %s", e)
        except Exception as e:
            logger.warning("Background refresh failed: %s", e)

        # Probability map live record (src/scanner/map_record.py), outside the
        # scan's try so a failed scan cannot skip it: save the last finished
        # session's tables and score earlier ones. The "anything to do?" check
        # runs outside the heavy-step lock; a failed run writes nothing and is
        # retried after 30 minutes.
        try:
            from src.scanner import map_record
            if map_record.due() and map_record.needs_work() and not heavy.should_skip("map record"):
                done = heavy.run("map record", map_record.run_daily)
                if done:
                    logger.info("Map record: %s", done)
        except Exception as e:
            logger.warning("Map record failed: %s", str(e)[:200])

        # Next Green Day (src/scanner/next_green_record.py): mark the forecasts
        # whose session is over and save the next session's, once per finished
        # session. A failed run writes nothing and is tried again after 30 minutes.
        try:
            from src.scanner import next_green_record
            if next_green_record.due() and next_green_record.needs_work() and not heavy.should_skip("next green day"):
                done = heavy.run("next green day", next_green_record.run_evening)
                if done:
                    logger.info("Next green day: %s", done)
        except Exception as e:
            logger.warning("Next green day failed: %s", str(e)[:200])

        # The opening trap on paper (src/scanner/opening_trap.py): each session's
        # morning is worked out once, from 11:30. No alert comes of it. A failed
        # run writes nothing and is tried again after 30 minutes.
        try:
            from src.scanner import opening_trap
            if opening_trap.due() and not heavy.should_skip("opening trap"):
                done = heavy.run("opening trap", opening_trap.run)
                if done:
                    logger.info("Opening trap: %s", done)
        except Exception as e:
            logger.warning("Opening trap failed: %s", str(e)[:200])

        # The breadth thrust (src/scanner/breadth_thrust.py): how many of the
        # exchange's issues rose and fell is counted once after each close, and
        # a message goes out on the day the signal fires. A run that fails, or
        # finds too few prices, is tried again after ten minutes.
        try:
            from src.scanner import breadth_thrust
            if breadth_thrust.due() and not heavy.should_skip("breadth thrust"):
                done = heavy.run("breadth thrust", breadth_thrust.run)
                if done:
                    logger.info("Breadth thrust: %s", done)
        except Exception as e:
            logger.warning("Breadth thrust failed: %s", str(e)[:200])

        # Probability map evening digest and volatility-shift alerts
        # (src/notifications/map_alerts.py): once per finished session.
        try:
            from src.notifications import map_alerts
            if map_alerts.evening_due() and not heavy.should_skip("map digest"):
                sent = heavy.run("map digest", map_alerts.evening)
                if sent:
                    logger.info("Map alerts: %s", sent)
        except Exception as e:
            logger.warning("Map digest failed: %s", str(e)[:200])

        _stop_event.wait(_REFRESH_INTERVAL)


def _warm_profile_cache_on_startup() -> None:
    if not settings.profile_warmup_enabled:
        logger.info("Startup profile cache warmup off (PROFILE_WARMUP_ENABLED); "
                    "the Stock Screener loads on demand")
        return
    try:
        from src.scanner.profile_screener import warm_cache
        if heavy.should_skip("startup profile warmup"):
            return
        rows = heavy.run("startup profile warmup", warm_cache)
        logger.info("Startup profile cache warmup: %d rows", rows)
    except Exception as e:
        logger.warning("Startup profile cache warmup failed: %s", e)


def _intraday_scan_loop():
    """Faster scan loop dedicated to intraday-pattern detection.

    Runs every 5 minutes, but only during regular US market hours so
    we never burn Alpaca rate limit pre-market or overnight. Each cycle:
      1. Build a small universe (watchlist + top 100 dollar-volume names
         from the most recent daily scan).
      2. Run all three pattern detectors over 5-min bars.
      3. Skip patterns already seen in this trading session.
      4. Dispatch new patterns through the intraday-specific dispatcher
         (separate dedup grain from the daily Signal flow).
      5. Cache the latest detection batch for the REST endpoint.
    """
    from src.data.redis_store import (
        load_intraday_seen,
        save_intraday_seen,
        save_intraday_latest,
    )
    from src.scanner.intraday_patterns import scan_intraday_patterns
    from src.scanner.gap_recovery import scan_gap_recoveries
    from src.scanner.pattern_universe import pattern_universe
    from src.data import live_price
    from src.scanner import trade_plan
    from src.notifications import alert_mute, alert_rules
    from src.scanner.intraday_movers import scan_intraday as scan_intraday_movers
    from src.scanner import scorecard, spike_reversal
    from src.trading import auto_trader
    from src.notifications.dispatcher import (
        alert_label,
        dispatch_alerts,
        dispatch_intraday_patterns,
        dispatch_intraday_watches,
        retry_failed_telegram,
    )
    from datetime import datetime

    # None means the read failed: asked again each cycle, and nothing is
    # scanned or sent until it answers. (A failed read used to count as "nothing
    # sent today": the loop saved an empty set over the stored one, and every
    # pattern, setup and whole-market V of the day went out again.)
    seen_known, seen_keys, seen_date = _seen_record(load_intraday_seen)
    logger.info(
        "Intraday loop boot: %d seen keys (date=%s)",
        len(seen_keys), seen_date or "none",
    )

    while not _stop_event.is_set():
        try:
            # Resend Telegram alerts that failed earlier (the loops mark alerts
            # seen whether or not they were delivered). Runs outside market
            # hours too, because the refresh loop's alerts can fire any time.
            retry_failed_telegram()

            # The weekly whole-market overnight scan (src/scanner/whole_market.py):
            # a background build when the last one is a week old, at quiet times.
            try:
                from src.scanner import whole_market
                whole_market.maybe_refresh()
            except Exception as e:
                logger.warning("Whole-market scan check failed: %s", e)

            # Daily V bottoms (src/scanner/v_bottoms.py): built in the background
            # once a session's daily bars are final, then sent and scored.
            try:
                from src.scanner import v_bottoms
                v_bottoms.maybe_build()
            except Exception as e:
                logger.warning("V bottoms check failed: %s", e)

            # "What followed" cards (src/scanner/what_followed.py): prepared in the
            # background once a session's bars are final, so a chart page gets
            # them from memory.
            try:
                from src.scanner import what_followed
                what_followed.maybe_warm()
            except Exception as e:
                logger.warning("What followed warm-up check failed: %s", e)

            # CLSK alerts for a possible 5% or 10% move (src/scanner/stock_alerts.py):
            # bitcoin's overnight move before the open, a wild-days heads-up in
            # the morning, the live move in the session. Runs at any hour.
            try:
                from src.scanner import stock_alerts
                stock_alerts.tick()
            except Exception as e:
                logger.warning("Stock alerts failed: %s", e)

            if not _is_market_hours_et():
                _stop_event.wait(_INTRADAY_INTERVAL)
                continue

            if not seen_known:
                seen_known, seen_keys, seen_date = _seen_record(load_intraday_seen)
                if not seen_known:
                    logger.warning("Intraday loop: the day's sent-list is unreadable; nothing is scanned or sent this cycle")
                    _stop_event.wait(_SEEN_RETRY_SECONDS)
                    continue

            today_str = datetime.utcnow().strftime("%Y-%m-%d")
            if today_str != seen_date:
                logger.info(
                    "Intraday daily rollover: clearing %d seen keys (was %s -> %s)",
                    len(seen_keys), seen_date or "none", today_str,
                )
                seen_keys = set()
                seen_date = today_str
                save_intraday_seen(seen_keys, seen_date)

            # Everything this loop sends is built from bars that may be behind
            # the market (15 minutes on the free data plan). Measure it once
            # per cycle and put it in the header of every alert.
            try:
                from src.data import freshness
                delay_suffix = freshness.label()
            except Exception:
                delay_suffix = ""

            symbols = _intraday_universe(top_n=100)
            if not symbols:
                logger.debug("Intraday loop: empty universe, skipping cycle")
                _stop_event.wait(_INTRADAY_INTERVAL)
                continue

            # The pattern and gap scans also look at today's most traded stocks
            # and biggest movers (src/scanner/pattern_universe.py); the screens
            # further down keep `symbols`.
            pattern_symbols, added = pattern_universe(symbols)
            # A failed pattern scan must not cost the cycle everything after
            # it (gap recoveries, the movers screen and the paper bot's
            # entries, spike watch, big-open alerts, overnight picks).
            scan_ok = True
            try:
                patterns = heavy.run("intraday patterns", scan_intraday_patterns, pattern_symbols)
            except Exception as e:
                logger.warning("Intraday pattern scan failed: %s", str(e)[:200])
                patterns, scan_ok = [], False
            # Gap-down recoveries (src/scanner/gap_recovery.py): the drop came
            # before the open, which the 90-minute window above cannot see.
            # A failure here must not cost the cycle its other patterns.
            try:
                patterns = patterns + heavy.run("gap recoveries", scan_gap_recoveries, pattern_symbols)
            except Exception as e:
                logger.warning("Gap recovery scan failed: %s", e)
            # V-reversals on every other liquid stock, every 15 minutes
            # (src/scanner/wide_v.py): all scored, only the strongest sent.
            try:
                from src.scanner import wide_v
                if wide_v.due() and not heavy.should_skip("wide V scan"):
                    patterns = patterns + heavy.run("wide V scan", wide_v.scan, pattern_symbols, frozenset(seen_keys))
            except Exception as e:
                logger.warning("Wide V scan failed: %s", e)
            logger.info(
                "Intraday scan: %d patterns from %d symbols (%d most traded and %d movers added today)",
                len(patterns), len(pattern_symbols), added["most_traded"], added["movers"],
            )

            # A plan for each pattern from the live price: entry, a stop where
            # the pattern is proven wrong, a target at 2R; V-reversals have no target and
            # are sold at the close (src/scanner/trade_plan.py).
            # Without a live price the plan starts from the bar price.
            try:
                trade_plan.attach(patterns, live_price.last_trades([p.symbol for p in patterns]))
            except Exception as e:
                logger.warning("Trade plans skipped: %s", e)

            # Cache the full batch for the REST endpoint so the mobile
            # Reversals card always has data, even if every pattern was
            # already seen and not re-dispatched.
            # whole-market Vs come every third cycle: left out here, or the card would flicker
            # (after a failed scan the last batch stays: "no patterns" would be a guess)
            if scan_ok:
                save_intraday_latest([p.to_dict() for p in patterns if p.universe != "wide"])
            # The tape of every stock this cycle (src/scanner/chop.py), from the
            # same cached 5-minute bars: logged with each alert, and Choppy
            # stocks get no alert.
            from src.scanner import chop
            from src.scanner.intraday_patterns import DEFAULT_WINDOW_MINUTES
            # same symbols and window as the pattern scan above, so its cached bars are reused
            chop_map = chop.for_symbols(pattern_symbols, minutes_back=DEFAULT_WINDOW_MINUTES + 30)
            wide_syms = [p.symbol for p in patterns if p.universe == "wide"]
            if wide_syms:                      # their own small fetch: the list above keeps its cached bars
                try:
                    chop_map.update(chop.for_symbols(wide_syms, minutes_back=DEFAULT_WINDOW_MINUTES + 30))
                except Exception as e:
                    logger.warning("Chop for whole-market Vs failed: %s", e)
            _score(scorecard, [
                {"symbol": p.symbol, "kind": p.pattern_type,
                 "direction": _pattern_direction(p.pattern_type),
                 "price": p.entry_price or p.trigger_price, "signal_price": p.trigger_price,
                 "stop": p.stop_price, "target": p.target_price,
                 # a bar price is graded from the first trade after the alert (scorecard.bar_priced)
                 "priced": "live" if p.priced_live else "bar",
                 **_chop_fields(chop_map.get(p.symbol))}
                for p in patterns
            ])

            new_patterns = [
                p for p in patterns
                if f"{p.symbol}:{p.pattern_type}" not in seen_keys
            ]
            # whole-market Vs past the send cap: scored above, marked seen below, not sent
            new_patterns, unsent = _split_unsent(new_patterns)
            if unsent:
                logger.info("Whole-market Vs scored, not sent: %s", ", ".join(p.symbol for p in unsent))
            # "Only V alerts" (Notifications page): the other types are scored, not sent
            v_only = _v_only()
            if v_only:
                new_patterns, not_v = _only_vs(new_patterns)
                if not_v:
                    logger.info("Only V alerts: not sent %s", ", ".join(f"{p.symbol} {p.pattern_type}" for p in not_v))
            # No alert that contradicts one on the same stock from the last
            # hour, from any scanner (src/notifications/alert_rules.py). Held
            # patterns stay on the scorecard; only the alert is withheld, and
            # they are marked seen below so they do not fire later.
            new_patterns, choppy_patterns = _drop_choppy(
                new_patterns, lambda p: chop_map.get(p.symbol),
                lambda p: {"symbol": p.symbol, "setup": p.pattern_type,
                           "direction": _pattern_direction(p.pattern_type)})
            # Types the scorecard says lose, or muted by hand: scored, not sent
            # (src/notifications/alert_mute.py).
            new_patterns, _ = alert_mute.split(
                new_patterns, lambda p: (p.pattern_type, _pattern_direction(p.pattern_type)))
            # A pattern whose live price is already past its stop broke before
            # the alert could go out: scored, not sent.
            new_patterns, broke = trade_plan.split_broken(new_patterns)
            if broke:
                logger.info("Not sent, broke before sending: %s",
                            ", ".join(f"{p.symbol} {p.pattern_type} at {p.entry_price}" for p in broke))
            new_patterns, held = alert_rules.claim(new_patterns)
            if held:
                logger.info(
                    "Held back %d patterns that contradict an alert within the hour: %s",
                    len(held), alert_rules.describe(held),
                )
            if new_patterns:
                logger.info("Dispatching %d new intraday patterns", len(new_patterns))
                try:
                    with alert_label(delay_suffix):
                        result = dispatch_intraday_patterns(new_patterns)
                    logger.info(
                        "Intraday dispatch result: telegram=%s sms=%s push=%s",
                        result.get("telegram"), result.get("sms"), result.get("push"),
                    )
                except Exception as e:
                    logger.warning("Intraday dispatch failed: %s", e)
                _mark_wide_sent(new_patterns, seen_keys)

            # Mark all current patterns as seen for this session, so a
            # restart mid-day doesn't re-fire them.
            seen_keys.update(f"{p.symbol}:{p.pattern_type}" for p in patterns)
            save_intraday_seen(seen_keys, seen_date)

            # Buy now? on every stock every 30 minutes, sent nowhere: the record
            # it is judged and tuned by (src/scanner/buy_check_shadow.py). After
            # the alerts above, so they never wait for it.
            try:
                from src.scanner import buy_check_shadow
                if buy_check_shadow.due() and not heavy.should_skip("buy now on every stock"):
                    heavy.run("buy now on every stock", buy_check_shadow.tick, pattern_symbols, patterns, chop_map)
            except Exception as e:
                logger.warning("Buy now? on every stock failed: %s", e)

            # --- Intraday movers screen (0.5-1% scalp framework) ---
            # Risk-managed setups (range break / VWAP reclaim-reject /
            # higher low) with entry/stop/target. Shares this loop's
            # cadence and Redis seen-state; "M:"-prefixed keys keep its
            # dedup grain (symbol+setup+direction per day) separate from
            # the pattern keys above.
            try:
                movers = heavy.run("intraday movers", scan_intraday_movers, symbols=symbols)
                mover_signals = [s for r in movers for s in r.signals]
                new_setups = [
                    s for s in mover_signals
                    if f"M:{s.symbol}:{s.setup_type.value}:{s.action.value}"
                    not in seen_keys
                ]
                logger.info(
                    "Intraday movers: %d rows, %d setups (%d new)",
                    len(movers), len(mover_signals), len(new_setups),
                )
                row_chop = {r.symbol: {"score": r.chop_score, "choppy": r.choppy,
                                       "efficiency": r.chop_efficiency}
                            for r in movers if r.chop_score is not None}
                _score(scorecard, [{**scorecard.from_signal(s), **_chop_fields(row_chop.get(s.symbol))}
                                   for s in mover_signals])
                if new_setups:
                    # Paper auto-trader first (the quote is freshest now).
                    # No-op unless AUTO_TRADE_ENABLED is set and not paused.
                    try:
                        records = auto_trader.handle_new_setups(
                            new_setups, {r.symbol: r for r in movers}
                        )
                        placed = [r for r in records if r.get("type") == "trade"]
                        if records:
                            logger.info(
                                "Auto-trader: %d orders placed, %d setups skipped",
                                len(placed), len(records) - len(placed),
                            )
                    except Exception as e:
                        logger.warning("Auto-trader failed: %s", e)
                    # The alerts for them (_movers_alerts).
                    _movers_alerts(new_setups, row_chop, v_only, delay_suffix)
                seen_keys.update(
                    f"M:{s.symbol}:{s.setup_type.value}:{s.action.value}"
                    for s in mover_signals
                )

                # Forming setups (box intact, VWAP tag): alert once per
                # symbol+type per day, before the trigger, with levels.
                mover_watches = [w for r in movers for w in r.watches]
                new_watches = [
                    w for w in mover_watches
                    if f"W:{w.symbol}:{w.watch_type}" not in seen_keys
                ]
                if new_watches and v_only:             # "Only V alerts": marked seen below, not sent
                    logger.info("Only V alerts: %d setup watches not sent", len(new_watches))
                    new_watches = []
                if new_watches:
                    logger.info("Dispatching %d new setup watches", len(new_watches))
                    try:
                        with alert_label(delay_suffix):
                            result = dispatch_intraday_watches(new_watches)
                        logger.info(
                            "Watch dispatch result: telegram=%s sms=%s push=%s",
                            result.get("telegram"), result.get("sms"), result.get("push"),
                        )
                    except Exception as e:
                        logger.warning("Watch dispatch failed: %s", e)
                seen_keys.update(
                    f"W:{w.symbol}:{w.watch_type}" for w in mover_watches
                )
                save_intraday_seen(seen_keys, seen_date)
            except Exception as e:
                logger.warning("Intraday movers screen failed: %s", e)

            # --- Spikes and reversals: measured, not alerted ---
            # None of these detectors has proved itself (the failed breaks:
            # spike_reversal.detect_failed_break). They are shown on the Spike
            # Watch page and logged to the scorecard; no SMS until the
            # scorecard shows which of them are worth one.
            try:
                watch_universe = list(dict.fromkeys(
                    symbols + spike_reversal.default_universe()
                ))
                # Usual-volume profile: about 15 sessions of 5-minute bars,
                # built once a day a few symbols at a time and saved, so it is
                # limited to the active intraday universe. Spike Watch sends
                # no alerts, so it is the first thing dropped when memory is high.
                if not heavy.should_skip("spike watch"):
                    heavy.run("volume profile", spike_reversal.ensure_volume_profile, symbols)
                    spikes = heavy.run("spike watch", spike_reversal.scan_spikes_reversals,
                                       watch_universe)
                    _score(scorecard, spikes["events"])
                    logger.info("Spike watch: %d events", len(spikes["events"]))
            except Exception as e:
                logger.warning("Spike watch failed: %s", e)

            # --- Peer groups moving together at 10:30: measured, not alerted ---
            # (src/scanner/group_moves.py). Fetches nothing outside 10:30-11:30.
            try:
                from src.scanner import group_moves
                if not heavy.should_skip("group moves"):
                    moved = heavy.run("group moves", group_moves.scan)
                    if moved:
                        _score(scorecard, moved)
                        logger.info("Group moves: %s", ", ".join(
                            f"{m['symbol']} {m['move_pct']:+.1f}%" for m in moved))
            except Exception as e:
                logger.warning("Group move check failed: %s", e)

            # Probability map big-open alert, 9:45-10:30, once per stock per day.
            try:
                from src.notifications import map_alerts
                if map_alerts.open_due() and not heavy.should_skip("open odds alerts"):
                    sent = heavy.run("open odds alerts", map_alerts.open_tick)
                    if sent:
                        logger.info("Big-open alerts: %s", ", ".join(sent))
            except Exception as e:
                logger.warning("Big-open alert check failed: %s", e)

            # Tonight's overnight picks to Telegram, once a day 35 minutes before
            # the close (src/scanner/overnight_picks.py, exchange calendar).
            try:
                from src.scanner import overnight_picks
                overnight_picks.warm()             # the hour before: build the screen in the background
                if overnight_picks.due():
                    overnight_picks.maybe_send()
            except Exception as e:
                logger.warning("Overnight picks failed: %s", e)
        except Exception as e:
            logger.warning("Intraday loop iteration failed: %s", e)

        _stop_event.wait(_INTRADAY_INTERVAL)


def _pattern_direction(pattern_type: str) -> str:
    """Which way an intraday pattern points, for the scorecard."""
    return "down" if pattern_type in ("inverted_v", "breakdown") else "up"


def _chop_fields(reading: dict | None) -> dict:
    """The chop score and flag to log with a scorecard alert (empty when unknown)."""
    if not reading or reading.get("score") is None:
        return {}
    return {"chop": reading["score"], "choppy": bool(reading.get("choppy"))}


V_KINDS = ("v_reversal", "v_reversal_wide")


def _v_only() -> bool:
    """The Notifications page's "only V alerts" switch; off when unreadable.
    When on, the trade-signal alerts other than V-reversals are not sent:
    intraday patterns and movers setups (still scored on the Scorecard), the
    daily scan's signals (still tracked on the Leaderboard) and setup watches
    (not tracked anywhere). Daily V bottoms, the CLSK alerts, overnight
    picks and the probability-map alerts are separate and still sent; the
    paper auto-trader is not an alert and is not affected."""
    try:
        from src.notifications.dispatcher import load_config
        return bool(load_config().v_only)
    except Exception:
        return False


def _only_vs(patterns: list) -> tuple[list, list]:
    """(V-reversals, the rest) for the "only V alerts" switch."""
    return ([p for p in patterns if p.pattern_type in V_KINDS],
            [p for p in patterns if p.pattern_type not in V_KINDS])


def _mark_wide_sent(dispatched: list, seen_keys: set) -> int:
    """For each whole-market V that went to dispatch: a seen key counting it
    against the daily cap (kept with the day's seen keys, so restarts keep
    it), and the stock's core V marked seen, so the same V is not sent twice."""
    from src.scanner import wide_v
    wide = [p for p in dispatched if getattr(p, "universe", "core") == "wide"]
    for p in wide:
        seen_keys.add(f"{wide_v.SENT_MARK}{p.symbol}")
        seen_keys.add(f"{p.symbol}:v_reversal")
    return len(wide)


def _split_unsent(patterns: list) -> tuple[list, list]:
    """(to consider sending, scored only): the whole-market V scan marks
    the ones past its cap send=False (src/scanner/wide_v.py)."""
    keep = [p for p in patterns if getattr(p, "send", True)]
    return keep, [p for p in patterns if not getattr(p, "send", True)]


def _drop_choppy(items: list, reading_of, describe) -> tuple[list, list]:
    """Split alerts into (to send, skipped because their stock's tape is
    Choppy), log each skip, and keep everything when ALERTS_SKIP_CHOPPY is off."""
    if not items or not settings.alerts_skip_choppy:
        return list(items), []
    keep, skipped = [], []
    for it in items:
        reading = reading_of(it)
        (skipped if reading and reading.get("choppy") else keep).append(it)
    if skipped:
        from src.scanner import chop
        rows = []
        for it in skipped:
            reading = reading_of(it) or {}
            rows.append({**describe(it), "where": "alert", "score": reading.get("score"),
                         "efficiency": reading.get("efficiency")})
        chop.log_skips(rows)
        logger.info("Skipped %d alerts on Choppy tapes: %s", len(skipped),
                    ", ".join(f"{r['symbol']} {r['setup']} ({r['score']})" for r in rows))
    return keep, skipped


def _score(scorecard, alerts: list[dict]) -> None:
    """Log alerts to the scorecard. Measurement must never break a scan."""
    try:
        added = scorecard.log_alerts(alerts)
        if added:
            logger.info("Scorecard: %d new alerts logged", added)
    except Exception as e:
        logger.warning("Scorecard logging failed: %s", e)


def _auto_trade_guard_loop():
    """Closes the auto-trader's own positions before the bell.

    Separate from the 5-minute scan loop on purpose: the close has a short
    window, and a slow scan must not be able to miss it. Ticks every 30
    seconds whether or not the master switch is on, so a position opened
    before the bot was switched off is still closed, and a failed attempt is
    retried within seconds. `maybe_flatten` makes no broker call outside
    session hours and only a clock call away from the close.
    """
    from src.trading import auto_trader

    while not _stop_event.is_set():
        try:
            closed = auto_trader.maybe_flatten()
            if closed:
                logger.info("Auto-trader closing: %s", closed)
        except Exception as e:
            logger.warning("Auto-trader guard failed: %s", e)
        # Entry limits the price ran away from (src/trading/auto_trader.py).
        try:
            auto_trader.cancel_stale_entries()
        except Exception as e:
            logger.warning("Auto-trader entry sweep failed: %s", e)
        _stop_event.wait(30)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Start background refresh thread
    thread = threading.Thread(target=_refresh_loop, daemon=True)
    thread.start()
    # Intraday-pattern scan thread (5-min cadence, market hours only)
    threading.Thread(target=_intraday_scan_loop, daemon=True).start()
    # Auto-trader end-of-day close (30s cadence, no-op unless it owns positions)
    threading.Thread(target=_auto_trade_guard_loop, daemon=True).start()
    # Warm the yfinance cache in a separate thread so startup is not blocked
    threading.Thread(target=_warm_profile_cache_on_startup, daemon=True).start()
    # Keep a sleep-when-idle host awake through the trading day (no-op locally)
    from src import keepalive
    threading.Thread(target=keepalive.run, args=(_stop_event,), daemon=True).start()
    # Telegram status: restart notice at startup, morning check before the open
    from src.notifications import heartbeat
    threading.Thread(target=heartbeat.run, args=(_stop_event,), daemon=True).start()
    # Probability map price-level alerts: every minute in regular hours
    from src.notifications import map_alerts
    threading.Thread(target=map_alerts.run_levels, args=(_stop_event,), daemon=True).start()
    # Company filings and trading halts: a turn a minute
    from src.notifications import event_alerts
    threading.Thread(target=event_alerts.run, args=(_stop_event,), daemon=True).start()
    yield
    _stop_event.set()


app = FastAPI(
    title="Momentum Signal Engine",
    description="Stock trading analysis platform for high-probability momentum setups",
    version="0.1.0",
    lifespan=lifespan,
)

origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]

# Size limits on every request, and a validation answer that cannot itself
# fail (src/api/limits.py). Added before CORS, so the CORS layer wraps it and
# a refusal still carries the headers a browser needs.
from src.api import limits as _limits
_limits.install(app)

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=PORT)
