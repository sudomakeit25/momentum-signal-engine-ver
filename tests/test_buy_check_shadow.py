"""Buy now? on every stock every 30 minutes (src/scanner/buy_check_shadow.py). No network."""

from datetime import datetime

import pytest

from src.scanner import buy_check as bc
from src.scanner import buy_check_shadow as sh
from src.scanner import scorecard as sc
from src.scanner.intraday_movers import ET
from src.scanner.intraday_patterns import IntradayPattern

NOW = datetime(2026, 12, 14, 11, 0, tzinfo=ET)
HOLD = {"verdict": "hold", "grade": "C", "trend": "bullish"}
AVOID = {"verdict": "avoid", "grade": "F", "trend": "bearish"}
GOOD = {"n": 60, "right_pct": 55.0, "avg_move": 0.4, "n_r": 40, "avg_r": 0.2, "avg_r_net": 0.18}


def pat(symbol, kind, trigger, extreme, move=-5.0):
    action = "SELL" if kind in ("breakdown", "inverted_v") else "BUY"
    p = IntradayPattern(symbol=symbol, pattern_type=kind, action=action, trigger_price=trigger,
                        extreme_price=extreme, move_pct=move, recovery_pct=40.0, volume_confirmed=True,
                        detected_at=NOW)
    from src.scanner import trade_plan
    trade_plan.attach([p], {symbol: trigger + 1})
    return p


@pytest.fixture
def world(monkeypatch):
    st = {"daily": {"AAA": HOLD, "BBB": HOLD, "CCC": AVOID, "DDD": HOLD, "EEE": HOLD}, "daily_calls": [],
          "live": {"AAA": 99.0, "BBB": 94.5, "CCC": 50.0, "DDD": 20.0}, "records": {("v_reversal", "up"): GOOD}}
    monkeypatch.setattr(sh, "_state", {"last_tick": 0.0, "day": None, "daily": {}})
    monkeypatch.setattr(sh, "_store", sc.Store(sh.KEY, sh.MAX_RECORDS, 100_000))
    monkeypatch.setattr(sc, "_get_redis", lambda: None)
    monkeypatch.setattr(sc, "_mem", None)
    monkeypatch.setattr(sh, "_daily_batch", lambda syms: st["daily_calls"].append(list(syms)) or
                        {s: st["daily"].get(s) for s in syms})
    from src.data import live_price
    st["live_calls"] = []
    monkeypatch.setattr(live_price, "last_trades", lambda syms, now=None: st["live_calls"].append(list(syms)) or
                        {s: st["live"][s] for s in syms if s in st["live"]})
    monkeypatch.setattr(bc, "track_records", lambda now=None: st["records"])
    from src.notifications import alert_mute
    monkeypatch.setattr(alert_mute, "muted", lambda now=None: {})
    return st


def by_symbol():
    return {r["symbol"]: r for r in sc._load(sh.store())}


def test_every_stock_gets_a_verdict_in_its_own_store(world):
    patterns = [pat("AAA", "v_reversal", 98.0, 95.0), pat("BBB", "breakdown", 94.0, 100.0, -6.0)]
    chop = {"AAA": {"score": 30, "choppy": False}, "BBB": {"score": 20, "choppy": False}}
    assert sh.tick(["AAA", "BBB", "CCC", "DDD", "EEE"], patterns, chop, now=NOW) == 4     # EEE: no price
    recs = by_symbol()
    assert (recs["AAA"]["kind"], recs["AAA"]["direction"]) == (bc.KIND, "up")           # BUY
    # a V's plan: its stop, then the close (no target)
    assert recs["AAA"]["price"] == 99.0 and recs["AAA"]["stop"] == 95.0 and recs["AAA"]["target"] is None
    assert recs["AAA"]["setup"] == "v_reversal" and recs["AAA"]["daily"] == "hold" and recs["AAA"]["chop"] == 30
    assert (recs["BBB"]["kind"], recs["BBB"]["direction"]) == (bc.KIND, "down")         # falling setup: AVOID
    assert recs["BBB"]["stop"] is None and recs["BBB"]["setup"] == "breakdown"
    assert (recs["CCC"]["kind"], recs["CCC"]["direction"]) == (bc.KIND, "down")         # no setup, daily avoid
    assert "setup" not in recs["CCC"] and recs["CCC"]["daily"] == "avoid"
    assert (recs["DDD"]["kind"], recs["DDD"]["direction"]) == (sh.WAIT_KIND, "up")      # nothing to do: WAIT
    assert sc._load() == []                                                             # the alerts' store is untouched


def test_a_buy_setup_it_holds_back_is_kept_with_its_plan_and_why(world):
    world["records"] = {("v_reversal", "up"): {**GOOD, "avg_r_net": -0.38}}
    sh.tick(["AAA", "DDD"], [pat("AAA", "v_reversal", 98.0, 95.0)], {}, now=NOW)
    recs = by_symbol()
    assert (recs["AAA"]["kind"], recs["AAA"]["direction"]) == (sh.BLOCKED_KIND, "up")
    assert recs["AAA"]["why"] == "lost" and recs["AAA"]["stop"] == 95.0 and recs["AAA"]["target"] is None
    assert recs["DDD"]["kind"] == sh.WAIT_KIND and "why" not in recs["DDD"] and recs["DDD"]["stop"] is None


def test_held_back_later_in_the_day_is_kept_beside_the_mornings_wait(world, monkeypatch):
    clock = [10_000.0]
    monkeypatch.setattr(sh.time, "time", lambda: clock[0])
    sh.tick(["AAA"], [], {}, now=NOW)                                                  # 11:00: nothing, a WAIT
    clock[0] += sh.EVERY_SECONDS
    sh.tick(["AAA"], [pat("AAA", "v_reversal", 98.0, 95.0)], {"AAA": {"score": 80, "choppy": True}}, now=NOW)
    kinds = sorted(r["kind"] for r in sc._load(sh.store()))
    assert kinds == [sh.BLOCKED_KIND, sh.WAIT_KIND]
    assert next(r for r in sc._load(sh.store()) if r["kind"] == sh.BLOCKED_KIND)["why"] == "choppy"


def test_without_a_live_price_the_chart_price(world):
    world["live"].pop("AAA")
    sh.tick(["AAA"], [pat("AAA", "v_reversal", 98.0, 95.0)], {}, now=NOW)
    assert by_symbol()["AAA"]["price"] == 99.0          # the plan's entry (trigger + 1 in this test)


def test_every_thirty_minutes_in_the_checks_hours(world, monkeypatch):
    clock = [10_000.0]
    monkeypatch.setattr(sh.time, "time", lambda: clock[0])
    assert sh.due(NOW) and sh.tick(["DDD"], [], {}, now=NOW) == 1
    assert not sh.due(NOW) and sh.tick(["AAA"], [], {}, now=NOW) == 0                  # too soon: not even priced
    assert world["live_calls"] == [["DDD"]]
    clock[0] += sh.EVERY_SECONDS
    assert sh.due(NOW) and sh.tick(["DDD"], [], {}, now=NOW) == 0                      # ran; WAIT already logged today
    assert len(world["live_calls"]) == 2
    closed = datetime(2026, 12, 14, 15, 50, tzinfo=ET)
    clock[0] += sh.EVERY_SECONDS
    assert not sh.due(closed) and sh.tick(["AAA"], [], {}, now=closed) == 0           # after 15:45: nothing
    assert len(world["live_calls"]) == 2
    assert not sh.due(datetime(2026, 12, 12, 11, 0, tzinfo=ET))                         # Saturday


def test_daily_ratings_once_a_day_and_for_new_stocks(world, monkeypatch):
    clock = [10_000.0]
    monkeypatch.setattr(sh.time, "time", lambda: clock[0])
    sh.tick(["AAA", "DDD"], [], {}, now=NOW)
    clock[0] += sh.EVERY_SECONDS
    sh.tick(["AAA", "DDD", "CCC"], [], {}, now=NOW)
    clock[0] += sh.EVERY_SECONDS
    sh.tick(["AAA", "CCC"], [], {}, now=datetime(2026, 12, 15, 11, 0, tzinfo=ET))       # the next day
    assert world["daily_calls"] == [["AAA", "DDD"], ["CCC"], ["AAA", "CCC"]]


def test_without_daily_bars_it_tries_next_cycle(world, monkeypatch):
    """Judged without the daily ratings, AVOIDs would be logged as WAITs for the day."""
    monkeypatch.setattr(sh, "_daily_batch", lambda syms: 1 / 0)
    assert sh.tick(["CCC"], [], {}, now=NOW) == 0 and by_symbol() == {} and sh.due(NOW)
    monkeypatch.setattr(sh, "_daily_batch", lambda syms: {s: world["daily"].get(s) for s in syms})
    sh.tick(["CCC"], [], {}, now=NOW)
    assert by_symbol()["CCC"]["direction"] == "down"            # rated avoid: an AVOID after all


def test_an_unreadable_scorecard_waits_for_the_next_cycle(world):
    world["records"] = {("_meta", ""): {"available": False}}
    assert sh.tick(["AAA"], [pat("AAA", "v_reversal", 98.0, 95.0)], {}, now=NOW) == 0
    assert by_symbol() == {} and sh.due(NOW)


def test_never_raises(world, monkeypatch):
    from src.data import live_price
    monkeypatch.setattr(live_price, "last_trades", lambda syms, now=None: 1 / 0)
    assert sh.tick(["AAA"], [], {}, now=NOW) == 0


def test_daily_batch_reads_one_fetch(monkeypatch):
    import pandas as pd
    from src.data import client
    from src.scanner import analyzer
    fetched, analysed = [], []
    frame = pd.DataFrame({"close": [1.0]})
    monkeypatch.setattr(client, "get_multi_bars", lambda syms, days=0: fetched.append((list(syms), days)) or
                        {"AAA": frame, "SPY": frame})
    monkeypatch.setattr(analyzer, "analyze_symbol", lambda s, df=None, spy_df=None: analysed.append(s) or
                        {"verdict": "hold", "grade": "C", "trend": "bullish", "price": 1})
    out = sh._daily_batch(["AAA", "BBB"])
    assert fetched == [(["AAA", "BBB", "SPY"], sh.DAILY_DAYS)] and analysed == ["AAA"]
    assert out == {"AAA": {"verdict": "hold", "grade": "C", "trend": "bullish"}, "BBB": None}


def test_refresh_scores_the_shadow_store(monkeypatch):
    seen = []
    monkeypatch.setattr(sc, "refresh_outcomes", lambda now=None, min_interval=0, store=None: seen.append((min_interval, store)) or 3)
    assert sh.refresh() == 3 and seen == [(sh.REFRESH_SECONDS, sh.store())]
    monkeypatch.setattr(sc, "refresh_outcomes", lambda **k: 1 / 0)
    assert sh.refresh() == 0


def test_the_loops_run_it():
    import inspect
    from src import main
    loop = inspect.getsource(main._intraday_scan_loop)
    # after the patterns' alerts went out, so they never wait for it
    assert loop.index("dispatch_intraday_patterns(new_patterns)") < loop.index("buy_check_shadow.tick")
    assert loop.index("buy_check_shadow.tick") < loop.index("--- Intraday movers screen")
    assert "buy_check_shadow.due()" in loop
    src = inspect.getsource(main)
    assert src.index('"scorecard outcomes", scorecard.refresh_outcomes') < src.index("buy_check_shadow.refresh)")



def test_summary_by_verdict(world):
    """The summary counts 30 days back from the real date, so the verdicts
    are kept on New York's last weekday (a Saturday or Sunday has no session
    to keep one in, and this failed all weekend)."""
    from datetime import timedelta
    day = datetime.now(tz=ET)
    while day.weekday() > 4:
        day -= timedelta(days=1)
    patterns = [pat("AAA", "v_reversal", 98.0, 95.0)]
    sh.tick(["AAA", "CCC", "DDD"], patterns, {}, now=day.replace(hour=11, minute=0, second=0, microsecond=0))
    s = sh.summary()
    assert s["ok"] and s["records"] == 3 and set(s["by_verdict"]) == {"buy", "avoid", "wait"}
    assert s["by_verdict"]["buy"]["alerts"] == 1 and s["latest"]


def test_the_route(world, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.api.routes import router
    monkeypatch.setattr(sh, "summary", lambda days=30: {"ok": True, "days": days})
    app = FastAPI()
    app.include_router(router)
    c = TestClient(app)
    assert c.get("/buy-check-record?days=10").json() == {"ok": True, "days": 10}
    assert c.get("/buy-check-record?days=99").status_code == 422
    routes = [getattr(r, "path", "") for r in router.routes]
    assert routes.index("/buy-check-record") < routes.index("/buy-check/{symbol}")


def test_summary_never_raises(monkeypatch):
    monkeypatch.setattr(sc, "_load", lambda store=None: 1 / 0)
    assert sh.summary()["ok"] is False
