"""The weekly whole-market overnight scan (src/scanner/whole_market.py)."""

import json
import threading
import time
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from src.scanner import whole_market as wm
from src.scanner.intraday_movers import ET

FRI = date(2026, 12, 11)
BEFORE = date(2026, 12, 14)                          # Monday morning: nights through Friday's open
MON_0800 = datetime(2026, 12, 14, 8, 0, tzinfo=ET)
MON_1100 = datetime(2026, 12, 14, 11, 0, tzinfo=ET)
SAT_1200 = datetime(2026, 12, 12, 12, 0, tzinfo=ET)


def bars(nights, days=None, start=100.0, volume=1_000_000, end=FRI):
    """A session per night: it opens `nights[i]`% from the prior close and
    closes `days[i]`% from its open (0 by default); a first session sets the
    first close. Stamped like Alpaca's daily bars (midnight New York in UTC)."""
    days = days or [0.0] * len(nights)
    rows, close = [(start, start)], start
    for n, d in zip(nights, days):
        o = close * (1 + n / 100)
        close = o * (1 + d / 100)
        rows.append((o, close))
    idx = pd.bdate_range(end=pd.Timestamp(end), periods=len(rows)).tz_localize("UTC") + pd.Timedelta(hours=5)
    df = pd.DataFrame(rows, columns=["open", "close"], index=idx)
    df["volume"] = float(volume)
    return df


SPY_NIGHTS = [0.3, -0.2] * 50                        # average +0.05%, typical +0.05%


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(wm, "_state", {"loaded_at": 0.0, "stored": None, "failed_at": 0.0, "error": None})
    monkeypatch.setattr(wm, "_mem", {})
    monkeypatch.setattr(wm, "_lock", threading.Lock())
    monkeypatch.setattr(wm, "PAUSE_SECONDS", 0)
    from src.data import redis_store
    monkeypatch.setattr(redis_store, "_get_redis", lambda: None)


def spy_moves():
    from src.scanner import gap_stats
    return gap_stats.night_moves(bars(SPY_NIGHTS), BEFORE, 100)


def row(nights, **kw):
    return wm.stock_row("ABC", kw.pop("name", "ABC Corp Common Stock"), bars(nights, **kw), BEFORE, spy_moves(),
                        0.04, 0.05)


# ---- which listings count as stocks

def test_funds_are_told_from_companies_by_name():
    funds = ["State Street SPDR S&P 500 ETF Trust", "Invesco QQQ Trust, Series 1", "SPDR Gold Trust, SPDR Gold Shares",
             "Direxion Daily Semiconductor Bull 3X Shares", "ProShares UltraPro QQQ", "iShares Bitcoin Trust ETF Shares",
             "GraniteShares Gold Shares", "MicroSectors FANG+ ETNs due January 8, 2038", "Defiance Daily Target 2x Long MSTR ETF",
             "UBS AG ETRACS Gold Shares Covered Call ETNs", "BlackRock Municipal Income Fund",
             "Sprott Physical Gold and Silver Trust", "Sprott Physical Silver Trust", "Morgan Stanley Bitcoin Trust",
             "Morgan Stanley Solana Trust"]
    stocks = ["Apple Inc. Common Stock", "Invesco Ltd. Common Stock", "WisdomTree, Inc.", "Northern Trust Corporation Common Stock",
              "Ultra Clean Holdings, Inc. Common Stock", "Daily Journal Corp. (S.C.) Common Stock", "Build-A-Bear Workshop, Inc.",
              "Federal Realty Investment Trust", "Gold Fields Ltd ADR", "The Charles Schwab Corporation Common Stock",
              "Air T, Inc. Air T Funding Alpha Income Trust", "U.S. Physical Therapy, Inc. Common Stock",
              "Bitcoin Depot Inc. Class A Common Stock", "Preferred Bank Common Stock"]
    assert [n for n in funds if not wm.is_fund(n)] == []
    assert [n for n in stocks if wm.is_fund(n)] == []


def test_pick_stocks():
    assets = [
        {"symbol": "AAPL", "exchange": "NASDAQ", "tradable": True, "name": "Apple Inc. Common Stock"},
        {"symbol": "AAPL", "exchange": "NASDAQ", "tradable": True, "name": "Apple Inc. Common Stock"},      # listed twice
        {"symbol": "SPY", "exchange": "ARCA", "tradable": True, "name": "State Street SPDR S&P 500 ETF Trust"},
        {"symbol": "SOXL", "exchange": "ARCA", "tradable": True, "name": "Direxion Daily Semiconductor Bull 3X Shares"},
        {"symbol": "GFI", "exchange": "NYSE", "tradable": True, "name": "Gold Fields Ltd ADR"},
        {"symbol": "BRK.B", "exchange": "NYSE", "tradable": True, "name": "Berkshire Hathaway Inc."},     # not a plain ticker
        {"symbol": "ABCDEF", "exchange": "NYSE", "tradable": True, "name": "Six Letters Inc."},
        {"symbol": "OTCX", "exchange": "OTC", "tradable": True, "name": "Over The Counter Inc."},
        {"symbol": "TXS", "exchange": "TXSE", "tradable": True, "name": "Texas Listing Inc."},
        {"symbol": "HALT", "exchange": "NYSE", "tradable": False, "name": "Not Tradable Inc."},
        {"exchange": "NYSE", "tradable": True, "name": "No Symbol Inc."},
        {"symbol": "BATS", "exchange": "BATS", "tradable": True, "name": None},
    ]
    assets += [
        {"symbol": "SATA", "exchange": "NASDAQ", "tradable": True,
         "name": "Strive, Inc. Variable Rate Series A Perpetual Preferred Stock"},
        {"symbol": "GOOGM", "exchange": "NASDAQ", "tradable": True,
         "name": "Alphabet Inc. Depositary Shares representing a 1/20th Interest in a Share of Preferred Stock"},
        {"symbol": "ACQU", "exchange": "NASDAQ", "tradable": True, "name": "Some Acquisition Corp Units"},
        {"symbol": "EMBJ", "exchange": "NYSE", "tradable": True,
         "name": "Embraer S.A. American Depositary Shares (Each representing 4 Common Shares)"},
    ]
    stocks, names, funds, others = wm.pick_stocks(assets)
    assert stocks == ["AAPL", "BATS", "EMBJ", "GFI"] and funds == 2 and others == 3
    assert names["GFI"] == "Gold Fields Ltd ADR" and names["BATS"] == ""


# ---- timing

def test_cutoff_counts_todays_session_once_it_is_over():
    assert wm.cutoff(datetime(2026, 12, 14, 16, 29, tzinfo=ET)) == date(2026, 12, 14)
    assert wm.cutoff(datetime(2026, 12, 14, 16, 30, tzinfo=ET)) == date(2026, 12, 15)
    assert wm.cutoff(MON_0800) == date(2026, 12, 14)
    assert wm.cutoff(SAT_1200) == date(2026, 12, 12)                    # Friday's session is before Saturday


def test_quiet_times():
    assert wm.is_quiet(SAT_1200) and wm.is_quiet(MON_0800)
    assert wm.is_quiet(datetime(2026, 12, 14, 8, 59, tzinfo=ET))
    assert not wm.is_quiet(datetime(2026, 12, 14, 9, 0, tzinfo=ET)) and not wm.is_quiet(MON_1100)
    assert not wm.is_quiet(datetime(2026, 12, 14, 16, 29, tzinfo=ET))
    assert wm.is_quiet(datetime(2026, 12, 14, 16, 30, tzinfo=ET))


# ---- one stock's figures

def test_a_steady_stock():
    r = row([0.6, -0.2] * 50)
    assert r["up"] == 50 and r["sessions"] == 100
    assert r["avg_night"] == pytest.approx(0.2) and r["typical_night"] == pytest.approx(0.2)
    assert r["first_half"] == pytest.approx(0.2) and r["second_half"] == pytest.approx(0.2)
    assert r["recent_avg_night"] == pytest.approx(0.2)
    nights = np.array([0.6, -0.2] * 50) - 0.04
    assert r["net100"] == round((np.prod(1 + nights / 100) - 1) * 100, 1)
    assert r["net20"] == round((np.prod(1 + nights[-20:] / 100) - 1) * 100, 1)
    assert r["avg_up_night"] == 0.6 and r["avg_down_night"] == -0.2
    assert r["price"] == pytest.approx(bars([0.6, -0.2] * 50)["close"].iloc[-1], abs=0.01)
    assert r["dollar_volume_m"] == pytest.approx(r["price"], rel=0.05)         # a million shares a day
    assert r["passes"] and not r["few_nights"] and not r["fading"] and not r["adr"]
    assert r["t"] is not None and r["t"] > 3                                   # beats SPY by 0.15 every two nights


def test_a_few_big_nights_and_fading_are_flagged():
    spikes = row([0.0] * 95 + [10.0] * 5)                                      # all of it in five nights
    assert spikes["few_nights"] and spikes["typical_night"] == pytest.approx(0.0) and not spikes["passes"]
    faded = row([0.8] * 50 + [0.1] * 50)
    assert faded["fading"] and faded["first_half"] == pytest.approx(0.8) and faded["second_half"] == pytest.approx(0.1)


def test_each_check_can_fail_alone():
    assert row([0.6, -0.2] * 50)["passes"] and row([0.1] * 100)["passes"]
    swing = row([10.0, -9.5] * 50)                                             # averages +0.25% a night ...
    assert swing["typical_night"] > 0.05 and swing["net100"] < 0 and not swing["passes"]     # ... and loses
    assert not row([-0.4] * 50 + [0.8] * 50)["passes"]                         # first half below zero
    second = row([0.8] * 50 + [-0.6] * 30 + [0.2] * 20)                        # second half below zero only
    assert second["second_half"] < 0 < second["recent_avg_night"] and not second["passes"]
    assert not row([0.6] * 80 + [-0.05] * 20)["passes"]                        # last 20 below zero
    old_swings = row([10.0, -9.5] * 40 + [0.3] * 20)                           # 100 nights lose after costs, the last 20 do not
    assert old_swings["net100"] < 0 < old_swings["net20"] and old_swings["first_half"] > 0 < old_swings["second_half"]
    assert old_swings["typical_night"] > 0.05 and not old_swings["passes"]
    assert not row([0.045] * 100)["passes"]                                    # up after costs, under SPY's typical night


def test_passing_is_decided_before_rounding():
    """+0.04% over 20 nights after costs shows as +0.0% but is still up."""
    r = row([0.1] * 80 + [0.042] * 20)
    assert r["net20"] == 0.0 and r["passes"]


def test_who_is_left_out():
    assert row([0.6, -0.2] * 50, start=4.0, volume=10_000_000) is None         # $4.88 at the last close, $48M a day
    assert row([0.6, -0.2] * 50, volume=150_000) is None                       # about $15M a day
    assert row([0.6, -0.2] * 40) is None                                       # 80 nights
    r = row([0.6, -0.2] * 50, name="Gold Fields Ltd ADR")
    assert r["adr"] and r["name"] == "Gold Fields Ltd ADR"


def test_todays_bar_is_not_a_completed_night():
    b = bars([0.6, -0.2] * 50 + [50.0], end=BEFORE)                            # a bar dated the cutoff day itself
    r = wm.stock_row("ABC", "ABC Corp", b, BEFORE, spy_moves(), 0.04, 0.05)
    assert r["avg_night"] == pytest.approx(0.2)
    assert r["price"] == pytest.approx(round(b["close"].iloc[-2], 2))         # Friday's close, not today's


# ---- the build

def fake_market(monkeypatch, stocks: dict[str, pd.DataFrame], fail_batches=(), assets=None):
    calls = []
    monkeypatch.setattr(wm, "_assets", lambda: assets if assets is not None else
                        [{"symbol": s, "exchange": "NYSE", "tradable": True, "name": f"{s} Corp"} for s in stocks])

    def fetch(symbols, start, end):
        calls.append((list(symbols), start, end))
        if symbols == ["SPY"]:
            return {"SPY": bars(SPY_NIGHTS)}
        if len(calls) - 1 in fail_batches:
            raise ConnectionError("down")
        return {s: stocks[s] for s in symbols if s in stocks}

    monkeypatch.setattr(wm, "_bars", fetch)
    return calls


def T_LUCKY():
    return row([0.0] * 95 + [10.0] * 5)["t"]


def test_build(monkeypatch):
    stocks = {"GOOD": bars([0.6, -0.2] * 50), "BEST": bars([0.8, -0.2] * 50), "FLAT": bars([0.0] * 100),
              "LUCKY": bars([0.0] * 95 + [10.0] * 5), "THIN": bars([0.6, -0.2] * 50, volume=1000)}
    calls = fake_market(monkeypatch, stocks)
    r = wm.build(MON_0800)
    assert [x["symbol"] for x in r["rows"]] == ["BEST", "GOOD"]
    s = r["summary"]
    assert (s["stocks_listed"], s["liquid"], s["passed"], s["batches_failed"]) == (5, 4, 2, 0)
    assert s["funds_left_out"] == 0 and s["others_left_out"] == 0
    # LUCKY's five +10% nights clear 2 standard errors too (t about 2.04) without passing: luck looks like evidence
    assert T_LUCKY() > 2 and s["t2"] == 3 and s["t3"] == 2
    assert s["chance_t2"] == round(4 * wm.CHANCE_2) and s["chance_t3"] == round(4 * wm.CHANCE_3, 1) and s["spy"]["up"] == 50
    assert r["through"] == "2026-12-11" and r["built_at"] == "2026-12-14T08:00-05:00"
    assert r["cost_bp"] == 2.0 and r["night_cost"] == 0.04
    assert "passes" not in r["rows"][0]
    spy_call = calls[0]
    assert spy_call[0] == ["SPY"] and spy_call[2] == MON_0800 - timedelta(minutes=20)


def test_build_in_batches(monkeypatch):
    calls = fake_market(monkeypatch, {})
    assets = [{"symbol": "".join(chr(65 + (i // 26 ** k) % 26) for k in range(3)), "exchange": "NYSE", "tradable": True,
               "name": "Co"} for i in range(450)]                              # 450 three-letter tickers
    monkeypatch.setattr(wm, "_assets", lambda: assets)
    wm.build(MON_0800)
    assert [len(c[0]) for c in calls[1:]] == [200, 200, 50]


def test_keep_at_most_keep(monkeypatch):
    monkeypatch.setattr(wm, "KEEP", 2)
    stocks = {s: bars([0.5 + k / 10, -0.2] * 50) for k, s in enumerate(["AA", "BB", "CC", "DD"])}
    fake_market(monkeypatch, stocks)
    r = wm.build(MON_0800)
    assert [x["symbol"] for x in r["rows"]] == ["DD", "CC"] and r["summary"]["passed"] == 4 and r["summary"]["kept"] == 2


def test_a_failed_batch_is_counted_and_too_many_fail_the_build(monkeypatch):
    stocks = {s: bars([0.6, -0.2] * 50) for s in ["AA", "BB", "CC", "DD", "EE"]}
    monkeypatch.setattr(wm, "BATCH", 1)
    fake_market(monkeypatch, stocks, fail_batches={1})                         # 1 of 5
    r = wm.build(MON_0800)
    assert r["summary"]["batches_failed"] == 1 and r["summary"]["liquid"] == 4
    fake_market(monkeypatch, stocks, fail_batches={1, 2})                      # 2 of 5
    with pytest.raises(RuntimeError, match="stopped after 2 of 5 batches failed"):
        wm.build(MON_0800)


def test_the_build_stops_early_when_alpaca_stops_answering(monkeypatch):
    stocks = {f"{a}{b}": bars([0.6, -0.2] * 50) for a in "ABCDE" for b in "ABCD"}      # 20, one a batch
    monkeypatch.setattr(wm, "BATCH", 1)
    calls = fake_market(monkeypatch, stocks, fail_batches={2, 3, 4})                     # three in a row
    with pytest.raises(RuntimeError, match="stopped after 3 of 20"):
        wm.build(MON_0800)
    assert len(calls) == 1 + 4                                                           # SPY, then four batches
    calls = fake_market(monkeypatch, dict(list(stocks.items())[:10]), fail_batches={1, 3, 5})   # 3 of 10, apart
    with pytest.raises(RuntimeError, match="stopped after 3 of 10"):
        wm.build(MON_0800)
    assert len(calls) == 1 + 5                                                           # not all ten
    calls = fake_market(monkeypatch, stocks, fail_batches={1, 3, 5})                     # 3 of 20, apart: carries on
    r = wm.build(MON_0800)
    assert len(calls) == 1 + 20 and r["summary"]["batches_failed"] == 3 and r["summary"]["liquid"] == 17


def test_batches_are_spaced_out(monkeypatch):
    sleeps = []
    monkeypatch.setattr(wm, "PAUSE_SECONDS", 0.6)
    monkeypatch.setattr(wm.time, "sleep", lambda s: sleeps.append(s))
    monkeypatch.setattr(wm, "BATCH", 2)
    fake_market(monkeypatch, {s: bars([0.6, -0.2] * 50) for s in ["AA", "BB", "CC", "DD", "EE"]})
    wm.build(MON_0800)
    assert sleeps == [0.6, 0.6]                                                          # between three batches


def test_no_spy_or_no_assets_fails_the_build(monkeypatch):
    fake_market(monkeypatch, {"AA": bars([0.6, -0.2] * 50)})
    monkeypatch.setattr(wm, "_bars", lambda symbols, start, end: {})
    with pytest.raises(RuntimeError, match="no SPY"):
        wm.build(MON_0800)
    fake_market(monkeypatch, {}, assets=[])
    with pytest.raises(RuntimeError, match="no assets"):
        wm.build(MON_0800)


def test_a_bad_stock_does_not_stop_the_build(monkeypatch):
    broken = bars([0.6, -0.2] * 50).drop(columns=["volume"])
    fake_market(monkeypatch, {"GOOD": bars([0.6, -0.2] * 50), "BROKEN": broken})
    r = wm.build(MON_0800)
    assert [x["symbol"] for x in r["rows"]] == ["GOOD"] and r["summary"]["liquid"] == 1


# ---- storage, timing of builds

class FakeRedis:
    def __init__(self):
        self.d, self.gets = {}, 0

    def get(self, k):
        self.gets += 1
        return self.d.get(k)

    def set(self, k, v):
        self.d[k] = v


def stored(built_at="2026-12-07T20:00-05:00", rows=None):
    return {"built_at": built_at, "through": "2026-12-07", "summary": {"liquid": 3}, "cost_bp": 2.0, "night_cost": 0.04,
            "took_seconds": 30, "rows": rows if rows is not None else [
                {"symbol": "AA", "typical_night": 0.3, "t": -1.0, "up": 60, "net20": 5.0, "net100": 30.0, "avg_night": 0.3},
                {"symbol": "BB", "typical_night": 0.2, "t": 2.5, "up": 55, "net20": 9.0, "net100": 20.0, "avg_night": 0.5},
                {"symbol": "CC", "typical_night": 0.1, "t": None, "up": 65, "net20": 1.0, "net100": 40.0, "avg_night": 0.1}]}


def test_save_and_load(monkeypatch):
    from src.data import redis_store
    r = FakeRedis()
    monkeypatch.setattr(redis_store, "_get_redis", lambda: r)
    wm._save(stored())
    assert json.loads(r.d[wm.KEY])["through"] == "2026-12-07"
    wm._state.update(stored=None, loaded_at=0.0)
    assert wm.load()["through"] == "2026-12-07" and r.gets == 1
    assert wm.load()["through"] == "2026-12-07" and r.gets == 1                # from memory
    wm._state["loaded_at"] -= wm.LOAD_SECONDS
    wm.load()
    assert r.gets == 2


def test_load_survives_redis_trouble(monkeypatch):
    from src.data import redis_store

    def broken():
        raise ConnectionError("redis down")
    wm._mem[wm.KEY] = json.dumps(stored())
    monkeypatch.setattr(redis_store, "_get_redis", broken)
    assert wm.load(force=True)["through"] == "2026-12-07"                      # falls back to memory
    wm._mem[wm.KEY] = "{not json"
    wm._state.update(stored=None, loaded_at=0.0)
    assert wm.load(force=True) is None
    wm._state.update(stored=stored(), loaded_at=0.0)
    wm._mem.pop(wm.KEY)
    assert wm.load(force=True)["through"] == "2026-12-07"                      # an empty read keeps what we had


def test_a_failed_read_after_a_restart_does_not_start_a_build(monkeypatch):
    """One failed read read as "no build stored", and "none stored" may build
    at any hour: the weekly scan (about 96 bar requests) started in market
    hours, ahead of the first pattern scan."""
    from src.data import redis_store
    started = []
    monkeypatch.setattr(wm, "refresh_in_background", lambda now=None: started.append(now) or True)
    r = FakeRedis()
    r.d[wm.KEY] = json.dumps(stored("2026-12-13T20:00-05:00"))                 # a build from last night is stored
    state = {"fail": True}

    def flaky():
        if state["fail"]:
            raise ConnectionError("redis down")
        return r

    monkeypatch.setattr(redis_store, "_get_redis", flaky)
    assert wm.maybe_refresh(MON_1100) is False and started == []              # unknown: no build
    assert wm._state["unread"] is True and wm.load() is None
    note = wm.view(now=MON_1100)
    assert note["ok"] is False and note["building"] is False and "could not be read" in note["note"]
    assert started == []                                                      # nor does looking at the page start one
    state["fail"] = False
    assert wm.maybe_refresh(MON_1100) is False and started == []              # read: a day old, nothing to do
    assert wm._state["unread"] is False and wm.load()["through"] == "2026-12-07"


def test_the_pages_note_says_what_is_happening(monkeypatch):
    """Three different states with nothing to show yet."""
    from src.data import redis_store
    monkeypatch.setattr(wm, "refresh_in_background", lambda now=None: True)

    def broken():
        raise ConnectionError("redis down")

    # the store cannot be read, market hours: nothing is being built
    monkeypatch.setattr(redis_store, "_get_redis", broken)
    busy = wm.view(now=MON_1100)
    assert busy["building"] is False and "could not be read" in busy["note"]
    # the store cannot be read, a quiet time: a build has started, and the note says so
    quiet = wm.view(now=MON_0800)
    assert quiet["building"] is True and "being built" in quiet["note"]
    # a first start, nothing stored: a build starts at any hour
    monkeypatch.setattr(redis_store, "_get_redis", lambda: FakeRedis())
    wm._state.update(stored=None, loaded_at=0.0)
    first = wm.view(now=MON_1100)
    assert first["building"] is True and "being built" in first["note"]
    # nothing stored, the store readable, and the build did not start this time: not "could not be read"
    monkeypatch.setattr(wm, "refresh_in_background", lambda now=None: False)
    wm._state.update(stored=None, loaded_at=0.0)
    idle = wm.view(now=MON_1100)
    assert idle["building"] is False and "could not be read" not in idle["note"]


def test_a_store_that_stays_down_still_gets_a_build_at_a_quiet_time(monkeypatch):
    """Never due while unread, the page had nothing for as long as the store was down after a restart."""
    from src.data import redis_store
    started = []
    monkeypatch.setattr(wm, "refresh_in_background", lambda now=None: started.append(now) or True)

    def broken():
        raise ConnectionError("redis down")

    monkeypatch.setattr(redis_store, "_get_redis", broken)
    assert wm.maybe_refresh(MON_1100) is False                                 # market hours: still not
    assert wm.maybe_refresh(MON_0800) is True and started == [MON_0800]        # a quiet time: built, kept in memory
    assert wm.maybe_refresh(SAT_1200) is True


def test_nothing_stored_still_builds_at_any_hour(monkeypatch):
    """The control: a read that worked and found nothing."""
    from src.data import redis_store
    started = []
    monkeypatch.setattr(wm, "refresh_in_background", lambda now=None: started.append(now) or True)
    monkeypatch.setattr(redis_store, "_get_redis", lambda: FakeRedis())
    assert wm.maybe_refresh(MON_1100) is True and started == [MON_1100] and wm._state["unread"] is False


def test_a_failed_read_with_a_build_in_hand_changes_nothing(monkeypatch):
    from src.data import redis_store

    def broken():
        raise ConnectionError("redis down")

    monkeypatch.setattr(redis_store, "_get_redis", broken)
    wm._state.update(stored=stored("2026-12-06T20:00-05:00"), loaded_at=0.0)
    assert wm.load(force=True)["through"] == "2026-12-07" and wm._state["unread"] is False
    assert wm.due(MON_0800, wm.load()) is True                                 # a week old at a quiet time: due as usual


def test_a_stored_build_that_cannot_be_decoded_is_built_again(monkeypatch):
    from src.data import redis_store
    r = FakeRedis()
    r.d[wm.KEY] = "{not json"
    monkeypatch.setattr(redis_store, "_get_redis", lambda: r)
    assert wm.load() is None and wm._state["unread"] is False and wm.due(MON_1100, None) is True


def test_due():
    assert wm.due(MON_1100, None)                                              # nothing yet: any time
    week_old = stored("2026-12-07T08:00-05:00")
    assert wm.due(MON_0800, week_old) and wm.due(SAT_1200, stored("2026-12-05T12:00-05:00"))
    assert not wm.due(MON_1100, week_old)                                      # busy hours wait
    assert not wm.due(MON_0800, stored("2026-12-07T08:01-05:00"))              # a minute short of a week
    assert wm.due(MON_0800, stored("not a date"))
    wm._state["failed_at"] = time.time()
    assert not wm.due(MON_1100, None)                                          # failed lately: wait an hour
    wm._state["failed_at"] = time.time() - wm.RETRY_AFTER
    assert wm.due(MON_1100, None)


def test_one_build_at_a_time_and_a_failure_keeps_the_last(monkeypatch):
    from src import heavy
    gate = threading.Event()

    def slow(now):
        gate.wait(5)
        raise RuntimeError("alpaca down")
    monkeypatch.setattr(wm, "build", slow)
    monkeypatch.setattr(heavy, "run", lambda name, fn, *a: fn(*a))
    wm._state["stored"] = stored()
    assert wm.refresh_in_background(MON_0800) is True
    assert wm.refresh_in_background(MON_0800) is False                         # one already running
    gate.set()
    for _ in range(100):
        if not wm._lock.locked():
            break
        time.sleep(0.02)
    assert not wm._lock.locked()
    assert wm._state["stored"]["through"] == "2026-12-07" and "alpaca down" in wm._state["error"]
    assert wm._state["failed_at"] > 0


def test_a_good_build_is_stored(monkeypatch):
    from src import heavy
    monkeypatch.setattr(wm, "build", lambda now: stored("2026-12-14T08:00-05:00"))
    monkeypatch.setattr(heavy, "run", lambda name, fn, *a: fn(*a))
    assert wm.refresh_in_background(MON_0800)
    for _ in range(100):
        if not wm._lock.locked():
            break
        time.sleep(0.02)
    assert wm.load()["built_at"] == "2026-12-14T08:00-05:00" and wm._state["error"] is None


def test_no_build_when_memory_is_already_high(monkeypatch):
    from src import heavy
    built = []
    monkeypatch.setattr(heavy, "should_skip", lambda name: name == "whole market scan")
    monkeypatch.setattr(heavy, "run", lambda name, fn, *a: built.append(name))
    assert wm.refresh_in_background(MON_0800)
    for _ in range(100):
        if not wm._lock.locked():
            break
        time.sleep(0.02)
    assert built == [] and not wm._lock.locked() and wm._state["failed_at"] == 0.0      # tried again next check


def test_a_thread_that_cannot_start_releases_the_lock(monkeypatch):
    class NoThread:
        def __init__(self, *a, **k):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")
    monkeypatch.setattr(threading, "Thread", NoThread)
    assert wm.refresh_in_background(MON_0800) is False and not wm._lock.locked()


def test_maybe_refresh(monkeypatch):
    started = []
    monkeypatch.setattr(wm, "refresh_in_background", lambda now=None: started.append(now) or True)
    wm._state.update(stored=stored("2026-12-13T20:00-05:00"), loaded_at=time.time())
    assert wm.maybe_refresh(MON_0800) is False and started == []              # a day old
    wm._state.update(stored=stored("2026-12-06T20:00-05:00"), loaded_at=time.time())
    assert wm.maybe_refresh(MON_1100) is False                                 # due, but busy hours
    assert wm.maybe_refresh(MON_0800) is True and started == [MON_0800]
    monkeypatch.setattr(wm, "load", lambda: 1 / 0)
    assert wm.maybe_refresh(MON_0800) is False                                 # never raises


# ---- the view

def test_view_with_nothing_yet_starts_a_build(monkeypatch):
    started = []
    monkeypatch.setattr(wm, "refresh_in_background", lambda now=None: started.append(1) or True)
    v = wm.view(now=MON_1100)
    assert v["ok"] is False and v["retry"] is True and v["building"] is True and started == [1]
    assert "being built" in v["note"] and v["rows"] == []


def test_view_after_a_failure_says_so(monkeypatch):
    wm._state.update(failed_at=time.time(), error="alpaca down")
    v = wm.view(now=MON_1100)
    assert v["ok"] is False and v["building"] is False and "failed" in v["note"]


def test_view_sorts_and_limits(monkeypatch):
    wm._state.update(stored=stored("2026-12-13T20:00-05:00"), loaded_at=time.time())
    order = lambda sort, **k: [r["symbol"] for r in wm.view(sort=sort, now=MON_1100, **k)["rows"]]
    assert order("typical") == ["AA", "BB", "CC"]
    assert order("t") == ["BB", "AA", "CC"]                                    # no t sorts last, below a negative one
    assert order("up") == ["CC", "AA", "BB"]
    assert order("recent") == ["BB", "AA", "CC"]
    assert order("net100") == ["CC", "AA", "BB"]
    assert order("avg") == ["BB", "AA", "CC"]
    assert order("nonsense") == ["AA", "BB", "CC"] and wm.view(sort="nonsense", now=MON_1100)["sort"] == "typical"
    assert order("typical", limit=1) == ["AA"] and order("typical", limit=0) == ["AA"]
    v = wm.view(now=MON_1100)
    assert v["ok"] and v["building"] is False and v["age_days"] == pytest.approx(0.6, abs=0.1)
    assert v["through"] == "2026-12-07" and v["summary"] == {"liquid": 3} and v["cost_bp"] == 2.0


def test_view_of_an_old_build_refreshes_at_quiet_times(monkeypatch):
    started = []
    monkeypatch.setattr(wm, "refresh_in_background", lambda now=None: started.append(1) or True)
    wm._state.update(stored=stored("2026-12-05T20:00-05:00"), loaded_at=time.time())
    v = wm.view(now=MON_1100)
    assert v["ok"] and v["building"] is False and started == []
    v = wm.view(now=MON_0800)
    assert v["ok"] and v["building"] is True and started == [1] and len(v["rows"]) == 3


def test_route(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.api.routes import router
    seen = []
    monkeypatch.setattr(wm, "view", lambda sort, limit: seen.append((sort, limit)) or {"ok": True, "rows": []})
    app = FastAPI()
    app.include_router(router)
    c = TestClient(app)
    assert c.get("/whole-market?sort=t&limit=50").json() == {"ok": True, "rows": []}
    assert c.get("/whole-market").status_code == 200
    assert seen == [("t", 50), ("typical", 100)]
    assert c.get("/whole-market?limit=501").status_code == 422


def test_the_loop_checks_before_the_market_hours_gate():
    import inspect
    from src import main
    loop = inspect.getsource(main._intraday_scan_loop)
    assert loop.index("whole_market.maybe_refresh()") < loop.index("if not _is_market_hours_et():")



def test_standard_error_counts_include_the_boundary(monkeypatch):
    """2.0 counts at 2 and 3.0 at 3; a stock without a test counts at neither."""
    ts = {"AA": 2.0, "BB": 3.0, "CC": 1.99, "DD": None}
    fake_market(monkeypatch, {s: bars([0.6, -0.2] * 50) for s in ts})
    monkeypatch.setattr(wm, "stock_row", lambda sym, *a: {"symbol": sym, "t": ts[sym], "typical_night": 0.1, "passes": False})
    s = wm.build(MON_0800)["summary"]
    assert (s["liquid"], s["t2"], s["t3"], s["passed"]) == (4, 2, 1, 0)



def test_other_securities_are_not_common_stock():
    others = ["Strive, Inc. Variable Rate Series A Perpetual Preferred Stock",
              "Alphabet Inc. Depositary Shares representing a 1/20th Interest in a Share of Preferred Stock",
              "Adamas Trust, Inc. 9.125% Senior Notes due 2030", "Some Acquisition Corp Units",
              "Some Acquisition Corp Warrants", "Some Acquisition Corp Rights", "Citigroup Fixed-Rate Notes",
              "Example Corp Depositary Shares, each representing a 1/40th interest in a share of Series B"]
    stocks = ["Preferred Bank Common Stock", "Embraer S.A. American Depositary Shares (Each representing 4 Common Shares)",
              "Ascentage Pharma Group International American Depository Shares", "Unit Corporation Common Stock",
              "Apple Inc. Common Stock"]
    assert [n for n in others if not wm.is_other_security(n)] == []
    assert [n for n in stocks if wm.is_other_security(n)] == []
    assert wm.ADR.search("Ascentage Pharma Group International American Depository Shares")
