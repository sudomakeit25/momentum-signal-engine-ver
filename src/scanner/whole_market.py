"""Whole-market overnight scan, built about once a week.

Every stock Alpaca lists on the main US exchanges (NYSE, Nasdaq, NYSE Arca,
NYSE American, Cboe BZX), plain tickers only, with funds and ETFs left out by
name, that closed at MIN_PRICE or more and traded MIN_DOLLAR_VOLUME a day on
average over its last 20 sessions: about 1,900 stocks of about 6,400. For each,
over its last 100 completed nights (prior close to open, the same moves as
the overnight screen in src/scanner/gap_stats.py):
- its typical night (the average without the biggest and smallest 5%), its
  average night, the average of each half of the 100, and of the last 20;
- the nights compounded after costs (two trades a night at
  settings.overnight_cost_bp each, as tonight's picks);
- how many standard errors its nights beat SPY's on the same nights.

A stock passes when its typical night beats SPY's, both halves of the 100
averaged above zero, and it is up after costs over both the 100 and the
last 20 (so the last 20 averaged above zero too). Passing stocks are kept, ranked by the typical night, at
most KEEP. The summary counts how many of all of them clear 2 and 3 standard
errors against how many would by chance alone: with about 1,900 compared,
some look good by luck (2026-12-15: 27 at 2 or more where luck gives about
44, 1 at 3 or more where it gives about 3).

Built in batches of BATCH symbols with only the figures kept, so memory stays
low on the 512 MB server; through the heavy-step guard; in the background;
when the last build is REFRESH_DAYS old, and only at quiet times (weekends, or
weekdays outside QUIET_FROM to QUIET_TO New York time) unless there is no
build at all. A failed build keeps the last good one and is not retried for
RETRY_AFTER seconds. Stored in Redis (KEY), or in memory without Redis.
"""

from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
from datetime import date, datetime, timedelta, time as dtime

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

KEY = "mse:whole_market"
SESSIONS = 100
RECENT = 20
MIN_PRICE = 5.0
MIN_DOLLAR_VOLUME = 20e6            # a day, 20-session average: big enough to buy at the close and sell at the open
EXCHANGES = {"NYSE", "NASDAQ", "ARCA", "AMEX", "BATS"}
TICKER = re.compile(r"[A-Z]{1,5}")
# Funds by name (Alpaca marks no ETFs): a fund word, or a fund issuer's name
# that does not read as a company (Invesco Ltd. and WisdomTree, Inc. are
# stocks; "Invesco QQQ Trust, Series 1" is a fund). Words real companies use
# are not fund words ("Trust": Northern Trust; "Ultra": Ultra Clean Holdings;
# "Daily": Daily Journal; "Bear": Build-A-Bear Workshop).
FUND_WORDS = re.compile(r"\b(ETF|ETFs|ETN|ETNs|Fund|Funds|Leveraged|Inverse|2X|3X|-1X|-2X|-3X)\b", re.I)
FUND_ISSUERS = re.compile(r"\b(ProShares|Direxion|iShares|SPDR|Invesco|Vanguard|Grayscale|First Trust|Global X|"
                          r"WisdomTree|VanEck|GraniteShares|Tradr|Defiance|YieldMax|Roundhill|T-Rex|"
                          r"Leverage Shares|MicroSectors|Xtrackers|ETRACS)\b", re.I)
COMPANY = re.compile(r"\b(Inc|Ltd|Corp|Corporation|plc|Holdings|Common Stock)\b", re.I)
# Trusts holding metal or coins: funds on assets that trade all night (U.S. Physical Therapy is a company)
ASSET_TRUSTS = re.compile(r"\bPhysical (Gold|Silver|Platinum|Palladium|Uranium|Precious|Metals?)\b|"
                          r"\b(Bitcoin|Ether|Ethereum|Solana|XRP|Litecoin|Crypto|Digital Asset)\b.*\bTrust\b", re.I)
# Not common shares: preferreds, notes, units, warrants, rights and depositary
# interests in them (coupons carry a "%"; American Depositary Shares are ADRs, kept)
OTHER_SECURITIES = re.compile(r"\bPreferred (Stock|Shares|Securities)\b|\bPerpetual\b|\bNotes?\b|\bDebentures?\b|"
                              r"\bUnits\b|\bWarrants?\b|\bRights\b|\d%|\b(Variable|Floating|Fixed)[- ]Rate\b|"
                              r"(?<!American )\bDeposit[ao]ry Shares?\b", re.I)


def is_fund(name: str) -> bool:
    return bool(FUND_WORDS.search(name) or ASSET_TRUSTS.search(name)
                or (FUND_ISSUERS.search(name) and not COMPANY.search(name)))


def is_other_security(name: str) -> bool:
    return bool(OTHER_SECURITIES.search(name))


ADR = re.compile(r"\b(ADR|ADS|American Deposit[ao]ry)\b", re.I)
BATCH = 200                         # symbols a bars request (the URL-length limit src/data/client.py keeps)
KEEP = 1000                         # passing rows stored (about 360 bytes each); every ranking sorts these
REFRESH_DAYS = 7
QUIET_FROM, QUIET_TO = dtime(9, 0), dtime(16, 30)
SESSION_DONE = dtime(16, 30)        # after this on a weekday, today's session counts as completed
RETRY_AFTER = 3600
MAX_FAILED_SHARE = 0.2              # more batches than this failing and the build is not kept
MAX_FAILED_IN_A_ROW = 3             # Alpaca has stopped answering: stop instead of holding the heavy guard
PAUSE_SECONDS = 0.6                 # between batches: three requests a batch stay under the free plan's 200 a minute
LOAD_SECONDS = 1800                 # how long the stored build is kept in memory before reading Redis again
CHANCE_2 = 0.02275                  # one-sided share of a normal beyond 2 standard errors
CHANCE_3 = 0.00135                  # and beyond 3
SORTS = ("typical", "t", "up", "recent", "net100", "avg")

_lock = threading.Lock()            # one build at a time
_state: dict = {"loaded_at": 0.0, "stored": None, "failed_at": 0.0, "error": None}
_mem: dict = {}


def _et():
    from zoneinfo import ZoneInfo
    return ZoneInfo("America/New_York")


def cutoff(now_et: datetime) -> date:
    """Nights are counted on sessions before this date: today's session too
    once it is over (a weekday after SESSION_DONE)."""
    today = now_et.date()
    if today.weekday() < 5 and now_et.time() >= SESSION_DONE:
        return today + timedelta(days=1)
    return today


def is_quiet(now_et: datetime) -> bool:
    """Weekends, and weekdays outside the scans' busy hours."""
    return now_et.weekday() >= 5 or not (QUIET_FROM <= now_et.time() < QUIET_TO)


def pick_stocks(assets: list[dict]) -> tuple[list[str], dict[str, str], int, int]:
    """(plain-ticker common stocks on the main exchanges, their names, funds
    and ETFs left out, other securities left out) from Alpaca's raw asset list."""
    stocks, names, funds, others = [], {}, 0, 0
    for a in assets:
        sym = str(a.get("symbol") or "")
        if not a.get("tradable") or str(a.get("exchange") or "") not in EXCHANGES or not TICKER.fullmatch(sym):
            continue
        name = str(a.get("name") or "")
        if is_fund(name):
            funds += 1
        elif is_other_security(name):
            others += 1
        else:
            stocks.append(sym)
            names[sym] = name
    return sorted(set(stocks)), names, funds, others


def _compound(moves) -> float:
    return float((np.prod(1 + np.asarray(moves, dtype=float) / 100) - 1) * 100)


def stock_row(symbol: str, name: str, bars: pd.DataFrame, before: date, spy_moves: pd.Series | None,
              night_cost: float, spy_typical: float) -> dict | None:
    """One stock's figures, or None when it is under MIN_PRICE, trades under
    MIN_DOLLAR_VOLUME a day or has fewer than SESSIONS nights before `before`.
    "passes" is decided on the exact figures, before rounding. Pure."""
    from src.scanner import gap_stats
    df = bars[["open", "close", "volume"]].astype(float).dropna().sort_index()
    df = df[[pd.Timestamp(i).date() < before for i in df.index]]
    if len(df) < SESSIONS + 1:
        return None
    last = df.tail(RECENT)
    price = float(df["close"].iloc[-1])
    dollar_volume = float((last["close"] * last["volume"]).mean())
    if price < MIN_PRICE or not dollar_volume >= MIN_DOLLAR_VOLUME:
        return None
    m = gap_stats.night_moves(df, before, SESSIONS)
    if m is None:
        return None
    half = SESSIONS // 2
    avg, typical = float(m.mean()), gap_stats.trimmed_mean(m)
    first, second = float(m.iloc[:half].mean()), float(m.iloc[half:].mean())
    recent = m.iloc[-RECENT:]
    up, down = m[m > 0], m[m <= 0]
    net100, net20, recent_avg = _compound(m - night_cost), _compound(recent - night_cost), float(recent.mean())
    return {
        "symbol": symbol, "name": name[:60], "adr": bool(ADR.search(name)),
        "price": round(price, 2), "dollar_volume_m": round(dollar_volume / 1e6, 1),
        "sessions": SESSIONS, "up": int((m > 0).sum()),
        "avg_night": round(avg, 3), "typical_night": round(typical, 3),
        "first_half": round(first, 3), "second_half": round(second, 3),
        "recent_sessions": RECENT, "recent_avg_night": round(recent_avg, 3),
        "net100": round(net100, 1), "net20": round(net20, 1),
        "t": gap_stats._paired_t(m, spy_moves),
        "avg_up_night": round(float(up.mean()), 2) if len(up) else None,
        "avg_down_night": round(float(down.mean()), 2) if len(down) else None,
        # most of the average from a few big nights, or most of it in the first half
        "few_nights": avg > 0 and typical < avg / 2,
        "fading": first > 0 and second < first / 2,
        "passes": passes(typical, first, second, net100, net20, spy_typical),
    }


def passes(typical: float, first: float, second: float, net100: float, net20: float, spy_typical: float) -> bool:
    """Typical night above SPY's, both halves above zero on average, and up
    after costs over both windows. (Up after costs over the last RECENT nights
    means they averaged above zero: no separate check.)"""
    return typical > spy_typical and first > 0 and second > 0 and net100 > 0 and net20 > 0


def _assets(exchange: str | None = None) -> list[dict]:
    """Alpaca's raw list of active US stocks and funds, or of one exchange's alone."""
    from alpaca.trading.client import TradingClient
    from alpaca.trading.enums import AssetClass, AssetExchange, AssetStatus
    from alpaca.trading.requests import GetAssetsRequest
    from config.settings import settings
    # raw: alpaca-py's Asset model rejects exchanges it does not know yet (TXSE, 2026-12)
    client = TradingClient(settings.alpaca_api_key, settings.alpaca_secret_key,
                           paper="paper" in (settings.alpaca_base_url or ""), raw_data=True)
    return client.get_all_assets(GetAssetsRequest(asset_class=AssetClass.US_EQUITY, status=AssetStatus.ACTIVE,
                                                  exchange=AssetExchange(exchange) if exchange else None)) or []


def _bars(symbols: list[str], start: datetime, end: datetime) -> dict[str, pd.DataFrame]:
    """Daily bars by symbol, split-adjusted, consolidated feed."""
    from alpaca.data.enums import Adjustment, DataFeed
    from alpaca.data.requests import StockBarsRequest
    from alpaca.data.timeframe import TimeFrame
    from src.data.client import _get_data_client
    df = _get_data_client().get_stock_bars(StockBarsRequest(
        symbol_or_symbols=symbols, timeframe=TimeFrame.Day, start=start, end=end,
        adjustment=Adjustment.ALL, feed=DataFeed.SIP)).df
    if df is None or df.empty:
        return {}
    return {str(s): g.droplevel(0) for s, g in df.groupby(level=0)}


def build(now: datetime | None = None) -> dict:
    """The whole scan. Raises when it cannot be trusted (no SPY, no asset
    list, too many failed batches): the last good build is then kept."""
    from src.scanner import gap_stats, overnight_picks
    started = time.time()
    now_et = (now or datetime.now(tz=_et())).astimezone(_et())
    before = cutoff(now_et)
    end = (now or datetime.now(tz=_et())).astimezone(_et()) - timedelta(minutes=20)    # the free feed's 15-minute delay
    start = datetime.combine(before - timedelta(days=int(SESSIONS * 1.6) + 15), dtime(0), tzinfo=_et())
    stocks, names, funds, others = pick_stocks(_assets())
    if not stocks:
        raise RuntimeError("no assets")
    spy_bars = _bars(["SPY"], start, end).get("SPY")
    spy = gap_stats.night_moves(spy_bars, before, SESSIONS) if spy_bars is not None else None
    if spy is None:
        raise RuntimeError("no SPY nights")
    cost = overnight_picks.night_cost()
    spy_typical = gap_stats.trimmed_mean(spy)
    rows, liquid, failed, batches, in_a_row = [], 0, 0, 0, 0
    liquid_symbols: list[str] = []          # every liquid stock, for the whole-market V scan (src/scanner/wide_v.py)
    t2 = t3 = 0
    total = math.ceil(len(stocks) / BATCH)
    for i in range(0, len(stocks), BATCH):
        if batches:
            time.sleep(PAUSE_SECONDS)
        batches += 1
        batch = stocks[i:i + BATCH]
        try:
            frames = _bars(batch, start, end)
            in_a_row = 0
        except Exception as e:
            failed += 1
            in_a_row += 1
            logger.warning("Whole market: batch %d failed: %s", batches, str(e)[:120])
            if failed / total > MAX_FAILED_SHARE or in_a_row >= MAX_FAILED_IN_A_ROW:
                raise RuntimeError(f"stopped after {failed} of {total} batches failed") from e
            continue
        for sym, bars in frames.items():
            try:
                row = stock_row(sym, names.get(sym, ""), bars, before, spy, cost, spy_typical)
            except Exception:
                row = None
            if row is None:
                continue
            liquid += 1
            liquid_symbols.append(sym)
            t = row["t"]
            t2 += t is not None and t >= 2
            t3 += t is not None and t >= 3
            if row.pop("passes"):
                rows.append(row)
        del frames
    rows.sort(key=lambda r: (r["typical_night"], r["t"] if r["t"] is not None else -99), reverse=True)
    last_night = spy.index[-1]
    return {
        "built_at": now_et.isoformat(timespec="minutes"), "through": str(last_night),
        "took_seconds": round(time.time() - started), "cost_bp": overnight_picks.cost_bp(), "night_cost": cost,
        "summary": {
            "stocks_listed": len(stocks), "funds_left_out": funds, "others_left_out": others,
            "liquid": liquid, "passed": len(rows),
            "kept": min(len(rows), KEEP), "batches_failed": failed,
            "t2": t2, "t3": t3, "chance_t2": round(liquid * CHANCE_2), "chance_t3": round(liquid * CHANCE_3, 1),
            "spy": {"avg_night": round(float(spy.mean()), 3), "typical_night": round(spy_typical, 3),
                    "up": int((spy > 0).sum()), "net100": round(_compound(spy - cost), 1),
                    "net20": round(_compound(spy.iloc[-RECENT:] - cost), 1)},
        },
        "rows": rows[:KEEP],
        "liquid_symbols": sorted(liquid_symbols),
    }


def _save(result: dict) -> None:
    raw = json.dumps(result, separators=(",", ":"))
    _mem[KEY] = raw
    try:
        from src.data.redis_store import _get_redis
        r = _get_redis()
        if r is not None:
            r.set(KEY, raw)
    except Exception as e:
        logger.warning("Whole market: could not store the scan: %s", str(e)[:120])
    _state.update(stored=result, loaded_at=time.time())


def load(force: bool = False) -> dict | None:
    """The last stored build, from memory for LOAD_SECONDS, then Redis."""
    if not force and _state["stored"] is not None and time.time() - _state["loaded_at"] < LOAD_SECONDS:
        return _state["stored"]
    raw = None
    read_ok = True
    try:
        from src.data.redis_store import _get_redis
        r = _get_redis()
        raw = r.get(KEY) if r is not None else None
    except Exception as e:
        read_ok = False
        logger.warning("Whole market: could not read the stored scan: %s", str(e)[:120])
    raw = raw or _mem.get(KEY)
    try:
        stored = json.loads(raw) if raw else None
    except (TypeError, ValueError):
        stored = None
    if stored is not None or _state["stored"] is None:
        _state.update(stored=stored, loaded_at=time.time())
    # Nothing in hand and the read failed: whether a build is stored is not
    # known. That is not "none stored" (see due).
    _state["unread"] = not read_ok and _state["stored"] is None
    return _state["stored"]


def _age_days(stored: dict | None, now_et: datetime) -> float | None:
    try:
        built = datetime.fromisoformat(stored["built_at"])
    except Exception:
        return None
    return (now_et - built.astimezone(now_et.tzinfo)).total_seconds() / 86400


def due(now_et: datetime, stored: dict | None) -> bool:
    """A build is due with none stored (any time), or when the stored one is
    REFRESH_DAYS old and it is a quiet time; not within RETRY_AFTER of a failure."""
    if time.time() - _state["failed_at"] < RETRY_AFTER:
        return False
    if stored is None and _state.get("unread"):
        # The stored build could not be read (load). Taken for "none stored",
        # one failed read after a restart started the weekly scan at once, in
        # market hours, ahead of the pattern scan. The next check reads again;
        # at a quiet time a build may start, so a store that stays down does
        # not leave the page empty for good.
        return is_quiet(now_et)
    age = _age_days(stored, now_et)
    if stored is None or age is None:
        return True
    return age >= REFRESH_DAYS and is_quiet(now_et)


def refresh_in_background(now: datetime | None = None) -> bool:
    """Start a build in a thread unless one is running; True when started."""
    if not _lock.acquire(blocking=False):
        return False

    def work():
        try:
            from src import heavy
            if heavy.should_skip("whole market scan"):      # memory already high: the next check tries again
                return
            result = heavy.run("whole market scan", build, now)
            _save(result)
            _state["error"] = None
            s = result.get("summary") or {}
            logger.info("Whole market: %s liquid stocks, %s pass, in %ss", s.get("liquid"), s.get("passed"),
                        result.get("took_seconds"))
        except Exception as e:
            _state.update(failed_at=time.time(), error=str(e)[:200])
            logger.warning("Whole market: build failed, keeping the last one: %s", str(e)[:120])
        finally:
            _lock.release()

    try:
        threading.Thread(target=work, name="whole-market", daemon=True).start()
    except Exception as e:                     # do not keep the lock
        _lock.release()
        logger.warning("Whole market: build not started: %s", str(e)[:120])
        return False
    return True


def maybe_refresh(now: datetime | None = None) -> bool:
    """From the intraday loop: start a build when one is due. Never raises."""
    try:
        now_et = (now or datetime.now(tz=_et())).astimezone(_et())
        if due(now_et, load()):
            return refresh_in_background(now)
    except Exception as e:
        logger.warning("Whole market: refresh check failed: %s", str(e)[:120])
    return False


def _sort_key(sort: str):
    if sort == "t":
        return lambda r: (r["t"] if r["t"] is not None else -99, r["typical_night"])
    if sort == "up":
        return lambda r: (r["up"], r["typical_night"])
    if sort == "recent":
        return lambda r: (r["net20"], r["typical_night"])
    if sort == "net100":
        return lambda r: (r["net100"], r["typical_night"])
    if sort == "avg":
        return lambda r: (r["avg_night"], r["typical_night"])
    return lambda r: (r["typical_night"], r["t"] if r["t"] is not None else -99)


def view(sort: str = "typical", limit: int = 100, now: datetime | None = None) -> dict:
    """GET /whole-market: the stored build, sorted; starts a build when one
    is due (the answer then says so). Never raises."""
    sort = sort if sort in SORTS else "typical"
    limit = max(1, min(KEEP, int(limit)))
    now_et = (now or datetime.now(tz=_et())).astimezone(_et())
    stored = load()
    building = _lock.locked()
    if due(now_et, stored):
        building = refresh_in_background(now) or building
    rules = ("Every common stock on the main US exchanges at $%g or more trading $%gM or more a day (funds, "
             "ETFs, preferreds, notes, units and warrants left out). It passes when its typical night (without "
             "the biggest and smallest 5%%) beats SPY's over the last %d nights, both halves of them averaged "
             "above zero, and it is up after costs over the %d and the last %d."
             % (MIN_PRICE, MIN_DOLLAR_VOLUME / 1e6, SESSIONS, SESSIONS, RECENT))
    if stored is None:
        failed = _state["error"] and not building
        if failed:
            note = "The whole-market scan failed; it will be tried again within the hour"
        elif _state.get("unread") and not building:
            # nothing is being built: it used to say "being built" here
            note = "The stored whole-market scan could not be read just now; trying again"
        else:
            note = "The whole-market scan is being built; it takes a minute or two"
        return {"ok": False, "retry": True, "building": building, "rows": [], "sort": sort, "rules": rules,
                "note": note}
    rows = sorted(stored.get("rows") or [], key=_sort_key(sort), reverse=True)[:limit]
    age = _age_days(stored, now_et)
    return {"ok": True, "retry": False, "building": building, "sort": sort, "rules": rules,
            "built_at": stored.get("built_at"), "through": stored.get("through"),
            "age_days": None if age is None else round(age, 1), "took_seconds": stored.get("took_seconds"),
            "cost_bp": stored.get("cost_bp"), "night_cost": stored.get("night_cost"),
            "summary": stored.get("summary") or {}, "rows": rows,
            "note": "Past nights, rebuilt weekly. Not a forecast: with this many stocks some look good by luck."}
