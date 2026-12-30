"""The daily scan's record-and-send step, whole cycles of the daily loop, and
one cycle of the intraday loop, run for real with only their outside calls
replaced.

These replace assertions on the loops' source text, which a wrong change
could satisfy: with the intraday wait disabled the whole suite still passed.
"""

import pytest

import src.main as main
from src.api import routes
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


class Stop:
    """_stop_event for a set number of cycles: running, then stopped. Records
    the waits; `begin` is called as each cycle starts, `end` as it waits."""

    def __init__(self, cycles=1, begin=None, end=None):
        self.left, self.waits, self.begin, self.end = cycles, [], begin, end

    def is_set(self):
        self.left -= 1
        if self.left >= 0 and self.begin:
            self.begin()
        return self.left < 0

    def wait(self, timeout=None):
        self.waits.append(timeout)
        if self.end:
            self.end()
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


# Every step of a cycle in which each optional step is due, in order; the
# hourly cyclical scan is counted apart.
EVERY_CYCLE = ["universe", "bars", "scan", "alerts", "profile warmup", "short squeeze", "catalyst watch",
               "pre-market gaps", "pre-market score", "scorecard outcomes", "buy now due", "buy now record",
               "map record due", "map record", "next green due", "next green day", "opening trap due", "opening trap",
               "breadth thrust due", "breadth thrust", "map digest due", "map digest"]
# a step (left) that has nothing to do when the one it follows (right) breaks
NEEDS = {"pre-market score": "pre-market gaps", "buy now record": "buy now due",
         "map record": "map record due", "next green day": "next green due", "opening trap": "opening trap due",
         "breadth thrust": "breadth thrust due", "map digest": "map digest due"}
# the steps kept outside the scan's guard: they run even in a cycle whose scan failed
AFTER_THE_SCAN = ["map record due", "map record", "next green due", "next green day", "opening trap due", "opening trap",
                  "breadth thrust due", "breadth thrust", "map digest due", "map digest"]


@pytest.fixture
def daily(world, monkeypatch):
    """Whole cycles of the real daily loop. Its flow, its sent record and the
    record-and-send step are real. The bars, the scan, each warm-up, the
    stored record and the clock are replaced, so nothing reaches the network
    and a cycle runs at a chosen time. Every optional step is due in every
    cycle. The scan's rows carry their signals already and it hands back no
    bars, so the step that works the signals out has nothing to do unless a
    test sets `found`.

    Settings are by cycle, counted from 0; `ran[i]` lists the steps cycle i
    did, in order. A step set to break raises and is not listed."""
    import time
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from src import heavy
    from src.data import client
    from src.notifications import map_alerts
    from src.scanner import (advanced_signals, breadth_thrust, buy_check_shadow, catalyst_watch, cyclical, map_record,
                             next_green_record, opening_trap, premarket, profile_screener, scorecard, screener)
    from src.signals import generator, patterns

    class Daily:
        pass

    d = Daily()
    d.batches = [[Row("AMD", [Sig("AMD")])]]     # what the scan finds in each cycle; the last repeats
    d.breaks = {}                                # step -> the cycles it raises in (None: every cycle)
    d.says = {}                                  # step -> what its error says (default "<step> broke")
    d.cyclicals_age = {}                         # cycle -> how old, in seconds, it finds the stored cyclicals
    d.day = {}                                   # cycle -> the host's date (default TODAY)
    d.new_york = {}                              # cycle -> (hour, minute) in New York (default 9:30)
    d.gaps = {"gaps": [{"symbol": "AMD"}]}       # what the pre-market scan finds
    d.found = {}                                 # symbol -> the bars the scan hands back for it
    d.cannot = set()                             # the symbols whose signals cannot be worked out (it raises)
    d.ran, d.handed, d.days, d.served, d.scored, d.cards = [], [], [], [], [], []
    d.asks = {"spy": [], "bars": [], "scan": [], "cyclical": [], "signals": []}
    d.args = {}                                  # step -> what it was called with each time: (args, keywords)
    d.cache = {}
    d.timed = {}                                 # the heavy steps, as /health/memory lists them
    real_alerts = main._daily_alerts

    def cycle():
        return len(d.ran) - 1

    def did(step):
        if step in d.breaks and (d.breaks[step] is None or cycle() in d.breaks[step]):
            raise RuntimeError(d.says.get(step, f"{step} broke"))
        d.ran[-1].append(step)

    def begin():
        d.ran.append([])
        age = d.cyclicals_age.get(cycle())
        if age is not None:
            d.cache["cyclicals"] = (time.time() - age, d.cache["cyclicals"][1])

    def end():                                   # what the pages would be served as the cycle ends
        d.served.append((d.cache.get("scan_full"), d.cache.get("scan_20_5.0_500.0_500000")))

    def universe():
        did("universe")
        return ["AMD", "NVDA"]

    def bars(symbols, **kw):
        did("bars")
        d.asks["bars"].append((list(symbols), kw))
        return {}

    def scan(symbols, **kw):
        did("scan")
        d.asks["scan"].append((list(symbols), kw))
        return d.batches[min(cycle(), len(d.batches) - 1)], d.found

    def signals_of(df, symbol):                  # called from the loop's worker threads
        if symbol in d.cannot:
            raise RuntimeError(f"{symbol} cannot be worked out")
        d.asks["signals"].append((symbol, len(df)))
        return [Sig(symbol)]

    def alerts(all_signals, seen, today):
        did("alerts")
        d.handed.append(names(all_signals))
        d.days.append(today)
        return real_alerts(all_signals, seen, today)

    def cyclicals(symbols, **kw):
        did("cyclical scan")
        d.asks["cyclical"].append((list(symbols), kw))
        return [Cyc("XLU", 2.0), Cyc("AMD", 9.0)] if kw else [Cyc("AMD", 1.0)]

    def score(card, found):
        did("pre-market score")
        d.cards.append(card)
        d.scored.append(found)

    def new_york():
        hour, minute = d.new_york.get(cycle(), (9, 30))
        year, month, day = (int(x) for x in TODAY.split("-"))
        return datetime(year, month, day, hour, minute, tzinfo=ZoneInfo("America/New_York"))

    def step(name, answer):
        def stand_in(*a, **kw):
            did(name)
            d.args.setdefault(name, []).append((a, kw))
            return answer() if callable(answer) else answer
        return stand_in

    world.stored = ({"ZZZ:BUY"}, TODAY)          # an ordinary day already under way
    monkeypatch.setattr(main, "_scan_cache", d.cache)
    monkeypatch.setattr(main, "_build_scan_universe", universe)
    monkeypatch.setattr(main, "_daily_alerts", alerts)
    monkeypatch.setattr(main, "_local_day", lambda: d.day.get(cycle(), TODAY))
    monkeypatch.setattr(main, "_new_york_now", new_york)
    monkeypatch.setattr(main, "_score", score)
    monkeypatch.setattr(main.settings, "profile_warmup_enabled", True)
    monkeypatch.setattr(heavy, "_state", {"steps": d.timed, "skipped": {}, "waited_out": 0, "allocator": {}})
    monkeypatch.setattr(heavy, "should_skip", lambda name: False)
    monkeypatch.setattr(heavy, "release", lambda: None)     # freeing memory after each step: slow, and not what is tested
    monkeypatch.setattr(redis_store, "load_seen_signals", world.load)
    monkeypatch.setattr(redis_store, "get_watchlist", lambda: ["CLSK"])
    monkeypatch.setattr(client, "get_bars", lambda symbol, **kw: d.asks["spy"].append((symbol, kw)))
    monkeypatch.setattr(client, "get_multi_bars", bars)
    monkeypatch.setattr(screener, "scan_universe", scan)
    monkeypatch.setattr(generator, "generate_signals", signals_of)
    monkeypatch.setattr(patterns, "detect_patterns", lambda df: ["flag", "flag"])
    monkeypatch.setattr(profile_screener, "warm_cache", step("profile warmup", 5))
    monkeypatch.setattr(cyclical, "scan_cyclicals", cyclicals)
    monkeypatch.setattr(advanced_signals, "scan_short_squeeze", step("short squeeze", []))
    monkeypatch.setattr(catalyst_watch, "scan_catalyst_watch",
                        step("catalyst watch", {"upcoming": [], "reacting": []}))
    monkeypatch.setattr(premarket, "scan_premarket_gaps", step("pre-market gaps", lambda: d.gaps))
    monkeypatch.setattr(premarket, "scorecard_alerts", lambda result: [("gap", g["symbol"]) for g in result["gaps"]])
    monkeypatch.setattr(scorecard, "refresh_outcomes", step("scorecard outcomes", 2))
    monkeypatch.setattr(buy_check_shadow, "refresh_due", step("buy now due", True))
    monkeypatch.setattr(buy_check_shadow, "refresh", step("buy now record", 3))
    monkeypatch.setattr(map_record, "due", step("map record due", True))
    monkeypatch.setattr(map_record, "needs_work", lambda: True)
    monkeypatch.setattr(map_record, "run_daily", step("map record", "saved 1"))
    monkeypatch.setattr(next_green_record, "due", step("next green due", True))
    monkeypatch.setattr(next_green_record, "needs_work", lambda: True)
    monkeypatch.setattr(next_green_record, "run_evening", step("next green day", "saved 22"))
    monkeypatch.setattr(opening_trap, "due", step("opening trap due", True))
    monkeypatch.setattr(opening_trap, "run", step("opening trap", "7 trades on 2026-12-28"))
    monkeypatch.setattr(breadth_thrust, "due", step("breadth thrust due", True))
    monkeypatch.setattr(breadth_thrust, "run", step("breadth thrust", "1 counted, the average 59.3% on 2026-12-28"))
    monkeypatch.setattr(map_alerts, "evening_due", step("map digest due", True))
    monkeypatch.setattr(map_alerts, "evening", step("map digest", ["digest"]))

    def run(cycles):
        stop = Stop(cycles, begin, end)
        monkeypatch.setattr(main, "_stop_event", stop)
        main._refresh_loop()
        return stop

    d.run = run
    return d


def _steps(d):
    """Each cycle's steps, the hourly cyclical scan left out."""
    return [[s for s in steps if s != "cyclical scan"] for steps in d.ran]


def _all_but(*gone):
    return [s for s in EVERY_CYCLE if s not in gone]


def _loud(logs):
    """Everything said at WARNING or above, once each: (level, message)."""
    import logging
    return sorted({(r.levelname, r.getMessage()) for r in logs.records if r.levelno >= logging.WARNING})


def _times(logs, text):
    return len({id(r) for r in logs.records if text in r.getMessage()})


def _said(logs, text):
    """Each different thing said that has `text` in it."""
    return sorted({r.getMessage() for r in logs.records if text in r.getMessage()})


def _guard_is_held():
    """Whether a heavy step is under way. The guard is re-entrant, so it is
    asked from another thread."""
    import threading
    from src import heavy
    free = []

    def ask():
        free.append(heavy._lock.acquire(blocking=False))
        if free[0]:
            heavy._lock.release()

    asker = threading.Thread(target=ask)
    asker.start()
    asker.join()
    return not free[0]


class TestEveryCycleOfTheDailyLoop:
    def test_every_cycle_does_every_step(self, daily, world, mse_logs):
        """The hourly cyclical scan kept its symbols in the name the loop
        used for its sent record, so from the second cycle after every start
        the alerts step raised and took the rest of the cycle with it."""
        stop = daily.run(3)
        assert _steps(daily) == [EVERY_CYCLE] * 3
        assert _loud(mse_logs) == []
        assert _times(mse_logs, "Background refresh complete") == 3
        assert stop.waits == [main._REFRESH_INTERVAL] * 3 == [600] * 3

    def test_the_alerts_step_gets_each_cycles_own_signals_and_sends_the_new_ones_once(self, daily, world):
        amd, nvda, mara = Row("AMD", [Sig("AMD")]), Row("NVDA", [Sig("NVDA")]), Row("MARA", [Sig("MARA", "SELL")])
        daily.batches = [[amd], [amd, nvda], [Row("AMD"), nvda, mara]]            # AMD's signal is gone by the third
        daily.run(4)
        assert daily.handed == [["AMD:BUY"], ["AMD:BUY", "NVDA:BUY"], ["NVDA:BUY", "MARA:SELL"],
                                ["NVDA:BUY", "MARA:SELL"]]
        assert world.sent == [["AMD:BUY"], ["NVDA:BUY"], ["MARA:SELL"]]
        assert world.stored == ({"ZZZ:BUY", "AMD:BUY", "NVDA:BUY", "MARA:SELL"}, TODAY)
        assert world.loads == 1                                                    # one record for the loop's life

    def test_each_cycle_builds_its_universe_reads_its_own_bars_and_keeps_every_result(self, daily):
        daily.run(2)
        assert [steps.count("universe") for steps in daily.ran] == [1, 1]
        fresh = main._BARS_MAX_AGE
        assert fresh == 60                                                         # its own bars, or those of a page just now
        # 200 days: the scan's longest average
        assert daily.asks["bars"] == [(["AMD", "NVDA"], {"days": 200, "max_age": fresh})] * 2
        assert daily.asks["spy"] == [("SPY", {"days": 200, "max_age": fresh})] * 2
        # every result (top_n), so every signal can be sent; the bars, for the checks that follow; no price
        # ceiling to speak of, so a stock like AVGO is scanned; and the floor and the volume that the
        # default view's name states (scan_20_5.0_500.0_500000)
        assert daily.asks["scan"] == [(["AMD", "NVDA"], {"top_n": 2, "min_price": 5.0, "max_price": 10_000.0,
                                                         "min_volume": 500_000, "return_bars": True})] * 2
        asked = daily.asks["scan"][0][1]                       # the limits of /scan without filters, which serves this ranking
        assert routes._LOOP_SCAN_KEY == "scan_all_{min_price}_{max_price}_{min_volume}".format(**asked)

    def test_the_bars_and_the_scan_are_read_as_one_heavy_step(self, daily, monkeypatch):
        """Under the guard that lets one heavy step run at a time: the cycle's
        largest read must not overlap another loop's heavy step on the host's
        512 MB."""
        from src.data import client
        from src.scanner import screener
        held = []

        def watched(inner, name):
            def stand_in(*a, **kw):
                held.append((name, _guard_is_held()))
                return inner(*a, **kw)
            return stand_in

        monkeypatch.setattr(client, "get_bars", watched(client.get_bars, "spy"))
        monkeypatch.setattr(client, "get_multi_bars", watched(client.get_multi_bars, "bars"))
        monkeypatch.setattr(screener, "scan_universe", watched(screener.scan_universe, "scan"))
        daily.run(1)
        assert held == [("spy", True), ("bars", True), ("scan", True)]
        assert _guard_is_held() is False                                           # and let go of afterwards
        assert _steps(daily) == [EVERY_CYCLE]

    def test_every_other_step_is_called_with_nothing_of_its_own(self, daily):
        """The catalyst watch, the pre-market gaps and the profile warm-up keep
        their result by what they were asked with (the catalyst watch keeps
        none at all when it is given a time), so asked with anything of their
        own they would warm nothing a page reads. The short squeeze keeps one
        result whatever it was asked with, so asked with its own settings it
        would hand the page those in place of the defaults. The rest are
        records and digests, which take nothing."""
        daily.run(2)
        others = [s for s in EVERY_CYCLE if s not in ("universe", "bars", "scan", "alerts", "pre-market score")]
        assert daily.args == {name: [((), {})] * 2 for name in others}

    def test_each_heavy_step_is_timed_under_its_own_name(self, daily):
        """/health/memory lists these with when each last ran: it is how a
        step that has stopped running is seen from outside the host."""
        daily.run(1)
        assert sorted(daily.timed) == ["breadth thrust", "buy now record", "catalyst watch", "cyclical scan", "cyclical scan (daily)",
                                       "daily scan", "map digest", "map record", "next green day", "opening trap", "pre-market gaps",
                                       "profile warmup", "scorecard outcomes", "short squeeze"]

    def test_what_a_record_did_is_noted(self, daily, mse_logs):
        daily.run(1)
        assert _times(mse_logs, "Next green day: saved 22") == _times(mse_logs, "Opening trap: 7 trades on 2026-12-28") == 1
        assert _times(mse_logs, "Breadth thrust: 1 counted, the average 59.3% on 2026-12-28") == 1

    def test_the_pages_get_each_cycles_results(self, daily):
        import time
        first = [Row("AMD", [Sig("AMD")])]
        second = [Row(f"S{i:02d}", price={3: 500.01, 5: 500.0, 7: 700.0}.get(i, 10.0 + i)) for i in range(25)]
        daily.batches = [first, second]
        before = time.time()
        daily.run(3)
        after = time.time()
        assert [full[1] is want for (full, _), want in zip(daily.served, [first, second, second])] == [True] * 3
        cheap = [r for r in second if r.price <= 500.0]
        view = daily.served[1][1][1]
        assert len(cheap) == 23 and view == cheap[:20]                             # the default view: 20 rows, none above $500
        assert second[5] in view and second[3] not in view                         # $500 itself is in; a cent more is out
        assert daily.served[0][1][1] == first
        for full, view in daily.served:
            assert before <= full[0] <= after and before <= view[0] <= after      # stamped when stored

    def test_a_new_day_is_noticed_while_the_loop_runs(self, daily, world):
        world.stored = ({"ZZZ:BUY"}, YESTERDAY)
        daily.day = {0: YESTERDAY, 1: YESTERDAY}
        daily.run(3)
        assert daily.days == [YESTERDAY, YESTERDAY, TODAY]
        assert world.sent == [["AMD:BUY"]]                                         # yesterday; not again today
        assert world.stored == ({"AMD:BUY"}, TODAY)                                # the record is today's now


class TestWorkingTheSignalsOut:
    """The scan returns its rows without signals; the loop works each row's
    out from the bars the scan read."""

    def test_each_rows_signals_come_from_the_scans_bars_and_are_sent(self, daily, world):
        rows = [Row("AMD"), Row("NVDA"), Row("TINY"), Row("NOBARS")]
        daily.batches = [rows]
        daily.found = {"AMD": [0] * 50, "NVDA": [0] * 60, "TINY": [0] * 49}       # 50 bars are enough, 49 are not
        daily.run(2)
        assert sorted(daily.asks["signals"]) == [("AMD", 50), ("AMD", 50), ("NVDA", 60), ("NVDA", 60)]   # each cycle
        assert [sorted(handed) for handed in daily.handed] == [["AMD:BUY", "NVDA:BUY"]] * 2
        assert [sorted(sent) for sent in world.sent] == [["AMD:BUY", "NVDA:BUY"]]
        assert rows[0].setup_types == ["flag"]                                     # its patterns, each once
        assert (rows[2].signals, rows[2].setup_types, rows[3].signals, rows[3].setup_types) == ([], [], [], [])
        assert _steps(daily) == [EVERY_CYCLE] * 2

    def test_every_row_is_worked_out_and_handed_over_whatever_its_place_or_price(self, daily, world):
        """More rows than the 20 the Scanner page shows by default, two of
        them priced above that page's $500: the alerts are not that page."""
        rows = [Row(f"S{i:02d}", price=700.0 if i in (2, 22) else 10.0 + i) for i in range(25)]
        daily.batches = [rows]
        daily.found = {r.symbol: [0] * 60 for r in rows}
        daily.run(1)
        every = [f"S{i:02d}:BUY" for i in range(25)]
        assert sorted(symbol for symbol, _ in daily.asks["signals"]) == [r.symbol for r in rows]
        assert sorted(daily.handed[0]) == every and sorted(world.sent[0]) == every
        assert [r.symbol for r in daily.served[0][0][1]] == [r.symbol for r in rows]      # the full results keep all 25
        assert [r.symbol for r in daily.served[0][1][1]] == [                            # the default view: 20 under $500
            f"S{i:02d}" for i in range(22) if i != 2][:20]

    def test_a_stock_that_cannot_be_worked_out_does_not_lose_the_others(self, daily, world):
        daily.batches = [[Row("BAD"), Row("AMD"), Row("NVDA")]]
        daily.found = {"BAD": [0] * 60, "AMD": [0] * 60, "NVDA": [0] * 60}
        daily.cannot = {"BAD"}
        daily.run(1)
        assert [sorted(handed) for handed in daily.handed] == [["AMD:BUY", "NVDA:BUY"]]
        assert [sorted(sent) for sent in world.sent] == [["AMD:BUY", "NVDA:BUY"]]
        assert _steps(daily) == [EVERY_CYCLE]

    def test_every_signal_of_a_row_reaches_the_alerts_step(self, daily):
        daily.batches = [[Row("AMD", [Sig("AMD"), Sig("AMD", "SELL")]), Row("NVDA", [Sig("NVDA")])]]
        daily.run(1)
        assert daily.handed == [["AMD:BUY", "AMD:SELL", "NVDA:BUY"]]


class TestTheHourlyCyclicalScan:
    def test_it_runs_in_the_first_cycle_and_again_once_an_hour_has_passed(self, daily, world, mse_logs):
        daily.cyclicals_age = {1: 59 * 60, 2: 60 * 60 + 1}
        daily.batches = [[Row("AMD", [Sig("AMD")])]] * 3 + [[Row("AMD", [Sig("AMD")]), Row("NVDA", [Sig("NVDA")])]]
        daily.run(5)
        assert [steps.count("cyclical scan") for steps in daily.ran] == [2, 0, 2, 0, 0]    # fast and slow, each time
        assert _steps(daily) == [EVERY_CYCLE] * 5                                  # and every cycle after each is whole
        assert world.sent == [["AMD:BUY"], ["NVDA:BUY"]]
        assert _loud(mse_logs) == []

    def test_the_fast_scan_takes_the_watchlist_and_the_300_best_scores(self, daily):
        rows = [Row(f"S{i:03d}", score=float(i)) for i in range(1, 303)]
        rows = rows[150:] + rows[:150] + [Row("NOSCORE", score=None)]              # not in score order
        daily.batches = [rows]
        daily.run(1)
        fast, kw = daily.asks["cyclical"][0]
        assert kw == {}                                                            # hourly bars, the scan's own lookback
        assert sorted(fast) == sorted(["CLSK"] + [f"S{i:03d}" for i in range(3, 303)])

    def test_a_watchlist_that_cannot_be_read_leaves_the_best_scores(self, daily, monkeypatch, mse_logs):
        monkeypatch.setattr(redis_store, "get_watchlist", lambda: None)
        daily.run(1)
        assert daily.asks["cyclical"][0] == (["AMD"], {}) and _loud(mse_logs) == []

    def test_with_nothing_for_the_fast_scan_the_slow_one_still_runs(self, daily, monkeypatch, mse_logs):
        monkeypatch.setattr(redis_store, "get_watchlist", lambda: [])
        daily.batches = [[]]                                                       # the scan found nothing
        daily.run(1)
        assert [bool(kw) for _, kw in daily.asks["cyclical"]] == [True]            # the slow scan alone
        assert daily.cache["cyclicals"][1] == [{"symbol": "AMD", "score": 9.0}, {"symbol": "XLU", "score": 2.0}]
        assert _loud(mse_logs) == []

    def test_the_slow_scan_takes_the_fixed_list_on_daily_bars(self, daily):
        from alpaca.data.timeframe import TimeFrame
        from src.scanner.cyclical import CYCLICAL_CANDIDATES_EXTRA
        daily.run(1)
        slow, kw = daily.asks["cyclical"][1]
        assert slow == list(CYCLICAL_CANDIDATES_EXTRA) and "CLSK" not in slow
        assert set(kw) == {"timeframe", "lookback_days"} and kw["lookback_days"] == 60
        assert str(kw["timeframe"]) == str(TimeFrame.Day)

    def test_one_row_per_symbol_the_fast_scans_kept_best_score_first(self, daily):
        daily.run(1)
        assert daily.cache["cyclicals"][1] == [{"symbol": "XLU", "score": 2.0}, {"symbol": "AMD", "score": 1.0}]


class TestThePreMarketStep:
    def test_gaps_are_scored_from_nine_in_new_york(self, daily):
        daily.new_york = {0: (8, 59), 1: (9, 0)}
        daily.run(2)
        assert [("pre-market gaps" in steps, "pre-market score" in steps) for steps in daily.ran] == [
            (True, False), (True, True)]
        from src.scanner import scorecard
        assert daily.scored == [[("gap", "AMD")]] and daily.cards == [scorecard]   # logged to the scorecard itself

    def test_a_scan_that_finds_no_gaps_scores_nothing(self, daily):
        daily.gaps = {"gaps": []}
        daily.run(1)
        assert "pre-market gaps" in daily.ran[0] and daily.scored == []

    def test_it_runs_from_four_to_the_close_only(self, daily):
        daily.new_york = {0: (3, 59), 1: (4, 0), 2: (15, 59), 3: (16, 0)}
        daily.run(4)
        assert ["pre-market gaps" in steps for steps in daily.ran] == [False, True, True, False]
        assert _steps(daily)[0] == _all_but("pre-market gaps", "pre-market score") == _steps(daily)[3]


# each step that has a guard of its own, and what the loop says when it breaks
SAID = {
    "cyclical scan": "Cyclical scan failed: cyclical scan broke",
    "short squeeze": "Short squeeze scan failed: short squeeze broke",
    "catalyst watch": "Catalyst watch scan failed: catalyst watch broke",
    "pre-market gaps": "Pre-market scan failed: pre-market gaps broke",
    "scorecard outcomes": "Scorecard refresh failed: scorecard outcomes broke",
    "buy now due": "Buy now? record refresh failed: buy now due broke",
    "buy now record": "Buy now? record refresh failed: buy now record broke",
    "map record due": "Map record failed: map record due broke",
    "map record": "Map record failed: map record broke",
    "next green due": "Next green day failed: next green due broke",
    "next green day": "Next green day failed: next green day broke",
    "opening trap due": "Opening trap failed: opening trap due broke",
    "opening trap": "Opening trap failed: opening trap broke",
    "breadth thrust due": "Breadth thrust failed: breadth thrust due broke",
    "breadth thrust": "Breadth thrust failed: breadth thrust broke",
    "map digest due": "Map digest failed: map digest due broke",
    "map digest": "Map digest failed: map digest broke",
}


class TestAStepThatBreaks:
    def test_a_broken_alerts_step_does_not_take_the_cycle_with_it(self, daily, world, mse_logs):
        """Each warm-up had its own guard and the alerts step had none, so
        its failure also kept the pages on old results."""
        first, second = [Row("AMD", [Sig("AMD")])], [Row("NVDA", [Sig("NVDA")])]
        daily.batches, daily.breaks = [first, second], {"alerts": None}
        stop = daily.run(2)
        assert _steps(daily) == [_all_but("alerts")] * 2
        assert daily.served[0][0][1] is first and daily.served[1][0][1] is second  # each cycle's own results
        assert world.sent == [] and world.saves == []
        assert _loud(mse_logs) == [("ERROR", "Daily alerts failed (RuntimeError): alerts broke")]
        assert _times(mse_logs, "Daily alerts failed") == 2                        # said every cycle
        assert stop.waits == [600, 600]

    def test_what_is_said_of_it_is_cut_at_200_characters(self, daily, mse_logs):
        daily.breaks, daily.says = {"alerts": None}, {"alerts": "x" * 500}
        daily.run(1)
        assert _loud(mse_logs) == [("ERROR", "Daily alerts failed (RuntimeError): " + "x" * 200)]

    @pytest.mark.parametrize("step", AFTER_THE_SCAN)
    def test_what_is_said_of_a_broken_map_step_is_cut_at_200_characters_too(self, step, daily, mse_logs):
        daily.breaks, daily.says = {step: None}, {step: "y" * 500}
        daily.run(1)
        assert _loud(mse_logs) == [("WARNING", SAID[step].split(":")[0] + ": " + "y" * 200)]

    def test_the_same_loop_sends_again_once_the_step_works(self, daily, world):
        daily.breaks = {"alerts": {0}}
        daily.run(3)                                     # one loop: the record it holds must have come through
        assert daily.handed == [["AMD:BUY"], ["AMD:BUY"]]
        assert world.sent == [["AMD:BUY"]]
        assert world.stored == ({"ZZZ:BUY", "AMD:BUY"}, TODAY)
        assert world.loads == 1

    @pytest.mark.parametrize("step", list(SAID))
    def test_any_other_step_that_breaks_is_said_by_name_and_the_rest_runs(self, step, daily, world, mse_logs):
        daily.breaks = {step: None}
        stop = daily.run(2)
        gone = [step] + [s for s, first in NEEDS.items() if first == step]
        assert _steps(daily) == [_all_but(*gone)] * 2
        assert world.sent == [["AMD:BUY"]] and stop.waits == [600, 600]
        assert _loud(mse_logs) == [("WARNING", SAID[step])]                        # that, and nothing else

    def test_a_broken_profile_warm_up_is_said_quietly_and_the_rest_runs(self, daily, world, mse_logs):
        """Said at DEBUG only: the warm-up is an extra, off unless switched on."""
        daily.breaks = {"profile warmup": None}
        daily.run(2)
        assert _steps(daily) == [_all_but("profile warmup")] * 2
        assert _loud(mse_logs) == [] and world.sent == [["AMD:BUY"]]
        assert _times(mse_logs, "Profile screener warmup failed: profile warmup broke") == 2

    @pytest.mark.parametrize("step", ["universe", "bars", "scan"])
    def test_a_failed_scan_ends_the_cycle_is_waited_out_and_the_next_cycle_is_whole(self, step, daily, world, mse_logs):
        """The steps kept outside the scan's guard still run, and the loop
        waits its ten minutes: one that came straight round would hammer a
        broker that is down."""
        daily.breaks = {step: {0}}
        stop = daily.run(2)
        reached = ["universe", "bars", "scan"][:["universe", "bars", "scan"].index(step)]
        assert _steps(daily) == [reached + AFTER_THE_SCAN, EVERY_CYCLE]
        assert _loud(mse_logs) == [("WARNING", f"Background refresh failed: {step} broke")]
        assert stop.waits == [600, 600]
        assert world.sent == [["AMD:BUY"]]


class TestStepsThatMayBeLeftOut:
    def test_the_profile_warm_up_runs_only_when_switched_on(self, daily, monkeypatch):
        """Off unless PROFILE_WARMUP_ENABLED: it held about 110 MB on the host."""
        monkeypatch.setattr(main.settings, "profile_warmup_enabled", False)
        daily.run(2)
        assert _steps(daily) == [_all_but("profile warmup")] * 2

    def test_a_step_that_is_not_due_does_not_run(self, daily, monkeypatch):
        from src.notifications import map_alerts
        from src.scanner import breadth_thrust, buy_check_shadow, map_record, next_green_record, opening_trap
        monkeypatch.setattr(buy_check_shadow, "refresh_due", lambda: False)
        monkeypatch.setattr(map_record, "due", lambda: False)
        monkeypatch.setattr(next_green_record, "due", lambda: False)
        monkeypatch.setattr(opening_trap, "due", lambda: False)
        monkeypatch.setattr(breadth_thrust, "due", lambda: False)
        monkeypatch.setattr(map_alerts, "evening_due", lambda: False)
        daily.run(2)
        assert _steps(daily) == [_all_but("buy now due", "buy now record", "map record due", "map record",
                                          "next green due", "next green day", "opening trap due", "opening trap",
                                          "breadth thrust due", "breadth thrust", "map digest due", "map digest")] * 2

    @pytest.mark.parametrize("module,step", [("map_record", "map record"), ("next_green_record", "next green day")])
    def test_a_record_runs_only_with_work_to_do(self, module, step, daily, monkeypatch):
        import importlib
        monkeypatch.setattr(importlib.import_module(f"src.scanner.{module}"), "needs_work", lambda: False)
        daily.run(2)
        assert _steps(daily) == [_all_but(step)] * 2

    def test_short_of_memory_the_optional_steps_wait_and_the_alerts_still_go_out(self, daily, world, mse_logs,
                                                                                 monkeypatch):
        from src import heavy
        asked = []
        monkeypatch.setattr(heavy, "should_skip", lambda name: asked.append(name) or True)
        daily.run(2)
        # the scan, the alerts and the pre-market gaps are never skipped; a "due" question costs nothing
        assert _steps(daily) == [["universe", "bars", "scan", "alerts", "pre-market gaps", "pre-market score",
                                  "buy now due", "map record due", "next green due", "opening trap due", "breadth thrust due", "map digest due"]] * 2
        assert [steps.count("cyclical scan") for steps in daily.ran] == [0, 0]
        assert sorted(set(asked)) == ["breadth thrust", "buy now record", "catalyst watch", "cyclical scan", "map digest",
                                      "map record", "next green day", "opening trap", "profile warmup", "scorecard outcomes",
                                      "short squeeze"]
        assert world.sent == [["AMD:BUY"]] and _loud(mse_logs) == []


class TestWhatTheLoopSaysAsItStarts:
    def test_how_many_keys_it_starts_from_and_of_which_day(self, daily, mse_logs):
        daily.run(2)
        assert _said(mse_logs, "Auto-dispatch boot") == [f"Auto-dispatch boot: loaded 1 seen keys (date={TODAY})"]
        assert _times(mse_logs, "Auto-dispatch boot") == 1                         # as it starts, not each cycle

    def test_nothing_stored_yet(self, daily, world, mse_logs):
        world.stored = None
        daily.run(1)
        assert _said(mse_logs, "Auto-dispatch boot") == ["Auto-dispatch boot: loaded 0 seen keys (date=none)"]

    def test_a_record_that_could_not_be_read_is_said(self, daily, world, mse_logs):
        world.stored = "fail"
        daily.run(1)
        assert _said(mse_logs, "Auto-dispatch boot") == [
            "Auto-dispatch boot: loaded 0 seen keys (date=none) [record unreadable]"]


class TestTheLoopsClock:
    def test_the_day_is_written_year_month_day_each_of_them_padded(self, monkeypatch):
        """Asked on 2 January 2027: a Saturday whose ISO week still belongs to
        2026, with a month and a day of one figure that are not the same."""
        import datetime as module

        class SecondOfJanuary(module.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2027, 1, 2, 0, 30, tzinfo=tz)

        with monkeypatch.context() as m:
            m.setattr(module, "datetime", SecondOfJanuary)
            got = main._local_day()
        assert got == "2027-01-02"

    def test_the_day_is_the_hosts_own(self, monkeypatch):
        """Asked in two zones picked for this moment: one where it is just
        past midnight and the next one west, where it is still the evening
        before. Their dates differ, so the date of any one fixed zone (UTC,
        New York) is wrong in one of them, and so is a clock an hour or more
        slow or fast."""
        import time
        from datetime import datetime, timedelta, timezone
        if not hasattr(time, "tzset"):
            pytest.skip("this platform cannot change its time zone in a running process")

        def day_at(east):
            return (datetime.now(timezone.utc) + timedelta(hours=east)).strftime("%Y-%m-%d")

        east = -datetime.now(timezone.utc).hour % 24     # hours east of UTC where the hour is 0 now
        east = east if east <= 12 else east - 24
        try:
            for hours in (east, east - 1):
                with monkeypatch.context() as m:
                    m.setenv("TZ", f"TST{-hours:+d}")    # POSIX form, hours west of UTC: needs no zone files
                    time.tzset()
                    before, got, after = day_at(hours), main._local_day(), day_at(hours)
                assert got in (before, after), (hours, got, before)      # (two, should the hour turn meanwhile)
        finally:
            time.tzset()                                 # the environment is back; so is the zone

    def test_the_pre_market_clock_is_new_yorks(self):
        from datetime import datetime, timezone
        now = main._new_york_now()
        assert str(now.tzinfo) == "America/New_York"
        assert abs((now - datetime.now(timezone.utc)).total_seconds()) < 60


# --------------------------------------------------------------- the intraday loop


@pytest.fixture
def intraday(monkeypatch):
    """One cycle of the real loop. Everything before the sent-list gate is a
    no-op; the cycle is ended at a chosen step by a stub that raises, so no
    scanner runs for real and nothing reaches the network."""
    from src.data import live_price
    from src.notifications import dispatcher
    from src.scanner import (chop, gap_recovery, intraday_patterns, pattern_universe, stock_alerts, v_bottoms,
                             what_followed, whole_market, wide_v)
    calls = {"reached": 0, "scans": 0, "saves": [], "latest": [], "loads": 0, "stored": "fail",
             "end_at": "universe", "scan_fails": False, "warm_ups": 0}
    stop = Stop()
    monkeypatch.setattr(main, "_stop_event", stop)
    monkeypatch.setattr(main, "_is_market_hours_et", lambda now_utc=None: True)
    monkeypatch.setattr(dispatcher, "retry_failed_telegram", lambda: None)
    monkeypatch.setattr(whole_market, "maybe_refresh", lambda: None)
    monkeypatch.setattr(v_bottoms, "maybe_build", lambda: None)
    monkeypatch.setattr(stock_alerts, "tick", lambda: None)

    def warm_up():                               # the real one starts a thread that reads 16 stocks' bars
        calls["warm_ups"] += 1
        return False

    monkeypatch.setattr(what_followed, "maybe_warm", warm_up)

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


@pytest.mark.parametrize("v_only", [False, True])
def test_the_loop_logs_every_spike_and_reversal_and_sends_none(intraday, monkeypatch, v_only):
    """What the Spike Watch page says of its detectors (the note at its end), whichever alerts are switched on."""
    from src import heavy
    from src.notifications import dispatcher, telegram
    from src.scanner import chop, intraday_movers, overnight_picks, scorecard, spike_reversal
    calls, _ = intraday
    calls["stored"], calls["end_at"] = (set(), _today_utc()), None
    events = [{"symbol": "X", "kind": kind, "direction": "up", "price": 1.0}
              for kind in ("volume_ignition", "failed_breakout", "failed_breakdown", "exhaustion_top", "capitulation_low")]
    logged, sent = [], []
    monkeypatch.setattr(chop, "for_symbols", lambda *a, **k: {})
    monkeypatch.setattr(intraday_movers, "scan_intraday", lambda *a, **k: [])
    monkeypatch.setattr(heavy, "should_skip", lambda name: name != "spike watch")
    monkeypatch.setattr(overnight_picks, "warm", lambda: None)              # these two go by the real clock, near the close
    monkeypatch.setattr(overnight_picks, "due", lambda: False)
    monkeypatch.setattr(spike_reversal, "default_universe", lambda: [])
    monkeypatch.setattr(spike_reversal, "ensure_volume_profile", lambda *a, **k: True)
    monkeypatch.setattr(spike_reversal, "scan_spikes_reversals", lambda *a, **k: {"events": events})
    monkeypatch.setattr(scorecard, "log_alerts", lambda alerts, *a, **k: logged.extend(alerts) or len(alerts))
    monkeypatch.setattr(main, "_v_only", lambda: v_only)
    ways_out = [(module, name) for module in (dispatcher, telegram) for name in dir(module) if name.startswith(("dispatch_", "send_"))]
    for module, name in ways_out:
        monkeypatch.setattr(module, name, lambda *a, _name=name, **k: sent.append(_name) or {})
    main._intraday_scan_loop()
    assert [e for e in logged if e in events] == events and not sent and (telegram, "send_text") in ways_out and (dispatcher, "dispatch_alerts") in ways_out
    assert not {e["kind"] for e in events} & scorecard.TELEGRAM_KINDS       # the kinds counted as sent elsewhere in the app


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

    def test_the_what_followed_warm_up_is_asked_for_every_cycle_and_not_run_for_real(self, intraday, monkeypatch):
        """The real one starts a thread that reads 16 stocks' bars and
        outlives the test, so the fixture stands in for it. Had the real one
        run, the first thing it asks is whether the V bottoms are busy
        (tests/test_suite_guards.py holds it to that)."""
        from src.scanner import v_bottoms, what_followed
        calls, _ = intraday
        asked = []
        monkeypatch.setattr(what_followed, "_warm", {**what_followed._warm, "running": False, "failed_at": 0.0, "session": None})
        monkeypatch.setattr(v_bottoms, "is_busy", lambda now: asked.append(now) or True)     # busy: it would start nothing
        monkeypatch.setattr(main, "_stop_event", Stop(cycles=3))
        main._intraday_scan_loop()
        assert calls["warm_ups"] == 3 and calls["reached"] == 0
        assert asked == []

    def test_the_warm_up_is_asked_for_outside_market_hours_too(self, intraday, monkeypatch):
        """Its own time is after the close: asked for only while the market
        is open, it would never run."""
        calls, _ = intraday
        stop = Stop(cycles=2)
        monkeypatch.setattr(main, "_stop_event", stop)
        monkeypatch.setattr(main, "_is_market_hours_et", lambda now_utc=None: False)
        main._intraday_scan_loop()
        assert calls["warm_ups"] == 2
        # closed: the cycle goes no further than that (the sent list was read once, at the start)
        assert calls["reached"] == 0 and calls["loads"] == 1 and stop.waits == [main._INTRADAY_INTERVAL] * 2

    def test_a_warm_up_that_fails_is_logged_and_the_cycle_goes_on(self, intraday, monkeypatch, mse_logs):
        from src.scanner import what_followed
        calls, stop = intraday
        calls["stored"] = ({"AMD:v_reversal"}, _today_utc())            # a readable list: the cycle can reach the scans

        def broken():
            calls["warm_ups"] += 1
            raise RuntimeError("no bars today")

        monkeypatch.setattr(what_followed, "maybe_warm", broken)
        main._intraday_scan_loop()
        assert calls["warm_ups"] == 1 and calls["reached"] == 1
        assert "What followed warm-up check failed: no bars today" in mse_logs.messages
        assert stop.waits == [main._INTRADAY_INTERVAL]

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
