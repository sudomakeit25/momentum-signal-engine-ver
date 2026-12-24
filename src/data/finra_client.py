"""FINRA short sale volume data client.

Uses the FINRA API gateway to fetch RegSHO daily short volume data.
Free, no API key needed. Data is T+1 (one day delayed).
Short volume is a proxy for dark pool / off-exchange activity.
"""

import logging
import time
from datetime import datetime, timedelta

import requests

from src.data.cache import Cache

logger = logging.getLogger("mse.finra")

_cache = Cache()
# A published day's report and a published short-interest cycle do not change,
# but they were kept 15 minutes like everything else: one short-squeeze
# refresh is 55 requests of up to 5,000 rows, and it was repeated all day.
REPORT_KEEP_SECONDS = 24 * 60 * 60
_reports = Cache(ttl_seconds=REPORT_KEEP_SECONDS, subdir="finra")
# Only a report old enough to be sure it is all there is kept that long. The
# newest day asked for (and, in the evening, the day FINRA is publishing) and
# a short-interest cycle in its first days are kept 15 minutes as before: one
# read while FINRA was still loading it would otherwise stay short for a day.
DAILY_SETTLED_AFTER_DAYS = 2
CYCLE_SETTLED_AFTER_DAYS = 14
RETRY_WAIT_SECONDS = 1.5    # one more try for a page FINRA throttled or failed


def _store_for(day, settled_after_days: int) -> Cache:
    """The day-long store for a settled report, the 15-minute one otherwise."""
    age = (datetime.now().date() - day).days
    return _reports if age >= settled_after_days else _cache
# A fetch that failed is not tried again for this long: with FINRA not
# answering, every candidate date waited out its own 30-second timeout.
FAILURE_MEMORY_SECONDS = 300
_failed_at: dict[str, float] = {}


def _recently_failed(key: str) -> bool:
    at = _failed_at.get(key)
    return at is not None and time.time() - at < FAILURE_MEMORY_SECONDS


def _note_failure(key: str) -> None:
    now = time.time()
    for k in [k for k, at in list(_failed_at.items()) if now - at >= FAILURE_MEMORY_SECONDS]:
        _failed_at.pop(k, None)
    _failed_at[key] = now


def _pages(url: str, payload: dict, what: str, limit: int = 5000):
    """Yield the pages of one report, then raise _CutShort if it could not be
    read to its end. A report whose later page failed used to be kept as the
    whole report: a symbol on a page that was never read was then "not in
    the report" for as long as it stayed cached."""
    offset = 0
    retried = False
    while True:
        try:
            resp = requests.post(url, json={**payload, "limit": limit, "offset": offset},
                                 headers=_HEADERS, timeout=30)
        except Exception as e:
            logger.warning("FINRA %s error at offset %d: %s", what, offset, e)
            raise _CutShort() from e
        if (resp.status_code == 429 or resp.status_code >= 500) and not retried:
            # One throttled page in a 55-request refresh used to cost the
            # whole day's report; it gets one more try first.
            retried = True
            time.sleep(RETRY_WAIT_SECONDS)
            continue
        retried = False
        if resp.status_code == 204:
            return                                  # no (more) rows
        if resp.status_code != 200:
            logger.debug("FINRA %s returned %d at offset %d", what, resp.status_code, offset)
            # (a first page throttled twice is a failure to remember, not "nothing published")
            if offset or resp.status_code >= 500 or resp.status_code == 429:
                raise _CutShort()
            return                                  # refused outright: nothing published for it
        try:
            rows = resp.json()
        except Exception as e:
            logger.warning("FINRA %s answer unreadable at offset %d: %s", what, offset, e)
            raise _CutShort() from e
        if not rows:
            return
        yield rows
        if len(rows) < limit:
            return
        offset += limit


class _CutShort(Exception):
    """A report could not be read to its end."""
_FINRA_API = "https://api.finra.org/data/group/OTCMarket/name/regShoDaily"
# Bi-monthly consolidated short interest (shares short, days-to-cover).
# Different dataset from the daily RegSHO short *volume* above — this is
# the real "short interest" feed, settled twice a month with ~2-week lag.
_FINRA_SI_API = "https://api.finra.org/data/group/otcMarket/name/consolidatedShortInterest"
_HEADERS = {"Content-Type": "application/json", "Accept": "application/json"}


def _aggregate_short_volume(result: dict[str, dict], rows: list[dict]) -> None:
    """Add one page of FINRA rows to `result`, summing a symbol's rows across
    reporting facilities."""
    for row in rows:
        symbol = row.get("securitiesInformationProcessorSymbolIdentifier", "")
        if not symbol:
            continue
        short_vol = int(row.get("shortParQuantity", 0))
        short_exempt = int(row.get("shortExemptParQuantity", 0))
        total_vol = int(row.get("totalParQuantity", 0))
        if symbol in result:
            result[symbol]["short_volume"] += short_vol
            result[symbol]["short_exempt_volume"] += short_exempt
            result[symbol]["total_volume"] += total_vol
        else:
            result[symbol] = {
                "short_volume": short_vol,
                "short_exempt_volume": short_exempt,
                "total_volume": total_vol,
            }


def _fetch_daily_report(date: datetime) -> dict[str, dict]:
    """Fetch FINRA short volume report for a given date.

    Returns dict mapping symbol -> {short_volume, short_exempt_volume, total_volume}.
    Aggregates across all reporting facilities.
    """
    date_str = date.strftime("%Y-%m-%d")
    cache_key = f"finra_daily_{date_str}"
    store = _store_for(date.date() if hasattr(date, "date") else date, DAILY_SETTLED_AFTER_DAYS)
    cached = store.get(cache_key)
    if cached is not None:
        return cached
    if _recently_failed(cache_key):
        return {}

    # FINRA API requires tradeReportDate as partition key
    # Fetch all symbols for this date (paginate with offset). Each page is
    # folded into the result as it arrives rather than collected first, so
    # the raw rows of a whole report are never held at once.
    payload = {
        "fields": [
            "securitiesInformationProcessorSymbolIdentifier",
            "shortParQuantity",
            "shortExemptParQuantity",
            "totalParQuantity",
        ],
        "compareFilters": [
            {
                "fieldName": "tradeReportDate",
                "fieldValue": date_str,
                "compareType": "EQUAL",
            }
        ],
    }
    result: dict[str, dict] = {}
    try:
        for rows in _pages(_FINRA_API, payload, f"daily report {date_str}"):
            _aggregate_short_volume(result, rows)
            del rows
    except _CutShort:
        _note_failure(cache_key)
        return {}                   # part of a report is not the day's report

    if result:
        store.set(cache_key, result)
        logger.info("FINRA: fetched %d symbols for %s", len(result), date_str)

    return result


def get_short_volume(symbol: str, days: int = 20) -> list[dict]:
    """Get daily short volume data for a symbol over the last N trading days."""
    cache_key = f"finra_short_{symbol}_{days}"
    cached = _cache.get(cache_key)
    if cached is not None:
        return cached

    entries = []
    date = datetime.now()
    attempts = 0
    max_attempts = days * 2

    while len(entries) < days and attempts < max_attempts:
        date -= timedelta(days=1)
        attempts += 1

        if date.weekday() >= 5:
            continue

        report = _fetch_daily_report(date)
        sym_upper = symbol.upper()
        if sym_upper in report:
            data = report[sym_upper]
            total = data["total_volume"]
            short = data["short_volume"]
            entries.append({
                "date": date.isoformat(),
                "short_volume": short,
                "short_exempt_volume": data["short_exempt_volume"],
                "total_volume": total,
                "short_pct": round(short / total * 100, 2) if total > 0 else 0,
            })

    entries.reverse()
    if entries:
        _cache.set(cache_key, entries)
    return entries


def _candidate_settlement_dates(lookback_months: int = 3) -> list[str]:
    """Short interest settles on the 15th and the last business day of each
    month. Generate candidate settlement dates (newest first) so we can
    probe for the most recent published cycle without hardcoding it.
    """
    today = datetime.now()
    candidates: list[datetime] = []

    def _prev_business_day(d: datetime) -> datetime:
        while d.weekday() >= 5:
            d -= timedelta(days=1)
        return d

    year, month = today.year, today.month
    for _ in range(lookback_months + 1):
        # Mid-month settlement (15th, rolled back if weekend)
        mid = _prev_business_day(datetime(year, month, 15))
        candidates.append(mid)
        # End-of-month settlement (last business day)
        if month == 12:
            first_next = datetime(year + 1, 1, 1)
        else:
            first_next = datetime(year, month + 1, 1)
        eom = _prev_business_day(first_next - timedelta(days=1))
        candidates.append(eom)
        # Step back a month
        month -= 1
        if month == 0:
            month = 12
            year -= 1

    # Only dates in the past, newest first, de-duplicated
    seen: set[str] = set()
    out: list[str] = []
    for d in sorted(candidates, reverse=True):
        s = d.strftime("%Y-%m-%d")
        if d <= today and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def _fetch_short_interest_cycle(date_str: str) -> dict[str, dict]:
    """Fetch the full consolidated short-interest cycle for one settlement
    date. Returns {symbol -> {shares_short, prev_shares_short,
    avg_daily_volume, days_to_cover, change_pct}}. Empty if not published.
    """
    cache_key = f"finra_si_{date_str}"
    try:
        store = _store_for(datetime.strptime(date_str, "%Y-%m-%d").date(), CYCLE_SETTLED_AFTER_DAYS)
    except ValueError:
        store = _cache
    cached = store.get(cache_key)
    if cached is not None:
        return cached
    if _recently_failed(cache_key):
        return {}

    payload = {
        "fields": [
            "symbolCode",
            "currentShortPositionQuantity",
            "previousShortPositionQuantity",
            "averageDailyVolumeQuantity",
            "daysToCoverQuantity",
            "changePercent",
            "settlementDate",
        ],
        "compareFilters": [
            {"fieldName": "settlementDate", "fieldValue": date_str, "compareType": "EQUAL"}
        ],
    }
    all_rows = []
    try:
        for rows in _pages(_FINRA_SI_API, payload, f"short interest {date_str}"):
            all_rows.extend(rows)
    except _CutShort:
        _note_failure(cache_key)
        return {}                   # part of a cycle is not the cycle

    result: dict[str, dict] = {}
    for row in all_rows:
        symbol = (row.get("symbolCode") or "").upper()
        if not symbol:
            continue
        # Last row wins if a symbol appears twice (revisions); fine here.
        result[symbol] = {
            "shares_short": int(row.get("currentShortPositionQuantity", 0) or 0),
            "prev_shares_short": int(row.get("previousShortPositionQuantity", 0) or 0),
            "avg_daily_volume": int(row.get("averageDailyVolumeQuantity", 0) or 0),
            "days_to_cover": float(row.get("daysToCoverQuantity", 0) or 0),
            "change_pct": float(row.get("changePercent", 0) or 0),
            "settlement_date": date_str,
        }

    if result:
        store.set(cache_key, result)
        logger.info("FINRA SI: fetched %d symbols for %s", len(result), date_str)
    return result


def get_short_interest() -> dict[str, dict]:
    """Return the most recent published consolidated short-interest cycle.

    Probes candidate settlement dates newest-first and returns the first
    cycle that has data. Each value: {shares_short, prev_shares_short,
    avg_daily_volume, days_to_cover, change_pct, settlement_date}.
    """
    cache_key = "finra_si_latest"
    cached = _cache.get(cache_key)
    if cached is not None:
        return cached

    for date_str in _candidate_settlement_dates():
        cycle = _fetch_short_interest_cycle(date_str)
        if cycle:
            _cache.set(cache_key, cycle)
            return cycle
    return {}


def get_short_volume_batch(symbols: list[str], days: int = 20) -> dict[str, list[dict]]:
    """Get short volume data for multiple symbols efficiently.

    Fetches daily reports once and extracts data for all symbols.
    """
    # The key names the symbols themselves: it used to be only their count,
    # so two different lists of the same length shared one cached answer.
    import hashlib
    names = ",".join(sorted({s.upper() for s in symbols}))
    cache_key = f"finra_batch_{hashlib.sha1(names.encode()).hexdigest()[:16]}_{days}"
    cached = _cache.get(cache_key)
    if cached is not None:
        return cached

    # Each daily report covers about 15,000 symbols. Keep only the requested
    # symbols from a report and drop it before fetching the next: holding
    # every report at once took the host up by about 150 MB on 2026-11-11.
    newest_first: dict[str, list[dict]] = {}
    found = 0
    date = datetime.now()
    attempts = 0
    max_attempts = days * 2

    while found < days and attempts < max_attempts:
        date -= timedelta(days=1)
        attempts += 1
        if date.weekday() >= 5:
            continue

        report = _fetch_daily_report(date)
        if not report:
            continue
        found += 1
        for symbol in dict.fromkeys(symbols):
            data = report.get(symbol.upper())
            if data is None:
                continue
            total = data["total_volume"]
            short = data["short_volume"]
            newest_first.setdefault(symbol, []).append({
                "date": date.isoformat(),
                "short_volume": short,
                "short_exempt_volume": data["short_exempt_volume"],
                "total_volume": total,
                "short_pct": round(short / total * 100, 2) if total > 0 else 0,
            })
        del report

    # Oldest first, as before.
    result = {s: entries[::-1] for s, entries in newest_first.items() if entries}

    if result:
        _cache.set(cache_key, result)
    return result
