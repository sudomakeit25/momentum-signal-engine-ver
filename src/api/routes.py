"""FastAPI routes for the Momentum Signal Engine."""

import logging
import math
import re
import threading
import time
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor
from fastapi import APIRouter, Header, HTTPException, Query

from src.backtest.engine import run_backtest
from src.data import client
import pandas as pd

# In-memory cache for scan results (avoids full recomputation). Bounded: its
# keys are built from callers' parameters (src.data.cache.BoundedCache). The
# AI answers cost money to make, so they are the last entries to go.
from src.data.cache import BoundedCache
_scan_cache: dict[str, tuple[float, list]] = BoundedCache(
    max_entries=128, max_age=3600.0,
    # as long as each reader uses them: transcript summaries a week, agent answers a day
    keep={"instr_trans_": 7 * 24 * 3600.0, "agent_": 24 * 3600.0}, max_kept=200,
    # fixed slots read at any age (the scan loops write the first three)
    pinned=("scan_full", "scan_20_5.0_500.0_500000", "cyclicals", "leaderboard_stats", "earnings_whisper_14_0"))
_SCAN_CACHE_TTL = 120  # seconds
_CACHE_TTL_MED = 300   # 5 min
_CACHE_TTL_LONG = 600  # 10 min

from src.data.models import (
    BacktestResult, ChartBar, ChartData, ChartPattern, IntradayResult,
    PositionSize, PriceProjection, ScanResult, Signal, SignalAction,
    SupportResistanceLevel, TechnicalAnalysis, TrendLine,
)
from src.risk.position_sizer import calculate_position_size
from src.scanner.intraday_movers import scan_intraday
from src.scanner.screener import get_default_universe, scan_universe
from src.signals.generator import generate_signals
from src.signals.indicators import add_all_indicators, relative_strength_vs_spy, vwap
from src.signals.patterns import detect_patterns

router = APIRouter()


@router.get("/health")
def health_check():
    return {"status": "ok", "service": "momentum-signal-engine"}


_data_probe_at = 0.0


@router.get("/health/data")
def health_data(probe: bool = Query(default=False)):
    """Which earnings source answered last, what Nasdaq's calendar last said,
    and what Financial Modeling Prep last answered per endpoint, including
    its own refusal text (wrong plan, retired route, bad key). No secrets.
    `probe=true` runs one earnings lookup first, at most once a minute."""
    from src.data import earnings_calendar, fmp_client
    global _data_probe_at
    probed = None
    if probe and time.time() - _data_probe_at >= 60:
        _data_probe_at = time.time()
        asked = ["NVDA", "AAPL", "MU"]
        earnings_calendar.ask_again()
        reporting, known = earnings_calendar.reporting_soon(asked)
        probed = {"asked": asked, "known": sorted(known), "reporting": sorted(reporting)}
    return {"probed": probed, "earnings": earnings_calendar.status(),
            "fmp": fmp_client.status()}


@router.get("/health/keepalive")
def health_keepalive():
    """Whether the keep-alive loop is running, its window, and when it last
    reached the service's own address."""
    from src import keepalive
    return keepalive.status()


@router.get("/health/memory")
def health_memory():
    """Memory in use now and at its peak since the last restart, against the
    host's limit, with how long each background step last took and what it
    left in memory, and which optional steps were skipped for lack of room.
    `redis`: what the requests to the store have moved since the start."""
    from src import heavy
    from src.data import redis_store
    return {**heavy.status(), "redis": redis_store.traffic()}


@router.get("/what-followed/{symbol}")
def what_followed_route(symbol: str):
    """For a stock that follows a coin (CLSK and the other miners): what it
    did after sessions like its last one, grouped by the size of its move
    over three sessions and by the coin's move over the same hours, with a
    walk-forward check of whether those groups told more than its plain
    share of green days. Past frequencies, not a forecast. Any other symbol
    answers `covered: false`."""
    from src.scanner import what_followed as wf
    return wf.what_followed(symbol)


@router.get("/recent-performance/{symbol}")
def recent_performance_route(
    symbol: str,
    sessions: int = Query(default=10, ge=2, le=40),      # recent_performance.MAX_SESSIONS (a test keeps the two equal)
    peers: str = Query(default="", max_length=80, description="Comma-separated tickers; blank uses the symbol's peer group"),
):
    """Day-by-day table for the last N sessions, the change against peers
    and the market over the same window, and headlines from the biggest days."""
    from src.scanner import recent_performance as rp
    sym = symbol.strip().upper()
    return rp.recent_performance(sym, sessions, rp.parse_peers(peers, sym) or None)


@router.get("/probability-map/{symbol}")
def probability_map_route(symbol: str):
    """How often the stock has traded through levels 5-30% either side of
    its last close within 1, 5, 10 and 20 sessions, scaled to its current
    volatility; the odds of a 10% close next session (redone from the open
    once it is known); what it said for the last session and what came; and
    a walk-forward check of how accurate those odds were over the last 500
    sessions. Past frequencies, not a forecast."""
    from src.scanner import probability_map as pm
    return pm.probability_map(symbol)


@router.get("/alerts/levels")
def alert_levels():
    """Price levels set for probability-map alerts, waiting or already hit."""
    from src.notifications import map_alerts
    return map_alerts.list_levels()


@router.post("/alerts/levels")
def add_alert_level(
    symbol: str = Query(..., min_length=1, max_length=12),
    price: float = Query(..., gt=0, allow_inf_nan=False),
    x_settings_key: str | None = Header(default=None),
):
    """Add a price level: Telegram and SMS the first time the stock trades
    there in regular hours, with the probability map's odds. Needs the
    settings key."""
    _require_settings_key(x_settings_key)
    from src.notifications import map_alerts
    return map_alerts.add_level(symbol, price)


@router.delete("/alerts/levels")
def delete_alert_level(
    symbol: str = Query(..., min_length=1, max_length=12),
    price: float = Query(..., gt=0, allow_inf_nan=False),
    x_settings_key: str | None = Header(default=None),
):
    """Remove a price level. Needs the settings key."""
    _require_settings_key(x_settings_key)
    from src.notifications import map_alerts
    return map_alerts.remove_level(symbol, price)


@router.get("/chop/skips")
def chop_skips(days: int = Query(default=7, ge=1, le=60)):
    """Alerts and paper trades skipped because the stock's tape was Choppy
    (src/scanner/chop.py), newest first."""
    from src.scanner import chop
    return {"days": days, "skips": chop.recent_skips(days)}


@router.get("/chop/{symbol}")
def chop_reading(symbol: str):
    """The stock's tape over the last 60 minutes of today's session:
    efficiency, VWAP crosses, spike ratio, the 0-100 chop score and whether
    it counts as Choppy (85 or more). Null outside the session."""
    import re
    from src.scanner import chop
    sym = symbol.strip().upper()
    if not re.match(r"^[A-Z0-9][A-Z0-9.\-]{0,9}$", sym):
        return {"symbol": sym, "reading": None, "note": "Not a stock symbol."}
    reading = chop.for_symbols([sym]).get(sym)
    return {"symbol": sym, "reading": reading,
            "note": None if reading else "Needs at least 30 minutes of today's session."}


@router.get("/probability-map-record")
def probability_map_record_route():
    """The probability map's live record: every tracked stock's table saved
    after each session and scored once its windows finished, pooled and for
    CLSK, RIOT, MARA, NVDA, AVGO and TSLA."""
    from src.scanner import map_record
    return map_record.report()


@router.get("/scanner/catalyst-watch")
def scanner_catalyst_watch(
    days_ahead: int = Query(default=5, ge=1, le=10),
    days_back: int = Query(default=5, ge=1, le=10),
    min_days_to_cover: float = Query(default=3.0, ge=0, allow_inf_nan=False),
    min_market_cap: float = Query(default=300_000_000, ge=0, allow_inf_nan=False),
):
    """Two lists: stocks with earnings in the next few sessions and heavy
    short interest (set up to move hard, direction unknown), and stocks that
    reported in the last few sessions and rose sharply on heavy volume.
    The first uncached call takes about half a minute."""
    from src.scanner.catalyst_watch import scan_catalyst_watch
    return scan_catalyst_watch(
        days_ahead=days_ahead, days_back=days_back,
        min_days_to_cover=min_days_to_cover, min_market_cap=min_market_cap,
    )


@router.get("/scanner/spike-watch")
def scanner_spike_watch():
    """Sudden spikes and reversals: volume ignition, failed breaks of
    yesterday's range, exhaustion and capitulation days, stretched names,
    and peer groups where a leader has moved and others have not."""
    from src.scanner.spike_reversal import scan_spikes_reversals
    return scan_spikes_reversals()


@router.get("/data/freshness")
def data_freshness():
    """How far behind the market the price data is right now, measured from
    the newest bar. The free data plan delays full-market bars 15 minutes."""
    from src.data import freshness
    return freshness.data_delay()


@router.get("/scanner/premarket-gaps")
def scanner_premarket_gaps(
    min_gap_pct: float = Query(default=2.0, ge=0.5, le=50, allow_inf_nan=False),
):
    """Stocks gapping before the open on real volume, with the headline and
    whether the company just reported. After the open it stays as the day's
    gap list and shows where each stock is now."""
    from src.scanner.premarket import scan_premarket_gaps
    return scan_premarket_gaps(min_gap_pct=min_gap_pct)


@router.get("/scorecard")
def scorecard_report(days: int = Query(default=30, ge=1, le=90), refresh: bool = True):
    """How each kind of alert actually did: share that went the alert's way
    and average move at 15 minutes, 1 hour, the close, +1 and +5 sessions;
    and which alert types are muted (scored, not sent) and why. `refresh`
    false: as it stands, without fetching prices for new results first (the
    server does that every 10 minutes anyway)."""
    from src.notifications import alert_mute
    from src.scanner import scorecard
    out = scorecard.report(days=days, refresh=refresh)
    try:
        out["muted"] = alert_mute.describe()
    except Exception as e:
        out["muted"] = None
        logging.getLogger("mse.api").warning("Muted alert list unavailable: %s", e)
    return out


@router.get("/scorecard/records")
def scorecard_records(days: int = Query(default=30, ge=1, le=90)):
    """Every scored alert of the last `days` days as stored (newest first),
    for studying which conditions make alerts work. Read only."""
    from src.scanner import scorecard
    records, whole = scorecard.history(days)
    if not whole:
        raise HTTPException(503, "Not all alerts could be read just now")
    return sorted(records, key=lambda r: r.get("ts", ""), reverse=True)


@router.get("/scorecard/alerts")
def scorecard_alerts():
    """The alerts on record of the kinds that go to Telegram, a short row each:
    [symbol, kind, 1 up or 0 down, when it went out in seconds, price], oldest
    first. For matching somebody's own trades in their browser, so that the
    trades are not sent here (frontend/src/lib/my-trades.ts)."""
    from src.scanner import scorecard
    try:
        return {"alerts": scorecard.went_out()}
    except RuntimeError as e:
        raise HTTPException(503, "Not all alerts could be read just now") from e


@router.get("/scorecard/opening-trap")
def scorecard_opening_trap():
    """The opening trap, a setup followed on paper for 14 coin stocks: how its
    trades did since it is followed and in the two tests before, whether its
    first 60 sessions pass, and the latest trades (src/scanner/opening_trap.py).
    It sends no alert."""
    from src.scanner import opening_trap
    return opening_trap.view()


@router.get("/intraday-screener", response_model=list[IntradayResult])
def intraday_screener(
    top: int = Query(default=25, ge=1, le=100),
    min_price: float = Query(default=20.0, ge=0, allow_inf_nan=False),
    min_avg_volume: int = Query(default=2_000_000, ge=0),
    min_change_pct: float = Query(default=2.0, ge=0, allow_inf_nan=False),
    min_rvol: float = Query(default=1.5, ge=0, allow_inf_nan=False),
):
    """Intraday movers screen: liquidity + volatility + a trigger.

    5-min bars, today's session only. Rows carry ATR%, time-adjusted RVOL,
    spread, VWAP distance, an earnings-soon flag, and any confirmed setups
    (range-box breakout, VWAP reclaim/rejection, higher-low continuation)
    with entry/stop/target at R:R >= 1.5.
    """
    cache_key = f"intraday_movers_{top}_{min_price}_{min_avg_volume}_{min_change_pct}_{min_rvol}"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < 60:  # shorter TTL: intraday moves fast
        return cached[1]

    results = scan_intraday(
        top_n=top,
        min_price=min_price,
        min_avg_volume=min_avg_volume,
        min_change_pct=min_change_pct,
        min_rvol=min_rvol,
    )
    _scan_cache[cache_key] = (time.time(), results)
    return results


# --- Mobile push token registration ---

@router.post("/mobile/register-token")
def mobile_register_token(
    token: str = Query(..., description="Expo push token (ExponentPushToken[...])", max_length=200),
    platform: str = Query(default="unknown", description="ios | android | web", max_length=20),
):
    """Register or refresh an Expo push token for the mobile app.

    Called by the mobile client on launch (and whenever the token changes).
    Tokens are stored in Redis; the dispatch loop reads them and sends
    alerts to every registered device.
    """
    from src.data.redis_store import MAX_PUSH_TOKENS, PushTokensFull, add_push_token, push_token_ok
    # The app looks only at the HTTP status: a 200 with "error" in it read as
    # registered, and its Settings screen said so.
    if not push_token_ok(token):
        raise HTTPException(status_code=400, detail="Not a valid Expo push token")
    try:
        ok = add_push_token(token, platform)
    except PushTokensFull:
        # (nothing in the app removes one; a place frees up by itself when
        # Expo reports a device's app as removed, at the next alert)
        raise HTTPException(status_code=409,
                            detail=f"All {MAX_PUSH_TOKENS} places are taken by devices that receive alerts.")
    if not ok:
        raise HTTPException(status_code=503, detail="Not registered just now; try again.")
    return {"status": "registered"}


@router.post("/mobile/unregister-token")
def mobile_unregister_token(
    token: str = Query(..., description="Expo push token to remove", max_length=200),
):
    from src.data.redis_store import remove_push_token
    ok = remove_push_token(token)
    return {"status": "removed" if ok else "not_found"}


@router.get("/mobile/token-count")
def mobile_token_count():
    """Quick diagnostic — how many devices are registered."""
    from src.data.redis_store import get_push_tokens
    tokens = get_push_tokens()
    return {"count": len(tokens)}


@router.post("/mobile/test-push")
def mobile_test_push():
    """Send a test push to every registered device (for debugging)."""
    from src.data.redis_store import get_push_tokens
    from src.notifications.dispatcher import send_expo_push

    # Fabricate one signal-like object so we can reuse send_expo_push.
    class _Stub:
        class _A:
            value = "BUY"
        class _ST:
            value = "test"
        symbol = "TEST"
        action = _A()
        setup_type = _ST()
        entry = 100.0
        confidence = 0.99
        reason = "Test push"
        rr_ratio = 2.0

    tokens = list(get_push_tokens().keys())
    if not tokens:
        return {"status": "no_tokens"}
    ok = send_expo_push(tokens, [_Stub()])
    if ok:
        return {"status": "sent", "token_count": len(tokens)}
    # The test text never changes, so a second tap within half an hour is
    # held back as a repeat: the commonest way to get here after a first
    # test that worked. The phone shows this answer as it is.
    return {"status": "error", "token_count": len(tokens),
            "message": "Not sent. The same test push is held back for 30 minutes after it was last sent; "
                       "if none was sent in that time, the push service refused it or could not be reached."}


@router.get("/market/strip")
def market_strip():
    """The prices in the strip at the top of every page (src/scanner/price_strip.py)."""
    from src.scanner import price_strip
    rows = price_strip.view()
    if not rows:                    # an error, so that a page keeps the prices it has
        raise HTTPException(503, "No prices just now")
    return rows


@router.get("/market/news-line")
def market_news_line():
    """The line of important news at the top of every page (src/scanner/news_line.py)."""
    from src.scanner import news_line
    return news_line.view()


@router.get("/scan", response_model=list[ScanResult])
def scan(
    top: int = Query(default=20, ge=1, le=100, description="Number of top results"),
    min_price: float = Query(default=5.0, ge=0, allow_inf_nan=False),
    max_price: float = Query(default=10_000.0, ge=0, allow_inf_nan=False),
    min_volume: int = Query(default=500_000, ge=0),
):
    """Run momentum scanner on the default universe.

    Requests that differ only in `top` share one scan of the 100 best, cut to
    each caller's number. Each `top` used to be its own scan: the heatmap and
    watchlist (76) and the performance page (50) each ran the whole universe
    every two minutes for the same ranking. With the limits left as they are
    (_LOOP_SCAN_KEY) it is the daily loop's ranking, while that is fresh. The
    Scanner page's own request (_LEGACY_SCAN_KEY, the slot the daily loop also
    writes) is left exactly as it was."""
    cache_key = f"scan_{top}_{min_price}_{max_price}_{min_volume}"
    shared = cache_key != _LEGACY_SCAN_KEY
    if shared:
        cache_key = f"scan_all_{min_price}_{max_price}_{min_volume}"
    if cache_key == _LOOP_SCAN_KEY:
        made, ranking = _scan_cache.get("scan_full") or (0.0, [])
        listed = set(get_default_universe())            # the loop ranks the watchlist too, and what FMP's screener finds
        ranking = [r for r in ranking if r.symbol in listed]
        if ranking and time.time() - made < _LOOP_SCAN_AGE:
            return ranking[:top]
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < _SCAN_CACHE_TTL:
        return cached[1][:top] if shared else cached[1]

    symbols = get_default_universe()
    results, bars_map = scan_universe(
        symbols, top_n=_SCAN_SHARED_TOP if shared else top, min_price=min_price, max_price=max_price,
        min_volume=min_volume, return_bars=True,
    )

    # Enrich with signals — reuse bars from scan, run in parallel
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

    _scan_cache[cache_key] = (time.time(), results)
    return results[:top] if shared else results


def _has_data(result) -> bool:
    """Whether an answer is worth keeping. A failed or empty answer (an
    {"error": ...}, an empty list, a dict whose lists are all empty) used to
    be kept like a good one, so a retry could not help until it aged out:
    Global Markets stayed blank for 5 minutes after one failed fetch, the
    sector map kept its error for 10, a symbol's "fetch failed" for 10."""
    if result is None:
        return False
    if isinstance(result, dict):
        if not result or result.get("error"):
            return False
        holders = [v for v in result.values() if isinstance(v, (list, dict))]
        return not holders or any(len(v) for v in holders)
    if isinstance(result, (list, tuple)):
        return len(result) > 0
    return True


# How long a failed answer is served before the source is asked again. Longer
# than the fastest poll of any of these pages (Global Markets, 60 s), so one
# open tab asks a failing source every other poll, and many tabs no more.
_FAILED_HOLD_SECONDS = 90


def _keep(cache_key: str, result, ttl: float, ok: bool | None = None):
    """Store `result` under `cache_key` and return it. An answer with data
    (or one `ok` vouches for) is kept the route's full `ttl`. A failed or
    empty one is held only _FAILED_HOLD_SECONDS, by stamping it as already
    old: long enough that pages polling every minute, or repeated views of
    an unknown ticker, cannot hammer a source that is down, and short enough
    that trying again a little later works. A failure never replaces an
    answer that is still in its keep time: two requests can miss the cache
    together, and the one that fails may finish after the one that worked."""
    good = _has_data(result) if ok is None else ok
    now = time.time()
    if not good:
        kept = _scan_cache.get(cache_key)
        if kept and now - kept[0] < ttl:
            return kept[1]          # the answer every other caller is getting, not this request's own failure
    stamp = now if good else now - max(0.0, ttl - _FAILED_HOLD_SECONDS)
    _scan_cache[cache_key] = (stamp, result)
    return result


_LEGACY_SCAN_KEY = "scan_20_5.0_500.0_500000"   # the Scanner page's request; the daily loop writes this slot too
_SCAN_SHARED_TOP = 100                          # the most a caller may ask for
_LOOP_SCAN_KEY = "scan_all_5.0_10000.0_500000"  # /scan without filters: the daily loop makes that ranking every ten minutes ("scan_full")
_LOOP_SCAN_AGE = 15 * 60                        # as old as the bars under a scan of its own may be (client.get_multi_bars)


@router.get("/company/{symbol}")
def company_name(symbol: str):
    """Return company name for a ticker symbol."""
    sym = symbol.upper()
    assets = client.get_tradeable_assets()
    match = next((a for a in assets if a["symbol"] == sym), None)
    if match:
        return {"symbol": sym, "name": match["name"]}
    # Fallback to FMP
    try:
        from src.data import fmp_client
        profile = fmp_client.get_company_profile(sym)
        if profile:
            return {"symbol": sym, "name": profile.get("companyName", sym)}
    except Exception:
        pass
    return {"symbol": sym, "name": sym}


@router.get("/scan/{symbol}", response_model=ScanResult | None)
def scan_symbol(symbol: str):
    """Detailed momentum analysis for a single stock."""
    results = scan_universe([symbol.upper()], top_n=1)
    if not results:
        return None
    result = results[0]
    try:
        df = client.get_bars(result.symbol, days=200)
        result.signals = generate_signals(df, result.symbol)
        result.setup_types.extend(detect_patterns(df))
        result.setup_types = list(set(result.setup_types))
    except Exception:
        pass
    return result


@router.get("/signals", response_model=list[Signal])
def get_signals(
    top: int = Query(default=20, ge=1, le=100),
):
    """Get current buy/sell signals across the default universe. Worked out
    once every two minutes for every caller: a page polls this each minute,
    and each call used to score the whole universe again."""
    cached = _scan_cache.get("signals_all")
    if cached and time.time() - cached[0] < _SCAN_CACHE_TTL:
        return cached[1][:top]
    symbols = get_default_universe()
    all_signals: list[Signal] = []

    bars_map = client.get_multi_bars(symbols, days=200)
    for symbol, df in bars_map.items():
        if len(df) < 50:
            continue
        try:
            signals = generate_signals(df, symbol)
            all_signals.extend(signals)
        except Exception:
            continue

    # Sort by confidence descending
    all_signals.sort(key=lambda s: s.confidence, reverse=True)
    if bars_map:                        # not an empty answer from a failed fetch
        _scan_cache["signals_all"] = (time.time(), all_signals)
    return all_signals[:top]


# NOTE: "/signals/{symbol}" is registered at the very end of this file. It
# matches every one-segment path under /signals/, so placed here it would
# swallow /signals/vix, /signals/short-squeeze and the other fixed routes.


CHART_WARMUP_DAYS = 300     # calendar days fetched before the window shown, so slow averages have values in it
SCAN_DAYS = 200             # the daily scan's window: the chart's signals are worked out on the same bars
ANALYSIS_MIN_BARS = 60      # trendlines, patterns and levels need this many bars


def _since(df: pd.DataFrame, days: int) -> pd.DataFrame:
    """The bars of the last `days` calendar days: what a fetch of `days` returns."""
    idx = pd.to_datetime(df.index)
    idx = idx.tz_localize("UTC") if idx.tz is None else idx.tz_convert("UTC")
    return df[idx >= pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=days)]


@router.get("/chart/{symbol}", response_model=ChartData)
def chart_data(
    symbol: str,
    days: int = Query(default=200, ge=30, le=1000),
):
    """Get OHLCV + indicators for charting: the bars of the last `days`
    calendar days.

    The indicators used to be worked out on those bars alone. 200 calendar
    days are about 140 bars, so the EMA200 never had a value at the default
    view, and at 30 and 60 days the EMA50, the BUY/SELL signals and the
    analysis panel were gone as well. Now:
    * more history is fetched (CHART_WARMUP_DAYS) and the averages, RSI, MACD
      and ATR are worked out on all of it, then cut to the window shown;
    * the signals are worked out on the daily scan's own window (SCAN_DAYS),
      so they say what an alert would say whatever window is shown, and a
      SELL shows on the day it starts, as its alert is sent once;
    * a window too short for the analysis gets the scan window's, without
      the lines that start before the first bar shown.
    VWAP stays anchored at the first bar shown, as before."""
    symbol = symbol.upper()
    full = client.get_bars(symbol, days=max(days, SCAN_DAYS) + CHART_WARMUP_DAYS)
    if full is None or len(full) < 10:
        return ChartData(symbol=symbol, bars=[], signals=[], technical_analysis=None)
    raw = full
    shown = _since(raw, days)
    if len(shown) < 10:
        return ChartData(symbol=symbol, bars=[], signals=[], technical_analysis=None)
    df = add_all_indicators(raw).loc[shown.index].copy()
    vwap_series = vwap(df)
    df["vwap_val"] = vwap_series

    # Compute relative strength vs SPY
    try:
        spy_df = client.get_bars("SPY", days=max(days, SCAN_DAYS) + CHART_WARMUP_DAYS)
        if len(raw) >= 20 and len(spy_df) >= 20:
            rs = relative_strength_vs_spy(raw["close"], spy_df["close"], 20)
            df["rs_vs_spy"] = rs.reindex(df.index)
    except Exception:
        pass

    bars = []
    for idx, row in df.iterrows():
        ts = idx.to_pydatetime() if hasattr(idx, "to_pydatetime") else idx
        bars.append(ChartBar(
            timestamp=ts,
            open=round(row["open"], 2),
            high=round(row["high"], 2),
            low=round(row["low"], 2),
            close=round(row["close"], 2),
            volume=int(row["volume"]),
            ema9=_safe_round(row.get("ema9")),
            ema21=_safe_round(row.get("ema21")),
            ema50=_safe_round(row.get("ema50")),
            ema200=_safe_round(row.get("ema200")),
            rsi=_safe_round(row.get("rsi")),
            macd_line=_safe_round(row.get("macd_line")),
            macd_signal=_safe_round(row.get("macd_signal")),
            macd_hist=_safe_round(row.get("macd_hist")),
            atr=_safe_round(row.get("atr")),
            volume_sma20=_safe_round(row.get("volume_sma20")),
            vwap=_safe_round(row.get("vwap_val")),
            rs_vs_spy=_safe_round(row.get("rs_vs_spy"), 3),
        ))

    # On the scan's window, from the plain bars: generate_signals then works
    # out its own indicators on exactly what the daily scan gives it.
    scan = _since(raw, SCAN_DAYS)
    signals = _signals_to_show(scan, symbol)

    # Technical analysis: on the window shown when it is long enough,
    # otherwise on the scan's window, keeping what can be drawn in view.
    technical_analysis = None
    if len(df) >= ANALYSIS_MIN_BARS:
        technical_analysis = _compute_technical_analysis(df)
    elif len(scan) >= ANALYSIS_MIN_BARS:
        technical_analysis = _compute_technical_analysis(scan, visible_from=df.index[0])

    return ChartData(symbol=symbol, bars=bars, signals=signals, technical_analysis=technical_analysis)


def _signals_to_show(scan: pd.DataFrame, symbol: str) -> list[Signal]:
    """The daily scan's signals, a SELL only on the day it starts: the first
    day the scan gives one. A stock under its trailing stop gives one every
    day it stays there, on about half of all days. The first day is also the
    day its alert goes out, unless it was too weak to be sent then (5 of 519
    alerts on 34 stocks, at the default minimum confidence)."""
    def is_sell(signal: Signal) -> bool:
        return signal.action == SignalAction.SELL

    signals = generate_signals(scan, symbol)
    if any(map(is_sell, signals)) and any(map(is_sell, generate_signals(scan.iloc[:-1], symbol))):
        return [s for s in signals if not is_sell(s)]
    return signals


def _safe_round(val, decimals=2):
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return None
    return round(float(val), decimals)


def _in_view(when, visible_from) -> bool:
    """Whether a time is on or after the first bar shown (anything is, with no limit)."""
    if visible_from is None:
        return True
    try:
        a, b = pd.Timestamp(when), pd.Timestamp(visible_from)
        a = a.tz_localize("UTC") if a.tzinfo is None else a.tz_convert("UTC")
        b = b.tz_localize("UTC") if b.tzinfo is None else b.tz_convert("UTC")
        return a >= b
    except Exception:
        return False


def _compute_technical_analysis(df: pd.DataFrame, visible_from=None) -> TechnicalAnalysis:
    """Run all technical analysis: S/R, trendlines, patterns, projections.
    With `visible_from` (the first bar the chart shows), trendlines and
    patterns that start before it are left out: they cannot be drawn there."""
    from src.signals.support_resistance import detect_support_resistance
    from src.signals.trendlines import analyze_trendlines
    from src.signals.chart_patterns import detect_all_patterns
    from src.signals.price_projection import project_price_zones

    # Support/Resistance
    sr = detect_support_resistance(df)
    support_levels = [SupportResistanceLevel(**s) for s in sr.get("support", [])]
    resistance_levels = [SupportResistanceLevel(**r) for r in sr.get("resistance", [])]

    # Trendlines
    tl_analysis = analyze_trendlines(df)
    trendlines = []
    for t in tl_analysis.get("uptrends", []) + tl_analysis.get("downtrends", []):
        ts_start = t["start_time"]
        ts_end = t["end_time"]
        if not _in_view(ts_start, visible_from):
            continue
        if hasattr(ts_start, "to_pydatetime"):
            ts_start = ts_start.to_pydatetime()
        if hasattr(ts_end, "to_pydatetime"):
            ts_end = ts_end.to_pydatetime()
        trendlines.append(TrendLine(
            start_time=ts_start,
            start_price=round(t["start_price"], 2),
            end_time=ts_end,
            end_price=round(t["end_price"], 2),
            touches=t["touches"],
            trend_type=t["trend_type"],
            projection=t.get("projection", []),
        ))

    # Chart patterns
    raw_patterns = detect_all_patterns(df)
    if visible_from is not None:
        raw_patterns = [p for p in raw_patterns
                        if all(_in_view(pt.get("time"), visible_from) for pt in p.get("boundary_points") or [])]
    patterns = [ChartPattern(**p) for p in raw_patterns]

    # Price projections
    raw_projections = project_price_zones(df, raw_patterns, tl_analysis)
    projections = [PriceProjection(**p) for p in raw_projections]

    # Trend summary
    dominant = tl_analysis.get("dominant_trend", "neutral")
    pattern_names = [p.pattern_type.replace("_", " ").title() for p in patterns]
    if pattern_names:
        summary = f"Trend: {dominant.title()}. Patterns detected: {', '.join(pattern_names)}."
    elif dominant != "neutral":
        summary = f"Trend: {dominant.title()}. No major chart patterns detected."
    else:
        summary = "Trend: Neutral/consolidating. No clear directional bias."

    for b in tl_analysis.get("recent_breaks", []):
        when = pd.Timestamp(b["broken_time"]).strftime("%b %-d")
        summary += (f" Broke above a {b['touches']}-touch downtrend line on {when}." if b["trend_type"] == "downtrend"
                    else f" Broke below a {b['touches']}-touch uptrend line on {when}.")
    if support_levels:
        summary += f" Key support at ${support_levels[0].price:.2f}."
    if resistance_levels:
        summary += f" Key resistance at ${resistance_levels[0].price:.2f}."

    return TechnicalAnalysis(
        support_levels=support_levels,
        resistance_levels=resistance_levels,
        trendlines=trendlines,
        patterns=patterns,
        projections=projections,
        trend_summary=summary,
    )


SECTOR_MAP = {
    "Tech": ["AAPL", "MSFT", "GOOGL", "AMZN", "NVDA", "META", "AMD", "AVGO", "QCOM", "INTC", "MU", "ORCL", "CRM", "ADBE", "NFLX"],
    "Semis": ["LRCX", "KLAC", "AMAT", "MRVL", "ON", "SWKS", "TXN"],
    "Software": ["NOW", "INTU", "WDAY", "TEAM", "ZM", "OKTA", "MDB", "HUBS"],
    "Fintech": ["XYZ", "PYPL", "COIN", "SOFI", "SHOP", "PLTR"],          # XYZ: Block, formerly SQ
    "Cloud/Cyber": ["SNOW", "DDOG", "NET", "CRWD", "ZS", "PANW"],
    "Consumer Disc.": ["TSLA", "ABNB", "UBER", "DASH", "RBLX", "U", "TTD", "NKE", "SBUX", "MCD", "HD", "LOW", "TGT"],
    "Consumer Staples": ["WMT", "COST", "PG", "KO", "PEP", "CL", "EL", "MNST"],
    "Energy": ["XOM", "CVX", "COP", "SLB", "OXY", "DVN", "MPC", "PSX", "EOG", "VLO", "HAL"],     # HES: bought by Chevron
    "Clean Energy": ["ENPH", "SEDG", "FSLR", "CEG"],
    "Healthcare": ["LLY", "UNH", "JNJ", "PFE", "ABBV", "MRK", "BMY", "AMGN", "TMO", "ABT", "DHR", "ISRG", "MDT", "GILD", "VRTX", "REGN"],
    "Financials": ["JPM", "BAC", "GS", "MS", "WFC", "C", "SCHW", "BLK", "AXP", "COF", "ICE", "CME", "SPGI", "MRSH"],     # MRSH: Marsh, formerly MMC
    "Industrials": ["CAT", "DE", "HON", "GE", "RTX", "LMT", "BA", "NOC", "UNP", "UPS", "FDX", "WM", "EMR", "ITW"],
    "Telecom/Media": ["DIS", "CMCSA", "T", "VZ", "CHTR", "TMUS"],
    "RE/Utilities": ["AMT", "PLD", "CCI", "EQIX", "NEE", "DUK", "SO", "AEP"],
    "Materials": ["LIN", "APD", "SHW", "ECL", "NEM", "FCX"],
    "Crypto": ["MARA", "RIOT"],
    "ETFs": ["SPY", "QQQ", "IWM", "DIA", "XLF", "XLE", "XLK", "XLV"],
}


def _sector_member(df, spy_df) -> dict | None:
    """One stock's part in its sector's averages, from its own daily bars:
    today's change, strength against SPY over three months, momentum score.
    None without two closes to compare."""
    if df is None or df.empty or len(df) < 2:
        return None
    last, prev = float(df["close"].iloc[-1]), float(df["close"].iloc[-2])
    if not (prev > 0 and last == last):
        return None
    rs = score = None
    spy_ok = spy_df is not None and not spy_df.empty
    if spy_ok:
        # on the days both have: SPY is fetched and cached apart from the
        # members, so one of the two can be a session ahead of the other
        own, spy = df["close"].align(spy_df["close"], join="inner")
        if len(own) >= 64:
            value = relative_strength_vs_spy(own, spy, 63).iloc[-1]
            rs = float(value) if pd.notna(value) else None
    if spy_ok and len(df) >= 50:
        try:
            from src.scanner.momentum import compute_momentum_score
            # On the days both have, for the same reason as above: with SPY
            # a session ahead or behind, the score's strength parts all read 0.
            score = float(compute_momentum_score(df[df.index.isin(spy_df.index)],
                                                 spy_df[spy_df.index.isin(df.index)]))
        except Exception:
            score = None
    return {"change_pct": (last - prev) / prev * 100, "rs": rs, "score": score}


def _bar_day(df):
    """The day of a frame's last daily bar; None when it has none."""
    try:
        return pd.Timestamp(df.index[-1]).date()
    except Exception:
        return None


def _mean(values: list) -> float:
    known = [v for v in values if v is not None and v == v]
    return sum(known) / len(known) if known else 0.0


@router.get("/sectors")
def sector_performance():
    """Sector rotation: average change %, strength against SPY and momentum
    score by sector, over EVERY member with price data.

    It used to average only the stocks that came through the momentum scan
    (the top 100 with a score of 20 or more, over $5 and 500,000 shares).
    Those are the strong ones, so a sector could show green on a day its
    members were mostly red: with half of each sector up 1% and half down
    2% it reported +0.3% to +1.0% where the average was -0.5%. It also ran
    a full scan on every request; the answer is now kept two minutes."""
    cache_key = "sectors"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < _SCAN_CACHE_TTL:
        return cached[1]

    every = list(dict.fromkeys(s for symbols in SECTOR_MAP.values() for s in symbols))
    with ThreadPoolExecutor(max_workers=2) as pool:
        spy_future = pool.submit(client.get_bars, "SPY", days=200)
        bars_future = pool.submit(client.get_multi_bars, every, days=200)
        spy_df, bars_map = spy_future.result(), bars_future.result()

    # Every member is measured on ONE session: the day most members' bars
    # end on (the newer day on a tie).
    # * A stock whose bars stopped some time ago (delisted, renamed, halted)
    #   is left out. It used to be shown with its last move as if it happened
    #   today: one such member, up 40% on its last day, turned a sector that
    #   was down 1% green and was named its leader.
    # * A member that is ahead (the first bars of a new session arrive stock
    #   by stock) is measured on that same session, not left out and not
    #   mixed in a day early.
    # * SPY has no say: it is fetched and cached apart from the members, so
    #   in the morning it can be a session ahead of their cached bars.
    spy_ok = spy_df is not None and not spy_df.empty
    counts: dict = {}
    for s in every:
        day = _bar_day(bars_map.get(s))
        if day:
            counts[day] = counts.get(day, 0) + 1
    session = max(counts, key=lambda d: (counts[d], d)) if counts else None

    sectors = []
    for sector, symbols in SECTOR_MAP.items():
        members = {}
        for s in symbols:
            try:
                df = bars_map.get(s)
                if df is not None and not df.empty and session is not None:
                    df = df[pd.to_datetime(df.index).date <= session]
                part = _sector_member(df, spy_df) if _bar_day(df) == session else None
            except Exception:
                part = None
            if part:
                members[s] = part
        if not members:
            continue
        sectors.append({
            "sector": sector,
            "avg_change_pct": round(_mean([m["change_pct"] for m in members.values()]), 2),
            "avg_rs": round(_mean([m["rs"] for m in members.values()]), 3),
            "avg_score": round(_mean([m["score"] for m in members.values()]), 1),
            "count": len(members),
            "of": len(symbols),
            "top_stock": max(members, key=lambda s: members[s]["change_pct"]),
        })

    sectors.sort(key=lambda s: s["avg_change_pct"], reverse=True)
    if spy_ok and len(spy_df) >= 64 and sectors:
        # Without SPY (or with too little of it for a three-month strength)
        # every strength reads 0, and an empty answer is a failed fetch:
        # neither is kept, so the next request asks again.
        _scan_cache[cache_key] = (time.time(), sectors)
    return sectors


@router.get("/breadth")
def market_breadth():
    """Market breadth: bullish vs bearish stock count. Kept two minutes: the
    web polls it every 30 seconds from the Scanner, and each call used to
    work out the indicators of the whole universe again."""
    cached = _scan_cache.get("breadth")
    if cached and time.time() - cached[0] < _SCAN_CACHE_TTL:
        return cached[1]
    symbols = get_default_universe()
    bars_map = client.get_multi_bars(symbols, days=200)

    bullish = 0
    bearish = 0
    neutral = 0
    above_ema21 = 0
    total = 0

    for symbol, df in bars_map.items():
        if len(df) < 50:
            continue
        total += 1
        try:
            df = add_all_indicators(df)
            last = df.iloc[-1]
            ema9 = last.get("ema9", 0)
            ema21 = last.get("ema21", 0)
            close = last["close"]

            if close > ema21:
                above_ema21 += 1

            if ema9 > ema21:
                bullish += 1
            elif ema9 < ema21:
                bearish += 1
            else:
                neutral += 1
        except Exception:
            continue

    answer = {
        "total": total,
        "bullish": bullish,
        "bearish": bearish,
        "neutral": neutral,
        "above_ema21": above_ema21,
        "bullish_pct": round(bullish / total * 100, 1) if total > 0 else 0,
        "above_ema21_pct": round(above_ema21 / total * 100, 1) if total > 0 else 0,
    }
    if total:                           # not an empty answer from a failed fetch
        _scan_cache["breadth"] = (time.time(), answer)
    return answer


@router.get("/backtest", response_model=BacktestResult)
def backtest(
    symbol: str = Query(default="SPY", max_length=15),
    days: int = Query(default=365, ge=30, le=1000),
    capital: float = Query(default=100_000, ge=1000, allow_inf_nan=False),
    risk_pct: float = Query(default=2.0, ge=0.1, le=10, allow_inf_nan=False),
):
    """Run backtest on a symbol with momentum strategy."""
    df = client.get_bars(symbol.upper(), days=days)
    return run_backtest(df, symbol.upper(), capital, risk_pct)


@router.get("/risk/position-size", response_model=PositionSize)
def position_size(
    account: float = Query(..., ge=0, description="Account size in dollars", allow_inf_nan=False),
    risk: float = Query(default=2.0, ge=0.1, le=10, description="Risk % per trade", allow_inf_nan=False),
    entry: float = Query(..., ge=0, description="Entry price", allow_inf_nan=False),
    stop: float = Query(..., ge=0, description="Stop-loss price", allow_inf_nan=False),
    target: float | None = Query(default=None, ge=0, description="Target price", allow_inf_nan=False),
):
    """Calculate position size."""
    return calculate_position_size(account, risk, entry, stop, target)



_CORRELATION_MIN_BARS = 15      # the fewest sessions a symbol needs to be in the matrix, whatever the window


def _correlation_floor(days: int) -> int:
    """Sessions a symbol needs for a window of `days` calendar days: half of
    the sessions the window holds, and never under 15. The matrix is worked
    out on the days every symbol has, so with one floor for every window a
    stock listed three weeks ago turned a one-year matrix into a 15-session
    one for every pair, and nothing said so."""
    return max(_CORRELATION_MIN_BARS, (days * 5 // 7) // 2)


@router.get("/correlation")
def correlation_matrix(
    symbols: str = Query(default="AAPL,MSFT,GOOGL,AMZN,NVDA,META,TSLA,AMD,JPM,XOM", max_length=2000),
    days: int = Query(default=90, ge=30, le=365),
):
    """Compute correlation matrix for a set of symbols."""
    sym_list = [s.strip().upper() for s in symbols.split(",") if s.strip()]
    bars_map = client.get_multi_bars(sym_list, days=days)

    # Build a DataFrame of daily closes
    # `days` is calendar days: the shortest window, 30, holds 20 to 22
    # sessions. The floor used to be "more than 20 bars", so on the days a
    # month held exactly 20 the 30-day matrix came back empty.
    floor = _correlation_floor(days)
    closes = {}
    for sym in sym_list:
        if sym in bars_map and len(bars_map[sym]) >= floor:
            closes[sym] = bars_map[sym]["close"]
    if len(closes) < 2:
        return {"symbols": [], "matrix": []}

    # The days every symbol has. Bars stamped at different hours (two data
    # sources) are matched by day, not by the exact stamp.
    by_day = {}
    for sym, series in closes.items():
        series = series.copy()
        # one clock for every source: stock bars carry a zone, index, forex
        # and commodity bars do not, and pandas refuses to join the two
        # ("AAPL,^GSPC" answered HTTP 500)
        series.index = pd.to_datetime(series.index, utc=True).tz_localize(None).normalize()
        by_day[sym] = series[~series.index.duplicated(keep="last")]
    df = pd.DataFrame(by_day).dropna()
    # The floor holds for the days they share too: two long histories that
    # overlap for a week gave a "one-year" matrix worked out on five sessions.
    if len(df) < floor:
        return {"symbols": [], "matrix": []}
    returns = df.pct_change().dropna()
    corr = returns.corr()

    syms = list(corr.columns)
    matrix = []
    for s1 in syms:
        row = []
        for s2 in syms:
            value = float(corr.loc[s1, s2])
            # a stock that did not move has no correlation: null, not NaN (which cannot be sent)
            row.append(round(value, 3) if math.isfinite(value) else None)
        matrix.append(row)

    return {"symbols": syms, "matrix": matrix, "sessions": int(len(returns))}


@router.get("/risk-report")
def daily_risk_report():
    """Daily risk report: portfolio exposure and signal summary."""
    try:
        from src.trading import paper
        tc = paper._get_trading_client()
        # Alpaca's own rows: the SDK's model rejects the whole list when one
        # holding is on an exchange it does not know (see paper.raw_positions).
        positions = paper.raw_positions(tc)
        account = tc.get_account()
        num = paper._num

        total_exposure = sum(abs(num(p.get("market_value"))) for p in positions)
        equity = float(account.equity)
        cash = float(account.cash)

        long_exposure = sum(num(p.get("market_value")) for p in positions if num(p.get("market_value")) > 0)
        short_exposure = abs(sum(num(p.get("market_value")) for p in positions if num(p.get("market_value")) < 0))
        unrealized_pl = sum(num(p.get("unrealized_pl")) for p in positions)

        position_list = []
        for p in positions:
            mv = num(p.get("market_value"))
            pct = (mv / equity * 100) if equity > 0 else 0
            position_list.append({
                "symbol": p["symbol"],
                "market_value": mv,
                "pct_of_portfolio": round(pct, 1),
                "unrealized_pl": num(p.get("unrealized_pl")),
                "unrealized_plpc": num(p.get("unrealized_plpc")) * 100,
            })
        position_list.sort(key=lambda x: abs(x["pct_of_portfolio"]), reverse=True)

        return {
            "equity": equity,
            "cash": cash,
            "total_exposure": total_exposure,
            "long_exposure": long_exposure,
            "short_exposure": short_exposure,
            "exposure_pct": round(total_exposure / equity * 100, 1) if equity > 0 else 0,
            "cash_pct": round(cash / equity * 100, 1) if equity > 0 else 0,
            "unrealized_pl": round(unrealized_pl, 2),
            "position_count": len(positions),
            "positions": position_list,
        }
    except Exception as e:
        return {
            "error": str(e),
            "equity": 0, "cash": 0, "total_exposure": 0,
            "long_exposure": 0, "short_exposure": 0,
            "exposure_pct": 0, "cash_pct": 0,
            "unrealized_pl": 0, "position_count": 0,
            "positions": [],
        }


@router.get("/portfolio")
def portfolio():
    """Get open positions from Alpaca paper account."""
    try:
        from src.trading import paper
        tc = paper._get_trading_client()
        positions = paper.raw_positions(tc)          # not the SDK's model: see paper.raw_positions
        account = tc.get_account()
        num = paper._num
        return {
            "equity": float(account.equity),
            "cash": float(account.cash),
            "buying_power": float(account.buying_power),
            "positions": [
                {
                    "symbol": p["symbol"],
                    "qty": num(p.get("qty")),
                    "avg_entry": num(p.get("avg_entry_price")),
                    "current_price": num(p.get("current_price")),
                    "market_value": num(p.get("market_value")),
                    "unrealized_pl": num(p.get("unrealized_pl")),
                    "unrealized_plpc": num(p.get("unrealized_plpc")) * 100,
                    "side": str(p.get("side") or ("long" if num(p.get("qty")) >= 0 else "short")),
                }
                for p in positions
            ],
        }
    except Exception as e:
        return {"error": str(e), "equity": 0, "cash": 0, "buying_power": 0, "positions": []}


@router.post("/webhook/test")
def test_webhook(
    url: str = Query(..., max_length=2000),
    platform: str = Query(default="discord", max_length=20),
    x_settings_key: str | None = Header(default=None),
):
    """Test a webhook URL by sending a sample message. Needs the settings key:
    otherwise anyone could make the server post to any address."""
    import requests as http_requests
    _require_settings_key(x_settings_key)
    if _is_masked(url):
        url = load_notification_config().webhook_url
    try:
        if platform == "discord":
            payload = {
                "embeds": [{
                    "title": "MSE Signal Alert (Test)",
                    "description": "This is a test message from Momentum Signal Engine.",
                    "color": 3447003,
                    "fields": [
                        {"name": "Symbol", "value": "AAPL", "inline": True},
                        {"name": "Action", "value": "BUY", "inline": True},
                        {"name": "Confidence", "value": "75%", "inline": True},
                    ],
                }]
            }
            resp = http_requests.post(url, json=payload, timeout=10)
        elif platform == "telegram":
            # URL format: https://api.telegram.org/bot<TOKEN>/sendMessage
            # chat_id passed as a second query param
            payload = {
                "text": "*MSE Signal Alert (Test)*\nSymbol: AAPL\nAction: BUY\nConfidence: 75%",
                "parse_mode": "Markdown",
            }
            resp = http_requests.post(url, json=payload, timeout=10)
        else:
            # Generic webhook
            payload = {
                "text": "MSE Signal Alert (Test) - AAPL BUY @ 75% confidence",
            }
            resp = http_requests.post(url, json=payload, timeout=10)

        return {"status": "sent", "http_status": resp.status_code}
    except Exception as e:
        return {"status": "error", "message": str(e)}


@router.post("/webhook/notify")
def notify_signals(
    url: str = Query(..., max_length=2000),
    platform: str = Query(default="discord", max_length=20),
    top: int = Query(default=5, ge=1, le=20),
    x_settings_key: str | None = Header(default=None),
):
    """Send current top signals to a webhook. Needs the settings key."""
    import requests as http_requests
    _require_settings_key(x_settings_key)
    if _is_masked(url):
        url = load_notification_config().webhook_url
    symbols = get_default_universe()
    all_signals = []
    bars_map = client.get_multi_bars(symbols, days=200)
    for symbol, df in bars_map.items():
        if len(df) < 50:
            continue
        try:
            sigs = generate_signals(df, symbol)
            all_signals.extend(sigs)
        except Exception:
            continue
    all_signals.sort(key=lambda s: s.confidence, reverse=True)
    top_signals = all_signals[:top]

    if not top_signals:
        return {"status": "no_signals"}

    try:
        if platform == "discord":
            fields = []
            for s in top_signals:
                emoji = "\U0001f7e2" if s.action.value == "BUY" else "\U0001f534"
                fields.append({
                    "name": f"{emoji} {s.symbol} — {s.action.value}",
                    "value": f"Entry: ${s.entry:.2f} | Conf: {s.confidence*100:.0f}%\n{s.reason[:80]}",
                    "inline": False,
                })
            payload = {"embeds": [{"title": "MSE Signal Alerts", "color": 3447003, "fields": fields}]}
            resp = http_requests.post(url, json=payload, timeout=10)
        else:
            lines = ["*MSE Signal Alerts*\n"]
            for s in top_signals:
                emoji = "\U0001f7e2" if s.action.value == "BUY" else "\U0001f534"
                lines.append(f"{emoji} *{s.symbol}* {s.action.value} @ ${s.entry:.2f} ({s.confidence*100:.0f}%)")
            payload = {"text": "\n".join(lines), "parse_mode": "Markdown"} if platform == "telegram" else {"text": "\n".join(lines)}
            resp = http_requests.post(url, json=payload, timeout=10)

        return {"status": "sent", "signals_count": len(top_signals), "http_status": resp.status_code}
    except Exception as e:
        return {"status": "error", "message": str(e)}


@router.post("/trade")
def place_trade(
    symbol: str = Query(..., max_length=15),
    qty: int = Query(..., ge=1),
    side: str = Query(..., max_length=10),
):
    """Place a paper market order for whole shares via Alpaca. The same
    checks and answers as /trading/order: any side but buy or sell is
    refused (it used to be sold), and a refused order is an HTTP error (it
    used to answer 200 with a message the page did not show)."""
    result = _order_result(place_order(symbol=symbol, qty=qty, side=side))
    return {"status": "submitted", "order_id": result["order_id"], "symbol": result["symbol"]}


# --- Notification Config Endpoints ---

from src.notifications.dispatcher import (
    load_config as load_notification_config,
    save_config as save_notification_config,
    NotificationConfig,
    send_sms,
    send_email_sms,
    CARRIER_GATEWAYS,
)


@router.get("/notifications/carriers")
def get_sms_carriers():
    """List supported carriers for email-to-SMS gateway."""
    return [{"key": k, "gateway": v} for k, v in CARRIER_GATEWAYS.items()]


# --- Settings key -----------------------------------------------------------
# These endpoints were open to anyone: reading the saved phone number,
# switching alerts off, and making the server send texts, emails or webhook
# posts to any address. Changing settings and sending test messages now need
# the SETTINGS_KEY secret in the X-Settings-Key header; without the key the
# saved phone number and webhook address are shown only partly.

_MASK_DOT = "•"
_MASK_END = "…"


def _settings_key_check(key: str | None) -> str:
    """"" when the key is right; otherwise why the request is refused."""
    import hmac
    from config.settings import settings as _s
    configured = _s.settings_key or ""
    if len(configured) < 16:
        return ("Changing alert settings is locked until SETTINGS_KEY "
                "(16+ characters) is set on the server.")
    if not key or not hmac.compare_digest(str(key), configured):
        return "Wrong or missing settings key."
    return ""


def _require_settings_key(key: str | None) -> None:
    why = _settings_key_check(key)
    if why:
        raise HTTPException(status_code=403, detail=why)


# What the instrument pages can open: US tickers and share classes (AAPL,
# BRK.B, NOVO-B.CO), indices (^GSPC), international listings (7203.T,
# RELIANCE.NS, R3NK.DE), futures (GC=F). One short token: no spaces and no
# other punctuation, so it cannot carry a sentence into a model's prompt.
_SYMBOL_SHAPE = re.compile(r"[A-Z0-9^][A-Z0-9.\-=^]{0,14}\Z")


def _symbol_or_none(symbol: str) -> str | None:
    """The symbol in upper case if it is shaped like an instrument symbol,
    else None. For endpoints where any text was costly: thousands of
    characters of it went into a paid model's prompt, or became a stored key."""
    sym = str(symbol or "").strip().upper()
    return sym if _SYMBOL_SHAPE.match(sym) else None


_TICKER_SHAPE = re.compile(r"[A-Z]{1,6}(\.[A-Z]{1,3})?\Z")


def _ticker_or_400(symbol: str) -> str:
    """The symbol in upper case if it is shaped like a US ticker (AAPL,
    BRK.B), else HTTP 400. The narrow shape, for an endpoint no page calls
    and whose every distinct symbol becomes a stored key."""
    sym = str(symbol or "").strip().upper()
    if not _TICKER_SHAPE.match(sym):
        raise HTTPException(status_code=400, detail="Not a ticker symbol.")
    return sym


def _mask_phone(value: str) -> str:
    digits = "".join(c for c in (value or "") if c.isdigit())
    return f"{_MASK_DOT * 7}{digits[-2:]}" if digits else ""


def _mask_url(value: str) -> str:
    from urllib.parse import urlsplit
    if not value:
        return ""
    parts = urlsplit(value)
    return f"{parts.scheme}://{parts.netloc}/{_MASK_END}" if parts.netloc else _MASK_END


def _is_masked(value: str) -> bool:
    return _MASK_DOT in (value or "") or _MASK_END in (value or "")


def _notification_config_or_503():
    from src.notifications.dispatcher import ConfigUnavailable
    try:
        return load_notification_config(strict=True)
    except ConfigUnavailable:
        raise HTTPException(status_code=503, detail="The settings could not be read. Try again in a moment.")


@router.get("/notifications/config")
def get_notification_config(x_settings_key: str | None = Header(default=None)):
    """Current notification settings. The phone number and webhook address
    are shown in full only with the settings key. HTTP 503 when they cannot
    be read: the defaults used to be shown instead, and a save from that
    page then wrote "alerts off, no phone" over the real settings."""
    data = _notification_config_or_503().to_dict()
    if _settings_key_check(x_settings_key):
        data["sms_to"] = _mask_phone(data.get("sms_to", ""))
        data["webhook_url"] = _mask_url(data.get("webhook_url", ""))
        data["masked"] = True
    else:
        data["masked"] = False
    return data


@router.post("/notifications/config")
def set_notification_config(
    webhook_url: str = Query(default="", max_length=2000),
    webhook_platform: str = Query(default="discord", max_length=20),
    sms_to: str = Query(default="", max_length=32),
    sms_method: str = Query(default="email_gateway", max_length=40),
    sms_carrier: str = Query(default="", max_length=40),
    sms_consent: bool = Query(default=False),
    auto_alerts_enabled: bool = Query(default=False),
    min_confidence: float = Query(default=0.6, ge=0, le=1, allow_inf_nan=False),
    v_only: bool | None = Query(default=None, description="Send only V-reversal intraday alerts; left out keeps the saved value"),
    x_settings_key: str | None = Header(default=None),
):
    """Save notification preferences. Needs the settings key. A phone number
    or webhook address sent back in its partly hidden form keeps the saved one."""
    from datetime import timezone
    _require_settings_key(x_settings_key)

    # Record consent timestamp when user opts in
    existing = _notification_config_or_503()      # never the defaults: a hidden phone number is kept from it
    if _is_masked(sms_to):
        sms_to = existing.sms_to
    if _is_masked(webhook_url):
        webhook_url = existing.webhook_url
    consent_ts = existing.sms_consent_timestamp
    if sms_consent and not existing.sms_consent:
        # Fresh opt-in — record the timestamp
        consent_ts = datetime.now(timezone.utc).isoformat()
    elif not sms_consent:
        consent_ts = ""

    config = NotificationConfig(
        webhook_url=webhook_url,
        webhook_platform=webhook_platform,
        sms_to=sms_to,
        sms_method=sms_method,
        sms_carrier=sms_carrier,
        sms_consent=sms_consent,
        sms_consent_timestamp=consent_ts,
        auto_alerts_enabled=auto_alerts_enabled,
        min_confidence=min_confidence,
        v_only=existing.v_only if v_only is None else v_only,
    )
    if not save_notification_config(config):
        raise HTTPException(status_code=503, detail="The settings could not be saved. Nothing was changed; try again.")
    saved = config.to_dict()
    saved["sms_to"] = _mask_phone(saved["sms_to"])
    saved["webhook_url"] = _mask_url(saved["webhook_url"])
    return {"status": "saved", "config": saved}


@router.post("/notifications/test-sms")
def test_sms(
    to: str = Query(..., description="Recipient phone number, e.g. +15559876543 or 5559876543", max_length=32),
    x_settings_key: str | None = Header(default=None),
):
    """Send a test SMS via the configured method (Twilio or email gateway).
    Needs the settings key: it sends from the owner's account."""
    _require_settings_key(x_settings_key)
    # Verify consent before sending
    config = load_notification_config()
    if _is_masked(to):
        to = config.sms_to
    if not config.sms_consent:
        return {"status": "error", "message": "SMS consent not given. Please opt in first."}

    from src.data.models import Signal, SignalAction, SetupType

    test_signal = Signal(
        symbol="AAPL",
        action=SignalAction.BUY,
        setup_type=SetupType.BREAKOUT,
        reason="Test signal from Momentum Signal Engine",
        entry=150.00,
        stop_loss=145.00,
        target=165.00,
        rr_ratio=3.0,
        confidence=0.85,
        timestamp=datetime.now(),
    )

    if config.sms_method == "email_gateway":
        if not config.sms_carrier:
            return {"status": "error", "message": "No carrier selected. Choose your carrier and save."}
        ok = send_email_sms(to, config.sms_carrier, [test_signal])
    else:
        ok = send_sms(to, [test_signal])

    if ok:
        return {"status": "sent", "to": to}
    # The page shows `message`. A second test within half an hour is held
    # back as a repeat of the same text, which is the commonest way to get
    # here after a first test worked: the page used to blame the settings.
    return {"status": "error", "to": to,
            "message": "Not sent. The same test text is held back for 30 minutes after it was last sent; "
                       "if no test was sent in that time, check the SMS settings on the server."}


# --- Dark Pool Endpoints ---

from src.data.models import DarkPoolResult
from src.scanner.dark_pool import analyze_symbol as dp_analyze, screen_universe as dp_screen


@router.get("/dark-pool/scan", response_model=list[DarkPoolResult])
def dark_pool_scan(
    top: int = Query(default=20, ge=1, le=50),
    days: int = Query(default=20, ge=5, le=60),
):
    """Scan the default universe for dark pool activity."""
    cache_key = f"dp_scan_{top}_{days}"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < 300:  # 5 min cache
        return cached[1]

    symbols = get_default_universe()
    results = dp_screen(symbols, days=days, top_n=top)
    _scan_cache[cache_key] = (time.time(), results)
    return results


@router.get("/dark-pool/{symbol}", response_model=DarkPoolResult)
def dark_pool_symbol(
    symbol: str,
    days: int = Query(default=20, ge=5, le=60),
):
    """Get dark pool activity for a single symbol."""
    result = dp_analyze(symbol.upper(), days=days)
    if result is None:
        return DarkPoolResult(
            symbol=symbol.upper(),
            entries=[],
            avg_short_pct=0,
            recent_short_pct=0,
            trend="neutral",
            trend_strength=0,
            price_change_pct=0,
            alert_reasons=[],
        )
    return result


# --- Earnings Whisper Endpoints ---

from src.data.models import EarningsConviction, EarningsEvent, InsiderTrade
from src.scanner.earnings_whisper import (
    get_upcoming_earnings,
    compute_conviction,
    screen_earnings,
)
from src.data.fmp_client import (
    get_earnings_calendar as fmp_earnings_cal,
    get_insider_trades as fmp_insider_trades,
)


@router.get("/earnings/upcoming", response_model=list[EarningsEvent])
def earnings_upcoming(
    days_ahead: int = Query(default=14, ge=1, le=30),
):
    """Get upcoming earnings events for stocks in our universe."""
    symbols = get_default_universe()
    return get_upcoming_earnings(symbols, days_ahead=days_ahead)


@router.get("/earnings/whisper", response_model=list[EarningsConviction])
def earnings_whisper(
    days_ahead: int = Query(default=14, ge=1, le=30),
    min_conviction: float = Query(default=0, ge=0, le=100, allow_inf_nan=False),
):
    """Get earnings conviction scores for upcoming earnings."""
    cache_key = f"earnings_whisper_{days_ahead}_{min_conviction}"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < 600:  # 10 min cache
        return cached[1]

    symbols = get_default_universe()
    results = screen_earnings(symbols, days_ahead=days_ahead, min_conviction=min_conviction)
    _scan_cache[cache_key] = (time.time(), results)
    return results


@router.get("/earnings/conviction/{symbol}", response_model=EarningsConviction)
def earnings_conviction(symbol: str):
    """Get earnings conviction score for a single symbol."""
    events = get_upcoming_earnings([symbol.upper()], days_ahead=30)
    if not events:
        return EarningsConviction(
            symbol=symbol.upper(),
            earnings_date=datetime.now(),
            conviction_score=0,
            eps_surprise_history=[],
            insider_sentiment="neutral",
            analyst_revisions="stable",
            components={},
            alert_reasons=["No upcoming earnings found"],
        )
    result = compute_conviction(symbol.upper(), events[0].date)
    if result is None:
        return EarningsConviction(
            symbol=symbol.upper(),
            earnings_date=events[0].date,
            conviction_score=0,
            eps_surprise_history=[],
            insider_sentiment="neutral",
            analyst_revisions="stable",
            components={},
            alert_reasons=["Could not compute conviction (FMP API key missing?)"],
        )
    return result


@router.get("/insider/{symbol}", response_model=list[InsiderTrade])
def insider_trades(
    symbol: str,
    limit: int = Query(default=20, ge=1, le=100),
):
    """Get insider trading activity for a symbol."""
    trades = fmp_insider_trades(symbol.upper(), limit=limit)
    results = []
    for t in trades:
        try:
            tx_type = t.get("transactionType", "").lower()
            if "purchase" in tx_type or "buy" in tx_type or tx_type == "p-purchase":
                transaction = "purchase"
            else:
                transaction = "sale"

            shares = abs(t.get("securitiesTransacted", 0))
            price = t.get("price", 0) or 0

            results.append(InsiderTrade(
                symbol=symbol.upper(),
                insider_name=t.get("reportingName", "Unknown"),
                title=t.get("typeOfOwner", ""),
                transaction_type=transaction,
                shares=int(shares),
                price=price,
                total_value=round(shares * price, 2),
                filing_date=t.get("filingDate", "2000-01-01"),
            ))
        except Exception:
            continue
    return results


# --- Options Flow Endpoints ---

from src.data.models import OptionsFlowResult
from src.scanner.options_flow import (
    analyze_symbol as of_analyze,
    screen_universe as of_screen,
)


@router.get("/options-flow/scan", response_model=list[OptionsFlowResult])
def options_flow_scan(
    top: int = Query(default=20, ge=1, le=50),
):
    """Scan for unusual options activity across the universe.

    Note: Due to Polygon's 5 calls/min rate limit, this scans symbols
    sequentially and may take several minutes for large scans.
    """
    cache_key = f"of_scan_{top}"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < 300:  # 5 min cache
        return cached[1]

    symbols = get_default_universe()
    results = of_screen(symbols, top_n=top)
    _scan_cache[cache_key] = (time.time(), results)
    return results


@router.get("/options-flow/{symbol}", response_model=OptionsFlowResult)
def options_flow_symbol(symbol: str):
    """Get options flow analysis for a single symbol."""
    result = of_analyze(symbol.upper())
    if result is None:
        return OptionsFlowResult(
            symbol=symbol.upper(),
            unusual_contracts=[],
            put_call_ratio=0,
            total_call_volume=0,
            total_put_volume=0,
            flow_sentiment="neutral",
            alert_reasons=["No options data available (Polygon API key missing or no data)"],
        )
    return result


# --- Smart Money Convergence Endpoint ---

from src.scanner.smart_money import find_convergence


@router.get("/smart-money/convergence")
def smart_money_convergence():
    """Find symbols where multiple smart money signals converge.

    Combines dark pool, options flow, earnings, and momentum data.
    Returns symbols with 2+ aligned signals, sorted by convergence score.
    """
    cache_key = "smart_money_convergence"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < 300:  # 5 min cache
        return cached[1]

    symbols = get_default_universe()

    # Gather data from each feature (use cached scan results where available)
    dp_results = []
    dp_cached = _scan_cache.get("dp_scan_20_20")
    if dp_cached and time.time() - dp_cached[0] < 600:
        dp_results = dp_cached[1]
    else:
        try:
            dp_results = dp_screen(symbols, days=20, top_n=50)
        except Exception:
            pass

    of_results = []
    of_cached = _scan_cache.get("of_scan_20")
    if of_cached and time.time() - of_cached[0] < 600:
        of_results = of_cached[1]

    earn_results = []
    earn_cached = _scan_cache.get("earnings_whisper_14_0")
    if earn_cached and time.time() - earn_cached[0] < 600:
        earn_results = earn_cached[1]
    else:
        try:
            earn_results = screen_earnings(symbols, days_ahead=14)
        except Exception:
            pass

    mom_results = []
    mom_cached = _scan_cache.get("scan_20_5.0_500.0_500000")
    if mom_cached and time.time() - mom_cached[0] < 300:
        mom_results = mom_cached[1]

    results = find_convergence(dp_results, of_results, earn_results, mom_results)
    _scan_cache[cache_key] = (time.time(), results)
    return results


# --- Trade Journal Endpoints ---

from src.data.redis_store import (
    get_trades, save_trade, delete_trade, update_trade,
    get_alert_history, get_watchlist, save_watchlist,
)
from src.journal.trade_journal import compute_stats


@router.get("/journal/trades")
def journal_trades():
    """Get all trades from the journal."""
    return get_trades()


@router.post("/journal/trades")
def journal_add_trade(
    symbol: str = Query(..., max_length=32),
    side: str = Query(default="buy", max_length=10),
    shares: float = Query(..., gt=0, le=1e9, allow_inf_nan=False),
    entry_price: float = Query(..., gt=0, le=1e7, allow_inf_nan=False),
    stop_loss: float = Query(default=0, ge=0, le=1e7, allow_inf_nan=False),
    target: float = Query(default=0, ge=0, le=1e7, allow_inf_nan=False),
    setup_type: str = Query(default="", max_length=60),
    notes: str = Query(default="", max_length=2000),
):
    """Add a trade manually."""
    trade = {
        "symbol": symbol.upper(),
        "side": side,
        "shares": shares,
        "entry_price": entry_price,
        "exit_price": None,
        "stop_loss": stop_loss or None,
        "target": target or None,
        "status": "open",
        "setup_type": setup_type,
        "notes": notes,
        "entry_date": datetime.now().isoformat(),
        "exit_date": None,
        "pnl": None,
        "r_multiple": None,
    }
    ok = save_trade(trade)
    return _saved_or_503(ok, {"status": "saved"})


def _saved_or_503(ok: bool, answer: dict) -> dict:
    """The answer when the change was stored; HTTP 503 when it was not. These
    endpoints used to answer 200 with {"status": "error"}, and the web and
    phone pages clear their form on any 200: the entry vanished without a word."""
    if not ok:
        raise HTTPException(status_code=503, detail="Could not be saved just now. Nothing was changed; try again.")
    return answer


@router.post("/journal/trades/{trade_id}/close")
def journal_close_trade(
    trade_id: str,
    exit_price: float = Query(..., ge=0, le=1e7, allow_inf_nan=False),
):
    """Close an open trade with an exit price. Zero is a real price (a
    position that became worthless), so it is accepted; the web Journal used
    to send 0 for EVERY close, whatever was typed, which is fixed in the page."""
    # A trade that is not there is a 404, and a journal that cannot be read
    # is a 503. Both used to answer 200 {"status": "error"}: the web and the
    # phone look only at the status, closed the dialog and showed nothing,
    # so a trade that was still open read as closed.
    from fastapi import HTTPException
    from src.data import redis_store
    try:
        trades = redis_store.read_trades_strict()
    except redis_store.ReadFailed:
        raise HTTPException(status_code=503, detail="The journal could not be read just now. Try again.")
    trade = next((t for t in trades if isinstance(t, dict) and t.get("id") == trade_id), None)
    if not trade:
        raise HTTPException(status_code=404, detail="Trade not found.")

    entry = trade.get("entry_price", 0)
    shares = trade.get("shares", 0)
    is_buy = trade.get("side", "buy").lower() in ("buy", "long")

    if is_buy:
        pnl = (exit_price - entry) * shares
    else:
        pnl = (entry - exit_price) * shares

    stop = trade.get("stop_loss")
    r_multiple = None
    if stop and stop != entry:
        risk = abs(entry - stop)
        if is_buy:
            r_multiple = round((exit_price - entry) / risk, 2) if risk > 0 else 0
        else:
            r_multiple = round((entry - exit_price) / risk, 2) if risk > 0 else 0

    ok = update_trade(trade_id, {
        "exit_price": exit_price,
        "exit_date": datetime.now().isoformat(),
        "status": "closed",
        "pnl": round(pnl, 2),
        "r_multiple": r_multiple,
    })
    return _saved_or_503(ok, {"status": "closed", "pnl": round(pnl, 2)})


@router.delete("/journal/trades/{trade_id}")
def journal_delete_trade(trade_id: str):
    """Delete a trade from the journal."""
    ok = delete_trade(trade_id)
    return _saved_or_503(ok, {"status": "deleted"})


@router.get("/journal/stats")
def journal_stats():
    """Get trade journal performance statistics."""
    return compute_stats()


# --- Alert History Endpoints ---

_LONG_ACTIONS = {"BUY", "LONG"}
_SHORT_ACTIONS = {"SELL", "SHORT"}


def _alert_pnl(action, entry, current) -> tuple[float | None, str | None]:
    """(P&L %, "profit"/"loss"/"flat") of an alert from its entry to the
    current price, signed by its side: a SELL or SHORT gains when the price
    falls. None for a missing price or an action that is neither side (a
    webhook may send EXIT or CLOSE)."""
    import math
    try:
        entry, current = float(entry), float(current)
    except (TypeError, ValueError):
        return None, None
    side = str(action or "").strip().upper()
    # NaN or inf would make the whole response fail (JSON refuses them)
    if not (math.isfinite(entry) and math.isfinite(current)) or entry <= 0 or current <= 0 \
            or side not in _LONG_ACTIONS | _SHORT_ACTIONS:
        return None, None
    move = (current - entry) / entry * 100
    pnl = -move if side in _SHORT_ACTIONS else move
    return round(pnl, 2), "profit" if pnl > 0 else "loss" if pnl < 0 else "flat"


_ALERT_HISTORY_MAX = 500


@router.get("/alerts/history")
def alert_history(
    limit: int = Query(default=100, ge=1, le=_ALERT_HISTORY_MAX),
    enrich: bool = Query(default=False, description="Add current price and P&L"),
):
    """Get dispatched alert history, optionally enriched with current prices."""
    if not enrich:
        return get_alert_history(limit=limit)

    # One cached copy of the whole enriched history, cut to `limit` for each
    # caller. (A copy per limit was 500 entries of the same list.)
    cache_key = "alert_history_enriched"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < 120:
        return cached[1][:limit]
    alerts = get_alert_history(limit=_ALERT_HISTORY_MAX)
    if not alerts:
        return alerts

    # Batch fetch current prices for all alerted symbols in one call
    symbols = list({a.get("symbol", "") for a in alerts if a.get("symbol")})
    prices = {}
    if symbols:
        try:
            bars_map = client.get_multi_bars(symbols, days=5)
            for sym, df in bars_map.items():
                if df is not None and not df.empty:
                    prices[sym] = float(df["close"].iloc[-1])
        except Exception:
            pass

    for a in alerts:
        current = prices.get(a.get("symbol", ""))
        a["current_price"] = round(current, 2) if current else None
        # signed by the alert's side: a SELL that the price fell after is a profit
        a["pnl_pct"], a["pnl_direction"] = _alert_pnl(a.get("action"), a.get("entry"), current)

    _scan_cache[cache_key] = (time.time(), alerts)
    return alerts[:limit]


# --- Signal Backtester Endpoints ---

from src.backtest.signal_tester import backtest_signals


@router.get("/backtest/signals/{symbol}")
def backtest_symbol_signals(
    symbol: str,
    days: int = Query(default=200, ge=50, le=500),
    lookforward: int = Query(default=10, ge=3, le=30),
):
    """Backtest generated signals for a symbol against historical outcomes."""
    cache_key = f"signal_bt_{symbol.upper()}_{days}_{lookforward}"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < 600:
        return cached[1]

    result = backtest_signals(symbol.upper(), days=days, lookforward=lookforward)
    # "Insufficient data" is also what a failed fetch reads as: held briefly,
    # not ten minutes. A run that found no signals is an answer and is kept.
    return _keep(cache_key, result, 600, ok=not result.get("error"))


# --- Watchlist Alerts Endpoints ---

def _stored_watchlist_or_503() -> list[str]:
    """The stored watchlist, or HTTP 503 when it cannot be read."""
    from src.data.redis_store import watchlist_for_update
    try:
        return watchlist_for_update()
    except Exception:
        raise HTTPException(status_code=503, detail="The watchlist could not be read. Nothing was changed; try again.")


_watchlist_lock = threading.Lock()      # one read-change-save at a time


@router.get("/watchlist/server")
def watchlist_get():
    """Get server-side watchlist (synced to Redis). 503 when it cannot be
    read: an empty list here was taken by the phone for "nothing is starred",
    and its next save then replaced the stored list."""
    return _stored_watchlist_or_503()


@router.post("/watchlist/server")
def watchlist_save(
    symbols: str | None = Query(default=None, max_length=4000, description="The whole list, comma-separated"),
    add: str | None = Query(default=None, max_length=32, description="One symbol to add"),
    remove: str | None = Query(default=None, max_length=32, description="One symbol to remove"),
):
    """Change the watchlist in Redis. Give exactly one of:

    * add or remove: one name, applied here to the stored list. The phone's
      star and its remove button use these, so they no longer depend on the
      phone's own copy of the list.
    * symbols: the whole list, as older builds of the phone app send it. A
      tap there adds one name or removes one, so a list that differs from
      the stored one by more than one name was built from a copy that had
      not loaded or was out of date: refused with 409, nothing saved. (Such
      a save used to replace every stored name with the one just starred.)
      Use POST /watchlist/sync to replace the list outright.

    Names that are not ticker-shaped are left out and the list is cut to
    redis_store.WATCHLIST_MAX; the answer shows the list as stored."""
    from src.data.redis_store import WATCHLIST_MAX, clean_watchlist
    if sum(v is not None for v in (symbols, add, remove)) != 1:
        raise HTTPException(status_code=400, detail="Give exactly one of symbols, add or remove.")
    with _watchlist_lock:
        stored = _stored_watchlist_or_503()
        if symbols is not None:
            asked = clean_watchlist(symbols.split(","), limit=0)
            wanted = asked[:WATCHLIST_MAX]
            if stored and set(asked) - set(wanted) and set(wanted) == set(stored):
                # a full list and one more name: the cut drops the new name, so
                # nothing would change. That answered "saved".
                raise HTTPException(status_code=409, detail=f"The watchlist is full ({WATCHLIST_MAX} names).")
            if stored and len(set(wanted) ^ set(stored)) > 1:
                raise HTTPException(
                    status_code=409,
                    detail="The watchlist has changed since this list was loaded. Nothing was saved; reload it and try again.",
                )
        else:
            name = clean_watchlist([add if add is not None else remove])
            if not name:
                raise HTTPException(status_code=400, detail="Not a symbol.")
            if add is not None:
                if name[0] not in stored and len(stored) >= WATCHLIST_MAX:
                    raise HTTPException(status_code=409, detail=f"The watchlist is full ({WATCHLIST_MAX} names).")
                wanted = stored if name[0] in stored else stored + name
            else:
                wanted = [s for s in stored if s != name[0]]
        if wanted == stored:
            return {"status": "saved", "symbols": stored}           # nothing to change
        ok = save_watchlist(wanted)
    return _saved_or_503(ok, {"status": "saved", "symbols": wanted})


@router.post("/watchlist/sync")
def watchlist_sync(symbols: str = Query(..., max_length=4000, description="Comma-separated symbols")):
    """Sync frontend watchlist to server for alert monitoring. `count` is how
    many names were kept (see watchlist_save)."""
    from src.data.redis_store import clean_watchlist
    sym_list = clean_watchlist(symbols.split(","))
    with _watchlist_lock:               # not in the middle of a phone's add or remove
        ok = save_watchlist(sym_list)
    return {"status": "synced" if ok else "error", "count": len(sym_list)}


# --- Auth Endpoints ---

from pydantic import BaseModel as _PydanticBase, ConfigDict, Field
from src.auth.users import register as auth_register, login as auth_login
from src.auth.deps import get_current_user, optional_user
from src.data.redis_store import get_user_data, set_user_data
from fastapi import Depends


class PydanticBaseModel(_PydanticBase):
    """Request bodies. No NaN or infinity in a number field: they were stored
    as sent, and the JSON encoder refuses them, so one such value made every
    page that read the list back fail. Text fields carry length limits: two
    of them reached patterns whose running time grows with the square of
    the input, which froze the whole server (one worker) for minutes."""
    model_config = ConfigDict(allow_inf_nan=False)


class AuthRequest(PydanticBaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)
    name: str = Field(default="", max_length=100)


class PasswordChangeRequest(PydanticBaseModel):
    current_password: str = Field(max_length=200)
    new_password: str = Field(max_length=200)


@router.post("/auth/register")
def register(req: AuthRequest):
    """Register a new user."""
    result = auth_register(req.email, req.password, req.name)
    if "error" in result:
        return {"status": "error", "message": result["error"]}
    return {"status": "ok", **result}


@router.post("/auth/login")
def login(req: AuthRequest):
    """Login and get a JWT token."""
    result = auth_login(req.email, req.password)
    if "error" in result:
        return {"status": "error", "message": result["error"]}
    return {"status": "ok", **result}


@router.get("/auth/me")
def auth_me(user: dict = Depends(get_current_user)):
    """Get current user info."""
    from src.auth.users import _load_users
    users = _load_users()
    full_user = users.get(user["email"], {})
    return {
        "user_id": user["user_id"],
        "email": user["email"],
        "name": full_user.get("name", ""),
        "created_at": full_user.get("created_at", ""),
    }


@router.post("/auth/change-password")
def change_password(
    req: PasswordChangeRequest,
    user: dict = Depends(get_current_user),
):
    """Change password for the authenticated user."""
    import bcrypt
    from src.auth.users import MAX_PASSWORD_BYTES, STORE_DOWN, _save_users, _users_for_update, password_fits

    if len(req.new_password) < 6:
        return {"status": "error", "message": "New password must be at least 6 characters"}
    if not password_fits(req.new_password):
        return {"status": "error", "message": f"New password must be at most {MAX_PASSWORD_BYTES} bytes"}

    try:
        users = _users_for_update()          # the whole list is written back below
    except Exception:
        raise HTTPException(status_code=503, detail=STORE_DOWN)
    full_user = users.get(user["email"])
    if not full_user:
        return {"status": "error", "message": "User not found"}

    if (not password_fits(req.current_password)
            or not bcrypt.checkpw(req.current_password.encode(), full_user["password_hash"].encode())):
        return {"status": "error", "message": "Current password is incorrect"}

    new_hash = bcrypt.hashpw(req.new_password.encode(), bcrypt.gensalt()).decode()
    full_user["password_hash"] = new_hash
    users[user["email"]] = full_user
    if not _save_users(users):
        raise HTTPException(status_code=503, detail="The new password could not be saved. Try again.")

    return {"status": "ok", "message": "Password updated"}


class NameUpdateRequest(PydanticBaseModel):
    name: str = Field(max_length=100)


@router.post("/auth/update-name")
def update_name(
    req: NameUpdateRequest,
    user: dict = Depends(get_current_user),
):
    """Update display name for the authenticated user."""
    from src.auth.users import STORE_DOWN, _save_users, _users_for_update

    try:
        users = _users_for_update()          # the whole list is written back below
    except Exception:
        raise HTTPException(status_code=503, detail=STORE_DOWN)
    full_user = users.get(user["email"])
    if not full_user:
        return {"status": "error", "message": "User not found"}

    full_user["name"] = req.name.strip()
    users[user["email"]] = full_user
    if not _save_users(users):
        raise HTTPException(status_code=503, detail="The name could not be saved. Try again.")

    return {"status": "ok", "name": req.name.strip()}


# --- Per-user Data Endpoints ---

@router.get("/user/trades")
def user_trades(user: dict = Depends(get_current_user)):
    """Get trades for the authenticated user."""
    data = get_user_data(user["user_id"], "trades")
    return data or []


@router.post("/user/trades")
def user_add_trade(
    symbol: str = Query(..., max_length=32),
    side: str = Query(default="buy", max_length=10),
    shares: float = Query(..., gt=0, le=1e9, allow_inf_nan=False),
    entry_price: float = Query(..., gt=0, le=1e7, allow_inf_nan=False),
    stop_loss: float = Query(default=0, ge=0, le=1e7, allow_inf_nan=False),
    target: float = Query(default=0, ge=0, le=1e7, allow_inf_nan=False),
    setup_type: str = Query(default="", max_length=60),
    notes: str = Query(default="", max_length=2000),
    user: dict = Depends(get_current_user),
):
    """Add a trade for the authenticated user."""
    from src.data.redis_store import user_list_for_update
    try:
        trades = user_list_for_update(user["user_id"], "trades")     # written back whole below
    except Exception:
        raise HTTPException(status_code=503, detail="Your trades could not be read. Nothing was changed; try again.")
    trade = {
        "id": f"t_{datetime.now().strftime('%Y%m%d%H%M%S%f')}",
        "symbol": symbol.upper(),
        "side": side,
        "shares": shares,
        "entry_price": entry_price,
        "exit_price": None,
        "stop_loss": stop_loss or None,
        "target": target or None,
        "status": "open",
        "setup_type": setup_type,
        "notes": notes,
        "entry_date": datetime.now().isoformat(),
        "exit_date": None,
        "pnl": None,
        "r_multiple": None,
        "created_at": datetime.now().isoformat(),
    }
    trades.append(trade)
    ok = set_user_data(user["user_id"], "trades", trades)
    return _saved_or_503(ok, {"status": "saved"})


@router.get("/user/watchlist")
def user_watchlist(user: dict = Depends(get_current_user)):
    """Get watchlist for the authenticated user."""
    data = get_user_data(user["user_id"], "watchlist")
    return data or []


@router.post("/user/watchlist")
def user_save_watchlist(
    symbols: str = Query(..., description="Comma-separated symbols", max_length=2000),
    user: dict = Depends(get_current_user),
):
    """Save watchlist for the authenticated user."""
    sym_list = [s.strip().upper() for s in symbols.split(",") if s.strip()]
    ok = set_user_data(user["user_id"], "watchlist", sym_list)
    return {"status": "saved" if ok else "error", "symbols": sym_list}


@router.get("/user/config")
def user_config(user: dict = Depends(get_current_user)):
    """Get notification config for the authenticated user."""
    data = get_user_data(user["user_id"], "notification_config")
    return data or {}


@router.post("/user/config")
def user_save_config(
    sms_to: str = Query(default="", max_length=32),
    sms_method: str = Query(default="email_gateway", max_length=40),
    sms_carrier: str = Query(default="", max_length=40),
    sms_consent: bool = Query(default=False),
    auto_alerts_enabled: bool = Query(default=False),
    min_confidence: float = Query(default=0.6, ge=0, le=1, allow_inf_nan=False),
    user: dict = Depends(get_current_user),
):
    """Save notification config for the authenticated user."""
    config = {
        "sms_to": sms_to,
        "sms_method": sms_method,
        "sms_carrier": sms_carrier,
        "sms_consent": sms_consent,
        "auto_alerts_enabled": auto_alerts_enabled,
        "min_confidence": min_confidence,
    }
    ok = set_user_data(user["user_id"], "notification_config", config)
    return {"status": "saved" if ok else "error"}


# --- Signal Leaderboard Endpoints (public) ---

from src.scanner.leaderboard import compute_leaderboard


@router.get("/leaderboard")
def leaderboard():
    """Get signal accuracy leaderboard (public, no auth required)."""
    cache_key = "leaderboard_stats"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < 120:
        return cached[1]

    result = compute_leaderboard()
    _scan_cache[cache_key] = (time.time(), result)
    return result


# --- News Sentiment Endpoints ---

from src.scanner.news_sentiment import fetch_news, get_symbol_sentiment, get_market_sentiment


@router.get("/news/feed")
def news_feed():
    """Get latest news with sentiment scoring."""
    cache_key = "news_feed"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < 300:
        return cached[1]

    symbols = get_default_universe()
    articles = fetch_news(symbols)
    market = get_market_sentiment(articles)
    result = {"market_sentiment": market, "articles": articles[:50]}
    return _keep(cache_key, result, 300, ok=bool(articles))     # no articles is a failed fetch, not "neutral 0 0 0"


@router.get("/news/{symbol}")
def news_symbol(symbol: str):
    """Get news sentiment for a specific symbol."""
    sym = symbol.upper()
    # (tagged with the default list only, a symbol outside it always read "0 articles, neutral")
    articles = fetch_news([*get_default_universe(), sym])
    return get_symbol_sentiment(sym, articles)


# --- Sector Flow Endpoints ---

from src.scanner.sector_flow import compute_sector_flow


@router.get("/sectors/flow")
def sector_flow():
    """Get sector rotation dashboard with aggregated flow data."""
    cache_key = "sector_flow"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < 300:
        return cached[1]

    symbols = get_default_universe()

    dp_results = []
    dp_cached = _scan_cache.get("dp_scan_20_20")
    if dp_cached and time.time() - dp_cached[0] < 600:
        dp_results = dp_cached[1]

    of_results = []
    of_cached = _scan_cache.get("of_scan_20")
    if of_cached and time.time() - of_cached[0] < 600:
        of_results = of_cached[1]

    mom_results = []
    mom_cached = _scan_cache.get("scan_20_5.0_500.0_500000")
    if mom_cached and time.time() - mom_cached[0] < 300:
        mom_results = mom_cached[1]

    result = compute_sector_flow(dp_results, of_results, mom_results)
    # With none of the three scans in memory this is 13 rows of zeros reading
    # "neutral"; kept five minutes, it outlived the scans arriving seconds later.
    return _keep(cache_key, result, 300, ok=bool(dp_results or of_results or mom_results))


# --- Correlation Alerts Endpoints ---

from src.scanner.correlation_alerts import scan_pairs, analyze_pair


@router.get("/correlation/scan")
def correlation_scan(
    days: int = Query(default=60, ge=20, le=200),
):
    """Scan predefined pairs for correlation divergences."""
    cache_key = f"corr_scan_{days}"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < 300:
        return cached[1]

    return _keep(cache_key, scan_pairs(days=days), 300)


@router.get("/correlation/{sym_a}/{sym_b}")
def correlation_pair(
    sym_a: str,
    sym_b: str,
    days: int = Query(default=60, ge=20, le=200),
):
    """Analyze correlation between two specific symbols."""
    result = analyze_pair(sym_a.upper(), sym_b.upper(), days=days)
    if result is None:
        return {"pair": [sym_a.upper(), sym_b.upper()], "error": "Insufficient data"}
    return result


# --- Market Regime Endpoints ---

from src.scanner.market_regime import detect_regime


@router.get("/market/regime")
def market_regime():
    """Detect current market regime (trending, choppy, volatile, etc.)."""
    cache_key = "market_regime"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < 300:
        return cached[1]

    result = detect_regime()
    # "unknown" is what it answers when SPY could not be read: all zeros, shown as "UNKNOWN, SPY: $0"
    return _keep(cache_key, result, 300, ok=_has_data(result) and result.get("regime") != "unknown")


# --- Index outlook ---

_OUTLOOK_TTL = 600      # the daily bars behind it are kept 15 minutes
_OUTLOOK_PAGE_HOLDS = 600      # the web page shows a whole answer this long before it asks again (use-index-outlook.ts)


@router.get("/market/outlook")
def market_outlook():
    """Where the S&P 500, the Nasdaq 100 and the Russell 2000 stand, from the
    daily bars of the ETF that tracks each (src/scanner/index_outlook.py):
    the 200-day, 55-day and 20-week averages and when the close last crossed
    each, the chart pattern in play with its confirming level and target,
    RSI against price, and the nearest levels each side of the close. The
    patterns, lines and levels are the chart page's own analysis, on its
    default view. An index that cannot be read says so; the others answer."""
    from src.scanner import index_outlook
    cache_key = "market_outlook"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < _OUTLOOK_TTL:
        return cached[1]

    def analyse(bars):
        shown = _since(bars, index_outlook.ANALYSIS_DAYS)     # the bars the chart page analyses by default
        if len(shown) < ANALYSIS_MIN_BARS:
            return None
        return _compute_technical_analysis(shown).model_dump()

    # the age a card states for a price so far is the oldest it can be on the reader's screen
    result = index_outlook.build(
        lambda symbol: client.get_bars(symbol, days=index_outlook.HISTORY_DAYS), analyse,
        kept_minutes=(_OUTLOOK_TTL + _OUTLOOK_PAGE_HOLDS) / 60)
    # one index missing is tried again soon, like an answer with nothing in it
    return _keep(cache_key, result, _OUTLOOK_TTL, ok=all(card.get("ok") for card in result["indexes"]))


# --- How large the next day is likely to be ---

_VIX_TTL = 300              # the files behind it change twice an evening
_VIX_STOCK_TTL = 1800       # a stock's card changes once a day


@router.get("/market/breadth-thrust")
def market_breadth_thrust():
    """The breadth thrust: the share of the New York Stock Exchange's issues
    that rose, averaged over about ten sessions, whether it went from under 40%
    to over 61.5% within ten of them or still can, and what followed the 14
    times it did (src/scanner/breadth_thrust.py, counted once after each close)."""
    from src.scanner import breadth_thrust
    return breadth_thrust.view()


@router.get("/market/vix")
def market_vix():
    """How large the S&P's next day is likely to be, never which way: the VIX
    with the typical day after evenings in each of its zones, and the range the
    one-day VIX expects of the next session with its record
    (src/scanner/vix_range.py, from Cboe's daily files)."""
    from src.scanner import vix_range
    cache_key = "market_vix"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < _VIX_TTL:
        return cached[1]
    result = vix_range.view()
    return _keep(cache_key, result, _VIX_TTL, ok=result["ok"])


@router.get("/market/vix/{symbol}")
def market_vix_stock(symbol: str):
    """Whether the VIX, or the stock's own last 20 days, says anything about
    the size of this stock's next day, and how large that day typically was."""
    from src.scanner import vix_range
    symbol = symbol.strip().upper()
    if not vix_range.is_us_ticker(symbol):
        return vix_range.stock_view(symbol)         # its own note; nothing is read and nothing kept
    cache_key = f"market_vix_{symbol}"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < _VIX_STOCK_TTL:
        return cached[1]
    result = vix_range.stock_view(symbol)
    return _keep(cache_key, result, _VIX_STOCK_TTL, ok=result["ok"])


_NEXT_GREEN_TTL = 60            # before the open the stocks' prices move


@router.get("/next-green")
def next_green_day(symbol: str = Query(default="CLSK", max_length=15)):
    """When a stock is likely to close green next, and up 5% and 10%: the
    chances for the session ahead and by each one after it, with the record of
    what was said before and what came (src/scanner/next_green_record.py)."""
    from src.scanner import next_green_record, vix_range
    symbol = symbol.strip().upper()
    if not vix_range.is_us_ticker(symbol):
        return next_green_record.view(symbol)       # its own note; nothing is read for it and nothing kept
    cache_key = f"next_green_{symbol}"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < _NEXT_GREEN_TTL:
        return cached[1]
    result = next_green_record.view(symbol)
    return _keep(cache_key, result, _NEXT_GREEN_TTL, ok=result["ok"])


_AVERAGE_LINE_TTL = 600         # it changes once a day


@router.get("/average-line")
def average_line_route(symbol: str = Query(default="CLSK", max_length=15)):
    """Whether a stock is under its 20-day average, and what came a month
    after it closed under it before (src/scanner/average_line.py)."""
    from src.scanner import average_line, vix_range
    symbol = symbol.strip().upper()
    if not vix_range.is_us_ticker(symbol):
        return average_line.view(symbol)            # its own note; nothing is read for it and nothing kept
    cache_key = f"average_line_{symbol}"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < _AVERAGE_LINE_TTL:
        return cached[1]
    result = average_line.view(symbol)
    return _keep(cache_key, result, _AVERAGE_LINE_TTL, ok=result["ok"])


# --- Paper Trading Endpoints ---

from src.trading.paper import (
    get_positions, get_account_info, place_order, close_position,
    get_orders, cancel_order,
)


def _broker_read(read, *args, **kwargs):
    """What the broker answers, or HTTP 502 when it cannot be read. These
    endpoints answered 200 with an empty list or {} then, and the Trading
    page showed "No open positions." over tiles reading "$NaN"."""
    try:
        return read(*args, strict=True, **kwargs)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=502, detail="The paper account could not be read just now. Try again.")


@router.get("/trading/account")
def trading_account():
    """Get paper trading account info."""
    return _broker_read(get_account_info)


@router.get("/trading/positions")
def trading_positions():
    """Get all open positions."""
    return _broker_read(get_positions)


@router.get("/trading/orders")
def trading_orders(status: str = Query(default="open", pattern="^(open|closed|all)$")):
    """Get recent orders: open, closed or all."""
    return _broker_read(get_orders, status=status)


def _order_result(result: dict) -> dict:
    """A hand order that was not carried out is an HTTP error, so the page
    that sent it can tell: 400 when the request itself was wrong, 502 when
    Alpaca refused it or could not be reached. These used to answer 200."""
    if isinstance(result, dict) and "error" in result:
        raise HTTPException(status_code=400 if result.get("invalid") else 502,
                            detail=str(result["error"])[:300])
    return result


class OrderRequest(PydanticBaseModel):
    symbol: str = Field(max_length=15)
    qty: float
    side: str = Field(max_length=10)
    order_type: str = Field(default="market", max_length=20)
    limit_price: float | None = None
    stop_price: float | None = None
    time_in_force: str = Field(default="day", max_length=10)


@router.post("/trading/order")
def trading_place_order(req: OrderRequest):
    """Place a paper trade order."""
    return _order_result(place_order(
        symbol=req.symbol,
        qty=req.qty,
        side=req.side,
        order_type=req.order_type,
        limit_price=req.limit_price,
        stop_price=req.stop_price,
        time_in_force=req.time_in_force,
    ))


@router.post("/trading/close/{symbol}")
def trading_close_position(symbol: str):
    """Close an open position."""
    return _order_result(close_position(symbol))


@router.post("/trading/cancel/{order_id}")
def trading_cancel_order(order_id: str):
    """Cancel an open order."""
    return _order_result(cancel_order(order_id))


# --- Auto-trader (paper) ---
# The master switch is the AUTO_TRADE_ENABLED setting. These endpoints can
# only pause and resume; resume has no effect while the master switch is off.

@router.get("/trading/auto/status")
def trading_auto_status():
    """Auto-trader mode, limits, and today's trades and skipped setups."""
    from src.trading import auto_trader
    return auto_trader.status()


@router.get("/trading/auto/history")
def trading_auto_history(days: int = Query(default=30, ge=1, le=90)):
    """Every paper trade the auto-trader made in the last `days` days, rebuilt
    from the broker's order history: entry, exit, how it ended, profit or
    loss, and totals by day and by setup. Orders placed by hand are ignored."""
    from src.trading import trade_history
    return trade_history.history(days)


@router.post("/trading/auto/pause")
def trading_auto_pause():
    """Kill switch: stop new entries. Open to anyone, because it can only
    make the bot safer. Open positions are still closed at the end-of-day
    flatten time."""
    from fastapi import HTTPException
    from src.trading import auto_trader
    durable = auto_trader.set_paused(True)
    if not durable and auto_trader.has_persistent_store():
        # Paused in this process, but a restart would lose it. Say so.
        raise HTTPException(
            status_code=503,
            detail="Paused for now, but the pause could not be saved; it would "
                   "be lost on a restart. Try again.",
        )
    return auto_trader.status()


@router.post("/trading/auto/resume")
def trading_auto_resume(x_resume_key: str = Header(default="")):
    """Clear the pause. Needs the server-side resume key in the X-Resume-Key
    header. Never enables trading if the master switch is off."""
    from fastapi import HTTPException
    from src.trading import auto_trader
    allowed, why = auto_trader.can_resume(x_resume_key)
    if not allowed:
        raise HTTPException(status_code=403, detail=why)
    if not auto_trader.set_paused(False) and auto_trader.has_persistent_store():
        raise HTTPException(status_code=503, detail="Could not save the change. Try again.")
    return auto_trader.status()


# --- Custom Screener Endpoints ---

from src.scanner.custom_screener import run_custom_scan, get_available_filters


@router.get("/screener/filters")
def screener_filters():
    """Get available filter options for custom screener."""
    return get_available_filters()


@router.get("/screener/scan")
def screener_scan(
    min_price: float = Query(default=5, allow_inf_nan=False),
    max_price: float = Query(default=10_000, allow_inf_nan=False),
    min_volume: int = Query(default=500_000),
    min_score: float = Query(default=0, allow_inf_nan=False),
    min_rs: float = Query(default=0, allow_inf_nan=False),
    setup_types: str = Query(default="", max_length=300),
    require_ema: bool = Query(default=False),
    min_change: float = Query(default=-999, allow_inf_nan=False),
    max_change: float = Query(default=999, allow_inf_nan=False),
    top_n: int = Query(default=50, ge=1, le=200),
):
    """Run a custom scan with user-defined criteria."""
    types_list = [s.strip() for s in setup_types.split(",") if s.strip()] if setup_types else None

    cache_key = f"custom_scan_{min_price}_{max_price}_{min_volume}_{min_score}_{min_rs}_{setup_types}_{require_ema}_{min_change}_{max_change}_{top_n}"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < _SCAN_CACHE_TTL:
        return cached[1]

    result = run_custom_scan(
        min_price=min_price,
        max_price=max_price,
        min_volume=min_volume,
        min_score=min_score,
        min_rs=min_rs,
        setup_types=types_list,
        require_ema_aligned=require_ema,
        min_change_pct=min_change if min_change > -999 else None,
        max_change_pct=max_change if max_change < 999 else None,
        top_n=top_n,
    )
    _scan_cache[cache_key] = (time.time(), result)
    return result


# --- Multi-Timeframe Endpoints ---

from src.scanner.multi_timeframe import analyze_multi_timeframe


@router.get("/multi-tf/{symbol}")
def multi_timeframe(symbol: str):
    """Analyze a symbol across weekly, daily, and hourly timeframes."""
    cache_key = f"multi_tf_{symbol}"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < _SCAN_CACHE_TTL:
        return cached[1]

    result = analyze_multi_timeframe(symbol.upper())
    # an answer with no data on any timeframe (an outage, or an unknown symbol) is only held briefly
    return _keep(cache_key, result, _SCAN_CACHE_TTL, ok=result.get("alignment") != "unknown")


# --- Share Signals + Community Feed Endpoints ---

from src.social import community as _community
from src.social.community import (
    MAX_COMMENT_CHARS, MAX_POST_CHARS,
    share_signal, get_shared_signal, get_recent_shares,
    create_post, get_feed, add_comment, like_post,
)


def _community_answer(result, what: str):
    """Pass a community function's answer on, or refuse with the right status.

    A like, a comment or a share that was not stored used to answer 200
    {"error": ...}: a caller that looks at the status took it as done. The
    status comes from the function's "code", never from the words of an
    error text; anything unrecognised is a 503 with a text of our own, so
    the store's error text is not sent out.
    """
    if not (isinstance(result, dict) and result.get("error")):
        return result
    from fastapi import HTTPException
    code = result.get("code")
    if code == _community.NOT_FOUND:
        raise HTTPException(status_code=404, detail="Post not found.")
    if code in (_community.TOO_LONG, _community.EMPTY):
        raise HTTPException(status_code=400, detail=str(result["error"]))
    raise HTTPException(status_code=503, detail=f"{what} could not be saved just now. Try again.")


@router.post("/share/signal")
def share_signal_endpoint(
    symbol: str = Query(..., max_length=15),
    action: str = Query(..., max_length=20),
    entry: float = Query(..., gt=0, le=1e7, allow_inf_nan=False),
    target: float = Query(..., gt=0, le=1e7, allow_inf_nan=False),
    stop_loss: float = Query(..., gt=0, le=1e7, allow_inf_nan=False),
    setup_type: str = Query(default="", max_length=60),
    confidence: float = Query(default=0.5, ge=0, le=1, allow_inf_nan=False),
    user: dict | None = Depends(optional_user),
):
    """Share a signal and get a shareable link."""
    signal_data = {
        "symbol": symbol.upper(),
        "action": action.upper(),
        "entry": entry,
        "target": target,
        "stop_loss": stop_loss,
        "setup_type": setup_type,
        "confidence": confidence,
    }
    user_id = user["user_id"] if user else ""
    user_name = user.get("email", "").split("@")[0] if user else ""
    return _community_answer(share_signal(signal_data, user_id, user_name), "The shared signal")


@router.get("/share/{share_id}")
def get_share(share_id: str):
    """Get a shared signal by ID."""
    from fastapi import HTTPException
    try:
        result = get_shared_signal(share_id)
    except _community.StoreUnavailable:
        # (an outage used to read "Signal not found or has been removed")
        raise HTTPException(status_code=503, detail="The shared signal could not be read just now. Try again.")
    if not result:
        # 404, which the page reads as "not found or removed"; it was 200 {"error": ...}
        raise HTTPException(status_code=404, detail="Signal not found.")
    return result


@router.get("/share/recent/list")
def recent_shares(limit: int = Query(default=20, ge=1, le=100)):
    """Get recently shared signals."""
    return get_recent_shares(limit=limit)


class PostRequest(PydanticBaseModel):
    content: str = Field(max_length=5000)
    symbol: str = Field(default="", max_length=15)
    trade_data: dict | None = None


@router.post("/community/post")
def community_post(req: PostRequest, user: dict = Depends(get_current_user)):
    """Create a community feed post."""
    from fastapi import HTTPException
    # judged by its length here, not by the wording of an error text further down
    if len(req.content) > MAX_POST_CHARS:
        raise HTTPException(status_code=400, detail=f"Post too long (max {MAX_POST_CHARS} characters)")
    if not req.content.strip():          # (the page blocks an empty post; the route stored one)
        raise HTTPException(status_code=400, detail="The post is empty.")
    result = create_post(
        user_id=user["user_id"],
        user_name=user.get("email", "").split("@")[0],
        content=req.content,
        symbol=req.symbol,
        trade_data=req.trade_data,
    )
    # A post that was not stored used to answer 200 {"error": ...}. The page
    # looks at the status only, so it cleared the text as if it had posted:
    # the post was gone and the feed did not have it.
    if isinstance(result, dict) and result.get("error"):
        raise HTTPException(status_code=503, detail="The post could not be saved just now. Try again.")
    return result


@router.get("/community/feed")
def community_feed(
    limit: int = Query(default=50, ge=1, le=200),
    symbol: str = Query(default="", max_length=15),
):
    """Get community feed posts."""
    return get_feed(limit=limit, symbol=symbol)


class CommentRequest(PydanticBaseModel):
    content: str = Field(max_length=2000)


@router.post("/community/post/{post_id}/comment")
def community_comment(
    post_id: str,
    req: CommentRequest,
    user: dict = Depends(get_current_user),
):
    """Add a comment to a post."""
    from fastapi import HTTPException
    if len(req.content) > MAX_COMMENT_CHARS:
        raise HTTPException(status_code=400, detail=f"Comment too long (max {MAX_COMMENT_CHARS} characters)")
    if not req.content.strip():
        raise HTTPException(status_code=400, detail="The comment is empty.")
    return _community_answer(add_comment(
        post_id=post_id,
        user_id=user["user_id"],
        user_name=user.get("email", "").split("@")[0],
        content=req.content,
    ), "The comment")


@router.post("/community/post/{post_id}/like")
def community_like(post_id: str):
    """Like a post."""
    return _community_answer(like_post(post_id), "The like")


# --- Options Strategy Builder Endpoints ---

from src.trading.options_strategies import build_strategy, list_strategies


@router.get("/options/strategies")
def options_strategy_list():
    """List available options strategies."""
    return list_strategies()


@router.get("/options/strategy/{strategy_key}")
def options_strategy_build(
    strategy_key: str,
    stock_price: float = Query(..., ge=0.01, le=1e7, description="Current stock price", allow_inf_nan=False),
    days: int = Query(default=45, ge=1, le=1100, description="Days to expiration"),
    volatility: float = Query(default=40, ge=1, le=500, description="Percent a year", allow_inf_nan=False),
):
    """What an options strategy makes or loses at expiration, with estimated premiums."""
    return build_strategy(strategy_key, stock_price, days, volatility)


# --- Advanced Signal Scanners (1-4, 14-18, 20) ---

from src.scanner.advanced_signals import (
    get_vix_adjustment, scan_gaps, scan_unusual_volume, scan_short_squeeze,
    scan_bollinger_squeeze, scan_macd_divergence, scan_ema_crosses,
    analyze_gap_fill, calculate_pivots, scan_atr_ranking,
    scan_extended_hours_movers,
)


@router.get("/signals/vix")
def vix_status():
    """Get VIX level and confidence adjustment."""
    return get_vix_adjustment()


@router.get("/signals/gaps")
def gap_scanner(min_gap: float = Query(default=2.0, allow_inf_nan=False)):
    """Scan for premarket/afterhours gaps."""
    return scan_gaps(min_gap_pct=min_gap)


@router.get("/signals/extended-hours")
def extended_hours_movers(
    session: str = Query(default="auto", pattern="^(auto|premarket|afterhours)$"),
    min_move: float = Query(default=1.0, allow_inf_nan=False),
):
    """Live premarket / after-hours movers vs prior regular session close."""
    return scan_extended_hours_movers(session=session, min_move_pct=min_move)


@router.get("/signals/unusual-volume")
def unusual_volume(min_ratio: float = Query(default=3.0, allow_inf_nan=False)):
    """Flag stocks with unusually high volume."""
    return scan_unusual_volume(min_ratio=min_ratio)


@router.get("/signals/short-squeeze")
def short_squeeze():
    """Scan for short squeeze candidates."""
    return scan_short_squeeze()


@router.get("/signals/bollinger-squeeze")
def bollinger_squeeze():
    """Detect Bollinger Band squeezes."""
    return scan_bollinger_squeeze()


@router.get("/signals/macd-divergence")
def macd_divergence():
    """Scan for MACD divergences."""
    return scan_macd_divergence()


@router.get("/signals/ema-crosses")
def ema_crosses():
    """Detect golden/death crosses (50/200 EMA)."""
    return scan_ema_crosses()


@router.get("/signals/gap-fill/{symbol}")
def gap_fill(symbol: str):
    """Calculate gap fill probability for a symbol."""
    return analyze_gap_fill(symbol.upper())


@router.get("/signals/pivots/{symbol}")
def pivot_points(symbol: str):
    """Calculate pivot points for a symbol."""
    return calculate_pivots(symbol.upper())


@router.get("/signals/atr-ranking")
def atr_ranking():
    """Rank stocks by ATR volatility."""
    return scan_atr_ranking()


# --- Market Data Features (5-8, 11-13) ---

from src.scanner.market_data import (
    get_insider_aggregation, get_ipo_calendar, get_dividend_calendar,
    get_stock_splits, calculate_fibonacci, calculate_volume_profile,
    calculate_ichimoku,
)


@router.get("/market/insiders")
def insider_aggregation():
    """Get aggregated insider buying across sectors."""
    return get_insider_aggregation()


@router.get("/market/ipos")
def ipo_calendar():
    """Get upcoming and recent IPOs."""
    return get_ipo_calendar()


@router.get("/market/dividends")
def dividend_calendar():
    """Get upcoming dividend dates."""
    return get_dividend_calendar()


@router.get("/market/splits")
def stock_splits():
    """Get upcoming and recent stock splits."""
    return get_stock_splits()


@router.get("/analysis/fibonacci/{symbol}")
def fibonacci(symbol: str, days: int = Query(default=60)):
    """Calculate Fibonacci retracement levels."""
    return calculate_fibonacci(symbol.upper(), days=days)


@router.get("/analysis/volume-profile/{symbol}")
def volume_profile(symbol: str):
    """Calculate price-by-volume profile."""
    return calculate_volume_profile(symbol.upper())


@router.get("/analysis/ichimoku/{symbol}")
def ichimoku(symbol: str):
    """Calculate Ichimoku cloud components."""
    return calculate_ichimoku(symbol.upper())


# --- Portfolio Analytics (21-30) ---

from src.trading.portfolio_analytics import get_portfolio_analytics


@router.get("/portfolio/analytics")
def portfolio_analytics():
    """Get comprehensive portfolio analytics (heat map, drawdown, Sharpe, beta, etc.)."""
    cache_key = "portfolio_analytics"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < 60:
        return cached[1]

    result = get_portfolio_analytics()
    _scan_cache[cache_key] = (time.time(), result)
    return result


# --- Market Breadth, Economic Calendar, Crypto F&G (19, 61, 62, 70) ---

from src.scanner.market_breadth import (
    compute_market_breadth, get_relative_volume_profile,
    get_economic_calendar, get_crypto_fear_greed,
)


@router.get("/market/breadth")
def market_breadth():
    """Get market breadth indicators (advance/decline, % above SMAs)."""
    cache_key = "market_breadth"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < _CACHE_TTL_MED:
        return cached[1]
    return _keep(cache_key, compute_market_breadth(), _CACHE_TTL_MED)


@router.get("/market/economic-calendar")
def economic_calendar():
    """Get upcoming economic events."""
    return get_economic_calendar()


@router.get("/market/crypto-fear-greed")
def crypto_fear_greed():
    """Get crypto fear and greed index."""
    return get_crypto_fear_greed()


@router.get("/analysis/relative-volume/{symbol}")
def relative_volume(symbol: str):
    """Get hourly volume profile for a symbol."""
    return get_relative_volume_profile(symbol.upper())


# --- Notification Channels (41-50) ---

from src.notifications.channels import (
    send_telegram, send_discord, generate_morning_briefing,
    generate_eod_report, evaluate_custom_rules, check_cooldown,
)


@router.get("/notifications/briefing")
def morning_briefing():
    """Generate morning market briefing."""
    from src.scanner.market_regime import detect_regime
    from src.scanner.news_sentiment import fetch_news

    symbols = get_default_universe()
    mom_cached = _scan_cache.get("scan_20_5.0_500.0_500000")
    scan_results = mom_cached[1] if mom_cached else []
    regime = detect_regime()
    news = fetch_news(symbols)

    return {"briefing": generate_morning_briefing(scan_results, regime, news)}


@router.get("/notifications/eod-report")
def eod_report():
    """Generate end-of-day report."""
    from src.trading.paper import get_positions
    mom_cached = _scan_cache.get("scan_20_5.0_500.0_500000")
    scan_results = mom_cached[1] if mom_cached else []
    alerts = get_alert_history(limit=50)
    positions = get_positions()

    return {"report": generate_eod_report(scan_results, alerts, positions)}


@router.post("/notifications/test-telegram")
def test_telegram(
    bot_token: str = Query(..., max_length=200),
    chat_id: str = Query(..., max_length=64),
    message: str = Query(default="Test from MSE", max_length=1000),
    x_settings_key: str | None = Header(default=None),
):
    """Test any Telegram bot (legacy; the Notifications page uses
    /notifications/telegram/test). Needs the settings key."""
    _require_settings_key(x_settings_key)
    ok = send_telegram(bot_token, chat_id, message)
    return {"status": "sent" if ok else "error"}


_telegram_test_at = 0.0
_TELEGRAM_TEST_EVERY = 60  # seconds; the endpoint is public, so it must not become a way to flood the chat
_telegram_test_lock = threading.Lock()


@router.get("/notifications/telegram/status")
def telegram_status():
    """Whether the Telegram bot is set up (TELEGRAM_BOT_TOKEN and
    TELEGRAM_CHAT_ID in the environment), how the last send went, and how
    many failed alerts are waiting to be retried. Returns neither the token
    nor the chat id."""
    from src.notifications import telegram
    from src.notifications.dispatcher import telegram_pending
    return {**telegram.status(), "pending_retry": telegram_pending()}


@router.post("/notifications/telegram/test")
def telegram_test():
    """Send one fixed test message to the configured Telegram chat. At most
    one a minute. Takes no parameters: the message text and the destination
    cannot be chosen by the caller."""
    from src.notifications import telegram
    global _telegram_test_at
    if not telegram.configured():
        return {"status": "not_configured",
                "message": "Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID on the server first."}
    # Sync routes run on a thread pool, so the check and the claim must be atomic.
    with _telegram_test_lock:
        wait = _TELEGRAM_TEST_EVERY - (time.time() - _telegram_test_at)
        if wait > 0:
            return {"status": "wait", "message": f"Try again in {int(wait) + 1} seconds."}
        _telegram_test_at = time.time()
    ok = telegram.send_text("MSE test: Telegram alerts are connected.")
    state = telegram.status()
    return {"status": "sent" if ok else "error",
            "message": "Test message sent." if ok else (state["last_error"] or "Send failed.")}


@router.post("/notifications/test-discord")
def test_discord(
    webhook_url: str = Query(..., max_length=2000),
    message: str = Query(default="Test from MSE", max_length=1000),
    x_settings_key: str | None = Header(default=None),
):
    """Test Discord webhook. Needs the settings key."""
    _require_settings_key(x_settings_key)
    ok = send_discord(webhook_url, message)
    return {"status": "sent" if ok else "error"}


@router.get("/notifications/cooldown/{symbol}")
def alert_cooldown(symbol: str, minutes: int = Query(default=60)):
    """Check if a symbol is in alert cooldown."""
    ok = check_cooldown(symbol.upper(), minutes)
    return {"symbol": symbol.upper(), "can_alert": ok}


# --- RSS Feed of Signals (#98) ---

@router.get("/feed/signals.rss")
def signals_rss():
    """RSS feed of recent signals."""
    from fastapi.responses import Response

    mom_cached = _scan_cache.get("scan_20_5.0_500.0_500000")
    results = mom_cached[1][:10] if mom_cached else []

    items = ""
    for r in results:
        sym = r.symbol if hasattr(r, 'symbol') else r.get('symbol', '')
        score = r.score if hasattr(r, 'score') else r.get('score', 0)
        price = r.price if hasattr(r, 'price') else r.get('price', 0)
        items += f"""<item>
      <title>{sym} - Score {score:.0f}</title>
      <description>{sym} at ${price:.2f}, momentum score {score:.0f}</description>
      <link>https://momentum-signal-engine.vercel.app/chart/{sym}</link>
    </item>\n"""

    rss = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>MSE Signal Feed</title>
    <description>Momentum Signal Engine - Latest Signals</description>
    <link>https://momentum-signal-engine.vercel.app</link>
    {items}
  </channel>
</rss>"""

    return Response(content=rss, media_type="application/rss+xml")


# --- iCal Feed of Earnings (#99) ---

@router.get("/feed/earnings.ics")
def earnings_ical():
    """iCal feed of upcoming earnings dates."""
    from fastapi.responses import Response

    earn_cached = _scan_cache.get("earnings_whisper_14_0")
    events = earn_cached[1][:20] if earn_cached else []

    cal_events = ""
    for e in events:
        sym = e.symbol if hasattr(e, 'symbol') else e.get('symbol', '')
        date = e.earnings_date if hasattr(e, 'earnings_date') else e.get('earnings_date', '')
        date_str = date.strftime("%Y%m%d") if hasattr(date, 'strftime') else str(date)[:10].replace("-", "")
        cal_events += f"""BEGIN:VEVENT
DTSTART;VALUE=DATE:{date_str}
SUMMARY:{sym} Earnings
DESCRIPTION:Earnings report for {sym}
END:VEVENT
"""

    ical = f"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//MSE//Earnings Calendar//EN
{cal_events}END:VCALENDAR"""

    return Response(content=ical, media_type="text/calendar")


# --- Order Tools (57-59) ---

from src.trading.order_tools import (
    get_dca_schedules, add_dca_schedule, remove_dca_schedule,
    get_trailing_stops, add_trailing_stop, check_trailing_stops,
    build_bracket_order,
)


@router.get("/trading/dca")
def dca_list():
    """Get DCA schedules."""
    return get_dca_schedules()


@router.post("/trading/dca")
def dca_add(
    symbol: str = Query(..., max_length=15),
    amount: float = Query(..., gt=0, le=1e7, allow_inf_nan=False),
    frequency: str = Query(default="weekly", max_length=20),
):
    """Add a DCA schedule."""
    try:
        return add_dca_schedule(symbol, amount, frequency)
    except Exception:
        raise HTTPException(status_code=503, detail="The schedules could not be read or saved. Nothing was changed; try again.")


@router.delete("/trading/dca/{schedule_id}")
def dca_remove(schedule_id: str):
    """Remove a DCA schedule."""
    ok = remove_dca_schedule(schedule_id)
    return {"status": "removed" if ok else "error"}


@router.get("/trading/trailing-stops")
def trailing_stops_list():
    """Get all trailing stops."""
    return get_trailing_stops()


@router.post("/trading/trailing-stop")
def trailing_stop_add(
    symbol: str = Query(..., max_length=15),
    trail_pct: float = Query(..., gt=0, le=90, allow_inf_nan=False),
    entry_price: float = Query(..., gt=0, le=1e7, allow_inf_nan=False),
):
    """Add a trailing stop."""
    try:
        return add_trailing_stop(symbol, trail_pct, entry_price)
    except Exception:
        raise HTTPException(status_code=503, detail="The stops could not be read or saved. Nothing was changed; try again.")


@router.post("/trading/trailing-stops/check")
def trailing_stops_check():
    """Check all trailing stops against current prices."""
    return check_trailing_stops()


@router.post("/trading/bracket-order")
def bracket_order(
    symbol: str = Query(..., max_length=15),
    qty: float = Query(..., gt=0, le=1e9, allow_inf_nan=False),
    entry: float = Query(..., gt=0, le=1e7, allow_inf_nan=False),
    stop_loss: float = Query(..., gt=0, le=1e7, allow_inf_nan=False),
    take_profit: float = Query(..., gt=0, le=1e7, allow_inf_nan=False),
):
    """Submit a bracket order (entry + stop + target)."""
    return _order_result(build_bracket_order(symbol, qty, entry, stop_loss, take_profit))


# --- Comparison & Global Markets (55, 63-64, 69) ---

from src.scanner.comparison import (
    compare_stocks, get_yield_curve, get_global_markets,
    get_usage_stats, track_usage,
)


@router.get("/compare")
def stock_compare(symbols: str = Query(..., description="Comma-separated symbols", max_length=2000)):
    """Compare stocks side by side."""
    sym_list = [s.strip().upper() for s in symbols.split(",") if s.strip()]
    return compare_stocks(sym_list)


@router.get("/market/yield-curve")
def yield_curve():
    """Get treasury yield curve data."""
    return get_yield_curve()


@router.get("/market/global")
def global_markets():
    """Get global market dashboard."""
    cache_key = "global_markets"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < _CACHE_TTL_MED:
        return cached[1]
    return _keep(cache_key, get_global_markets(), _CACHE_TTL_MED)


@router.get("/analytics/usage")
def usage_analytics():
    """Get usage analytics."""
    return get_usage_stats()


# --- TradingView Webhook Receiver (#95) ---

class WebhookPayload(PydanticBaseModel):
    symbol: str = Field(default="", max_length=15)
    action: str = Field(default="", max_length=20)
    price: float = Field(default=0, ge=0, le=1e7)
    message: str = Field(default="", max_length=500)


@router.post("/webhook/tradingview")
def tradingview_webhook(payload: WebhookPayload):
    """Receive alerts from TradingView webhooks."""
    from src.data.redis_store import log_alert

    log_alert({
        "symbol": payload.symbol.upper(),
        "action": payload.action.upper(),
        "entry": payload.price,
        "confidence": 0,
        "reason": f"TradingView: {payload.message}",
        "sms_sent": False,
        "webhook_sent": False,
        "source": "tradingview",
    })

    # Optionally dispatch through our alert system
    logger_name = logging.getLogger("mse.webhook")
    logger_name.info("TradingView webhook: %s %s @ %s", payload.action, payload.symbol, payload.price)

    return {"status": "received", "symbol": payload.symbol, "action": payload.action}


# --- Extra Data (9, 56, 60, 65-68, 75, 77) ---

from src.scanner.extra_data import (
    get_spac_overview, get_sector_rotation_signal, sector_rotation_is_complete, get_currency_strength,
    get_commodities, get_reit_analysis, get_bond_market,
    detect_anomalies, optimize_portfolio,
)


@router.get("/market/spacs")
def spac_tracker():
    """Get SPAC market overview."""
    return get_spac_overview()


@router.get("/market/sector-rotation")
def sector_rotation():
    """Get sector rotation signals."""
    cache_key = "sector_rotation"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < _CACHE_TTL_MED:
        return cached[1]
    result = get_sector_rotation_signal()
    # "Buy the strongest" of a list with sectors missing is not the ranking.
    return _keep(cache_key, result, _CACHE_TTL_MED, ok=sector_rotation_is_complete(result))


@router.get("/market/currencies")
def currency_strength():
    """Get currency strength via forex ETFs."""
    return get_currency_strength()


@router.get("/market/commodities")
def commodities():
    """Track major commodities via ETFs."""
    return get_commodities()


@router.get("/market/reits")
def reit_analysis():
    """Analyze REITs and REIT ETFs."""
    return get_reit_analysis()


@router.get("/market/bonds")
def bond_market():
    """Monitor bond market via ETFs."""
    return get_bond_market()


@router.get("/signals/anomalies")
def anomalies():
    """Detect price/volume anomalies across the universe."""
    return detect_anomalies()


@router.get("/portfolio/optimize")
def portfolio_optimize(symbols: str = Query(..., description="Comma-separated symbols", max_length=2000)):
    """Optimize portfolio weights (mean-variance)."""
    sym_list = [s.strip().upper() for s in symbols.split(",") if s.strip()]
    return optimize_portfolio(sym_list)


# --- Natural Language Screener (#72) ---

from src.scanner.nl_screener import parse_query


@router.get("/screener/nl")
def natural_language_screen(q: str = Query(..., description="Natural language query", max_length=300)):
    """Parse natural language into scan filters and run the scan."""
    parsed = parse_query(q)
    filters = parsed["parsed_filters"]

    # Run the scan with parsed filters
    from src.scanner.custom_screener import YearBarsUnavailable, run_custom_scan
    note = None
    try:
        results = _nl_scan(run_custom_scan, filters)
    except YearBarsUnavailable:
        # the near-high filter needs a year of bars; without them the honest
        # answer is no rows and why, not a 500 and not unfiltered rows
        results = []
        note = "The 52-week-high filter could not be applied just now (price history unavailable). Try again."

    return {
        "query": parsed["query"],
        "parsed": parsed["parsed_filters"],
        "description": parsed["description"],
        "results": results,
        **({"note": note} if note else {}),
    }


def _nl_scan(run_custom_scan, filters: dict):
    return run_custom_scan(
        min_price=filters.get("min_price", 5),
        max_price=filters.get("max_price", 10_000),
        min_volume=filters.get("min_volume", 500000),
        min_score=filters.get("min_score", 0),
        min_rs=filters.get("min_rs", 0),
        setup_types=[s.strip() for s in filters["setup_types"].split(",") if s.strip()] if filters.get("setup_types") else None,
        require_ema_aligned=filters.get("require_ema", False),
        top_n=filters.get("top_n", 20),
        near_high=bool(filters.get("near_high", False)),
    )


# --- Feedback Widget (#89) ---

from src.data.redis_store import _get_redis as get_redis_client
import json as json_module


class FeedbackRequest(PydanticBaseModel):
    type: str = Field(default="general", max_length=40)
    message: str = Field(default="", max_length=5000)
    page: str = Field(default="", max_length=300)
    rating: int = Field(default=0, ge=0, le=10)


@router.post("/feedback")
def submit_feedback(req: FeedbackRequest, user: dict | None = Depends(optional_user)):
    """Submit in-app feedback."""
    redis = get_redis_client()
    if not redis:
        return {"status": "error", "message": "Storage unavailable"}

    try:
        existing = redis.get("mse:feedback")
        feedback_list = json_module.loads(existing) if existing else []
        feedback_list.append({
            "type": req.type,
            "message": req.message,
            "page": req.page,
            "rating": req.rating,
            "user_id": user["user_id"] if user else "anonymous",
            "timestamp": datetime.now().isoformat(),
        })
        if len(feedback_list) > 500:
            feedback_list = feedback_list[-500:]
        redis.set("mse:feedback", json_module.dumps(feedback_list))
        return {"status": "submitted"}
    except Exception as e:
        return {"status": "error", "message": str(e)}


@router.get("/feedback")
def get_feedback():
    """Get all feedback (admin)."""
    redis = get_redis_client()
    if not redis:
        return []
    try:
        data = redis.get("mse:feedback")
        return json_module.loads(data) if data else []
    except Exception:
        return []


# --- Zapier/Make Integration (#100) ---

@router.post("/webhook/zapier")
def zapier_webhook(payload: WebhookPayload):
    """Generic webhook receiver for Zapier/Make integrations."""
    from src.data.redis_store import log_alert
    log_alert({
        "symbol": payload.symbol.upper(),
        "action": payload.action.upper(),
        "entry": payload.price,
        "confidence": 0,
        "reason": f"Zapier/Make: {payload.message}",
        "source": "zapier",
        "sms_sent": False,
        "webhook_sent": False,
    })
    return {"status": "received"}


# --- Tax Lot Optimizer (#27) ---

from src.trading.tax_lots import optimize_tax_lots


@router.get("/portfolio/tax-lots")
def tax_lots():
    """Analyze positions for tax-loss harvesting opportunities."""
    return optimize_tax_lots()


# --- Weekly Digest & Escalation (#44, #48) ---

from src.notifications.channels import (
    generate_weekly_digest, send_email_digest,
    check_escalation, get_social_sentiment_proxy,
)


@router.get("/notifications/weekly-digest")
def weekly_digest():
    """Generate weekly email digest."""
    mom_cached = _scan_cache.get("scan_20_5.0_500.0_500000")
    scan_results = mom_cached[1] if mom_cached else []

    lb_cached = _scan_cache.get("leaderboard_stats")
    leaderboard = lb_cached[1] if lb_cached else {}

    alerts = get_alert_history(limit=100)
    body = generate_weekly_digest(scan_results, leaderboard, len(alerts))
    return {"digest": body}


@router.post("/notifications/send-digest")
def send_digest(to_email: str = Query(..., max_length=254), x_settings_key: str | None = Header(default=None)):
    """Send weekly digest to an email address. Needs the settings key: it
    sends from the owner's email account."""
    _require_settings_key(x_settings_key)
    mom_cached = _scan_cache.get("scan_20_5.0_500.0_500000")
    scan_results = mom_cached[1] if mom_cached else []
    lb_cached = _scan_cache.get("leaderboard_stats")
    leaderboard = lb_cached[1] if lb_cached else {}
    alerts = get_alert_history(limit=100)

    body = generate_weekly_digest(scan_results, leaderboard, len(alerts))
    ok = send_email_digest(to_email, "MSE Weekly Digest", body)
    return {"status": "sent" if ok else "error"}


@router.get("/signals/escalation/{symbol}")
def signal_escalation(symbol: str, confidence: float = Query(..., ge=0, le=1, allow_inf_nan=False)):
    """Check if a signal has escalated (strengthened). This GET stores the
    confidence it is given, so the symbol must be ticker-shaped: any text
    used to get a stored key of its own, kept for good."""
    return check_escalation(_ticker_or_400(symbol), confidence)


# --- Social Sentiment (#60) ---

@router.get("/sentiment/{symbol}")
def social_sentiment(symbol: str):
    """Get social sentiment proxy for a symbol."""
    return get_social_sentiment_proxy(symbol.upper())


# --- Referral Program (#83) ---

from src.auth.referrals import get_referral_stats, record_referral


@router.get("/referral/stats")
def referral_stats(user: dict = Depends(get_current_user)):
    """Get referral stats for the authenticated user."""
    return get_referral_stats(user["user_id"])


@router.post("/referral/apply")
def apply_referral(code: str = Query(..., max_length=64)):
    """Apply a referral code during registration."""
    return {"applied": record_referral(code, ""), "code": code}


# --- Preset Screener + Analyzer + Multi-year Trends ---

from src.scanner.analyzer import analyze_symbol
from src.scanner.multi_year_trends import analyze_long_term
# Under its own name: imported as list_strategies it replaced the options
# builder's function of that name above, and /options/strategies listed the
# screener presets.
from src.scanner.preset_screener import list_strategies as list_preset_strategies, run_preset


@router.get("/screener/presets")
def screener_presets():
    """List available preset screener strategies."""
    return list_preset_strategies()


@router.get("/scanner/intraday-patterns")
def scanner_intraday_patterns():
    """Latest intraday-pattern detections (V-reversal, inverted-V,
    breakdown, breakout, gap recovery). Cached by the background scan loop, which
    runs every 5 min during US market hours."""
    from src.data.redis_store import load_intraday_latest
    return {"patterns": load_intraday_latest()}


@router.get("/scanner/cyclicals")
def scanner_cyclicals():
    """Stocks with regular, predictable oscillations — mean-reversion
    candidates. Scanned hourly over the last 7 days; results cached by
    the background refresh loop (1h cache). Each row carries a bias
    (BUY / SELL / HOLD) based on where the price currently sits within
    the recent range."""
    cached = _scan_cache.get("cyclicals")
    if cached:
        return {"cyclicals": cached[1], "generated_at": cached[0]}
    return {"cyclicals": [], "generated_at": None}


@router.get("/screener/preset/{strategy}")
def screener_preset_run(
    strategy: str,
    top_n: int = Query(default=25, ge=1, le=100),
):
    """Run a named preset screener over the default universe."""
    cache_key = f"preset_{strategy}_{top_n}"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < _SCAN_CACHE_TTL:
        return cached[1]
    result = run_preset(strategy, top_n=top_n)
    _scan_cache[cache_key] = (time.time(), result)
    return result


@router.get("/overnight-picks")
def overnight_picks_route():
    """Tonight's overnight picks: stocks up from the close to the open on
    clearly more of the last 100 nights than SPY, still doing it lately, with
    what was left out (earnings, ex-dividend) and how earlier picks did
    (src/scanner/overnight_picks.py). Sent to Telegram once a day, 35 minutes before the close (15:25)."""
    from src.scanner import overnight_picks
    return overnight_picks.tonight()


@router.get("/v-reversals")
def v_reversals_route(days: int = Query(default=30, ge=1, le=90)):
    """The V page (src/scanner/v_page.py): the latest session's intraday Vs,
    the daily V bottoms, and the record of each."""
    from src.scanner import v_page
    return v_page.view(days)


@router.get("/v-bottoms")
def v_bottoms_route():
    """Daily V bottoms (src/scanner/v_bottoms.py): the latest finished
    session's list, built after the close."""
    from src.scanner import v_bottoms
    return v_bottoms.view()


@router.get("/stock-alerts")
def stock_alerts_route():
    """CLSK's 5%/10% alerts (src/scanner/stock_alerts.py): what would be sent
    now and what was sent lately. Sends nothing."""
    from src.scanner import stock_alerts
    return stock_alerts.status()


@router.get("/filings")
def filings_route():
    """What the companies followed filed with the SEC over the last 90 days,
    in plain words, and what is halted now on any US exchange
    (src/notifications/event_alerts.py). Sends nothing."""
    from src.notifications import event_alerts
    return event_alerts.view()


@router.get("/morning-message")
def morning_message_route():
    """The Telegram message sent before the open, as it would read now, when
    the last one went and what holds the next one back
    (src/notifications/morning_message.py). Sends nothing."""
    from src.notifications import morning_message
    return morning_message.preview()


@router.get("/mining-earnings")
def mining_earnings_route():
    """What bitcoin mining earns per unit of work, over the last year, and the
    next difficulty change (src/scanner/mining_earnings.py). Information about
    the miners' business: it was tested and does not say where their stocks go."""
    from src.scanner import mining_earnings
    return mining_earnings.view()


@router.get("/btc-open")
def btc_open_route():
    """The crypto miners' opening gaps from bitcoin's move since the last
    close: before the open, each miner's estimated open and range; during the
    session, what bitcoin said at 9:30 against the actual open; and each
    estimate's record over the last 60 sessions (src/scanner/btc_open.py)."""
    from src.scanner import btc_open
    return btc_open.view()


@router.get("/whole-market")
def whole_market_route(
    sort: str = Query(default="typical", max_length=40),
    limit: int = Query(default=100, ge=1, le=500),
):
    """The weekly whole-market overnight scan: every liquid US stock whose
    nights from the close to the open held up over the last 100 and the last
    20, after costs, with how many beat SPY by 2 and 3 standard errors against
    how many would by chance. Sort by typical, t, up, recent, net100 or avg
    (src/scanner/whole_market.py). Starts a background build when the stored
    one is a week old; "retry" says to ask again in a minute."""
    from src.scanner import whole_market
    return whole_market.view(sort=sort, limit=limit)


@router.get("/overnight-screen")
def overnight_screen_route(
    sessions: int = Query(default=20),
    sort: str = Query(default="opened_higher", max_length=40),
    limit: int = Query(default=50, ge=1, le=200),
):
    """Which stocks keep opening above the prior close: over the last 10, 20,
    60 or 100 sessions, how often each opened higher, and gained at least
    0.5% overnight, its move overnight against its move during the day, and
    how often it rose overnight and fell by the close, with SPY as the
    yardstick; and its 5% days (closed 5%+ up or down, or swung 5%+ high to
    low). Sort by opened_higher, overnight_avg, half_net, up_half,
    night_minus_day, up_night_down_day, big_days, big_up or big_down
    (src/scanner/gap_stats.py)."""
    from src.scanner import gap_stats
    return gap_stats.overnight_screen(sessions=sessions, sort=sort, limit=limit)


@router.get("/gap-stats/{symbol}")
def gap_stats_route(symbol: str):
    """How often the stock opened above or below the prior close over the
    last 20, 60 and 250 sessions, the average gap, what the gaps did that day
    (held, kept part, filled), and today's gap against that history
    (src/scanner/gap_stats.py)."""
    from src.scanner import gap_stats
    return gap_stats.gap_stats(symbol)


@router.get("/buy-check-record")
def buy_check_record_route(days: int = Query(default=30, ge=1, le=35)):
    """The Buy now? check scored on every stock every 30 minutes: how many
    verdicts are kept and what came after each of BUY, AVOID and WAIT
    (src/scanner/buy_check_shadow.py)."""
    from src.scanner import buy_check_shadow
    return buy_check_shadow.summary(days=days)


@router.get("/buy-check/{symbol}")
def buy_check_route(symbol: str):
    """"Buy now?" for one stock: BUY, WAIT or AVOID from today's intraday
    setup, the daily trend, the tape and the live price, with the reasons, a
    trade plan for a BUY, and how such verdicts have done on the scorecard
    (src/scanner/buy_check.py). BUY and AVOID verdicts are logged there."""
    from src.scanner import buy_check
    return buy_check.check(symbol)


@router.get("/analyzer/{symbol}")
def analyzer(symbol: str):
    """Consolidated analyzer report for a single symbol."""
    cache_key = f"analyzer_{symbol.upper()}"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < _SCAN_CACHE_TTL:
        return cached[1]
    return _keep(cache_key, analyze_symbol(symbol), _SCAN_CACHE_TTL)


@router.get("/trends/{symbol}")
def multi_year_trends(symbol: str):
    """Multi-year trend analysis (returns, CAGR, drawdowns, regime)."""
    cache_key = f"trends_{symbol.upper()}"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < _CACHE_TTL_LONG:
        return cached[1]
    return _keep(cache_key, analyze_long_term(symbol), _CACHE_TTL_LONG)


# --- Portfolio paste parser (shared by /watchlist import and /holdings page) ---

from src.scanner.portfolio_parser import parse_portfolio_text


class PortfolioParseRequest(PydanticBaseModel):
    text: str = Field(max_length=50_000)


@router.post("/portfolio/parse")
def portfolio_parse(req: PortfolioParseRequest):
    """Parse pasted portfolio/watchlist text into (symbol, shares?) pairs."""
    holdings = parse_portfolio_text(req.text)
    return {"count": len(holdings), "holdings": holdings}


from src.scanner.portfolio_metrics import analyze_portfolio


MAX_ANALYZED_HOLDINGS = 200         # each holding costs data requests


class PortfolioAnalyzeRequest(PydanticBaseModel):
    holdings: list[dict]


@router.post("/portfolio/analyze")
def portfolio_analyze(req: PortfolioAnalyzeRequest):
    """Run portfolio-level metrics (sector weights, correlation, beta, DD).
    The first MAX_ANALYZED_HOLDINGS holdings with a symbol are analysed; the
    answer says how many were left out (a pasted page can yield hundreds of
    capitalised words, and each one costs data requests)."""
    usable = [h for h in req.holdings
              if isinstance(h, dict) and isinstance(h.get("symbol"), str) and _symbol_or_none(h["symbol"])]
    kept = usable[:MAX_ANALYZED_HOLDINGS]
    result = analyze_portfolio(kept)
    left_out = len(req.holdings) - len(kept)
    if left_out and isinstance(result, dict):
        result["holdings_left_out"] = left_out
    return result


# --- Instrument overview page ---

from src.scanner.instrument_fundamentals import get_fundamentals


@router.get("/instrument/{symbol}/fundamentals")
def instrument_fundamentals(symbol: str):
    """Return FMP-backed fundamentals bundle for the instrument page."""
    cache_key = f"instr_fund_{symbol.upper()}"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < _CACHE_TTL_LONG:
        return cached[1]
    result = get_fundamentals(symbol)
    _scan_cache[cache_key] = (time.time(), result)
    return result


from src.scanner.seasonality import analyze_seasonality


@router.get("/instrument/{symbol}/seasonality")
def instrument_seasonality(
    symbol: str,
    years: int = Query(default=10, ge=3, le=20),
):
    """Monthly seasonality stats for the instrument page."""
    cache_key = f"instr_seas_{symbol.upper()}_{years}"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < _CACHE_TTL_LONG:
        return cached[1]
    return _keep(cache_key, analyze_seasonality(symbol, years=years), _CACHE_TTL_LONG)


from src.scanner.instrument_indicators import get_indicator_series


@router.get("/instrument/{symbol}/indicators")
def instrument_indicators(symbol: str):
    """Indicator series (RSI, MACD, Bollinger) for Overbought-Oversold tab."""
    cache_key = f"instr_ind_{symbol.upper()}"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < _SCAN_CACHE_TTL:
        return cached[1]
    return _keep(cache_key, get_indicator_series(symbol), _SCAN_CACHE_TTL)


@router.get("/instrument/{symbol}/transcripts")
def instrument_transcripts_list(symbol: str):
    """List available quarterly earnings transcripts for a symbol."""
    sym = symbol.upper()
    cache_key = f"instr_tlist_{sym}"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < _CACHE_TTL_LONG:
        return cached[1]
    from src.data import fmp_client
    quarters = fmp_client.list_transcripts(sym)
    result = {"symbol": sym, "quarters": quarters}
    _scan_cache[cache_key] = (time.time(), result)
    return result


@router.get("/instrument/{symbol}/transcript/{year}/{quarter}")
def instrument_transcript_summary(symbol: str, year: int, quarter: int):
    """AI-summarized earnings call transcript for a given quarter."""
    # Each uncached call is a paid model request. A refusal is an {"error"}
    # answer, like every other failure of this endpoint: the web and phone
    # panels show that field (the phone app cannot be updated from here).
    sym = _symbol_or_none(symbol)
    if sym is None:
        return {"error": "Not a symbol."}
    if not (1990 <= year <= 2100 and 1 <= quarter <= 4):
        return {"error": "Not a fiscal quarter."}
    cache_key = f"instr_trans_{sym}_{year}_{quarter}"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < 7 * 24 * 60 * 60:
        return cached[1]
    from src.ai.transcript import summarize_transcript
    result = summarize_transcript(sym, quarter, year)
    if "error" not in result:
        _scan_cache[cache_key] = (time.time(), result)
    return result


@router.get("/instrument/{symbol}/events")
def instrument_events(symbol: str):
    """Earnings / dividends / splits for the instrument Overview panel."""
    sym = symbol.upper()
    cache_key = f"instr_events_{sym}"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < _CACHE_TTL_LONG:
        return cached[1]
    from src.data import fmp_client
    from datetime import datetime

    earnings = fmp_client.get_symbol_earnings(sym, limit=12) or []
    dividends = fmp_client.get_symbol_dividends(sym) or []
    splits = fmp_client.get_symbol_splits(sym) or []

    today = datetime.utcnow().strftime("%Y-%m-%d")
    upcoming = [e for e in earnings if (e.get("date") or "") >= today]
    past = [e for e in earnings if (e.get("date") or "") < today][:8]

    result = {
        "symbol": sym,
        "next_earnings": (
            {
                "date": upcoming[0].get("date", ""),
                "eps_estimated": upcoming[0].get("epsEstimated"),
                "revenue_estimated": upcoming[0].get("revenueEstimated"),
            }
            if upcoming else None
        ),
        "recent_earnings": [
            {
                "date": e.get("date", ""),
                "eps": e.get("eps"),
                "eps_estimated": e.get("epsEstimated"),
                "revenue": e.get("revenue"),
                "surprise_pct": _eps_surprise(e.get("eps"), e.get("epsEstimated")),
            }
            for e in past
        ],
        "recent_dividends": [
            {
                "date": d.get("date", "")[:10],
                "dividend": d.get("dividend"),
                "record_date": d.get("recordDate", "")[:10] if d.get("recordDate") else None,
                "payment_date": d.get("paymentDate", "")[:10] if d.get("paymentDate") else None,
            }
            for d in (dividends or [])[:6]
        ],
        "recent_splits": [
            {
                "date": s.get("date", "")[:10],
                "ratio": s.get("label"),
                "numerator": s.get("numerator"),
                "denominator": s.get("denominator"),
            }
            for s in (splits or [])[:4]
        ],
    }
    _scan_cache[cache_key] = (time.time(), result)
    return result


def _eps_surprise(actual, estimated) -> float | None:
    try:
        if actual is None or estimated is None or estimated == 0:
            return None
        return round((float(actual) - float(estimated)) / abs(float(estimated)) * 100, 1)
    except (TypeError, ValueError):
        return None


@router.get("/instrument/{symbol}/insider-trades")
def instrument_insider(symbol: str, limit: int = Query(default=30, ge=1, le=100)):
    """Insider transactions from FMP for the Insider tab."""
    sym = symbol.upper()
    cache_key = f"instr_insider_{sym}_{limit}"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < _CACHE_TTL_LONG:
        return cached[1]
    from src.data import fmp_client
    trades = fmp_client.get_insider_trades(sym, limit=limit)
    # Normalize shape
    rows = []
    for t in trades or []:
        rows.append({
            "filing_date": t.get("filingDate", "")[:10],
            "transaction_date": t.get("transactionDate", "")[:10],
            "reporter_name": t.get("reportingName") or t.get("typeOfOwner", ""),
            "reporter_title": t.get("typeOfOwner") or "",
            "transaction_type": t.get("transactionType") or "",
            "shares": t.get("securitiesTransacted", 0),
            "price": t.get("price", 0),
            "value": (t.get("securitiesTransacted", 0) or 0) * (t.get("price", 0) or 0),
            "acquired_disposed": t.get("acquistionOrDisposition", ""),
            "link": t.get("link", ""),
        })
    rows.sort(key=lambda r: r["filing_date"], reverse=True)
    result = {"symbol": sym, "count": len(rows), "trades": rows[:limit]}
    _scan_cache[cache_key] = (time.time(), result)
    return result


@router.get("/instrument/{symbol}/news")
def instrument_news(symbol: str, limit: int = Query(default=20, ge=1, le=50)):
    """Articles mentioning the symbol, sorted by sentiment strength."""
    sym = symbol.upper()
    cache_key = f"instr_news_{sym}_{limit}"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < _CACHE_TTL_MED:
        return cached[1]
    from src.scanner.news_sentiment import fetch_news
    articles = fetch_news([sym])
    filtered = [a for a in articles if sym in a.get("symbols", [])][:limit]
    result = {"symbol": sym, "count": len(filtered), "articles": filtered}
    # No article at all is every feed failing, not "nothing mentions it".
    return _keep(cache_key, result, _CACHE_TTL_MED, ok=bool(articles))


# --- Industry Rankings + Sector Map ---

from src.scanner.industry_rankings import (
    get_industry_ranking,
    list_known_industries,
)
from src.scanner.sector_map import get_sector_map


@router.get("/rankings/industries")
def rankings_industries():
    """List the industry slugs recognized by the rankings feature."""
    return list_known_industries()


@router.get("/rankings/industry/{industry_slug}")
def rankings_industry(industry_slug: str, limit: int = Query(default=30, ge=5, le=100)):
    """Ranked companies in an industry with Z/F/M scores."""
    return get_industry_ranking(industry_slug, limit=limit)


from src.scanner.cot import get_cot, list_contracts as cot_contracts


@router.get("/cot/contracts")
def cot_list():
    """Available COT contract codes + labels."""
    return cot_contracts()


@router.get("/cot/{contract_key}")
def cot_contract(contract_key: str, years: int = Query(default=3, ge=1, le=10)):
    """Weekly COT time series + snapshot for a futures contract."""
    return get_cot(contract_key, years=years)


@router.get("/sector-map")
def sector_map(days: int = Query(default=365, ge=90, le=1825)):
    """Sector ETF cumulative-return time series (for sector-rotation chart)."""
    cache_key = f"sector_map_{days}"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < _CACHE_TTL_LONG:
        return cached[1]
    return _keep(cache_key, get_sector_map(days=days), _CACHE_TTL_LONG)


# --- AI Agent ---

from src.ai.agent import list_topics, run_agent


@router.get("/agent/topics")
def agent_topics():
    """List available AI agent topics."""
    return list_topics()


@router.get("/instrument/{symbol}/agent/{topic}")
def instrument_agent(symbol: str, topic: str):
    """Run the AI agent for one topic on a symbol. Cached 24h per (symbol, topic)."""
    # Each uncached call is a paid model request with the symbol in its
    # prompt: any text used to be accepted, thousands of characters of it.
    # A refusal is an {"error"} answer, like every other failure of this
    # endpoint: the web and phone panels show that field.
    sym = _symbol_or_none(symbol)
    if sym is None:
        return {"error": "Not a symbol."}
    topics = [entry["key"] for entry in list_topics()]
    if topic not in topics:
        return {"error": f"unknown topic '{topic[:40]}'", "available": topics}
    cache_key = f"agent_{sym}_{topic}"
    cached = _scan_cache.get(cache_key)
    if cached and time.time() - cached[0] < 24 * 60 * 60:
        return cached[1]
    # Pass the FMP-known company name when we have it cached
    from src.scanner.instrument_fundamentals import get_fundamentals
    name = None
    fund_cache = _scan_cache.get(f"instr_fund_{sym}")
    if fund_cache:
        try:
            name = fund_cache[1].get("header", {}).get("name")
        except Exception:
            pass
    if not name:
        try:
            name = get_fundamentals(sym).get("header", {}).get("name") or sym
        except Exception:
            name = sym
    result = run_agent(sym, topic, company_name=name)
    # Only cache successful calls
    if "error" not in result:
        _scan_cache[cache_key] = (time.time(), result)
    return result


# --- Profile Screener (yfinance fundamentals) ---

from src.scanner.profile_screener import list_profiles, list_sectors, screen as profile_screen


@router.get("/profile-screener/profiles")
def profile_screener_profiles():
    """List available profile presets."""
    return {"profiles": list_profiles(), "sectors": list_sectors()}


@router.get("/profile-screener/run")
def profile_screener_run(
    sector: str = Query(default="semiconductors", max_length=60),
    max_fwd_pe: float | None = Query(default=None, allow_inf_nan=False),
    min_momentum: float | None = Query(default=None, allow_inf_nan=False),
    min_rev_growth: float | None = Query(default=None, allow_inf_nan=False),
    min_cap: float | None = Query(default=None, description="Raw market cap (e.g. 5e9)", allow_inf_nan=False),
    custom: str = Query(default="", max_length=2000),
):
    """Run the profile screener with fundamental + momentum filters.

    A cold Yahoo Finance load holds about 110 MB, so it runs as a heavy step
    (one at a time with the background scans) and is refused while memory
    is already high, rather than risk the host's 512 MB limit."""
    from src import heavy
    if heavy.should_skip("stock screener page"):
        return {"results": [], "count": 0, "sector": sector, "data_ok": False,
                "stale_minutes": 0,
                "note": "The server is short of memory right now; try again in a few minutes."}
    results = heavy.run(
        "stock screener page", profile_screen,
        sector=sector,
        max_fwd_pe=max_fwd_pe,
        min_momentum_6m=min_momentum,
        min_rev_growth=min_rev_growth,
        min_cap=min_cap,
        custom_tickers=custom,
    )
    # Tell the page when the data source failed, so "no matches" and "no
    # data" do not look the same.
    from src.scanner.profile_screener import last_load_meta
    return {"results": results, "count": len(results), "sector": sector,
            **last_load_meta(sector, custom)}



# --- Per-symbol signals: keep this LAST ---
# The wildcard below matches any one-segment path under /signals/. Routes are
# tried in registration order, so every fixed /signals/<name> route must be
# registered before it (tests/test_route_order.py enforces this).

@router.get("/signals/{symbol}", response_model=list[Signal])
def get_symbol_signals(symbol: str):
    """Get signals for a specific stock."""
    try:
        df = client.get_bars(symbol.upper(), days=200)
    except Exception:
        return []   # unknown or malformed symbol: the data provider refused it
    if df is None or len(df) < 50:
        return []
    try:
        return generate_signals(df, symbol.upper())
    except Exception:
        return []
