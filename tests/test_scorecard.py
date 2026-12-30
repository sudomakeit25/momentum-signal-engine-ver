"""Scorecard (src/scanner/scorecard.py): logging, outcomes, summary. No network."""

import base64
import json
import random
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pandas as pd
import pytest

from src.scanner import scorecard as sc

ET = ZoneInfo("America/New_York")
MON_10 = datetime(2026, 11, 9, 10, 0, tzinfo=ET)


class FakeRedis:
    def __init__(self):
        self.data, self.fail_get, self.fail_set = {}, False, False
    def get(self, k):
        if self.fail_get:
            raise TimeoutError()
        return self.data.get(k)
    def set(self, k, v, nx=None):
        if self.fail_set:
            raise TimeoutError()
        if nx and k in self.data:
            return False
        self.data[k] = v
        return True


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    monkeypatch.setattr(sc, "_get_redis", lambda: None)
    monkeypatch.setattr(sc, "_mem", None)
    monkeypatch.setattr(sc, "_last_refresh", 0.0)
    # SPY's bars are fetched and tested in tests/test_scorecard_spy.py; here
    # they would add requests to the counts these tests check
    monkeypatch.setattr(sc, "_spy_data", lambda: None)
    # Fixed dates are used throughout; do not let the retention window make
    # these tests depend on the day they are run.
    monkeypatch.setattr(sc, "_KEEP_DAYS", 100_000)
    yield


def alert(symbol="NVDA", kind="higher_low", direction="up", price=100.0, **kw):
    # graded from its own price: the delayed-price path is tested in test_real_entry.py
    return {"symbol": symbol, "kind": kind, "direction": direction, "price": price, "priced": "live", **kw}


def five_min(day: date, closes, start=(9, 30), highs=None, lows=None):
    t0 = datetime(day.year, day.month, day.day, *start, tzinfo=ET)
    idx = pd.DatetimeIndex([t0 + timedelta(minutes=5 * i) for i in range(len(closes))])
    return pd.DataFrame({"open": closes, "high": highs or closes, "low": lows or closes,
                         "close": closes, "volume": 1000}, index=idx)


def daily(pairs):
    """pairs: [(date, close)], stamped the way Alpaca stamps daily bars."""
    idx = pd.DatetimeIndex([pd.Timestamp(d, tz="UTC") + pd.Timedelta(hours=5) for d, _ in pairs])
    closes = [c for _, c in pairs]
    return pd.DataFrame({"open": closes, "high": closes, "low": closes, "close": closes,
                         "volume": 1000}, index=idx)


def weekdays(start: date, n: int) -> list[date]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


# ------------------------------------------------------------------ logging

class TestLogging:
    def test_logs_once_per_symbol_kind_direction_and_day(self):
        assert sc.log_alerts([alert(), alert()], now=MON_10) == 1
        assert sc.log_alerts([alert(price=105.0)], now=MON_10) == 0     # same day: kept as first seen
        assert sc.log_alerts([alert(kind="vwap_reclaim"), alert(direction="down")], now=MON_10) == 2
        assert sc.log_alerts([alert()], now=MON_10 + timedelta(days=1)) == 1
        recs = sc._load()
        assert len(recs) == 4 and recs[0]["price"] == 100.0
        assert recs[0]["id"] == "2026-11-09:NVDA:higher_low:up"

    def test_rejects_unusable_alerts(self):
        bad = [alert(direction="sideways"), alert(price=0), alert(price=None), alert(symbol=""),
               alert(kind=""), {"symbol": "X"}, alert(price="12")]
        assert sc.log_alerts(bad, now=MON_10) == 0 and sc._load() == []
        assert sc.log_alerts([], now=MON_10) == 0

    def test_uses_the_alert_time_when_given(self):
        sc.log_alerts([alert(time="2026-11-06T14:35:00-05:00")], now=MON_10)
        r = sc._load()[0]
        assert r["date"] == "2026-11-06" and r["ts"].startswith("2026-11-06T14:35:00")

    def test_naive_and_malformed_times(self):
        sc.log_alerts([alert(symbol="A", time="2026-11-06T14:35:00"),
                       alert(symbol="B", time="not a time")], now=MON_10)
        by = {r["symbol"]: r for r in sc._load()}
        assert by["A"]["date"] == "2026-11-06" and by["B"]["date"] == "2026-11-09"

    def test_from_signal(self):
        from src.data.models import SetupType, Signal, SignalAction
        s = Signal(symbol="NVDA", action=SignalAction.SELL, setup_type=SetupType.VWAP_REJECTION,
                   entry=100.0, stop_loss=101.0, target=98.0, rr_ratio=2.0, confidence=0.6,
                   timestamp=MON_10)
        a = sc.from_signal(s)
        assert (a["kind"], a["direction"], a["price"], a["stop"], a["target"]) == \
            ("vwap_rejection", "down", 100.0, 101.0, 98.0)
        assert sc.log_alerts([a]) == 1

    def test_old_records_and_overflow_are_trimmed(self, monkeypatch):
        monkeypatch.setattr(sc, "_MAX_RECORDS", 3)
        monkeypatch.setattr(sc, "_KEEP_DAYS", 90)
        today = datetime.now(tz=ET)
        sc.log_alerts([alert(symbol="OLD")], now=today - timedelta(days=200))
        assert sc._load() == []
        sc.log_alerts([alert(symbol=f"S{i}") for i in range(5)], now=today)
        assert [r["symbol"] for r in sc._load()] == ["S2", "S3", "S4"]

    def test_persists_to_redis_and_survives_a_restart(self, monkeypatch):
        r = FakeRedis()
        monkeypatch.setattr(sc, "_get_redis", lambda: r)
        sc.log_alerts([alert()], now=datetime.now(tz=ET))
        monkeypatch.setattr(sc, "_mem", None)                 # restart
        assert len(sc._load()) == 1

    def test_redis_failures_do_not_raise_or_lose_the_session_copy(self, monkeypatch):
        r = FakeRedis()
        monkeypatch.setattr(sc, "_get_redis", lambda: r)
        r.fail_set = True
        assert sc.log_alerts([alert()], now=datetime.now(tz=ET)) == 1
        r.fail_get = True
        assert len(sc._load()) == 1


# --------------------------------------------------------------- evaluation

def record(**kw):
    base = {"id": "x", "ts": "2026-11-09T10:00:00-05:00", "date": "2026-11-09", "symbol": "NVDA",
            "kind": "higher_low", "direction": "up", "price": 100.0, "stop": None,
            "target": None, "outcome": {}, "final": False,
            # graded from its own price: the delayed-price path is tested in test_real_entry.py
            "priced": "live"}
    base.update(kw)
    return base


MON = date(2026, 11, 9)
LATER = date(2026, 11, 20)


class TestEvaluate:
    def test_all_horizons_long(self):
        # bars at 09:30 .. ; alert at 10:00 -> 10:15 is bar 9, 11:00 is bar 18
        closes = [100.0] * 9 + [101.0] + [100.5] * 8 + [103.0] + [102.0] * 5
        days = weekdays(MON, 7)
        d = daily([(days[0], 102.0), (days[1], 99.0), (days[2], 99.5), (days[3], 100.0),
                   (days[4], 104.0), (days[5], 106.0), (days[6], 107.0)])
        out = sc.evaluate(record(), five_min(MON, closes), d, LATER)
        # night: the next open (99, these bars open at their close) against the day's close (102)
        assert out == {"m15": 1.0, "h1": 3.0, "eod": 2.0, "d1": -1.0, "d5": 6.0, "night": -2.94}

    def test_short_alerts_are_signed_so_a_fall_is_positive(self):
        closes = [100.0] * 9 + [98.0] + [98.0] * 14
        d = daily([(MON, 97.0)])
        out = sc.evaluate(record(direction="down"), five_min(MON, closes), d, LATER)
        assert out["m15"] == 2.0 and out["eod"] == 3.0

    def test_same_day_nothing_is_final_yet(self):
        closes = [100.0] * 9 + [101.0] * 3
        d = daily([(MON, 101.5)])                 # today's bar is still forming
        out = sc.evaluate(record(), five_min(MON, closes), d, today=MON)
        assert out == {"m15": 1.0}                # no eod / d1 until the session has closed

    def test_next_day_close_is_not_counted_until_that_day_is_over(self):
        days = weekdays(MON, 2)
        d = daily([(days[0], 102.0), (days[1], 105.0)])
        assert "d1" not in sc.evaluate(record(), None, d, today=days[1])
        assert sc.evaluate(record(), None, d, today=days[1] + timedelta(days=1))["d1"] == 5.0

    def test_alert_late_in_the_day_has_no_intraday_horizons(self):
        r = record(ts="2026-11-09T15:55:00-05:00")
        out = sc.evaluate(r, five_min(MON, [100.0] * 78), daily([(MON, 101.0)]), LATER)
        assert "m15" not in out and "h1" not in out and out["eod"] == 1.0

    def test_missing_data_yields_nothing_and_keeps_existing(self):
        assert sc.evaluate(record(), None, None, LATER) == {}
        assert sc.evaluate(record(), pd.DataFrame(), pd.DataFrame(), LATER) == {}
        kept = sc.evaluate(record(outcome={"m15": 9.9}), None, None, LATER)
        assert kept == {"m15": 9.9}

    def test_existing_values_are_not_recomputed(self):
        closes = [100.0] * 9 + [101.0] * 15
        out = sc.evaluate(record(outcome={"m15": -7.0}), five_min(MON, closes), None, LATER)
        assert out["m15"] == -7.0 and out["h1"] == 1.0

    def test_alert_date_missing_from_daily_bars(self):
        d = daily([(date(2026, 11, 2), 90.0), (date(2026, 11, 3), 91.0)])
        assert sc.evaluate(record(), None, d, LATER) == {}

    def test_unsorted_daily_bars(self):
        days = weekdays(MON, 2)
        d = daily([(days[1], 105.0), (days[0], 102.0)])
        out = sc.evaluate(record(), None, d, LATER)
        assert out["eod"] == 2.0 and out["d1"] == 5.0

    def test_first_touch_target_stop_and_neither(self):
        r = record(stop=99.0, target=102.0)
        up = five_min(MON, [100.0] * 20, highs=[100.5] * 12 + [102.1] + [100.5] * 7,
                      lows=[99.5] * 20)
        assert sc.evaluate(r, up, None, LATER)["first_touch"] == "target"
        down = five_min(MON, [100.0] * 20, highs=[100.5] * 20,
                        lows=[99.5] * 10 + [98.9] + [99.5] * 9)
        assert sc.evaluate(r, down, None, LATER)["first_touch"] == "stop"
        flat = five_min(MON, [100.0] * 20, highs=[100.5] * 20, lows=[99.5] * 20)
        assert sc.evaluate(r, flat, None, LATER)["first_touch"] == "neither"

    def test_first_touch_ignores_bars_before_the_alert(self):
        r = record(stop=99.0, target=102.0)
        early = five_min(MON, [100.0] * 20, highs=[103.0] * 3 + [100.5] * 17, lows=[99.5] * 20)
        assert sc.evaluate(r, early, None, LATER)["first_touch"] == "neither"

    def test_first_touch_both_in_one_bar_counts_as_stop(self):
        r = record(stop=99.0, target=102.0)
        both = five_min(MON, [100.0] * 20, highs=[100.5] * 12 + [102.5] + [100.5] * 7,
                        lows=[99.5] * 12 + [98.5] + [99.5] * 7)
        assert sc.evaluate(r, both, None, LATER)["first_touch"] == "stop"

    def test_first_touch_for_a_short(self):
        r = record(direction="down", stop=101.0, target=98.0)
        bars = five_min(MON, [100.0] * 20, highs=[100.5] * 20,
                        lows=[99.5] * 10 + [97.9] + [99.5] * 9)
        assert sc.evaluate(r, bars, None, LATER)["first_touch"] == "target"

    def test_first_touch_waits_for_the_day_to_end(self):
        r = record(stop=99.0, target=102.0)
        flat = five_min(MON, [100.0] * 20, highs=[100.5] * 20, lows=[99.5] * 20)
        assert "first_touch" not in sc.evaluate(r, flat, None, today=MON)


# ------------------------------------------------------------------ refresh

class TestRefresh:
    def _feeds(self, monkeypatch, daily_map, five_map=None, fail=False):
        calls = []
        def multi(symbols, days=200, timeframe=None):
            calls.append((sorted(symbols), "5m" if timeframe is not None else "1d"))
            if fail:
                raise RuntimeError("alpaca down")
            src = five_map if timeframe is not None else daily_map
            return {s: src[s] for s in symbols if s in (src or {})}
        monkeypatch.setattr(sc.client, "get_multi_bars", multi)
        return calls

    def test_fills_outcomes_and_marks_final(self, monkeypatch):
        days = weekdays(MON, 7)
        sc.log_alerts([alert()], now=MON_10)
        self._feeds(monkeypatch, {"NVDA": daily([(d, 100.0 + i) for i, d in enumerate(days)])})
        now = datetime(2026, 11, 20, 12, 0, tzinfo=ET)
        assert sc.refresh_outcomes(now=now) == 1
        r = sc._load()[0]
        assert r["outcome"] == {"eod": 0.0, "d1": 1.0, "d5": 5.0, "night": 1.0} and r["final"] is True
        assert sc.refresh_outcomes(now=now) == 0          # nothing pending any more

    def test_recent_alerts_fetch_intraday_bars_and_old_ones_do_not(self, monkeypatch):
        sc.log_alerts([alert(symbol="NEW")], now=datetime(2026, 11, 19, 10, 0, tzinfo=ET))
        sc.log_alerts([alert(symbol="OLD")], now=datetime(2026, 11, 10, 10, 0, tzinfo=ET))
        calls = self._feeds(monkeypatch, {})
        sc.refresh_outcomes(now=datetime(2026, 11, 20, 12, 0, tzinfo=ET))
        assert (["NEW", "OLD"], "1d") in calls and (["NEW"], "5m") in calls

    def test_very_old_pending_record_is_closed_out(self, monkeypatch):
        sc.log_alerts([alert()], now=datetime.now(tz=ET) - timedelta(days=20))
        self._feeds(monkeypatch, {})
        assert sc.refresh_outcomes(now=datetime.now(tz=ET)) == 1
        assert sc._load()[0]["final"] is True

    def test_price_failure_changes_nothing(self, monkeypatch):
        sc.log_alerts([alert()], now=MON_10)
        self._feeds(monkeypatch, {}, fail=True)
        assert sc.refresh_outcomes(now=datetime(2026, 11, 20, tzinfo=ET)) == 0
        assert sc._load()[0]["outcome"] == {}

    def test_throttled_without_an_explicit_time(self, monkeypatch):
        sc.log_alerts([alert()], now=datetime.now(tz=ET))
        calls = self._feeds(monkeypatch, {})
        sc.refresh_outcomes()
        n = len(calls)
        sc.refresh_outcomes()
        assert len(calls) == n

    def test_alert_logged_during_a_refresh_is_not_lost(self, monkeypatch):
        days = weekdays(MON, 7)
        sc.log_alerts([alert()], now=MON_10)
        def multi(symbols, days_=200, timeframe=None, **k):
            sc.log_alerts([alert(symbol="LATE")], now=MON_10)       # arrives mid-refresh
            return {"NVDA": daily([(d, 100.0 + i) for i, d in enumerate(days)])}
        monkeypatch.setattr(sc.client, "get_multi_bars", lambda symbols, days=200, timeframe=None: multi(symbols))
        sc.refresh_outcomes(now=datetime(2026, 11, 20, tzinfo=ET))
        by = {r["symbol"]: r for r in sc._load()}
        assert set(by) == {"NVDA", "LATE"} and by["NVDA"]["final"] is True

    def _many_recent(self, n):
        syms = [f"S{i:02d}" for i in range(n)]
        sc.log_alerts([alert(symbol=s) for s in syms], now=datetime(2026, 11, 19, 10, 0, tzinfo=ET))
        bars = {s: daily([(date(2026, 11, 19), 100.0), (date(2026, 11, 20), 101.0)]) for s in syms}
        return syms, bars

    def test_intraday_bars_are_fetched_a_few_symbols_at_a_time(self, monkeypatch):
        # Found on 2026-11-11: one request for every pending alert's 5-minute
        # bars took the host to 478 MB of its 512 MB.
        syms, bars = self._many_recent(25)
        calls = self._feeds(monkeypatch, bars)
        sc.refresh_outcomes(now=datetime(2026, 11, 20, 12, 0, tzinfo=ET))
        five = [c for c, kind in calls if kind == "5m"]
        assert five and all(len(c) <= sc._BARS5_CHUNK for c in five)
        assert sorted(s for c in five for s in c) == syms

    def test_a_failed_intraday_piece_leaves_only_its_alerts_pending(self, monkeypatch):
        syms, bars = self._many_recent(25)
        def multi(symbols, days=200, timeframe=None):
            if timeframe is not None and "S00" in symbols:
                raise RuntimeError("alpaca error")
            return {s: bars[s] for s in symbols} if timeframe is None else {}
        monkeypatch.setattr(sc.client, "get_multi_bars", multi)
        changed = sc.refresh_outcomes(now=datetime(2026, 11, 20, 12, 0, tzinfo=ET))
        by = {r["symbol"]: r for r in sc._load()}
        failed = syms[:sc._BARS5_CHUNK]
        assert all(by[s]["outcome"] == {} for s in failed)
        assert all(by[s]["outcome"] for s in syms if s not in failed)
        assert changed == len(syms) - len(failed)

    def test_same_outcomes_whether_fetched_in_pieces_or_at_once(self, monkeypatch):
        syms, bars = self._many_recent(12)
        self._feeds(monkeypatch, bars)
        monkeypatch.setattr(sc, "_BARS5_CHUNK", 1000)
        sc.refresh_outcomes(now=datetime(2026, 11, 20, 12, 0, tzinfo=ET))
        whole = {r["symbol"]: r["outcome"] for r in sc._load()}
        monkeypatch.setattr(sc, "_mem", None)
        self._many_recent(12)
        monkeypatch.setattr(sc, "_BARS5_CHUNK", 3)
        sc.refresh_outcomes(now=datetime(2026, 11, 20, 12, 0, tzinfo=ET))
        assert whole and {r["symbol"]: r["outcome"] for r in sc._load()} == whole


# ------------------------------------------------------------------ summary

class TestSummary:
    def test_win_rate_and_average_per_kind_and_direction(self):
        recs = [
            record(id="1", outcome={"m15": 1.0, "eod": 2.0, "first_touch": "target"}),
            record(id="2", outcome={"m15": -1.0, "eod": 4.0, "first_touch": "stop"}),
            record(id="3", outcome={"m15": 3.0}),
            record(id="4", kind="exhaustion_top", direction="down", outcome={}),
        ]
        rows = sc.summarize(recs)
        hl = rows[0]
        assert (hl["kind"], hl["direction"], hl["alerts"]) == ("higher_low", "up", 3)
        assert hl["m15"] == {"n": 3, "win_pct": 67.0, "avg_pct": 1.0, "vs_market": None, "vs_spy": None}
        assert hl["eod"] == {"n": 2, "win_pct": 100.0, "avg_pct": 3.0, "vs_market": None, "vs_spy": None}
        assert hl["d5"] == {"n": 0, "win_pct": None, "avg_pct": None, "vs_market": None, "vs_spy": None}
        assert hl["first_touch"] == {"n": 2, "target": 1, "stop": 1, "neither": 0}
        assert rows[1]["first_touch"] is None and rows[1]["m15"]["n"] == 0

    def test_zero_return_is_not_a_win(self):
        row = sc.summarize([record(outcome={"m15": 0.0})])[0]
        assert row["m15"]["win_pct"] == 0.0

    def test_empty(self):
        assert sc.summarize([]) == []

    def test_report_shape_and_window(self, monkeypatch):
        monkeypatch.setattr(sc.client, "get_multi_bars", lambda *a, **k: {})
        today = datetime.now(tz=ET)
        sc.log_alerts([alert(symbol="NEW")], now=today)
        sc.log_alerts([alert(symbol="OLDER")], now=today - timedelta(days=45))
        rep = sc.report(days=30)
        assert rep["total_alerts"] == 1 and [r["symbol"] for r in rep["recent"]] == ["NEW"]
        assert set(rep["horizons"]) == set(sc.HORIZONS)
        assert sc.report(days=90, refresh=False)["total_alerts"] == 2

    def test_route(self, monkeypatch):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from src.api.routes import router
        monkeypatch.setattr(sc.client, "get_multi_bars", lambda *a, **k: {})
        app = FastAPI(); app.include_router(router)
        c = TestClient(app)
        assert set(c.get("/scorecard").json()) >= {"summary", "recent", "total_alerts"}
        assert c.get("/scorecard?days=0").status_code == 422



class TestNight:
    """The next session's open against the alert day's close."""

    def test_measured_once_the_next_session_has_opened(self):
        days = weekdays(MON, 2)
        d = daily([(days[0], 100.0), (days[1], 103.0)])
        d.iloc[1, d.columns.get_loc("open")] = 101.0
        assert "night" not in sc.evaluate(record(), None, d.iloc[:1], today=days[0])
        assert sc.evaluate(record(), None, d, today=days[1])["night"] == 1.0
        assert sc.evaluate(record(direction="down"), None, d, today=days[1])["night"] == -1.0

    def test_not_measured_without_opens(self):
        days = weekdays(MON, 2)
        d = daily([(days[0], 100.0), (days[1], 103.0)]).drop(columns=["open"])
        assert "night" not in sc.evaluate(record(), None, d, today=days[1])

    def test_summary_reports_it(self):
        recs = [{"kind": "overnight_pick", "direction": "up", "outcome": {"night": v}} for v in (0.5, -0.2, 0.3)]
        row = sc.summarize(recs)[0]
        assert row["night"] == {"n": 3, "win_pct": 67.0, "avg_pct": 0.2, "vs_market": None, "vs_spy": None}


class TestAnotherStore:
    """A second set of records under its own key (the Buy now? verdicts on
    every stock): kept, trimmed and scored apart from the alerts."""

    def test_records_go_to_their_own_key_and_memory(self, monkeypatch):
        r = FakeRedis()
        monkeypatch.setattr(sc, "_get_redis", lambda: r)
        other = sc.Store("mse:test_other", max_records=2, keep_days=100_000)
        now = datetime.now(tz=ET)
        sc.log_alerts([alert(symbol="MAIN")], now=now)
        assert sc.log_alerts([alert(symbol=f"O{i}") for i in range(3)], now=now, store=other) == 3
        assert [x["symbol"] for x in sc._load()] == ["MAIN"]
        assert [x["symbol"] for x in sc._load(other)] == ["O1", "O2"]            # its own cap
        assert set(r.data) == {"mse:scorecard:packed", "mse:test_other:packed"}
        other.mem = None                                                          # a restart
        assert [x["symbol"] for x in sc._load(other)] == ["O1", "O2"]

    def test_its_own_retention(self, monkeypatch):
        other = sc.Store("mse:test_other", max_records=100, keep_days=30)
        today = datetime.now(tz=ET)
        sc.log_alerts([alert(symbol="OLD")], now=today - timedelta(days=40), store=other)
        sc.log_alerts([alert(symbol="NEW")], now=today, store=other)
        assert [x["symbol"] for x in sc._load(other)] == ["NEW"]

    def test_extra_fields_are_kept(self):
        other = sc.Store("mse:test_other", max_records=100, keep_days=100_000)
        sc.log_alerts([alert(setup="v_reversal", daily="hold", junk="x")], now=MON_10, store=other)
        (rec,) = sc._load(other)
        assert rec["setup"] == "v_reversal" and rec["daily"] == "hold" and "junk" not in rec
        sc.log_alerts([alert(symbol="NONE", setup=None)], now=MON_10, store=other)
        assert "setup" not in sc._load(other)[-1]

    def test_scored_on_its_own_timer(self, monkeypatch):
        from src.data import client
        calls = []
        monkeypatch.setattr(client, "get_multi_bars", lambda syms, **k: calls.append(list(syms)) or {})
        other = sc.Store("mse:test_other", max_records=100, keep_days=100_000)
        # today (so not final after one look) at 10:00, so its 15-minute and 1-hour results can still arrive
        today = datetime.now(tz=ET).replace(hour=10, minute=0, second=0, microsecond=0)
        sc.log_alerts([alert(symbol="MAIN")], now=today)
        sc.log_alerts([alert(symbol="OTHER")], now=today, store=other)
        sc.refresh_outcomes()                                  # the main store, now
        sc.refresh_outcomes(store=other)                       # the other store has its own timer
        assert [c for c in calls if c] == [["MAIN"], ["MAIN"], ["OTHER"], ["OTHER"]]      # daily, then 5-minute
        calls.clear()
        sc.refresh_outcomes(store=other)                       # throttled on its own
        sc.refresh_outcomes(store=other, min_interval=0)
        assert calls == [["OTHER"], ["OTHER"]]
        assert other.last_refresh > 0 and sc._last_refresh > 0



class TestFreshCopy:
    """One process writes the records: a copy read or written within
    FRESH_SECONDS is reused instead of reading Redis again."""

    def test_reads_reuse_a_fresh_copy(self, monkeypatch):
        r = FakeRedis()
        gets = []
        real_get = r.get
        r.get = lambda k: gets.append(k) or real_get(k)
        monkeypatch.setattr(sc, "_get_redis", lambda: r)
        monkeypatch.setattr(sc, "_loaded_at", 0.0)
        clock = [1000.0]
        monkeypatch.setattr(sc.time, "time", lambda: clock[0])
        sc.log_alerts([alert(symbol="A")], now=datetime.now(tz=ET))      # reads once, then writes
        asked = len(gets)                                                  # (the packed list, and with none the plain one)
        sc._load(); sc._load()
        assert len(gets) == asked == 2                                     # what it wrote is current
        clock[0] += sc.FRESH_SECONDS
        assert [x["symbol"] for x in sc._load()] == ["A"] and len(gets) == asked + 1

    def test_a_failed_read_is_not_treated_as_fresh(self, monkeypatch):
        r = FakeRedis()
        monkeypatch.setattr(sc, "_get_redis", lambda: r)
        monkeypatch.setattr(sc, "_loaded_at", 0.0)
        r.data[sc._KEY] = '[{"id": "x", "date": "2026-11-09", "symbol": "X"}]'
        r.fail_get = True
        assert sc._load() == []
        r.fail_get = False
        assert [x["symbol"] for x in sc._load()] == ["X"]                  # read again at once

    def test_each_store_keeps_its_own_clock(self, monkeypatch):
        r = FakeRedis()
        monkeypatch.setattr(sc, "_get_redis", lambda: r)
        monkeypatch.setattr(sc, "_loaded_at", 0.0)
        other = sc.Store("mse:test_other", 100, 100_000)
        sc._load()
        r.data["mse:test_other"] = '[{"id": "y", "date": "2026-11-09", "symbol": "Y"}]'
        assert [x["symbol"] for x in sc._load(other)] == ["Y"]


    def test_a_read_alone_is_fresh_and_a_late_write_extends_it(self, monkeypatch):
        r = FakeRedis()
        gets = []
        real_get = r.get
        r.get = lambda k: gets.append(k) or real_get(k)
        monkeypatch.setattr(sc, "_get_redis", lambda: r)
        monkeypatch.setattr(sc, "_loaded_at", 0.0)
        clock = [1000.0]
        monkeypatch.setattr(sc.time, "time", lambda: clock[0])
        r.data[sc._KEY + sc.PACKED] = sc._pack([])
        sc._load()
        sc._load()
        assert len(gets) == 1                                              # the read alone counts
        clock[0] += 100
        sc.log_alerts([alert(symbol="B")], now=datetime.now(tz=ET))       # reuses the copy, then writes
        clock[0] += 50                                                     # 150 s after the read, 50 after the write
        assert [x["symbol"] for x in sc._load()] == ["B"] and len(gets) == 1


def graded(n):
    """Records as they look once they are graded: a few hundred symbols, prices and results of all sizes."""
    draw = random.Random(4)
    names = ["".join(draw.choices("ABCDEFGHIJKLMNOPQRSTUVWXYZ", k=4)) for _ in range(400)]
    out = []
    for i in range(n):
        when = datetime(2026, 11, 2, 9, 45, tzinfo=ET) + timedelta(minutes=9 * i + draw.randrange(9), seconds=draw.randrange(60))
        kind, up, price = draw.choice(sc.PATTERN_KINDS + sc.BAR_TIMED_KINDS), draw.random() < 0.5, round(draw.uniform(1, 400), 4)
        symbol, direction, day = draw.choice(names), "up" if up else "down", when.date().isoformat()
        out.append({"id": f"{day}:{symbol}:{kind}:{direction}", "ts": when.isoformat(), "date": day, "symbol": symbol, "kind": kind,
                    "direction": direction, "price": price, "stop": round(price * 0.97, 4), "target": None, "signal_price": round(price * 1.002, 4),
                    "chop": draw.randrange(100), "choppy": draw.random() < 0.4,
                    "outcome": {**{h: round(draw.gauss(0, 3), 2) for h in sc.HORIZONS},
                                "spy": {"entry": round(draw.uniform(700, 750), 4), "beta": round(draw.uniform(0.5, 4), 2),
                                        **{h: round(draw.gauss(0, 0.6), 2) for h in sc.HORIZONS}}},
                    "final": True})
    return out


def upstash(kept: dict, seen: list):
    """upstash_redis's own client against a stand-in for its server, which holds `kept` and answers in base64
    as asked. `seen` gets (command, key, bytes) of every request."""
    from upstash_redis import Redis

    def server(request):
        command, key, *value = json.loads(request.content)
        seen.append((command, key, len(request.content)))
        if command == "SET":
            if value[1:] == ["NX"] and key in kept:
                return httpx.Response(200, json={"result": None})
            kept[key] = value[0]
            return httpx.Response(200, json={"result": base64.b64encode(b"OK").decode()})
        assert request.headers["Upstash-Encoding"] == "base64"
        got = kept.get(key)
        return httpx.Response(200, json={"result": None if got is None else base64.b64encode(got.encode()).decode()})
    client = Redis(url="https://store.test", token="t")
    client._http._client = httpx.Client(transport=httpx.MockTransport(server))
    return client


class TestPacked:
    """The lists are stored packed: the whole of one goes out with every change
    and comes back with most reads, and the free store has 10 GB a month."""

    @pytest.fixture(autouse=True)
    def r(self, monkeypatch):
        r = FakeRedis()
        for name, value in (("_get_redis", lambda: r), ("_loaded_at", 0.0), ("_read_ok", False)):
            monkeypatch.setattr(sc, name, value)
        return r

    def restart(self, monkeypatch):
        for name, value in (("_mem", None), ("_loaded_at", 0.0), ("_read_ok", False)):
            monkeypatch.setattr(sc, name, value)

    def test_a_month_of_sessions_takes_less_than_half_of_the_free_plan(self, r):
        """On 2026-12-29 the list went out about 95 times and came back as often. Plain, a
        month of that is past the limit, and with the store blocked the app sends no
        alerts after a restart. Packed, even a list that is full stays under it."""
        def month(text):                        # the client asks for its answers in base64: a third more on the way back
            return 21 * (95 * len(text) + 95 * len(text) * 4 / 3)
        sessions = len([d for d in weekdays(date(2026, 11, 19), 40) if d <= date(2026, 11, 19) + timedelta(days=sc.RECENT_DAYS)])
        sc._load()
        sc._save(graded(217 * sessions))
        (packed,) = r.data.values()
        assert month(packed) < 10e9 / 2 < 10e9 < month(json.dumps(sc._load(), separators=(",", ":")))
        sc._save(graded(sc._MAX_RECORDS))
        (packed,) = r.data.values()
        assert month(packed) < 0.75 * 10e9

    @pytest.mark.parametrize("records", [
        [], graded(3), graded(300)[::-1], random.Random(2).sample(graded(300), 300), graded(2) * 2,
        [{"id": "x", "date": "2026-12-29", "why": "caf\u00e9 \u2192 \"quoted\"\n", "stop": None, "outcome": {"spy": {"beta": None}}, "price": 1e-9}],
    ], ids=["none", "three", "newest first", "in no order", "twice the same", "odd content"])
    def test_what_is_stored_comes_back_as_it_was(self, monkeypatch, records):
        sc._load()
        sc._save(records)
        self.restart(monkeypatch)
        assert sc._load() == records

    def test_a_list_stored_earlier_can_still_be_read(self, r):
        """The format itself. A _pack and an _unpack changed together would pass every other test
        here, take the stored history for a broken one, and start again with nothing."""
        r.data["mse:scorecard:packed"] = "eJyLrlbKTFGyUqpQ0lEqKMpMTlWyMtQz1VEqLskvULLKK83JqY0FAMPFCzQ="
        assert sc._load() == [{"id": "x", "price": 1.5, "stop": None}]

    def test_a_list_stored_plain_is_read_once_and_packed(self, r, monkeypatch, mse_logs):
        """How every list was stored until 2026-12-29."""
        before, gets, get = graded(500), [], r.get
        monkeypatch.setattr(r, "get", lambda key: gets.append(key) or get(key))
        plain = r.data[sc._KEY] = json.dumps(before)
        assert sc._load() == before and sc._unpack(r.data["mse:scorecard:packed"]) == before
        assert "read the plain one and packed it (500 records)" in mse_logs.text   # it would say so if the packed list were lost, too
        self.restart(monkeypatch)
        assert sc._load() == before and gets == ["mse:scorecard:packed", "mse:scorecard", "mse:scorecard:packed"]
        assert sc.log_alerts([alert(symbol="NEW")], now=MON_10) == 1
        self.restart(monkeypatch)
        got = sc._load()
        assert got[:500] == before and [x["symbol"] for x in got[500:]] == ["NEW"]
        assert r.data[sc._KEY] == plain                                       # left as it was, for the code before this

    def test_an_alert_logged_before_the_list_could_be_packed_is_packed_with_it(self, r):
        """The store answers and takes nothing: a failed read, tried again at the next one."""
        before = graded(500)
        plain = r.data[sc._KEY] = json.dumps(before)
        r.fail_set = True
        assert sc.log_alerts([alert(symbol="NEW")], now=MON_10) == 1 and r.data == {sc._KEY: plain}
        r.fail_set = False
        got = sc._load()
        assert got[:500] == before and [x["symbol"] for x in got[500:]] == ["NEW"]
        assert sc._unpack(r.data["mse:scorecard:packed"]) == got and r.data[sc._KEY] == plain

    @pytest.mark.parametrize("running", [False, True], ids=["after a start", "in a running server"])
    def test_a_wrong_nothing_there_does_not_bring_the_old_list_back(self, r, monkeypatch, running):
        """The plain list is as old as this change. A store that once says it has no packed one, though
        it has, must not get the old one put over it: that would lose every day since."""
        newer = graded(530)
        r.data[sc._KEY], r.data[sc._KEY + sc.PACKED] = json.dumps(newer[:500]), sc._pack(newer)
        packed, get = r.data[sc._KEY + sc.PACKED], r.get
        if running:
            sc._load()
            monkeypatch.setattr(sc, "_loaded_at", 0.0)
        with monkeypatch.context() as m:
            m.setattr(r, "get", lambda key: None if key.endswith(sc.PACKED) else get(key))
            assert sc._load() == (newer if running else [])                    # a failed read, not an old list
            sc.log_alerts([alert(symbol="NEW")], now=MON_10)
            assert r.data[sc._KEY + sc.PACKED] == packed or running
        got = sc._load()
        assert got[:530] == newer and [x["symbol"] for x in got[530:]] == ["NEW"]

    def test_a_damaged_plain_list_is_not_packed_as_an_empty_one(self, r):
        r.data[sc._KEY] = json.dumps(graded(50))[:-20]
        assert sc._load() == [] and list(r.data) == [sc._KEY]

    def test_another_lists_plain_copy_goes_to_its_own_key(self, r):
        other = sc.Store("mse:test_other", 3, 400)
        r.data[sc._KEY], r.data[other.key] = json.dumps(graded(2)), json.dumps(graded(9)[6:])
        assert sc._load(other) == graded(9)[6:] and set(r.data) == {sc._KEY, other.key, "mse:test_other:packed"}
        assert sc._unpack(r.data["mse:test_other:packed"]) == graded(9)[6:] and sc._load() == graded(2)

    @pytest.mark.parametrize("newer", [graded(2), []], ids=["shorter", "empty"])
    def test_the_plain_list_does_not_come_back(self, r, newer):
        r.data[sc._KEY], r.data[sc._KEY + sc.PACKED] = json.dumps(graded(500)), sc._pack(newer)
        assert sc._load() == newer

    def test_through_the_client_the_server_uses(self, monkeypatch):
        kept, seen = {}, []
        client = upstash(kept, seen)
        monkeypatch.setattr(sc, "_get_redis", lambda: client)
        kept[sc._KEY] = json.dumps(graded(400))
        assert sc.log_alerts([alert(symbol="NEW")], now=MON_10) == 1
        assert max(size for *_, size in seen) < len(kept[sc._KEY]) / 4         # what a write sends
        assert {(c, key) for c, key, _ in seen if c != "GET"} == {("SET", "mse:scorecard:packed")}     # and the plain list is neither changed nor deleted
        self.restart(monkeypatch)
        assert sc._load()[:400] == graded(400) and sc._load()[400]["symbol"] == "NEW"
        self.restart(monkeypatch)
        with monkeypatch.context() as m:                                       # its answer to a SET NX that was refused
            m.setattr(client, "get", lambda key, ask=client.get: None if key.endswith(sc.PACKED) else ask(key))
            assert sc._load() == []
        assert len(sc._load()) == 401
