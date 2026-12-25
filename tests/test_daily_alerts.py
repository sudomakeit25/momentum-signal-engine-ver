"""The daily scan's record-and-send step, and one cycle of the intraday loop,
run for real with only their outside calls replaced.

These replace assertions on the loops' source text, which a wrong change
could satisfy: with the intraday wait disabled the whole suite still passed.
"""

import pytest

import src.main as main
from src.data import redis_store

FLOOR = 0.55
TODAY, YESTERDAY, LAST_WEEK = "2026-12-23", "2026-12-22", "2026-12-15"


class Sig:
    def __init__(self, symbol, action="BUY", confidence=0.7):
        self.symbol, self.confidence = symbol, confidence
        self.action = type("A", (), {"value": action})()

    def __repr__(self):
        return f"{self.symbol}:{self.action.value}@{self.confidence}"


def names(signals):
    return [f"{s.symbol}:{s.action.value}" for s in signals]


class World:
    """What _daily_alerts touches: the stored record, the market clock, the
    dispatcher and the leaderboard."""

    def __init__(self, monkeypatch):
        from src.notifications import alert_rules, dispatcher
        from src.scanner import leaderboard
        self.stored = None                # (keys, day) in Redis; None = nothing stored; "fail" = unreadable
        self.saves, self.sent, self.tracked, self.loads = [], [], [], 0
        self.market_open, self.v_only, self.dispatch_fails = True, False, False
        monkeypatch.setattr(main, "_min_confidence", lambda: FLOOR)
        monkeypatch.setattr(main, "_v_only", lambda: self.v_only)
        monkeypatch.setattr(redis_store, "save_seen_signals", self._save)
        monkeypatch.setattr(alert_rules, "market_open", lambda now=None: self.market_open)
        monkeypatch.setattr(alert_rules, "_redis", lambda: None)
        monkeypatch.setattr(alert_rules, "_recent", {})
        monkeypatch.setattr(alert_rules, "_loaded", False)
        monkeypatch.setattr(dispatcher, "dispatch_alerts", self._dispatch)
        monkeypatch.setattr(leaderboard, "track_signals", lambda signals: self.tracked.append(names(signals)) or len(signals))
        monkeypatch.setattr(leaderboard, "check_outcomes", lambda lookback_days=10: 0)

    def load(self):
        self.loads += 1
        if self.stored == "fail":
            return None
        return (set(self.stored[0]), self.stored[1]) if self.stored else (set(), "")

    def _save(self, keys, day):
        self.saves.append((set(keys), day))
        self.stored = (set(keys), day)
        return True

    def _dispatch(self, signals, floor=None):
        if self.dispatch_fails:
            raise RuntimeError("telegram down")
        assert floor == FLOOR               # the floor the step used, not a second read of the setting
        self.sent.append(names(signals))
        return {"telegram": True, "webhook": False, "sms": False}

    def record(self):
        return main._SeenRecord(self.load)


@pytest.fixture
def world(monkeypatch):
    return World(monkeypatch)


class TestAnUnreadableRecord:
    def test_nothing_is_sent_and_nothing_is_saved(self, world):
        """It used to count as "nothing recorded": every live signal was then
        recorded as seen without being sent, over the stored record."""
        world.stored = "fail"
        seen = world.record()
        assert main._daily_alerts([Sig("AMD"), Sig("NVDA")], seen, TODAY) == []
        assert world.sent == [] and world.saves == [] and world.tracked == []
        assert seen.known is False

    def test_it_is_asked_again_each_scan_and_resumes_from_the_stored_record(self, world):
        world.stored = "fail"
        seen = world.record()
        main._daily_alerts([Sig("AMD"), Sig("NVDA")], seen, TODAY)
        main._daily_alerts([Sig("AMD"), Sig("NVDA")], seen, TODAY)
        assert world.loads == 3                                           # at the start and at each scan
        world.stored = ({"AMD:BUY"}, TODAY)                              # Redis is back: AMD went out this morning
        assert names(main._daily_alerts([Sig("AMD"), Sig("NVDA")], seen, TODAY)) == ["NVDA:BUY"]
        assert world.sent == [["NVDA:BUY"]]
        assert world.stored == ({"AMD:BUY", "NVDA:BUY"}, TODAY)           # added to, not replaced

    def test_a_readable_record_is_not_read_again(self, world):
        world.stored = ({"AMD:BUY"}, TODAY)
        seen = world.record()
        for _ in range(3):
            main._daily_alerts([Sig("AMD")], seen, TODAY)
        assert world.loads == 1


class TestAnOrdinaryDay:
    def test_a_new_signal_is_sent_once(self, world):
        world.stored = ({"OLD:BUY"}, TODAY)
        seen = world.record()
        assert names(main._daily_alerts([Sig("OLD"), Sig("AMD")], seen, TODAY)) == ["AMD:BUY"]
        assert main._daily_alerts([Sig("OLD"), Sig("AMD")], seen, TODAY) == []
        assert world.sent == [["AMD:BUY"]] and world.tracked == [["AMD:BUY"]]
        assert world.stored == ({"OLD:BUY", "AMD:BUY"}, TODAY)

    def test_outside_market_hours_it_is_recorded_not_sent(self, world):
        world.stored, world.market_open = ({"OLD:BUY"}, TODAY), False
        seen = world.record()
        assert main._daily_alerts([Sig("AMD")], seen, TODAY) == []
        world.market_open = True
        assert main._daily_alerts([Sig("AMD")], seen, TODAY) == []         # not sent late either
        assert world.sent == [] and "AMD:BUY" in world.stored[0] and world.tracked == [["AMD:BUY"]]

    def test_only_v_alerts_records_without_sending(self, world):
        world.stored, world.v_only = ({"OLD:BUY"}, TODAY), True
        assert main._daily_alerts([Sig("AMD")], world.record(), TODAY) == []
        assert world.sent == [] and "AMD:BUY" in world.stored[0]

    def test_a_failed_send_is_still_recorded(self, world):
        """As before: the dispatcher's own retry queue takes it from there."""
        world.stored, world.dispatch_fails = ({"OLD:BUY"}, TODAY), True
        main._daily_alerts([Sig("AMD")], world.record(), TODAY)
        assert "AMD:BUY" in world.stored[0]

    def test_an_opposite_alert_within_the_hour_is_held_back(self, world):
        world.stored = ({"OLD:BUY"}, TODAY)
        seen = world.record()
        main._daily_alerts([Sig("AMD", "BUY")], seen, TODAY)
        assert main._daily_alerts([Sig("AMD", "BUY"), Sig("AMD", "SELL")], seen, TODAY) == []
        assert world.sent == [["AMD:BUY"]] and "AMD:SELL" in world.stored[0]

    def test_no_signals_at_all(self, world):
        world.stored = ({"OLD:BUY"}, TODAY)
        assert main._daily_alerts([], world.record(), TODAY) == []
        assert world.sent == [] and world.stored == ({"OLD:BUY"}, TODAY)


class TestWeakSignals:
    def test_a_weak_signal_is_tracked_once_and_never_claims_the_stock(self, world):
        world.stored = ({"OLD:BUY"}, TODAY)
        seen = world.record()
        assert main._daily_alerts([Sig("AMD", "BUY", 0.45)], seen, TODAY) == []
        assert main._daily_alerts([Sig("AMD", "BUY", 0.45)], seen, TODAY) == []
        assert world.tracked == [["AMD:BUY"]] and world.sent == []
        # an opposite alert 10 minutes later is not held back by the unsent one
        assert names(main._daily_alerts([Sig("AMD", "BUY", 0.45), Sig("AMD", "SELL", 0.8)], seen, TODAY)) == ["AMD:SELL"]

    def test_the_stronger_signal_later_that_day_is_sent(self, world):
        """0.45 at 10:05, 0.80 at 13:00: the second used to be "already seen"."""
        world.stored = ({"OLD:BUY"}, TODAY)
        seen = world.record()
        main._daily_alerts([Sig("AMD", "BUY", 0.45)], seen, TODAY)
        assert names(main._daily_alerts([Sig("AMD", "BUY", 0.80)], seen, TODAY)) == ["AMD:BUY"]
        assert main._daily_alerts([Sig("AMD", "BUY", 0.80)], seen, TODAY) == []
        assert world.sent == [["AMD:BUY"]]
        assert world.tracked == [["AMD:BUY"]]                              # once, not again when it strengthened
        assert world.stored[0] == {"OLD:BUY", "weak:AMD:BUY", "AMD:BUY"}


class TestTheFirstScanOfADay:
    def test_after_a_night_down_the_mornings_new_signals_are_sent(self, world):
        """First start of the day at 10:15: they used to be recorded as seen."""
        world.stored = ({"AMD:BUY", "NVDA:BUY"}, YESTERDAY)
        seen = world.record()
        sent = main._daily_alerts([Sig("AMD"), Sig("TSLA"), Sig("NVDA", "SELL")], seen, TODAY)
        assert names(sent) == ["TSLA:BUY", "NVDA:SELL"]
        assert world.stored == ({"AMD:BUY", "TSLA:BUY", "NVDA:SELL"}, TODAY)     # the new day starts from the live keys
        assert main._daily_alerts([Sig("AMD"), Sig("TSLA"), Sig("NVDA", "SELL")], seen, TODAY) == []

    def test_the_ordinary_rollover_with_the_market_closed_sends_nothing(self, world):
        world.stored, world.market_open = ({"AMD:BUY"}, YESTERDAY), False
        seen = world.record()
        assert main._daily_alerts([Sig("AMD"), Sig("TSLA")], seen, TODAY) == []
        assert world.sent == [] and world.stored == ({"AMD:BUY", "TSLA:BUY"}, TODAY)

    def test_a_record_from_days_ago_is_not_caught_up_from(self, world):
        """The server was off for a week: everything live would go out at once."""
        world.stored = ({"AMD:BUY"}, LAST_WEEK)
        seen = world.record()
        assert main._daily_alerts([Sig("AMD"), Sig("TSLA"), Sig("MU")], seen, TODAY) == []
        assert world.sent == [] and world.tracked == []
        assert world.stored == ({"AMD:BUY", "TSLA:BUY", "MU:BUY"}, TODAY)
        # from then on the day runs as usual
        assert names(main._daily_alerts([Sig("AMD"), Sig("TSLA"), Sig("MU"), Sig("NEW")], seen, TODAY)) == ["NEW:BUY"]

    @pytest.mark.parametrize("record_day, today, recent", [
        ("2026-12-22", "2026-12-23", True),      # Tuesday's record on Wednesday
        ("2026-12-23", "2026-12-23", True),      # the same day
        ("2026-12-18", "2026-12-21", True),      # Friday's on Monday
        ("2026-12-19", "2026-12-21", True),      # Saturday's (Friday evening's rollover) on Monday
        ("2026-12-18", "2026-12-22", True),      # Friday's on Tuesday: a holiday Monday
        ("2026-12-21", "2026-12-23", True),      # Monday's on Wednesday: one day missed
        ("2026-12-17", "2026-12-21", True),      # Thursday's on Monday: Friday missed
        ("2026-12-21", "2026-12-24", False),     # Monday's on Thursday: two days missed
        ("2026-12-21", "2026-12-25", False),     # Monday's on Friday (four calendar days: the old rule sent it)
        ("2026-12-18", "2026-12-23", False),     # Friday's on Wednesday
        ("2026-12-17", "2026-12-22", False),     # Thursday's on Tuesday
        ("2026-12-09", "2026-12-23", False),     # two weeks old
        ("2025-12-23", "2026-12-23", False),     # a year old
        ("2026-12-24", "2026-12-23", False),     # dated after today
        ("", "2026-12-23", False), ("not a date", "2026-12-23", False), (None, "2026-12-23", False),
        ("2026-12-22", "", False), ("2026-12-22", None, False),
    ])
    def test_how_old_a_record_may_be(self, record_day, today, recent):
        """The last trading day's record, give or take one: at most one
        weekday lies strictly between its day and today."""
        assert main.MAX_MISSED_WEEKDAYS == 1
        assert main._record_recent(record_day, today) is recent

    def test_a_first_start_ever_records_without_sending(self, world):
        world.stored = None
        seen = world.record()
        assert main._daily_alerts([Sig("AMD"), Sig("TSLA")], seen, TODAY) == []
        assert world.sent == [] and world.stored == ({"AMD:BUY", "TSLA:BUY"}, TODAY)
        assert names(main._daily_alerts([Sig("AMD"), Sig("TSLA"), Sig("NEW")], seen, TODAY)) == ["NEW:BUY"]

    def test_an_empty_record_for_today_is_seeded_too(self, world):
        world.stored = (set(), TODAY)
        assert main._daily_alerts([Sig("AMD")], world.record(), TODAY) == []
        assert world.stored == ({"AMD:BUY"}, TODAY)


class TestTheDailyLoopUsesIt:
    def test_the_loop_hands_its_signals_to_the_step(self):
        import inspect
        src = inspect.getsource(main._refresh_loop)
        assert "seen = _SeenRecord(load_seen_signals)" in src
        assert "_daily_alerts(all_signals, seen, today_str)" in src
        assert "save_seen_signals" not in src and "dispatch_alerts" not in src      # nothing sent or saved around it


class Stop:
    """_stop_event for one cycle: running, then stopped; records the waits."""

    def __init__(self, cycles=1):
        self.left, self.waits = cycles, []

    def is_set(self):
        self.left -= 1
        return self.left < 0

    def wait(self, timeout=None):
        self.waits.append(timeout)
        return False


# --------------------------------------------------------------- the daily loop, whole cycles

class Row:
    """A scan result, as far as the loop reads one."""

    def __init__(self, symbol, signals=(), price=10.0, score=50.0):
        self.symbol, self.signals, self.price, self.score = symbol, list(signals), price, score
        self.setup_types = []


class Cyc:
    def __init__(self, symbol, score=1.0):
        self.symbol, self.cyclical_score = symbol, score

    def to_dict(self):
        return {"symbol": self.symbol, "score": self.cyclical_score}


# what every cycle must do after its scan, whatever happened in the cycles before
EVERY_CYCLE = ["bars", "scan", "alerts", "short squeeze", "catalyst watch", "pre-market gaps",
               "scorecard outcomes", "buy now record"]


@pytest.fixture
def daily(world, monkeypatch):
    """Whole cycles of the real daily loop: its flow, its sent record and the
    record-and-send step are real; the bars, the scan, each warm-up and the
    stored record are replaced, so nothing reaches the network.

    `batches[i]` is what the scan finds in cycle i (the last one repeats);
    `ran[i]` lists the steps cycle i reached, in order."""
    from src import heavy
    from src.data import client
    from src.notifications import map_alerts
    from src.scanner import (advanced_signals, buy_check_shadow, catalyst_watch, cyclical,
                             map_record, premarket, scorecard, screener)

    class Daily:
        batches = [[Row("AMD", [Sig("AMD")])]]
        alerts_fail = False

    d = Daily()
    d.ran, d.cache, d.cyclical_asks = [], {}, []
    d.served = []                 # the Scanner page's results as each cycle left them
    d.hour_passes_in = set()      # cycles (counted from 0) that find the cyclicals an hour old
    d.scan_fails_in = set()       # cycles whose scan raises
    d.after = []                  # the steps outside the scan's guard, one entry per cycle
    real_alerts = main._daily_alerts

    def did(step):
        d.ran[-1].append(step)

    def bars(symbols, **kw):
        d.ran.append(["bars"])                          # the first thing a cycle does
        return {}

    def scan(symbols, **kw):
        did("scan")
        cycle = len(d.ran) - 1
        if cycle in d.scan_fails_in:
            raise RuntimeError("alpaca down")
        if cycle in d.hour_passes_in:
            stamp, rows = d.cache["cyclicals"]
            d.cache["cyclicals"] = (stamp - 3601, rows)
        return d.batches[min(cycle, len(d.batches) - 1)], {}

    def alerts(all_signals, seen, today):
        did("alerts")
        if d.alerts_fail:
            raise RuntimeError("the alerts step broke")
        return real_alerts(all_signals, seen, today)

    def cyclicals(symbols, **kw):
        did("cyclical scan")
        d.cyclical_asks.append((sorted(symbols), sorted(kw)))
        return [Cyc("XLU", 2.0), Cyc("AMD", 9.0)] if kw else [Cyc("AMD", 1.0)]

    def step(name, answer):
        return lambda *a, **kw: did(name) or answer

    def squeeze():
        did("short squeeze")                            # the first step after the results are stored
        d.served.append(d.cache.get("scan_full", (0, None))[1])
        return []

    world.stored = ({"ZZZ:BUY"}, _today_local())        # an ordinary day already under way
    monkeypatch.setattr(main, "_stop_event", Stop())
    monkeypatch.setattr(main, "_scan_cache", d.cache)
    monkeypatch.setattr(main, "_build_scan_universe", lambda: ["AMD", "NVDA"])
    monkeypatch.setattr(main, "_daily_alerts", alerts)
    monkeypatch.setattr(main.settings, "profile_warmup_enabled", False)
    monkeypatch.setattr(heavy, "_state", {"steps": {}, "skipped": {}, "waited_out": 0, "allocator": {}})
    monkeypatch.setattr(heavy, "should_skip", lambda name: False)
    monkeypatch.setattr(redis_store, "load_seen_signals", world.load)
    monkeypatch.setattr(redis_store, "get_watchlist", lambda: ["CLSK"])
    monkeypatch.setattr(client, "get_bars", lambda symbol, **kw: None)
    monkeypatch.setattr(client, "get_multi_bars", bars)
    monkeypatch.setattr(screener, "scan_universe", scan)
    monkeypatch.setattr(cyclical, "scan_cyclicals", cyclicals)
    monkeypatch.setattr(advanced_signals, "scan_short_squeeze", squeeze)
    monkeypatch.setattr(catalyst_watch, "scan_catalyst_watch",
                        step("catalyst watch", {"upcoming": [], "reacting": []}))
    monkeypatch.setattr(premarket, "in_scan_hours", lambda now: True)
    monkeypatch.setattr(premarket, "scan_premarket_gaps", step("pre-market gaps", {"gaps": []}))
    monkeypatch.setattr(scorecard, "refresh_outcomes", step("scorecard outcomes", 0))
    monkeypatch.setattr(buy_check_shadow, "refresh_due", step("buy now record", False))
    monkeypatch.setattr(map_record, "due", lambda: d.after.append(["map record"]) or False)
    monkeypatch.setattr(map_alerts, "evening_due", lambda: d.after[-1].append("map digest") or False)

    def run(cycles):
        stop = Stop(cycles)
        monkeypatch.setattr(main, "_stop_event", stop)
        main._refresh_loop()
        return stop

    d.run = run
    return d


def _today_local():
    from datetime import datetime
    return datetime.now().strftime("%Y-%m-%d")


def _without_cyclicals(steps):
    return [s for s in steps if s != "cyclical scan"]


def _failures(logs):
    return sorted({r.getMessage() for r in logs.records if "failed" in r.getMessage().lower()})


class TestEveryCycleOfTheDailyLoop:
    def test_every_cycle_does_every_step(self, daily, world, mse_logs):
        """The hourly cyclical scan kept its fast symbols in a name the loop
        already used for its sent record. From the second cycle after every
        restart the record-and-send step was handed a set of symbols, raised,
        and took the rest of the cycle with it: no daily alert, no fresh scan
        for the Scanner page, no warm-ups, no outcomes, until the next restart.
        The tests of the time only read the loop's source text."""
        stop = daily.run(3)
        assert len(daily.ran) == 3
        assert [_without_cyclicals(steps) for steps in daily.ran] == [EVERY_CYCLE] * 3
        assert _failures(mse_logs) == []
        assert len({id(r) for r in mse_logs.records if "Background refresh complete" in r.getMessage()}) == 3
        assert stop.waits == [main._REFRESH_INTERVAL] * 3 == [600] * 3
        assert daily.after == [["map record", "map digest"]] * 3

    def test_a_signal_that_appears_in_a_later_cycle_is_sent(self, daily, world):
        daily.batches = [[Row("AMD", [Sig("AMD")])],
                         [Row("AMD", [Sig("AMD")]), Row("NVDA", [Sig("NVDA")])],
                         [Row("AMD", [Sig("AMD")]), Row("NVDA", [Sig("NVDA")]), Row("MARA", [Sig("MARA", "SELL")])]]
        daily.run(4)
        assert world.sent == [["AMD:BUY"], ["NVDA:BUY"], ["MARA:SELL"]]            # each once, in its own cycle
        assert world.stored == ({"ZZZ:BUY", "AMD:BUY", "NVDA:BUY", "MARA:SELL"}, _today_local())
        assert world.loads == 1                                                    # one record for the loop's life

    def test_the_scanner_page_gets_each_cycles_results(self, daily):
        first = [Row("AMD", [Sig("AMD")])]
        second = [Row("NVDA", [Sig("NVDA")]), Row("BRK", price=700.0)]
        daily.batches = [first, second]
        daily.run(3)
        assert len(daily.served) == 3
        assert daily.served[0] is first and daily.served[1] is second and daily.served[2] is second
        assert [r.symbol for r in daily.cache["scan_20_5.0_500.0_500000"][1]] == ["NVDA"]   # the default view stops at $500

    def test_the_cyclical_scan_runs_in_the_first_cycle_and_then_hourly(self, daily):
        daily.hour_passes_in = {2}
        daily.run(4)
        assert [steps.count("cyclical scan") for steps in daily.ran] == [2, 0, 2, 0]       # fast and slow, each time
        fast, slow = daily.cyclical_asks[:2]
        assert fast == (["AMD", "CLSK"], [])                                               # the top scores and the watchlist
        assert slow[1] == ["lookback_days", "timeframe"] and "CLSK" not in slow[0]         # the fixed list, on daily bars
        # one row per symbol, the fast scan's kept, best score first
        assert daily.cache["cyclicals"][1] == [{"symbol": "XLU", "score": 2.0}, {"symbol": "AMD", "score": 1.0}]

    def test_cycles_after_each_cyclical_scan_still_do_every_step(self, daily, world, mse_logs):
        daily.batches = [[Row("AMD", [Sig("AMD")])]] * 3 + [[Row("AMD", [Sig("AMD")]), Row("NVDA", [Sig("NVDA")])]]
        daily.hour_passes_in = {2}
        daily.run(5)
        assert [_without_cyclicals(steps) for steps in daily.ran] == [EVERY_CYCLE] * 5
        assert world.sent == [["AMD:BUY"], ["NVDA:BUY"]]                           # the second after the second scan
        assert _failures(mse_logs) == []


class TestAStepThatBreaks:
    def test_a_broken_alerts_step_does_not_take_the_cycle_with_it(self, daily, world, mse_logs):
        """Every other step of the cycle has its own guard; the alerts step
        had none, so its failure also stopped the Scanner page's results and
        every step after it."""
        daily.alerts_fail = True
        daily.run(2)
        assert [_without_cyclicals(steps) for steps in daily.ran] == [EVERY_CYCLE] * 2
        assert daily.cache["scan_full"][1] is daily.batches[0]
        assert world.sent == [] and world.saves == []
        said = [r for r in mse_logs.records if "Daily alerts failed" in r.getMessage()]
        assert len({id(r) for r in said}) == 2                                     # said every cycle
        assert all(r.levelname == "ERROR" for r in said)
        assert "RuntimeError" in said[0].getMessage() and "the alerts step broke" in said[0].getMessage()
        assert _failures(mse_logs) == [said[0].getMessage()]                       # and nothing else failed

    def test_it_sends_again_once_the_step_works(self, daily, world):
        daily.alerts_fail = True
        daily.run(1)
        assert world.sent == []
        daily.alerts_fail = False
        daily.run(1)
        assert world.sent == [["AMD:BUY"]]

    def test_a_failed_scan_is_waited_out_and_the_next_cycle_is_whole(self, daily, world, mse_logs):
        """A cycle whose scan fails ends there, says so, still runs the steps
        kept outside the scan's guard, and waits the usual ten minutes: a
        loop that came straight round would hammer a broker that is down."""
        daily.scan_fails_in = {0}
        stop = daily.run(2)
        assert daily.ran[0] == ["bars", "scan"] and _without_cyclicals(daily.ran[1]) == EVERY_CYCLE
        assert _failures(mse_logs) == ["Background refresh failed: alpaca down"]
        assert daily.after == [["map record", "map digest"]] * 2
        assert stop.waits == [600, 600]
        assert world.sent == [["AMD:BUY"]]


# --------------------------------------------------------------- the intraday loop


@pytest.fixture
def intraday(monkeypatch):
    """One cycle of the real loop. Everything before the sent-list gate is a
    no-op; the cycle is ended at a chosen step by a stub that raises, so no
    scanner runs for real and nothing reaches the network."""
    from src.data import live_price
    from src.notifications import dispatcher
    from src.scanner import chop, gap_recovery, intraday_patterns, pattern_universe, stock_alerts, v_bottoms, whole_market, wide_v
    calls = {"reached": 0, "scans": 0, "saves": [], "latest": [], "loads": 0, "stored": "fail",
             "end_at": "universe", "scan_fails": False}
    stop = Stop()
    monkeypatch.setattr(main, "_stop_event", stop)
    monkeypatch.setattr(main, "_is_market_hours_et", lambda now_utc=None: True)
    monkeypatch.setattr(dispatcher, "retry_failed_telegram", lambda: None)
    monkeypatch.setattr(whole_market, "maybe_refresh", lambda: None)
    monkeypatch.setattr(v_bottoms, "maybe_build", lambda: None)
    monkeypatch.setattr(stock_alerts, "tick", lambda: None)

    class EndOfTest(RuntimeError):
        pass

    def load():
        calls["loads"] += 1
        return None if calls["stored"] == "fail" else calls["stored"]

    def save(keys, day):
        calls["saves"].append((set(keys), day))
        return True

    def universe(symbols):
        calls["reached"] += 1
        if calls["end_at"] == "universe":
            raise EndOfTest("the test ends the cycle here")
        return symbols, {"most_traded": 0, "movers": 0}

    def scan(symbols, **kw):
        calls["scans"] += 1
        if calls["scan_fails"]:
            raise RuntimeError("alpaca down")
        return []

    def chop_ends(symbols, **kw):
        raise EndOfTest("the test ends the cycle here")

    monkeypatch.setattr(redis_store, "load_intraday_seen", load)
    monkeypatch.setattr(redis_store, "save_intraday_seen", save)
    monkeypatch.setattr(redis_store, "save_intraday_latest", lambda patterns: calls["latest"].append(patterns) or True)
    monkeypatch.setattr(intraday_patterns, "scan_intraday_patterns", scan)
    monkeypatch.setattr(gap_recovery, "scan_gap_recoveries", lambda symbols, **kw: [])
    monkeypatch.setattr(wide_v, "due", lambda: False)
    monkeypatch.setattr(live_price, "last_trades", lambda symbols: {})
    monkeypatch.setattr(chop, "for_symbols", chop_ends)
    monkeypatch.setattr(main, "_intraday_universe", lambda top_n=100: ["AMD"])
    monkeypatch.setattr(pattern_universe, "pattern_universe", universe)
    return calls, stop


def _today_utc():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


class TestTheIntradayLoopWaitsForItsSentList:
    def test_with_the_list_unreadable_the_cycle_scans_nothing_and_saves_nothing(self, intraday):
        """A failed read used to count as "nothing sent today": the loop saved
        an empty list over the stored one and sent the day's alerts again."""
        calls, stop = intraday
        main._intraday_scan_loop()
        assert calls["reached"] == 0 and calls["scans"] == 0 and calls["saves"] == []
        assert stop.waits == [main._SEEN_RETRY_SECONDS] == [60]
        assert calls["loads"] == 2                                        # at the start and in the cycle

    def test_it_is_asked_again_every_cycle(self, intraday, monkeypatch):
        calls, _ = intraday
        stop = Stop(cycles=3)
        monkeypatch.setattr(main, "_stop_event", stop)
        main._intraday_scan_loop()
        assert calls["loads"] == 4 and calls["reached"] == 0 and calls["saves"] == []
        assert stop.waits == [60, 60, 60]

    def test_once_readable_the_cycle_goes_on_from_the_stored_list(self, intraday):
        """The control: with a readable list the same cycle reaches the scans,
        and nothing is saved over the stored keys on the way."""
        calls, stop = intraday
        calls["stored"] = ({"AMD:v_reversal", "WS:NVDA"}, _today_utc())
        main._intraday_scan_loop()
        assert calls["reached"] == 1 and calls["saves"] == []
        assert stop.waits == [main._INTRADAY_INTERVAL]

    def test_a_list_read_after_two_failed_cycles_is_used(self, intraday, monkeypatch):
        calls, _ = intraday
        stop = Stop(cycles=3)
        monkeypatch.setattr(main, "_stop_event", stop)
        real_load = redis_store.load_intraday_seen

        def load_then_recover():
            if calls["loads"] >= 3:                                       # the start and two cycles failed
                calls["stored"] = ({"AMD:v_reversal"}, _today_utc())
            return real_load()

        monkeypatch.setattr(redis_store, "load_intraday_seen", load_then_recover)
        main._intraday_scan_loop()
        assert calls["reached"] == 1 and calls["saves"] == [] and stop.waits == [60, 60, main._INTRADAY_INTERVAL]

    def test_a_new_day_starts_an_empty_list_only_when_the_old_one_was_read(self, intraday):
        calls, _ = intraday
        calls["stored"] = ({"AMD:v_reversal"}, "2026-01-02")
        main._intraday_scan_loop()
        assert calls["saves"] == [(set(), _today_utc())] and calls["reached"] == 1


class TestAFailedPatternScan:
    def test_the_cycle_goes_on_and_the_last_batch_of_patterns_is_kept(self, intraday):
        """The scan has its own guard so the movers screen and the rest still
        run; the phone's Reversals card keeps its last batch, since "no
        patterns" after a failed scan would be a guess."""
        calls, _ = intraday
        calls.update(stored=({"AMD:v_reversal"}, _today_utc()), end_at="chop", scan_fails=True)
        main._intraday_scan_loop()
        assert calls["scans"] == 1 and calls["latest"] == []

    def test_a_scan_that_finds_nothing_does_clear_the_batch(self, intraday):
        calls, _ = intraday
        calls.update(stored=({"AMD:v_reversal"}, _today_utc()), end_at="chop", scan_fails=False)
        main._intraday_scan_loop()
        assert calls["scans"] == 1 and calls["latest"] == [[]]
