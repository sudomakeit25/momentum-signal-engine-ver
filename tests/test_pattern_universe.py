"""The intraday pattern and gap scans add today's most traded stocks and
biggest movers to the daily-scan list (src/scanner/pattern_universe.py)."""

from __future__ import annotations

import inspect
import math
from datetime import datetime

import pandas as pd
import pytest

from src.data import most_actives as ma
from src.scanner import pattern_universe as pu
from src.scanner.intraday_movers import ET

REAL_FETCH_MOVERS = ma._fetch_movers   # kept before conftest replaces it for every test
NOW = datetime(2026, 12, 3, 9, 55, tzinfo=ET)


DAY = pd.Timedelta(days=1)


def _daily(close: float, dollar_volume: float, sessions: int = 25, today: tuple | None = (999.0, 1e12)):
    """Daily bars: `sessions` before NOW's date at `close`, trading
    `dollar_volume` a day, then (by default) a wild bar for today itself.
    Stamped like Alpaca's: UTC, at midnight New York time (05:00 in winter)."""
    end = pd.Timestamp(NOW.date()).tz_localize("UTC") + pd.Timedelta(hours=5)
    idx = [end - DAY * k for k in range(sessions, 0, -1)]
    rows = [{"open": close, "high": close, "low": close, "close": close, "volume": dollar_volume / close}
            for _ in idx]
    if today is not None:
        idx.append(end)
        rows.append({"open": today[0], "high": today[0], "low": today[0], "close": today[0],
                     "volume": today[1] / today[0]})
    return pd.DataFrame(rows, index=pd.DatetimeIndex(idx))


LIQUID = (50.0, 100e6)


@pytest.fixture
def lists(monkeypatch):
    """Serve fixed screener lists and daily bars; record the daily-bar requests."""
    state = {"movers": [], "active": [], "daily": {}, "asked": [], "error": None}

    def fetch_movers(top):
        assert top == ma.MOVERS_TOP
        return list(state["movers"])

    def multi_bars(symbols, timeframe=None, days=None, **kw):
        assert str(timeframe).lower().startswith("1day") and days >= pu.AVG_SESSIONS
        state["asked"].append(list(symbols))
        if state["error"]:
            raise state["error"]
        out = {}
        for s in symbols:
            spec = state["daily"].get(s)
            if spec is not None:
                out[s] = spec if isinstance(spec, pd.DataFrame) else _daily(*spec)
        return out

    monkeypatch.setattr(ma, "_fetch_movers", fetch_movers)
    monkeypatch.setattr(ma, "_fetch", lambda top: list(state["active"]))
    monkeypatch.setattr(pu.client, "get_multi_bars", multi_bars)
    monkeypatch.setattr(pu, "_daily_cache", {})
    monkeypatch.setattr(pu, "_added", {})
    return state


# --- the combined list ----------------------------------------------------------

def test_clsk_off_the_daily_list_is_scanned_when_it_is_among_the_most_traded(lists):
    """CLSK is not on the fixed 159-stock list. On 2026-12-03 it was busy:
    prior close $5.81, about $116M a day."""
    lists["active"] = ["NVDA", "CLSK", "TSLA"]
    lists["daily"] = {"CLSK": (5.81, 116e6), "TSLA": (430.0, 20e9)}
    symbols, added = pu.pattern_universe(["NVDA", "AMD"], now=NOW)
    assert symbols == ["NVDA", "AMD", "CLSK", "TSLA"]
    assert added == {"movers": 0, "most_traded": 2}


def test_base_first_then_movers_then_most_traded_each_once(lists):
    lists["movers"] = [("AGXI", 39.8), ("XHG", 6.07), ("AMD", 210.0)]
    lists["active"] = ["XHG", "SOXL", "AMD", "SOXL", "MU"]
    lists["daily"] = {s: LIQUID for s in ("AGXI", "XHG", "SOXL", "MU")}
    symbols, added = pu.pattern_universe(["AMD", "NVDA", "AMD"], now=NOW)
    assert symbols == ["AMD", "NVDA", "AGXI", "XHG", "SOXL", "MU"]
    assert added == {"movers": 2, "most_traded": 2}
    assert lists["asked"] == [["AGXI", "XHG", "SOXL", "MU"]]     # only the new ones, in one request


@pytest.mark.parametrize("close, kept", [(3.0, True), (2.99, False)])
def test_prior_close_floor(lists, close, kept):
    lists["active"] = ["ABCD"]
    lists["movers"] = [("WXYZ", 10.0)]
    lists["daily"] = {"ABCD": (close, 100e6), "WXYZ": (close, 100e6)}
    symbols, _ = pu.pattern_universe([], now=NOW)
    assert ("ABCD" in symbols) is kept and ("WXYZ" in symbols) is kept


def test_a_mover_under_the_floor_today_is_not_even_looked_up(lists):
    lists["movers"] = [("ABCD", 2.99)]
    lists["daily"] = {"ABCD": LIQUID}
    assert pu.pattern_universe([], now=NOW) == ([], {"movers": 0, "most_traded": 0})
    assert lists["asked"] == []


@pytest.mark.parametrize("shares, kept", [(2_000_000, True), (1_999_999, False)])
def test_dollar_volume_floor(lists, shares, kept):
    """$10 x 2,000,000 shares = exactly $20M a day."""
    lists["active"] = ["ABCD"]
    lists["daily"] = {"ABCD": (10.0, 10.0 * shares)}
    symbols, _ = pu.pattern_universe([], now=NOW)
    assert ("ABCD" in symbols) is kept


def test_todays_own_bar_counts_for_neither_floor(lists):
    """Thin for 25 sessions ($5M a day at $2.50), then a $1B day at $9 today:
    judged on the sessions before today, so left out."""
    lists["active"] = ["HOT"]
    lists["daily"] = {"HOT": _daily(2.5, 5e6, today=(9.0, 1e9))}
    assert pu.pattern_universe([], now=NOW)[0] == []


def test_only_the_last_twenty_sessions_count(lists):
    """Busy a month ago, thin for the last 20 sessions: left out."""
    df = _daily(10.0, 1e6, sessions=25, today=None)
    df.iloc[:5, df.columns.get_loc("volume")] = 1e9
    lists["active"] = ["FADED"]
    lists["daily"] = {"FADED": df}
    assert pu.pattern_universe([], now=NOW)[0] == []


def test_a_new_listing_is_judged_on_the_sessions_it_has(lists):
    lists["active"] = ["IPO"]
    lists["daily"] = {"IPO": (30.0, 200e6, 3)}
    assert pu.pattern_universe([], now=NOW)[0] == ["IPO"]


def test_no_daily_bars_means_left_out_and_asked_again_after_half_an_hour(lists, monkeypatch):
    clock = [10_000.0]
    monkeypatch.setattr(pu._time, "time", lambda: clock[0])
    lists["active"] = ["GHOST", "REAL"]
    lists["daily"] = {"REAL": LIQUID}
    assert pu.pattern_universe([], now=NOW)[0] == ["REAL"]
    clock[0] += pu.MISSING_RETRY_SECONDS - 1
    pu.pattern_universe([], now=NOW)
    assert lists["asked"] == [["GHOST", "REAL"]]                  # cached, both
    clock[0] += 2
    lists["daily"]["GHOST"] = LIQUID
    assert pu.pattern_universe([], now=NOW)[0] == ["REAL", "GHOST"]
    assert lists["asked"] == [["GHOST", "REAL"], ["GHOST"]]       # only the miss again


def test_a_new_day_asks_again(lists):
    lists["active"] = ["REAL"]
    lists["daily"] = {"REAL": LIQUID}
    pu.pattern_universe([], now=NOW)
    pu.pattern_universe([], now=NOW + pd.Timedelta(days=1))
    assert lists["asked"] == [["REAL"], ["REAL"]]
    assert list(pu._daily_cache) == [(NOW + pd.Timedelta(days=1)).date()]


def test_warrants_rights_and_sub_dollar_movers_are_left_out(lists):
    """Today's real top of the lists: EMISR (rights, $0.08), COPL.WS, JACS.RT,
    BLUWW ($0.10). Only XHG ($6.07) is a plain ticker over the floor."""
    lists["movers"] = [("EMISR", 0.08), ("COPL.WS", 0.06), ("JACS.RT", 0.0), ("BLUWW", 0.10),
                       ("XHG", 6.07), ("BRK.B", 500.0), ("brk", 500.0), ("", 10.0),
                       ("NAN", math.nan), ("INF", math.inf)]
    lists["daily"] = {s: LIQUID for s in ("XHG", "INF", "NAN", "BLUWW", "BRK.B", "brk", "")}
    symbols, added = pu.pattern_universe([], now=NOW)
    assert symbols == ["XHG"] and added["movers"] == 1


def test_one_list_down_still_adds_the_other(lists, monkeypatch):
    def boom(top):
        raise ConnectionError("down")
    lists["movers"] = [("AGXI", 39.8)]
    lists["active"] = ["CLSK"]
    lists["daily"] = {"AGXI": LIQUID, "CLSK": LIQUID}
    monkeypatch.setattr(ma, "_fetch_movers", boom)
    assert pu.pattern_universe(["AMD"], now=NOW) == (["AMD", "CLSK"], {"movers": 0, "most_traded": 1})
    monkeypatch.setattr(pu, "_added", {})
    monkeypatch.setattr(ma, "_fetch_movers", lambda top: [("AGXI", 39.8)])
    monkeypatch.setattr(ma, "_movers_cache", {"at": 0.0, "rows": [], "failed_at": 0.0})
    monkeypatch.setattr(ma, "_fetch", boom)
    monkeypatch.setattr(ma, "_cache", {"at": 0.0, "symbols": [], "failed_at": 0.0})
    assert pu.pattern_universe(["AMD"], now=NOW) == (["AMD", "AGXI"], {"movers": 1, "most_traded": 0})


def test_screener_down_gives_the_base_list(lists, monkeypatch):
    def boom(top):
        raise ConnectionError("screener down")
    monkeypatch.setattr(ma, "_fetch_movers", boom)
    monkeypatch.setattr(ma, "_fetch", boom)
    assert pu.pattern_universe(["AMD"], now=NOW) == (["AMD"], {"movers": 0, "most_traded": 0})
    assert lists["asked"] == []


def test_daily_bars_down_gives_the_base_list(lists):
    lists["movers"] = [("AGXI", 39.8)]
    lists["active"] = ["CLSK"]
    lists["error"] = ConnectionError("bars down")
    assert pu.pattern_universe(["AMD"], now=NOW) == (["AMD"], {"movers": 0, "most_traded": 0})


# --- additions stay for the day -----------------------------------------------

def test_a_stock_stays_after_it_drops_off_the_lists(lists, monkeypatch):
    """Gapped down 30%, on the losers list at 09:45; won half of it back by
    10:30 and fell off the list (the 50th loser was down 22%): still scanned."""
    lists["movers"] = [("GAPR", 35.0)]
    lists["daily"] = {"GAPR": LIQUID}
    assert pu.pattern_universe(["AMD"], now=NOW)[0] == ["AMD", "GAPR"]
    lists["movers"] = []
    monkeypatch.setattr(ma, "_movers_cache", {"at": 0.0, "rows": [], "failed_at": 0.0})
    later = NOW.replace(hour=10, minute=30)
    assert pu.pattern_universe(["AMD"], now=later) == (["AMD", "GAPR"], {"movers": 1, "most_traded": 0})
    assert lists["asked"] == [["GAPR"]]              # not looked up again
    # later among the most traded: still counted where it was first added
    lists["active"] = ["GAPR"]
    monkeypatch.setattr(ma, "_cache", {"at": 0.0, "symbols": [], "failed_at": 0.0})
    assert pu.pattern_universe(["AMD"], now=later) == (["AMD", "GAPR"], {"movers": 1, "most_traded": 0})


def test_the_next_day_starts_from_the_lists_again(lists, monkeypatch):
    lists["active"] = ["CLSK"]
    lists["daily"] = {"CLSK": LIQUID}
    pu.pattern_universe([], now=NOW)
    lists["active"] = []
    monkeypatch.setattr(ma, "_cache", {"at": 0.0, "symbols": [], "failed_at": 0.0})
    assert pu.pattern_universe([], now=NOW + pd.Timedelta(days=1))[0] == []
    assert list(pu._added) == [(NOW + pd.Timedelta(days=1)).date()]


def test_daily_bars_down_later_keeps_what_was_added(lists, monkeypatch):
    lists["active"] = ["CLSK"]
    lists["daily"] = {"CLSK": LIQUID}
    pu.pattern_universe(["AMD"], now=NOW)
    lists["active"] = ["CLSK", "NEW"]
    monkeypatch.setattr(ma, "_cache", {"at": 0.0, "symbols": [], "failed_at": 0.0})
    lists["error"] = ConnectionError("bars down")
    assert pu.pattern_universe(["AMD"], now=NOW) == (["AMD", "CLSK"], {"movers": 0, "most_traded": 1})


def test_a_kept_stock_that_joins_the_base_list_is_not_repeated(lists):
    lists["active"] = ["CLSK"]
    lists["daily"] = {"CLSK": LIQUID}
    pu.pattern_universe(["AMD"], now=NOW)
    assert pu.pattern_universe(["CLSK", "AMD"], now=NOW) == (["CLSK", "AMD"], {"movers": 0, "most_traded": 0})


def test_at_most_max_added_a_day(lists, monkeypatch):
    monkeypatch.setattr(pu, "MAX_ADDED", 2)
    lists["active"] = ["AAA", "BBB", "CCC"]
    lists["daily"] = {s: LIQUID for s in ("AAA", "BBB", "CCC")}
    assert pu.pattern_universe([], now=NOW)[0] == ["AAA", "BBB"]
    assert pu.pattern_universe([], now=NOW)[0] == ["AAA", "BBB"]


def test_the_full_most_traded_list_whatever_the_movers_screen_uses(lists, monkeypatch):
    """INTRADAY_MOST_ACTIVE_TOP sizes the movers screen's list, not this one."""
    from config.settings import settings
    monkeypatch.setattr(settings, "intraday_most_active_top", 3)
    names = [f"S{chr(65 + i)}{chr(65 + j)}" for i in range(10) for j in range(10)]
    lists["active"] = names
    lists["daily"] = {s: LIQUID for s in names}
    assert len(pu.pattern_universe([], now=NOW)[0]) == 100


def test_nothing_to_add(lists):
    assert pu.pattern_universe(["AMD", "NVDA"], now=NOW) == (["AMD", "NVDA"], {"movers": 0, "most_traded": 0})
    assert pu.pattern_universe([], now=NOW) == ([], {"movers": 0, "most_traded": 0})
    assert lists["asked"] == []                       # no daily bars for nothing


def test_the_base_list_is_not_reordered_or_mutated(lists):
    base = ["ZZZ", "AAA", "MMM"]
    lists["active"] = ["BBB"]
    lists["daily"] = {"BBB": LIQUID}
    symbols, _ = pu.pattern_universe(base, now=NOW)
    assert symbols == ["ZZZ", "AAA", "MMM", "BBB"] and base == ["ZZZ", "AAA", "MMM"]


# --- the movers list itself ------------------------------------------------------

def test_movers_are_cached_for_a_few_minutes(monkeypatch):
    calls = []
    monkeypatch.setattr(ma, "_fetch_movers", lambda top: calls.append(top) or [("AAA", 10.0)])
    assert ma.market_movers(now=1000.0) == ["AAA"]
    assert ma.market_movers(now=1000.0 + ma.TTL - 1) == ["AAA"]
    assert len(calls) == 1
    ma.market_movers(now=1000.0 + ma.TTL + 1)
    assert len(calls) == 2


def test_movers_failure_keeps_the_last_list_then_gives_up(monkeypatch):
    monkeypatch.setattr(ma, "_fetch_movers", lambda top: [("AAA", 10.0)])
    assert ma.market_movers(now=1000.0) == ["AAA"]

    def boom(top):
        raise TimeoutError("slow")
    monkeypatch.setattr(ma, "_fetch_movers", boom)
    assert ma.market_movers(now=1000.0 + ma.TTL + 1) == ["AAA"]             # stale but recent
    assert ma.market_movers(now=1000.0 + ma.TTL + 30) == ["AAA"]            # backing off, still recent
    assert ma.market_movers(now=1000.0 + ma.STALE_OK + 61) == []           # too old
    assert ma.market_movers(now=1000.0 + ma.STALE_OK + 90) == []           # backing off, still too old


def test_movers_failure_with_nothing_cached_is_an_empty_list_and_backs_off(monkeypatch):
    calls = []

    def boom(top):
        calls.append(top)
        raise TimeoutError("slow")
    monkeypatch.setattr(ma, "_fetch_movers", boom)
    assert ma.market_movers(now=5000.0) == []
    assert ma.market_movers(now=5030.0) == []
    assert len(calls) == 1                         # no retry within a minute
    ma.market_movers(now=5061.0)
    assert len(calls) == 2


def test_movers_fetch_asks_for_gainers_and_losers(monkeypatch):
    """The real fetch, with Alpaca's client replaced: gainers then losers."""
    from types import SimpleNamespace
    from alpaca.data.historical import screener

    seen = {}

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def get_market_movers(self, req):
            seen["top"], seen["market"] = req.top, str(req.market_type)
            mk = lambda s, p: SimpleNamespace(symbol=s, price=p)
            return SimpleNamespace(gainers=[mk("UP", 5.0)], losers=[mk("DOWN", 4.0)])

    monkeypatch.setattr(screener, "ScreenerClient", FakeClient)
    assert REAL_FETCH_MOVERS(50) == [("UP", 5.0), ("DOWN", 4.0)]
    assert seen["top"] == 50 and "stocks" in seen["market"].lower()


# --- wiring ---------------------------------------------------------------------

def test_only_the_pattern_gap_and_chop_steps_use_the_wider_list():
    from src import main
    src = inspect.getsource(main._intraday_scan_loop)
    assert "pattern_symbols, added = pattern_universe(symbols)" in src
    assert 'scan_intraday_patterns, pattern_symbols)' in src
    assert 'scan_gap_recoveries, pattern_symbols)' in src
    assert "chop.for_symbols(pattern_symbols," in src
    # the movers screen (paper auto-trader) and spike watch keep the daily-scan list
    assert 'scan_intraday_movers, symbols=symbols)' in src
    assert "symbols + spike_reversal.default_universe()" in src
    assert "spike_reversal.ensure_volume_profile, symbols)" in src
