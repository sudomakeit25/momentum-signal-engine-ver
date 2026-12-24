"""Multi-criteria stock screener — combines filters + momentum scoring."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pandas as pd

from config.settings import settings
from src.data import client
from src.data.models import ScanResult, SetupType
from src.scanner.filters import apply_filters
from src.scanner.momentum import (
    compute_momentum_score,
    detect_breakout,
    is_ema_aligned,
)
from src.signals.indicators import relative_strength_vs_spy, volume_sma
from src.signals.patterns import is_earnings_gap_up, is_flat_base


def scan_universe(
    symbols: list[str],
    top_n: int | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
    min_volume: int | None = None,
    return_bars: bool = False,
) -> list[ScanResult] | tuple[list[ScanResult], dict[str, pd.DataFrame]]:
    """Scan a list of symbols and return ranked momentum results.

    Args:
        symbols: List of ticker symbols to scan.
        top_n: Return top N results (default from settings).
        min_price: Minimum price filter.
        max_price: Maximum price filter.
        min_volume: Minimum average volume filter.
        return_bars: If True, also return the bars_map for reuse.

    Returns:
        List of ScanResult sorted by momentum score descending.
        If return_bars=True, returns (results, bars_map) tuple.
    """
    top_n = top_n or settings.scan_top_n
    min_price = min_price or settings.scan_min_price
    max_price = max_price or settings.scan_max_price
    min_volume = min_volume or settings.scan_min_volume

    # Fetch SPY and all symbol bars in parallel
    with ThreadPoolExecutor(max_workers=2) as fetch_pool:
        spy_future = fetch_pool.submit(client.get_bars, "SPY", days=200)
        bars_future = fetch_pool.submit(client.get_multi_bars, symbols, days=200)
        spy_df = spy_future.result()
        bars_map = bars_future.result()

    results: list[ScanResult] = []

    def _score_symbol(item: tuple[str, pd.DataFrame]) -> ScanResult | None:
        symbol, df = item
        try:
            if df.empty or len(df) < 50:
                return None
            if not apply_filters(df, min_price, max_price, min_volume):
                return None

            score = compute_momentum_score(df, spy_df)
            if score < 20:
                return None

            last_close = df["close"].iloc[-1]
            prev_close = df["close"].iloc[-2] if len(df) > 1 else last_close
            change_pct = ((last_close - prev_close) / prev_close) * 100
            last_volume = int(df["volume"].iloc[-1])
            avg_vol = int(volume_sma(df["volume"], 20).iloc[-1])

            rs_val = 0.0
            if len(df) >= 63 and len(spy_df) >= 63:
                rs = relative_strength_vs_spy(df["close"], spy_df["close"], 63)
                rs_val = float(rs.iloc[-1]) if pd.notna(rs.iloc[-1]) else 0.0

            setups: list[SetupType] = []
            if is_ema_aligned(df):
                setups.append(SetupType.EMA_CROSSOVER)
            if detect_breakout(df):
                setups.append(SetupType.BREAKOUT)
            # The same detectors the chart and the alerts use. These two
            # labels used to mean "within 5% of the highest high fetched"
            # (any stock near a high was a "flat base") and "any day on twice
            # the usual volume" (a stock down 8% on heavy volume that opened
            # at yesterday's close wore the Gap Up badge).
            if is_flat_base(df):
                setups.append(SetupType.FLAT_BASE)
            if is_earnings_gap_up(df):
                setups.append(SetupType.GAP_UP)

            return ScanResult(
                symbol=symbol,
                price=last_close,
                change_pct=round(change_pct, 2),
                volume=last_volume,
                avg_volume=avg_vol,
                relative_strength=round(rs_val, 3),
                score=round(score, 1),
                signals=[],
                setup_types=setups,
            )
        except Exception:
            return None

    with ThreadPoolExecutor(max_workers=8) as executor:
        for result in executor.map(_score_symbol, bars_map.items()):
            if result is not None:
                results.append(result)

    results.sort(key=lambda r: r.score, reverse=True)
    top_results = results[:top_n]
    if return_bars:
        return top_results, bars_map
    return top_results


def get_default_universe() -> list[str]:
    """Get a default scan universe of liquid US equities.

    Returns a curated list of well-known liquid stocks for scanning.
    In production, this would dynamically fetch from Alpaca's asset list.
    """
    return [
        # Tech mega-cap
        "AAPL", "MSFT", "GOOGL", "AMZN", "NVDA", "META", "TSLA", "AMD",
        "NFLX", "CRM", "ADBE", "ORCL", "AVGO", "QCOM", "INTC", "MU",
        # Fintech / payments
        "SHOP", "XYZ", "PYPL", "COIN", "MARA", "RIOT", "SOFI", "PLTR",   # XYZ: Block, formerly SQ
        # Cloud / cybersecurity
        "SNOW", "DDOG", "NET", "CRWD", "ZS", "PANW", "ABNB", "UBER",
        # Consumer / gaming
        "DASH", "RBLX", "U", "TTD", "ENPH", "SEDG", "FSLR", "CEG",
        # Healthcare / pharma
        "LLY", "UNH", "JNJ", "PFE", "ABBV", "MRK", "BMY", "AMGN",
        "TMO", "ABT", "DHR", "ISRG", "MDT", "GILD", "VRTX", "REGN",
        # Energy
        "XOM", "CVX", "COP", "SLB", "OXY", "DVN", "MPC", "PSX",
        "EOG", "VLO", "HAL",          # HES was bought by Chevron and delisted
        # Financials
        "JPM", "BAC", "GS", "MS", "WFC", "C", "SCHW", "BLK",
        "AXP", "COF", "ICE", "CME", "SPGI", "MRSH",   # MRSH: Marsh, formerly MMC
        # Industrials / defense
        "CAT", "DE", "HON", "GE", "RTX", "LMT", "BA", "NOC",
        "UNP", "UPS", "FDX", "WM", "EMR", "ITW",
        # Consumer staples / discretionary
        "WMT", "COST", "HD", "LOW", "TGT", "NKE", "SBUX", "MCD",
        "PG", "KO", "PEP", "CL", "EL", "MNST",
        # Telecom / media
        "DIS", "CMCSA", "T", "VZ", "CHTR", "TMUS",
        # Semiconductors
        "LRCX", "KLAC", "AMAT", "MRVL", "ON", "SWKS", "TXN",
        # Software / SaaS
        "NOW", "INTU", "WDAY", "TEAM", "ZM", "OKTA", "MDB", "HUBS",
        # Real estate / utilities
        "AMT", "PLD", "CCI", "EQIX", "NEE", "DUK", "SO", "AEP",
        # Materials
        "LIN", "APD", "SHW", "ECL", "NEM", "FCX",
        # ETFs
        "SPY", "QQQ", "IWM", "DIA", "XLF", "XLE", "XLK", "XLV",
        # Crypto
        "BTC/USD", "ETH/USD", "SOL/USD", "DOGE/USD", "AVAX/USD", "LINK/USD",
    ]
