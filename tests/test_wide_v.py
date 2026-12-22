"""Whole-market V-reversals (src/scanner/wide_v.py). No network."""

from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from src.scanner import intraday_patterns as ip
from src.scanner import wide_v

NOW = datetime(2026, 4, 23, 19, 0, tzinfo=timezone.utc)      # 15:00 New York; the bars are 18:00-18:55 UTC


def bars(closes, volumes=None):
    volumes = volumes or [100_000] * len(closes)
    t0 = datetime(2026, 4, 23, 18, 0, tzinfo=timezone.utc)
    rows = []
    for i, (c, v) in enumerate(zip(closes, volumes)):
        prev = closes[i - 1] if i else c
        rows.append({"open": prev, "high": max(prev, c) * 1.001, "low": min(prev, c) * 0.999, "close": c, "volume": v})
    return pd.DataFrame(rows, index=[t0 + timedelta(minutes=5 * i) for i in range(len(closes))])


def v_shape(drop_pct, start=100.0, confirmed=True):
    """Down drop_pct% over 6 bars, then back up half of it."""
    low = start * (1 - drop_pct / 100)
    down = [start - (start - low) * i / 5 for i in range(6)]
    up = [low + (start - low) * 0.5 * i / 5 for i in range(1, 7)]
    return bars(down + up, volumes=[100] * 6 + ([200] * 6 if confirmed else [50] * 6))


FLAT = bars([100.0, 100.2, 99.9, 100.1, 99.8, 100.3, 99.9, 100.1, 100.0, 99.9, 100.1, 100.0])


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(wide_v, "_state", {"last": 0.0})


def market(monkeypatch, frames, liquid=None, rows=None, calls=None):
    from src.scanner import whole_market
    stored = {"rows": [{"symbol": s} for s in (rows or [])]}
    if liquid is not None:
        stored["liquid_symbols"] = liquid
    monkeypatch.setattr(whole_market, "load", lambda force=False: stored)

    def fetch(symbols, **kw):
        if calls is not None:
            calls.append(list(symbols))
        return {s: frames[s] for s in symbols if s in frames}

    monkeypatch.setattr(wide_v.client, "get_intraday_multi_bars", fetch)


# ---- which stocks

def test_the_liquid_stocks_the_core_scan_leaves_out(monkeypatch):
    market(monkeypatch, {}, liquid=["AAA", "BBB", "CCC", "BBB"], rows=["ZZZ"])
    assert wide_v.universe(["BBB"]) == ["AAA", "CCC"]


def test_before_a_build_has_the_list_the_stored_rows(monkeypatch):
    market(monkeypatch, {}, rows=["XXX", "YYY", None])
    assert wide_v.universe(["YYY"]) == ["XXX"]
    from src.scanner import whole_market
    monkeypatch.setattr(whole_market, "load", lambda force=False: None)
    assert wide_v.universe([]) == []


def test_a_pass_every_15_minutes():
    assert wide_v.due(now=1000.0)
    wide_v._state["last"] = 1000.0
    assert not wide_v.due(now=1000.0 + wide_v.EVERY_SECONDS - 1)
    assert wide_v.due(now=1000.0 + wide_v.EVERY_SECONDS)


# ---- finding and choosing

def test_finds_volume_confirmed_vs_and_marks_them_wide(monkeypatch):
    frames = {"BIG": v_shape(8), "SMALL": v_shape(3.5), "THIN": v_shape(8, confirmed=False), "FLAT": FLAT}
    market(monkeypatch, frames, liquid=list(frames) + ["NOBARS"])
    found = wide_v.scan([], now=NOW)
    assert {p.symbol for p in found} == {"BIG", "SMALL"}
    assert all(p.pattern_type == "v_reversal_wide" and p.universe == "wide" for p in found)
    by = {p.symbol: p for p in found}
    assert by["BIG"].send is True and by["SMALL"].send is False          # under a 5% drop: scored, not sent
    assert by["BIG"].to_dict()["universe"] == "wide"


def test_at_most_five_sent_a_pass_the_biggest_drops_first(monkeypatch):
    frames = {f"S{i}": v_shape(5 + i) for i in range(8)}
    market(monkeypatch, frames, liquid=list(frames))
    found = wide_v.scan([], now=NOW)
    sent = sorted(p.symbol for p in found if p.send)
    assert len(found) == 8 and sent == ["S3", "S4", "S5", "S6", "S7"]


def test_only_new_vs_take_the_slots():
    """The review: Vs found again on later passes took the five slots, so a
    new one was marked unsent, then seen, and never sent."""
    found = [ip.IntradayPattern(f"S{i}", "v_reversal", "BUY", 1, 1, -(10 + i), 1, True, NOW) for i in range(6)]
    new = ip.IntradayPattern("NEW", "v_reversal", "BUY", 1, 1, -5.1, 1, True, NOW)
    seen = {f"S{i}:v_reversal_wide" for i in range(6)}
    wide_v.choose(found + [new], seen)
    assert new.send is True and not any(p.send for p in found)


def test_at_most_eight_a_day_counted_from_the_seen_keys():
    """Kept with the day's seen keys (in Redis), so a restart does not reset it."""
    found = [ip.IntradayPattern(f"S{i}", "v_reversal", "BUY", 1, 1, -(10 + i), 1, True, NOW) for i in range(5)]
    six = {f"WS:X{i}" for i in range(6)}
    wide_v.choose(found, six)
    assert sorted(p.symbol for p in found if p.send) == ["S3", "S4"]           # 2 left of 8, the biggest drops
    wide_v.choose(found, six | {"WS:X6", "WS:X7"})
    assert not any(p.send for p in found)
    wide_v.choose(found, frozenset())                                           # a new day: the keys are cleared
    assert sum(p.send for p in found) == 5
    assert wide_v.sent_today({"WS:A", "A:v_reversal", "B:v_reversal_wide"}) == 1


def test_a_core_v_already_seen_is_not_sent_again_as_a_wide_one():
    """The review: a restart can drop a stock from the core list after its V was sent."""
    xyz = ip.IntradayPattern("XYZ", "v_reversal", "BUY", 1, 1, -7, 1, True, NOW)
    abc = ip.IntradayPattern("ABC", "v_reversal", "BUY", 1, 1, -6, 1, True, NOW)
    wide_v.choose([xyz, abc], {"XYZ:v_reversal"})
    assert xyz.send is False and abc.send is True


def test_a_drop_of_exactly_5_can_be_sent():
    p = ip.IntradayPattern("X", "v_reversal", "BUY", 1, 1, -5.0, 1, True, NOW)
    q = ip.IntradayPattern("Y", "v_reversal", "BUY", 1, 1, -4.99, 1, True, NOW)
    wide_v.choose([p, q])
    assert p.send is True and q.send is False


def test_the_core_scans_stocks_are_not_scanned_again(monkeypatch):
    calls = []
    market(monkeypatch, {"BIG": v_shape(8)}, liquid=["BIG", "CORE"], calls=calls)
    assert [p.symbol for p in wide_v.scan(["CORE"], now=NOW)] == ["BIG"]
    assert calls == [["BIG"]]


def test_fetched_200_at_a_time_and_a_failed_chunk_is_skipped(monkeypatch):
    names = [f"T{i:04d}" for i in range(450)]
    frames = {"T0000": v_shape(8), "T0300": v_shape(9)}
    from src.scanner import whole_market
    monkeypatch.setattr(whole_market, "load", lambda force=False: {"liquid_symbols": names})
    calls = []

    def fetch(symbols, **kw):
        calls.append(len(symbols))
        if "T0000" in symbols:
            raise RuntimeError("alpaca error")
        return {s: frames[s] for s in symbols if s in frames}

    monkeypatch.setattr(wide_v.client, "get_intraday_multi_bars", fetch)
    found = wide_v.scan([], now=NOW)
    assert calls == [200, 200, 50] and [p.symbol for p in found] == ["T0300"]


def test_its_bars_are_not_left_in_the_fetch_cache(monkeypatch):
    """Ten chunks of bars held between passes would be about 2,000 stocks'
    worth of memory on a 512 MB host."""
    from src.data import client
    names = ["AAA", "BBB"]
    key = f"intraday_{'_'.join(sorted(names))}_{ip.DEFAULT_WINDOW_MINUTES + 30}_{ip.DEFAULT_TIMEFRAME_MINUTES}"

    def fetch(symbols, minutes_back=0, timeframe_minutes=0):
        # the real fetch caches under this key (src/data/client.py)
        client._intraday_cache[f"intraday_{'_'.join(sorted(symbols))}_{minutes_back}_{timeframe_minutes}"] = (0.0, {})
        return {}

    from src.scanner import whole_market
    monkeypatch.setattr(whole_market, "load", lambda force=False: {"liquid_symbols": names})
    monkeypatch.setattr(wide_v.client, "get_intraday_multi_bars", fetch)
    monkeypatch.setattr(client, "_intraday_cache", {"other": (0.0, {})})
    wide_v.scan([], now=NOW)
    assert key not in client._intraday_cache and "other" in client._intraday_cache


def test_a_pass_is_timed_from_its_start(monkeypatch):
    market(monkeypatch, {}, liquid=[])
    wide_v.scan([], now=NOW)
    assert not wide_v.due()


# ---- the weekly build keeps every liquid stock

def test_the_weekly_build_keeps_its_liquid_list(monkeypatch):
    from datetime import date
    from src.scanner import gap_stats, overnight_picks, whole_market
    monkeypatch.setattr(whole_market, "pick_stocks", lambda assets: (["AAA", "BBB", "CCC"], {}, 0, 0))
    monkeypatch.setattr(whole_market, "_assets", lambda: [])
    spy = pd.Series([0.1] * 100, index=pd.RangeIndex(100))
    monkeypatch.setattr(gap_stats, "night_moves", lambda bars, before, n: spy)
    monkeypatch.setattr(whole_market, "_bars", lambda syms, start, end: {s: pd.DataFrame({"close": [1.0]}) for s in syms})
    monkeypatch.setattr(overnight_picks, "night_cost", lambda: 0.04)
    rows = {"AAA": {"passes": True, "t": 1.0, "typical_night": 0.1}, "BBB": None,
            "CCC": {"passes": False, "t": 0.5, "typical_night": 0.0}}
    monkeypatch.setattr(whole_market, "stock_row", lambda sym, *a, **k: dict(rows[sym]) if rows.get(sym) else None)
    monkeypatch.setattr(whole_market, "PAUSE_SECONDS", 0)
    out = whole_market.build(now=datetime(2026, 12, 19, 12, 0, tzinfo=whole_market._et()))
    assert out["liquid_symbols"] == ["AAA", "CCC"]                       # liquid, passing or not
    assert len(out["rows"]) == 1 and out["summary"]["liquid"] == 2


# ---- the loop and the alert

def test_a_sent_wide_v_counts_and_marks_the_core_v_seen():
    """The same V is not sent twice when the stock later joins the core scan;
    an unsent wide V blocks nothing (it has its own key)."""
    from src.main import _mark_wide_sent
    core = ip.IntradayPattern("A", "v_reversal", "BUY", 1, 1, -8, 1, True, NOW)
    wide = ip.IntradayPattern("B", "v_reversal_wide", "BUY", 1, 1, -8, 1, True, NOW, universe="wide")
    seen = set()
    assert _mark_wide_sent([core, wide], seen) == 1
    assert seen == {"B:v_reversal", "WS:B"} and wide_v.sent_today(seen) == 1
    assert _mark_wide_sent([core], seen) == 0 and wide_v.sent_today(seen) == 1


def test_the_loop_holds_back_unsent_wide_vs():
    from src.main import _split_unsent
    a = ip.IntradayPattern("A", "v_reversal", "BUY", 1, 1, -8, 1, True, NOW)
    b = ip.IntradayPattern("B", "v_reversal", "BUY", 1, 1, -4, 1, True, NOW, universe="wide", send=False)
    c = ip.IntradayPattern("C", "breakout", "BUY", 1, 1, 3, 1, True, NOW)
    assert _split_unsent([a, b, c]) == ([a, c], [b])
    assert _split_unsent([]) == ([], [])


def test_the_alert_says_where_a_v_came_from():
    from src.notifications.dispatcher import _format_intraday_body
    core = ip.IntradayPattern("AAA", "v_reversal", "BUY", 10.0, 9.0, -8.0, 4.0, True, NOW)
    wide = ip.IntradayPattern("BBB", "v_reversal", "BUY", 20.0, 18.0, -7.0, 3.0, True, NOW, universe="wide")
    body = _format_intraday_body([core, wide])
    lines = body.splitlines()
    assert lines[1].endswith("(-8.0%/+4.0%)") and lines[2].endswith("(whole-market scan)")


def test_wide_vs_are_not_judged_by_the_core_vs_auto_mute():
    """The review: scored as v_reversal, a flood of them could auto-mute the core V alert."""
    from src.notifications import alert_mute
    assert "v_reversal" in alert_mute.SENT_KINDS and wide_v.WIDE_KIND not in alert_mute.SENT_KINDS


def test_a_wide_v_gets_the_v_trade_plan_and_glyph():
    from src.notifications.dispatcher import _intraday_arrow
    from src.scanner import buy_check, trade_plan
    p = ip.IntradayPattern("B", "v_reversal_wide", "BUY", 10.0, 9.0, -8.0, 4.0, True, NOW, universe="wide")
    assert trade_plan.stop_level(p) == 9.0 and _intraday_arrow("v_reversal_wide") == "V↑"
    assert "v_reversal_wide" in buy_check.BUY_SIDE


def test_a_pass_skips_vs_already_seen_when_choosing(monkeypatch):
    frames = {"OLD": v_shape(12), "NEW": v_shape(6)}
    market(monkeypatch, frames, liquid=list(frames))
    found = {p.symbol: p for p in wide_v.scan([], frozenset({"OLD:v_reversal_wide"}), now=NOW)}
    assert found["NEW"].send is True and found["OLD"].send is False
