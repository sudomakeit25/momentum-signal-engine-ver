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


# --------------------------------------------------------------- the intraday loop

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
