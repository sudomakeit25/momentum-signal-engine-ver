"""Gap statistics: how often a stock opens above or below the prior close,
and what the gap does that day (src/scanner/gap_stats.py)."""

from __future__ import annotations

import time
from datetime import date, datetime

import pandas as pd
import pytest

from src.scanner import gap_stats as gs
from src.scanner.intraday_movers import ET

TODAY = date(2026, 12, 14)


def _bars(rows, end=date(2026, 12, 11)):
    """rows: (open, high, low, close) per session, oldest first, ending on `end`."""
    idx = pd.bdate_range(end=pd.Timestamp(end), periods=len(rows))
    idx = idx.tz_localize("UTC") + pd.Timedelta(hours=5)          # like Alpaca: midnight New York
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=idx)


# Prior close 100 each time; one session of each kind.
BASE = (100.0, 100.0, 100.0, 100.0)
UP_HELD = (102.0, 104.0, 101.5, 103.0)        # gap up 2%, closed above its open
UP_KEPT = (102.0, 102.5, 100.5, 101.0)        # faded, still above the prior close
UP_FILLED = (102.0, 102.5, 99.5, 101.0)       # traded back to 99.5: filled, closed above 100
UP_LOST = (103.0, 103.0, 98.0, 99.0)          # filled and closed below the prior close
DOWN_HELD = (97.0, 98.0, 95.0, 96.0)          # gap down 3%, closed below its open
DOWN_FILLED = (98.0, 100.5, 97.5, 100.2)      # traded back above 100 and closed above it
LEVEL = (100.0, 101.0, 99.0, 100.0)


def _sessions(*kinds):
    """Each kind preceded by a reset session closing at 100."""
    rows = []
    for k in kinds:
        rows += [BASE, k]
    return rows


def test_counts_and_outcomes_for_gaps_up():
    out = gs.summarize(_bars(_sessions(UP_HELD, UP_KEPT, UP_FILLED, UP_LOST)), TODAY)
    w = out["windows"][0]
    assert w["sessions"] == 7                 # the first session has no prior close
    up = w["up"]
    assert up == {"n": 4, "avg_gap": 2.25, "held": 1, "kept": 3, "filled": 2}
    # the resets open at 100 after closes of 103, 101, 101, 99: three gap downs, one gap up
    assert w["down"]["n"] + w["up"]["n"] + w["level"] == 7


def test_counts_and_outcomes_for_gaps_down():
    out = gs.summarize(_bars([BASE, DOWN_HELD, (96.0, 96.0, 96.0, 100.0), DOWN_FILLED]), TODAY)
    d = out["windows"][0]["down"]
    assert d["n"] == 2 and d["avg_gap"] == -2.5
    assert (d["held"], d["kept"], d["filled"]) == (1, 1, 1)
    # two held gap downs and one that rose all day without filling
    out = gs.summarize(_bars([BASE, DOWN_HELD, (96.0, 96.0, 96.0, 100.0), DOWN_HELD,
                              (96.0, 96.0, 96.0, 100.0), (98.0, 99.5, 98.0, 99.0)]), TODAY)
    d = out["windows"][0]["down"]
    assert (d["n"], d["held"], d["kept"], d["filled"]) == (3, 2, 3, 0)


def test_boundaries_closing_at_the_open_and_touching_the_prior_close():
    """Closing exactly at its open is not "kept going"; a low exactly at the
    prior close is a fill; the mirror for a gap down."""
    up = gs.summarize(_bars([BASE, (102.0, 102.5, 100.0, 102.0)]), TODAY)["windows"][0]["up"]
    assert (up["held"], up["kept"], up["filled"]) == (0, 1, 1)
    down = gs.summarize(_bars([BASE, (98.0, 100.0, 97.0, 98.0)]), TODAY)["windows"][0]["down"]
    assert (down["held"], down["kept"], down["filled"]) == (0, 1, 1)


def test_level_opens_are_neither():
    out = gs.summarize(_bars([BASE, LEVEL, LEVEL]), TODAY)
    w = out["windows"][0]
    assert (w["up"]["n"], w["down"]["n"], w["level"]) == (0, 0, 2)
    assert w["up"]["avg_gap"] is None


def test_windows_are_the_last_20_60_and_250_completed_sessions():
    rows = [BASE] + [(101.0, 101.0, 101.0, 100.0)] * 300       # every session gaps up 1%
    out = gs.summarize(_bars(rows), TODAY)
    assert [w["sessions"] for w in out["windows"]] == [20, 60, 250]
    assert [w["up"]["n"] for w in out["windows"]] == [20, 60, 250]


def test_short_history_gives_no_repeated_windows():
    out = gs.summarize(_bars([BASE] + [UP_HELD, BASE] * 15), TODAY)     # 30 sessions with a prior close
    assert [w["sessions"] for w in out["windows"]] == [20, 30]
    out = gs.summarize(_bars([BASE, UP_HELD, BASE]), TODAY)
    assert [w["sessions"] for w in out["windows"]] == [2]


def test_today_is_compared_not_counted():
    rows = _sessions(UP_HELD, UP_KEPT, UP_FILLED) + [BASE]
    bars = _bars(rows + [(103.0, 103.5, 102.0, 103.2)], end=TODAY)     # today: gap up 3%
    out = gs.summarize(bars, TODAY)
    assert out["windows"][0]["sessions"] == 6 and out["windows"][0]["up"]["n"] == 3
    assert out["today"] == {"date": "2026-12-14", "open": 103.0, "prev_close": 100.0, "gap": 3.0,
                            "smaller_than": 3, "of": 3}
    assert out["last"] == "2026-12-11"


def test_no_today_before_its_bar_exists():
    assert gs.summarize(_bars(_sessions(UP_HELD)), TODAY)["today"] is None


def test_todays_gap_down_is_ranked_against_gap_downs():
    bars = _bars([BASE, DOWN_HELD, (96.0, 96.0, 96.0, 100.0), DOWN_FILLED, BASE, (99.0, 99.0, 98.0, 98.5)], end=TODAY)
    t = gs.summarize(bars, TODAY)["today"]
    # gap downs before today: -3%, -2% and -0.2% (BASE opens at 100 after a 100.20 close)
    assert t["gap"] == -1.0 and t["of"] == 3 and t["smaller_than"] == 1


def test_an_equal_gap_is_not_smaller():
    bars = _bars([BASE, UP_HELD, BASE, (102.0, 102.0, 102.0, 102.0)], end=TODAY)   # today +2%, like UP_HELD
    t = gs.summarize(bars, TODAY)["today"]
    assert t["gap"] == 2.0 and t["of"] == 1 and t["smaller_than"] == 0


def test_bad_rows_are_dropped():
    rows = _sessions(UP_HELD, UP_KEPT)
    bars = _bars(rows)
    bars.iloc[1, 0] = float("nan")             # an open missing
    out = gs.summarize(bars, TODAY)
    assert out["windows"][0]["up"]["n"] == 1


# --- the endpoint function ----------------------------------------------------------

@pytest.fixture
def fetch(monkeypatch):
    from src.data import client
    st = {"bars": _bars(_sessions(UP_HELD, DOWN_HELD)), "calls": 0, "raise": False}

    def get_bars(symbol, timeframe=None, days=200):
        st["calls"] += 1
        assert days == gs.FETCH_DAYS
        if st["raise"]:
            raise ConnectionError("down")
        return st["bars"]

    monkeypatch.setattr(client, "get_bars", get_bars)
    monkeypatch.setattr(gs, "_cache", {})
    return st


def test_answer(fetch):
    out = gs.gap_stats("clsk", now=datetime(2026, 12, 14, 11, 0, tzinfo=ET))
    assert out["ok"] and out["symbol"] == "CLSK" and out["windows"][0]["up"]["n"] == 1


@pytest.mark.parametrize("bad", ["", "BTC/USD", "TOOLONGX", "ÄPFEL", "12"])
def test_not_a_ticker(fetch, bad):
    out = gs.gap_stats(bad)
    assert out["ok"] is False and fetch["calls"] == 0


def test_failures_never_raise(fetch):
    fetch["raise"] = True
    assert gs.gap_stats("CLSK", now=datetime(2026, 12, 14, tzinfo=ET))["ok"] is False
    fetch["raise"] = False
    fetch["bars"] = _bars([BASE])
    assert gs.gap_stats("CLSK", now=datetime(2026, 12, 14, tzinfo=ET))["ok"] is False
    fetch["bars"] = pd.DataFrame({"x": [1, 2, 3]})
    assert gs.gap_stats("CLSK", now=datetime(2026, 12, 14, tzinfo=ET))["ok"] is False


def test_cached_ten_minutes_and_trimmed(fetch, monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(gs.time, "time", lambda: t[0])
    gs.gap_stats("CLSK")
    gs.gap_stats("CLSK")
    assert fetch["calls"] == 1
    t[0] += gs.CACHE_SECONDS + 1
    gs.gap_stats("OKTA")
    assert list(gs._cache) == ["OKTA"]


def test_route(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.api.routes import router
    monkeypatch.setattr(gs, "gap_stats", lambda s: {"symbol": s.upper(), "ok": True})
    app = FastAPI()
    app.include_router(router)
    assert TestClient(app).get("/gap-stats/clsk").json() == {"symbol": "CLSK", "ok": True}


# --- the overnight screen ------------------------------------------------------------

def _oc(pairs, end=date(2026, 12, 11)):
    """(open, close) per session, oldest first."""
    rows = [(o, max(o, c), min(o, c), c) for o, c in pairs]
    return _bars(rows, end=end)


def test_screen_row_net_like():
    """Closes 100, then two sessions up overnight and down in the day, one
    level, one down overnight and down in the day (not counted as up-then-down)."""
    bars = _oc([(100, 100), (102, 99), (101, 95), (95, 96), (94, 93)])
    r = gs.screen_row("NET", bars, TODAY, 4)
    assert (r["sessions"], r["opened_higher"], r["up_night_down_day"]) == (4, 2, 2)
    assert r["opened_higher_pct"] == pytest.approx(50.0)
    assert r["overnight_total"] == pytest.approx((1.02 * (101 / 99) * (95 / 95) * (94 / 96) - 1) * 100, abs=0.05)
    assert r["day_total"] == pytest.approx(((99 / 102) * (95 / 101) * (96 / 95) * (93 / 94) - 1) * 100, abs=0.05)
    assert r["night_minus_day"] == pytest.approx(r["overnight_total"] - r["day_total"], abs=0.11)
    assert r["last_close"] == 93 and r["to"] == "2026-12-11"


def test_screen_row_needs_the_whole_window_and_a_price():
    bars = _oc([(100, 100), (101, 100), (101, 100)])
    assert gs.screen_row("X", bars, TODAY, 3) is None                  # only 2 sessions with a prior close
    assert gs.screen_row("X", bars, TODAY, 2) is not None
    cheap = _oc([(2.0, 2.0), (2.1, 2.0), (2.1, 2.0)])
    assert gs.screen_row("X", cheap, TODAY, 2) is None                 # under $3


def test_screen_row_leaves_out_today():
    bars = _oc([(100, 100), (101, 100), (101, 100), (150, 160)], end=TODAY)
    r = gs.screen_row("X", bars, TODAY, 2)
    assert r["to"] == "2026-12-11" and r["last_close"] == 100


def _ccc():
    """Opens 1 above every prior close; closes 1 higher than its open, then 2
    lower, in turn: up overnight every session, down in the day every other."""
    rows, prev = [(100, 100)], 100
    for i in range(20):
        o = prev + 1
        c = o + 1 if i % 2 == 0 else o - 2
        rows.append((o, c))
        prev = c
    return rows


@pytest.fixture
def universe(monkeypatch):
    from src.data import client
    data = {
        "AAA": _oc([(100, 100)] + [(101, 100)] * 20),                  # opens higher every day, fades every day
        "BBB": _oc([(100, 100)] + [(99, 100)] * 20),                   # opens lower every day, rises every day
        "CCC": _oc(_ccc()),                                            # higher every day, fades half the time
        "DDD": _oc([(100, 100)] + [(101, 100), (101, 100), (101, 100), (100, 100)] * 5),  # higher 3 days in 4, fades each
    }
    calls = []
    monkeypatch.setattr(gs, "_universe", lambda: ["AAA", "BBB", "CCC", "DDD", "ZZZ"])
    monkeypatch.setattr(client, "get_multi_bars", lambda syms, days=0, **k: calls.append(days) or {s: data[s] for s in syms if s in data})
    monkeypatch.setattr(gs, "_screen_cache", {})
    return calls


def test_screen_sorts(universe):
    now = datetime(2026, 12, 14, 11, 0, tzinfo=ET)
    out = gs.overnight_screen(sessions=20, sort="up_night_down_day", now=now)
    assert out["ok"] and out["scanned"] == 6 and out["with_data"] == 4          # SPY is always added as the yardstick
    assert [r["symbol"] for r in out["rows"]] == ["AAA", "DDD", "CCC", "BBB"]
    assert [r["up_night_down_day"] for r in out["rows"]] == [20, 15, 10, 0]
    by_open = gs.overnight_screen(sessions=20, sort="opened_higher", now=now)
    assert [r["symbol"] for r in by_open["rows"]][2:] == ["DDD", "BBB"]
    by_gap = gs.overnight_screen(sessions=20, sort="night_minus_day", now=now)
    assert by_gap["rows"][-1]["symbol"] == "BBB"
    assert [r["symbol"] for r in gs.overnight_screen(sessions=20, sort="up_night_down_day", limit=2, now=now)["rows"]] == ["AAA", "DDD"]


def test_screen_rejects_odd_inputs(universe):
    now = datetime(2026, 12, 14, 11, 0, tzinfo=ET)
    out = gs.overnight_screen(sessions=7, sort="drop table", limit=10_000, now=now)
    assert out["sessions"] == 20 and out["sort"] == "opened_higher" and len(out["rows"]) == 4
    assert len(gs.overnight_screen(sessions=20, limit=0, now=now)["rows"]) == 1          # at least one


def test_screen_is_cached_half_an_hour(universe, monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(gs.time, "time", lambda: t[0])
    gs.overnight_screen(sessions=20)
    gs.overnight_screen(sessions=20, sort="night_minus_day")            # another sort: same data
    t[0] += gs.SCREEN_CACHE_SECONDS - 1
    gs.overnight_screen(sessions=20)
    assert len(universe) == 1
    t[0] += 2
    gs.overnight_screen(sessions=20)
    _join_refresh()
    assert len(universe) == 2


def test_screen_never_raises(monkeypatch):
    from src.data import client
    monkeypatch.setattr(gs, "_universe", lambda: ["AAA"])
    monkeypatch.setattr(gs, "_screen_cache", {})

    def boom(*a, **k):
        raise ConnectionError("down")
    monkeypatch.setattr(client, "get_multi_bars", boom)
    out = gs.overnight_screen(now=datetime(2026, 12, 14, tzinfo=ET))
    assert out["ok"] is False and out["retry"] is True and out["rows"] == []


def test_screen_route(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.api.routes import router
    seen = []
    monkeypatch.setattr(gs, "overnight_screen", lambda **k: seen.append(k) or {"ok": True, "rows": []})
    app = FastAPI()
    app.include_router(router)
    assert TestClient(app).get("/overnight-screen?sessions=10&sort=up_night_down_day&limit=5").json()["ok"]
    assert seen == [{"sessions": 10, "sort": "up_night_down_day", "limit": 5}]


def test_nights_up_half_a_percent_and_the_averages():
    """Nights of +0.4%, +0.5%, +2%, -1%, level and -0.3%: two of six gained
    0.5% or more, one lost 0.5% or more."""
    bars = _oc([(100, 100), (100.4, 100), (100.5, 100), (102, 100), (99, 100), (100, 100), (99.7, 100)])
    r = gs.screen_row("X", bars, TODAY, 6)
    assert (r["opened_higher"], r["up_half"], r["up_half_pct"]) == (3, 2, pytest.approx(33.3))
    assert (r["down_half"], r["half_net"]) == (1, 1)                     # the -1% night, not the -0.3%
    assert r["avg_up_night"] == pytest.approx((0.4 + 0.5 + 2.0) / 3, abs=0.01)
    assert r["avg_down_night"] == pytest.approx(-0.65, abs=0.001) and r["median_night"] == pytest.approx(0.2, abs=0.001)


def test_exact_boundaries_count_despite_floating_point():
    """$10.80 to $11.34 is exactly 5% but computes as 4.999999999999982%;
    $10.20 to $9.69 is exactly -5% but computes as -4.999999999999993%;
    $200 to $201 overnight is exactly 0.5%."""
    assert (11.34 / 10.8 - 1) * 100 < 5 and (9.69 / 10.2 - 1) * 100 > -5      # the float trap is real
    r = gs.screen_row("X", _bars([(10.8, 10.8, 10.8, 10.8), (10.8, 11.34, 10.8, 11.34)]), TODAY, 1)
    assert r["big_up"] == 1 and r["big_swing_days"] == 1
    r = gs.screen_row("X", _bars([(10.2, 10.2, 10.2, 10.2), (10.2, 10.2, 9.69, 9.69)]), TODAY, 1)
    assert r["big_down"] == 1
    r = gs.screen_row("X", _oc([(200, 200), (201, 201)]), TODAY, 1)
    assert r["up_half"] == 1


def test_no_up_or_down_nights_gives_no_average():
    r = gs.screen_row("X", _oc([(100, 100)] * 4), TODAY, 3)
    assert r["avg_up_night"] is None and r["avg_down_night"] is None and r["up_half"] == 0


def test_spy_is_the_yardstick_and_up_half_sorts(universe, monkeypatch):
    from src.data import client
    spy = _oc([(100, 100)] + [(100.6, 100), (100.2, 100)] * 50)        # up every night, 0.5%+ half of them
    real = client.get_multi_bars
    monkeypatch.setattr(client, "get_multi_bars", lambda syms, days=0, **k: {**real(syms, days=days), "SPY": spy})
    now = datetime(2026, 12, 14, 11, 0, tzinfo=ET)
    out = gs.overnight_screen(sessions=100, sort="up_half", now=now)
    assert out["sessions"] == 100 and out["up_step_pct"] == 0.5
    assert out["baseline"]["symbol"] == "SPY" and out["baseline"]["up_half_pct"] == 50.0
    out20 = gs.overnight_screen(sessions=20, sort="up_half", now=now)
    assert out20["rows"][0]["symbol"] in ("AAA", "CCC") and out20["rows"][0]["up_half_pct"] == 100.0
    assert out20["rows"][-1]["symbol"] == "BBB"


def test_half_net_ranks_steady_risers_above_volatile_ones(monkeypatch):
    """VOL gains 2% on 12 nights and loses 2% on 8 (up 12, net 4); STEADY
    gains 0.6% every other night and is level on the others (up 10, net 10)."""
    from src.data import client
    vol, prev = [(100, 100)], 100.0
    for i in range(20):
        o = prev * (1.02 if i < 12 else 0.98)
        vol.append((o, o))
        prev = o
    steady, prev = [(100, 100)], 100.0
    for i in range(20):
        o = prev * (1.006 if i % 2 else 1.0)
        steady.append((o, o))
        prev = o
    data = {"VOL": _oc(vol), "STEADY": _oc(steady)}
    monkeypatch.setattr(gs, "_universe", lambda: ["VOL", "STEADY"])
    monkeypatch.setattr(client, "get_multi_bars", lambda syms, days=0, **k: {s: data[s] for s in syms if s in data})
    monkeypatch.setattr(gs, "_screen_cache", {})
    now = datetime(2026, 12, 14, 11, 0, tzinfo=ET)
    by_net = gs.overnight_screen(sessions=20, sort="half_net", now=now)["rows"]
    assert [r["symbol"] for r in by_net] == ["STEADY", "VOL"]
    assert (by_net[0]["half_net"], by_net[1]["half_net"]) == (10, 4)
    assert by_net[1]["up_half"] == 12 and by_net[1]["down_half"] == 8
    by_up = gs.overnight_screen(sessions=20, sort="up_half", now=now)["rows"]
    assert [r["symbol"] for r in by_up] == ["VOL", "STEADY"]


def test_five_percent_days():
    """Closes 100, then +5% (exactly), -6%, +4.99% and a day that swings 5%
    high to low but closes level."""
    rows = [(100, 100, 100, 100), (100, 105, 100, 105), (105, 105, 98.7, 98.7),
            (98.7, 103.63, 98.7, 103.62), (103.62, 106.0, 100.5, 103.62)]
    r = gs.screen_row("X", _bars(rows), TODAY, 4)
    assert (r["big_up"], r["big_down"], r["big_days"]) == (1, 1, 2)
    assert r["biggest_up"] == 5.0 and r["biggest_down"] == -6.0
    # swings: 5/100, 6.3/105, 4.93/98.7 (under), 5.5/103.62
    assert r["big_swing_days"] == 3


def _sink():
    rows, prev = [(100, 100, 100, 100)], 100.0
    for _ in range(20):
        c = prev * 0.94
        rows.append((prev, prev, c, c))
        prev = c
    return rows


def test_big_day_sorts(monkeypatch):
    from src.data import client
    data = {
        "CALM": _bars([(100, 100, 100, 100)] + [(100, 101, 99, 100)] * 20),
        "WILD": _bars([(100, 100, 100, 100)] + [(100, 106, 100, 106), (106, 106, 100.8, 100.8)] * 10),  # up 5%+, down 4.9%
        "DROP": _bars([(100, 100, 100, 100)] + [(100, 100, 94, 94), (94, 100, 94, 100)] * 10),
        "SINK": _bars(_sink()),                                          # down 5%+ every day, never up
    }
    monkeypatch.setattr(gs, "_universe", lambda: list(data))
    monkeypatch.setattr(client, "get_multi_bars", lambda syms, days=0, **k: {s: data[s] for s in syms if s in data})
    monkeypatch.setattr(gs, "_screen_cache", {})
    now = datetime(2026, 12, 14, 11, 0, tzinfo=ET)
    rows = gs.overnight_screen(sessions=20, sort="big_days", now=now)["rows"]
    assert rows[-1]["symbol"] == "CALM" and rows[-1]["big_days"] == 0
    assert {r["symbol"] for r in rows[:2]} == {"DROP", "SINK"} and [r["big_days"] for r in rows] == [20, 20, 10, 0]
    down = gs.overnight_screen(sessions=20, sort="big_down", now=now)["rows"]
    assert [r["symbol"] for r in down[:2]] == ["SINK", "DROP"] and down[0]["big_down"] == 20 and down[0]["big_up"] == 0
    up = gs.overnight_screen(sessions=20, sort="big_up", now=now)["rows"]
    assert up[0]["symbol"] == "DROP" and up[0]["big_up"] == 10            # tie on 10 up days; more 5% days in all
    assert up[-1]["big_up"] == 0 and up[-1]["symbol"] in ("CALM", "SINK")
    assert next(r for r in up if r["symbol"] == "WILD")["big_up"] == 10


def test_one_fetch_serves_every_window(universe):
    gs.overnight_screen(sessions=20)
    gs.overnight_screen(sessions=100, sort="up_half")
    gs.overnight_screen(sessions=10, sort="big_days")
    assert len(universe) == 1 and universe[0] == int(100 * 1.6) + 15


def test_requests_that_arrive_together_share_one_fetch(monkeypatch):
    import threading
    from src.data import client
    calls, started = [], threading.Event()

    def slow(symbols, days=0, **k):
        calls.append(days)
        started.set()
        import time as _t
        _t.sleep(0.3)
        return {"AAA": _oc([(100, 100)] + [(101, 100)] * 20)}

    monkeypatch.setattr(gs, "_universe", lambda: ["AAA"])
    monkeypatch.setattr(client, "get_multi_bars", slow)
    monkeypatch.setattr(gs, "_screen_cache", {})
    results = []
    threads = [threading.Thread(target=lambda n=n: results.append(gs.overnight_screen(sessions=n)))
               for n in (100, 20, 20, 60)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert len(calls) == 1 and len(results) == 4 and all(r["ok"] for r in results)


def test_a_new_day_fetches_again(universe, monkeypatch):
    from datetime import date as _date
    days = iter([_date(2026, 12, 14), _date(2026, 12, 15)])
    real_now = gs.datetime

    class D(real_now):
        @classmethod
        def now(cls, tz=None):
            d = next(days, _date(2026, 12, 15))
            return real_now(d.year, d.month, d.day, 11, 0, tzinfo=tz)

    monkeypatch.setattr(gs, "datetime", D)
    gs.overnight_screen(sessions=20)
    gs.overnight_screen(sessions=20)
    assert len(universe) == 2


def test_each_window_carries_its_own_dates():
    rows = [BASE] + [(101.0, 101.0, 101.0, 100.0)] * 300
    out = gs.summarize(_bars(rows), TODAY)
    w20, w250 = out["windows"][0], out["windows"][-1]
    assert w20["to"] == w250["to"] == "2026-12-11"
    assert w20["from"] > w250["from"] and w250["from"] > out["first"]      # the 250 window is not the whole fetch


def test_the_fetch_goes_through_the_heavy_step_guard(universe, monkeypatch):
    from src import heavy
    seen = []
    real = heavy.try_run
    monkeypatch.setattr(heavy, "try_run", lambda name, wait, fn, *a, **k: seen.append((name, wait)) or real(name, wait, fn, *a, **k))
    gs.overnight_screen(sessions=20)
    gs.overnight_screen(sessions=20)
    assert len(seen) == 1 and seen[0][0] == "overnight screen"
    assert 0 < seen[0][1] <= gs.USER_WAIT_SECONDS                 # what is left of the request's deadline


def _join_refresh():
    import threading
    for th in threading.enumerate():
        if th.name == "overnight-refresh":
            th.join(5)


def test_a_stale_build_from_today_is_answered_at_once_and_refreshed_behind(universe, monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(gs.time, "time", lambda: t[0])
    first = gs.overnight_screen(sessions=20)
    t[0] += gs.SCREEN_CACHE_SECONDS + 1
    again = gs.overnight_screen(sessions=20)
    assert again["built"] == first["built"]                  # the old build, at once
    _join_refresh()
    assert len(universe) == 2                                # rebuilt in the background
    gs.overnight_screen(sessions=20)
    assert len(universe) == 2                                # and fresh again


def test_one_background_refresh_at_a_time(monkeypatch):
    import threading
    from src.data import client
    calls, gate = [], threading.Event()

    def slow(symbols, days=0, **k):
        calls.append(days)
        if len(calls) > 1:
            gate.wait(2)
        return {"AAA": _oc([(100, 100)] + [(101, 100)] * 20)}

    t = [1000.0]
    monkeypatch.setattr(gs.time, "time", lambda: t[0])
    monkeypatch.setattr(gs, "_universe", lambda: ["AAA"])
    monkeypatch.setattr(client, "get_multi_bars", slow)
    monkeypatch.setattr(gs, "_screen_cache", {})
    gs.overnight_screen(sessions=20)
    t[0] += gs.SCREEN_CACHE_SECONDS + 1
    for _ in range(3):
        assert gs.overnight_screen(sessions=20)["ok"]
    gate.set()
    _join_refresh()
    assert len(calls) == 2


def test_nothing_cached_and_a_long_scan_running_answers_busy(universe, monkeypatch):
    import threading
    from src import heavy
    monkeypatch.setattr(gs, "USER_WAIT_SECONDS", 0.2)
    held, release = threading.Event(), threading.Event()

    def scan():
        with heavy.heavy("daily scan"):
            held.set()
            release.wait(5)

    th = threading.Thread(target=scan)
    th.start()
    held.wait(2)
    t0 = time.time()
    out = gs.overnight_screen(sessions=20)
    release.set()
    th.join()
    assert out["ok"] is False and out["retry"] is True and "busy" in out["note"] and time.time() - t0 < 2
    assert universe == []                                    # nothing fetched while the scan ran
    assert gs.overnight_screen(sessions=20)["ok"]            # and fine once it finished


def test_try_run_gives_up_runs_when_free_and_nests():
    import threading
    from src import heavy
    assert heavy.try_run("free", 0.1, lambda: 7) == 7
    assert heavy.run("outer", lambda: heavy.try_run("inner", 0.1, lambda: 8)) == 8      # same thread: no wait
    held, release = threading.Event(), threading.Event()
    th = threading.Thread(target=lambda: heavy.run("other", lambda: (held.set(), release.wait(5))))
    th.start()
    held.wait(2)
    with pytest.raises(heavy.Busy):
        heavy.try_run("mine", 0.1, lambda: 9)
    release.set()
    th.join()


def test_a_refresh_thread_that_cannot_start_frees_the_lock(universe, monkeypatch):
    import threading
    t = [1000.0]
    monkeypatch.setattr(gs.time, "time", lambda: t[0])
    gs.overnight_screen(sessions=20)
    t[0] += gs.SCREEN_CACHE_SECONDS + 1

    class NoThread:
        def __init__(self, *a, **k):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr(gs.threading, "Thread", NoThread)
    assert gs.overnight_screen(sessions=20)["ok"]           # the stale answer, as before
    assert not gs._fetch_lock.locked()


def test_one_deadline_per_request_however_many_wait(universe, monkeypatch):
    """Three requests during a long scan: each is told it is busy about
    USER_WAIT_SECONDS after it arrived, not one after another."""
    import threading
    from src import heavy
    monkeypatch.setattr(gs, "USER_WAIT_SECONDS", 0.5)
    held, release = threading.Event(), threading.Event()
    scan = threading.Thread(target=lambda: heavy.run("daily scan", lambda: (held.set(), release.wait(10))))
    scan.start()
    held.wait(2)
    took, out = [], []

    def ask():
        t0 = time.monotonic()
        out.append(gs.overnight_screen(sessions=20))
        took.append(time.monotonic() - t0)

    asks = [threading.Thread(target=ask) for _ in range(3)]
    for a in asks:
        a.start()
    for a in asks:
        a.join()
    release.set()
    scan.join()
    assert all(not o["ok"] and "busy" in o["note"] for o in out)
    assert max(took) < 0.85                                 # each within its own 0.5 s, not 0.5 + 0.5


def test_the_scan_wait_is_what_is_left_after_the_lock_wait(universe, monkeypatch):
    """A request that waited 7 s for another request's build gets only the 13 s
    left of its 20 s, not a fresh 20 s, to wait for a scan."""
    from src import heavy
    clock = [100.0]
    monkeypatch.setattr(gs.time, "monotonic", lambda: clock[0])

    class SlowLock:
        def acquire(self, timeout=-1, blocking=True):
            clock[0] += 7.0                      # waited for another request's build
            return True

        def release(self):
            pass

    waits = []
    monkeypatch.setattr(gs, "_fetch_lock", SlowLock())
    monkeypatch.setattr(heavy, "try_run", lambda name, wait, fn, *a, **k: waits.append(wait) or fn(*a, **k))
    assert gs.overnight_screen(sessions=20)["ok"]
    assert waits == [pytest.approx(gs.USER_WAIT_SECONDS - 7.0)]


def test_only_passing_failures_ask_to_be_retried(fetch):
    """Clients poll again a minute later only when retry is set."""
    assert gs.gap_stats("BTC/USD")["retry"] is False
    fetch["bars"] = _bars([BASE])
    assert gs.gap_stats("CLSK", now=datetime(2026, 12, 14, tzinfo=ET))["retry"] is False      # not enough history
    fetch["raise"] = True
    assert gs.gap_stats("CLSK", now=datetime(2026, 12, 14, tzinfo=ET))["retry"] is True       # could not be loaded



def test_overnight_spread_and_the_average_night_ranking(monkeypatch):
    from src.data import client
    steady = _oc([(100, 100)] + [(100.2, 100)] * 20)                      # +0.2% every night
    jumpy = _oc([(100, 100)] + [(103, 100), (98, 100)] * 10)               # +3% and -2% in turn: avg +0.5%
    r = gs.screen_row("J", jumpy, TODAY, 20)
    assert r["overnight_avg"] == pytest.approx(0.5) and r["overnight_sd"] == pytest.approx(2.565, abs=0.01)
    assert gs.screen_row("S", steady, TODAY, 20)["overnight_sd"] == pytest.approx(0.0, abs=1e-9)
    monkeypatch.setattr(gs, "_universe", lambda: ["S", "J"])
    monkeypatch.setattr(client, "get_multi_bars", lambda syms, days=0, **k: {"S": steady, "J": jumpy})
    monkeypatch.setattr(gs, "_screen_cache", {})
    now = datetime(2026, 12, 14, 11, 0, tzinfo=ET)
    assert [x["symbol"] for x in gs.overnight_screen(sessions=20, sort="overnight_avg", now=now)["rows"]] == ["J", "S"]
    assert [x["symbol"] for x in gs.overnight_screen(sessions=20, sort="opened_higher", now=now)["rows"]] == ["S", "J"]


def test_trimmed_mean_drops_the_biggest_and_smallest_five_percent():
    vals = pd.Series([0.1] * 90 + [20.0] * 5 + [-20.0] * 5)              # 5 huge up and 5 huge down nights
    assert gs.trimmed_mean(vals) == pytest.approx(0.1)
    one_spike = pd.Series([0.1] * 99 + [40.0])
    assert one_spike.mean() == pytest.approx(0.499) and gs.trimmed_mean(one_spike) == pytest.approx(0.1)
    assert gs.trimmed_mean(pd.Series([0.0] * 19 + [10.0])) == pytest.approx(0.0)        # 20 nights: one each side
    assert gs.trimmed_mean(pd.Series([1.0] * 9 + [10.0])) == pytest.approx(1.9)         # 10 nights: nothing dropped


def test_paired_t_against_spy_on_the_same_nights():
    idx = [date(2026, 12, 1) + pd.Timedelta(days=i) for i in range(10)]
    spy = pd.Series([0.5, -0.5] * 5, index=idx)
    same = pd.Series([0.5, -0.5] * 5, index=idx)
    assert gs._paired_t(same, spy) is None                                # no difference at all
    better = spy + pd.Series([0.3, 0.1] * 5, index=idx)                   # beats SPY by 0.2 on average, sd 0.105
    assert gs._paired_t(better, spy) == pytest.approx(0.2 / (0.10541 / (10 ** 0.5)), abs=0.05)
    assert gs._paired_t(better, None) is None
    shifted = pd.Series(better.values, index=[d + pd.Timedelta(days=30) for d in idx])
    assert gs._paired_t(shifted, spy) is None                             # no nights in common


def test_rows_carry_the_typical_night_and_the_test_against_spy(monkeypatch):
    from src.data import client
    spy = _oc([(100, 100)] + [(100.3, 100), (99.8, 100)] * 10)
    stock = _oc([(100, 100)] + [(100.6, 100), (99.9, 100)] * 9 + [(120, 100), (99.9, 100)])     # one +20% night
    monkeypatch.setattr(gs, "_universe", lambda: ["STK"])
    monkeypatch.setattr(client, "get_multi_bars", lambda syms, days=0, **k: {"STK": stock, "SPY": spy})
    monkeypatch.setattr(gs, "_screen_cache", {})
    out = gs.overnight_screen(sessions=20, sort="overnight_avg", now=datetime(2026, 12, 14, 11, 0, tzinfo=ET))
    stk = out["rows"][0]
    assert stk["symbol"] == "STK" and out["baseline"]["paired_t"] is None
    assert stk["overnight_avg"] > 1.0 and stk["overnight_trimmed"] == pytest.approx(0.25, abs=0.01)
    assert stk["paired_t"] is not None and stk["paired_t"] < 3


def test_every_row_when_asked(universe):
    now = datetime(2026, 12, 14, 11, 0, tzinfo=ET)
    assert len(gs.overnight_screen(sessions=20, limit=None, now=now)["rows"]) == 4
    assert len(gs.overnight_screen(sessions=20, limit=2, now=now)["rows"]) == 2


def test_every_row_means_past_two_hundred(monkeypatch):
    from src.data import client
    syms = [f"S{i:03d}" for i in range(205)]
    bars = _oc([(100, 100)] + [(101, 100)] * 20)
    monkeypatch.setattr(gs, "_universe", lambda: list(syms))
    monkeypatch.setattr(client, "get_multi_bars", lambda s, days=0, **k: {x: bars for x in s if x in syms})
    monkeypatch.setattr(gs, "_screen_cache", {})
    now = datetime(2026, 12, 14, 11, 0, tzinfo=ET)
    assert len(gs.overnight_screen(sessions=20, limit=None, now=now)["rows"]) == 205
    assert len(gs.overnight_screen(sessions=20, limit=1000, now=now)["rows"]) == 200



def test_a_repeated_spy_date_does_not_cost_the_rows():
    idx = [date(2026, 12, 1) + pd.Timedelta(days=i) for i in range(10)]
    spy = pd.Series([0.5, -0.5] * 5, index=idx)
    stock = spy + pd.Series([0.3, 0.1] * 5, index=idx)
    doubled = pd.concat([spy, pd.Series([9.9], index=[idx[3]])])         # SPY has two bars on one date
    assert gs._paired_t(stock, doubled) is not None
    doubled_stock = pd.concat([stock, pd.Series([0.0], index=[idx[3]])])
    assert gs._paired_t(doubled_stock, spy) is not None
    assert gs._paired_t(pd.Series(["x"] * 10, index=idx), spy) is None   # anything odd: no test, no error
