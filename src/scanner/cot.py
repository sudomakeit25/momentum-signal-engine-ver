"""Commitment of Traders (COT) data from CFTC Socrata public API.

Weekly report covering futures contracts. We surface the two headline
groups most retail traders care about — non-commercial (large specs)
and commercial hedgers — and derive net positions, week-over-week
change, and a 3-year percentile rank so you can see when positioning
is at an extreme.

No API key required. Free, rate limits are generous.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone

import requests

logger = logging.getLogger("mse.cot")


# Curated contracts, each asked for by its CFTC contract market code.
#
# They used to be matched by name, and the CFTC renames markets: most of this
# list was renamed on 2022-02-08 ("NATURAL GAS" to "NAT GAS NYME", "COPPER-GRADE
# #1" to "COPPER- #1", "DOW JONES INDUSTRIAL AVG- x $5" to "DJIA x $5", ...).
# A name that no longer matched read as "no data for that contract" (copper,
# the Nasdaq, the Dow and NYMEX crude did), a look-back past a rename silently
# stopped at it, and the Dow button named an S&P MidCap 400 market. The code
# stays the same through a rename. Codes and names checked against the CFTC's
# data on 2026-12-24; the name beside each is the one it carried that day.
CONTRACTS: dict[str, dict] = {
    "gold": {"label": "Gold", "code": "088691"},                    # GOLD - COMMODITY EXCHANGE INC.
    "silver": {"label": "Silver", "code": "084691"},                # SILVER - COMMODITY EXCHANGE INC.
    "wti": {"label": "WTI Crude (ICE)", "code": "067411"},          # CRUDE OIL, LIGHT SWEET-WTI - ICE FUTURES EUROPE
    "wti_nymex": {"label": "WTI Crude (NYMEX)", "code": "067651"},  # WTI-PHYSICAL - NEW YORK MERCANTILE EXCHANGE
    "natgas": {"label": "Natural Gas", "code": "023651"},           # NAT GAS NYME - NEW YORK MERCANTILE EXCHANGE
    "copper": {"label": "Copper", "code": "085692"},                # COPPER- #1 - COMMODITY EXCHANGE INC.
    "corn": {"label": "Corn", "code": "002602"},                    # CORN - CHICAGO BOARD OF TRADE
    "wheat": {"label": "Wheat", "code": "001602"},                  # WHEAT-SRW - CHICAGO BOARD OF TRADE
    "soybeans": {"label": "Soybeans", "code": "005602"},            # SOYBEANS - CHICAGO BOARD OF TRADE
    "sp500": {"label": "S&P 500 E-mini", "code": "13874A"},         # E-MINI S&P 500 - CHICAGO MERCANTILE EXCHANGE
    "nasdaq": {"label": "Nasdaq-100 E-mini", "code": "209742"},     # NASDAQ MINI - CHICAGO MERCANTILE EXCHANGE
    "dow": {"label": "Dow E-mini", "code": "124603"},               # DJIA x $5 - CHICAGO BOARD OF TRADE
    "vix": {"label": "VIX Futures", "code": "1170E1"},              # VIX FUTURES - CBOE FUTURES EXCHANGE
    "eurusd": {"label": "EUR/USD", "code": "099741"},               # EURO FX - CHICAGO MERCANTILE EXCHANGE
    "gbpusd": {"label": "GBP/USD", "code": "096742"},               # BRITISH POUND - CHICAGO MERCANTILE EXCHANGE
    "jpy": {"label": "Japanese Yen", "code": "097741"},             # JAPANESE YEN - CHICAGO MERCANTILE EXCHANGE
    "audusd": {"label": "AUD/USD", "code": "232741"},               # AUSTRALIAN DOLLAR - CHICAGO MERCANTILE EXCHANGE
    "cadusd": {"label": "CAD/USD", "code": "090741"},               # CANADIAN DOLLAR - CHICAGO MERCANTILE EXCHANGE
    "bitcoin": {"label": "Bitcoin Futures", "code": "133741"},      # BITCOIN - CHICAGO MERCANTILE EXCHANGE
    "ten_year": {"label": "10-Year T-Note", "code": "043602"},      # UST 10Y NOTE - CHICAGO BOARD OF TRADE
    "two_year": {"label": "2-Year T-Note", "code": "042601"},       # UST 2Y NOTE - CHICAGO BOARD OF TRADE
}

# One report a week; the look-back also reaches 30 days further.
_REPORTS_PER_YEAR = 53
_EXTRA_REPORTS = 10

_CFTC_URL = "https://publicreporting.cftc.gov/resource/6dca-aqww.json"
_cache: dict[str, tuple[float, dict]] = {}
_TTL = 12 * 60 * 60  # 12 hours — CFTC releases weekly (Friday PM)


def list_contracts() -> list[dict]:
    return [{"key": k, "label": v["label"]} for k, v in CONTRACTS.items()]


def get_cot(contract_key: str, years: int = 3) -> dict:
    """Return COT time series + current snapshot for a contract."""
    if contract_key not in CONTRACTS:
        return {"error": f"unknown contract '{contract_key}'", "available": list(CONTRACTS.keys())}

    cache_key = f"{contract_key}_{years}"
    now = time.time()
    if cache_key in _cache and now - _cache[cache_key][0] < _TTL:
        return _cache[cache_key][1]

    code = CONTRACTS[contract_key]["code"]
    start = (datetime.now(timezone.utc) - timedelta(days=years * 365 + 30)).strftime("%Y-%m-%dT00:00:00")
    params = {
        "$where": f"cftc_contract_market_code = '{code}' and report_date_as_yyyy_mm_dd >= '{start}'",
        "$order": "report_date_as_yyyy_mm_dd DESC",
        # (a fixed 300 cut any look-back longer than about 5.7 years to its newest 300 weeks)
        "$limit": years * _REPORTS_PER_YEAR + _EXTRA_REPORTS,
    }

    try:
        resp = requests.get(_CFTC_URL, params=params, timeout=30)
        if resp.status_code != 200:
            return {"error": f"CFTC API returned {resp.status_code}"}
        rows = resp.json()
    except Exception as e:
        return {"error": f"fetch failed: {e}"}

    if not rows:
        return {"error": "no data for that contract"}

    # Normalize and chronologically sort
    series = []
    for r in rows:
        try:
            series.append({
                "date": (r.get("report_date_as_yyyy_mm_dd") or "")[:10],
                "open_interest": int(float(r.get("open_interest_all", 0) or 0)),
                "noncomm_long": int(float(r.get("noncomm_positions_long_all", 0) or 0)),
                "noncomm_short": int(float(r.get("noncomm_positions_short_all", 0) or 0)),
                "comm_long": int(float(r.get("comm_positions_long_all", 0) or 0)),
                "comm_short": int(float(r.get("comm_positions_short_all", 0) or 0)),
            })
        except (TypeError, ValueError):
            continue
    series.sort(key=lambda r: r["date"])

    for r in series:
        r["noncomm_net"] = r["noncomm_long"] - r["noncomm_short"]
        r["comm_net"] = r["comm_long"] - r["comm_short"]

    if not series:
        return {"error": "no usable rows"}

    latest = series[-1]
    prev = series[-2] if len(series) >= 2 else latest
    noncomm_nets = [r["noncomm_net"] for r in series]
    comm_nets = [r["comm_net"] for r in series]

    def _percentile(value: float, pool: list[float]) -> float:
        if not pool:
            return 50.0
        sorted_pool = sorted(pool)
        # Rank as fraction of values <= value
        rank = sum(1 for v in sorted_pool if v <= value)
        return round(rank / len(sorted_pool) * 100, 1)

    snapshot = {
        "report_date": latest["date"],
        "open_interest": latest["open_interest"],
        "noncomm_net": latest["noncomm_net"],
        "noncomm_net_change": latest["noncomm_net"] - prev["noncomm_net"],
        "noncomm_percentile_3y": _percentile(latest["noncomm_net"], noncomm_nets),
        "comm_net": latest["comm_net"],
        "comm_net_change": latest["comm_net"] - prev["comm_net"],
        "comm_percentile_3y": _percentile(latest["comm_net"], comm_nets),
        "noncomm_bias": "long" if latest["noncomm_net"] > 0 else "short",
        "comm_bias": "long" if latest["comm_net"] > 0 else "short",
    }

    bundle = {
        "contract": contract_key,
        "label": CONTRACTS[contract_key]["label"],
        "snapshot": snapshot,
        "series": series,
    }
    _cache[cache_key] = (now, bundle)
    return bundle
