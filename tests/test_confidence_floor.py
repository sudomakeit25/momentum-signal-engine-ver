"""A signal too weak to send must not cost another alert.

Daily signals carry a confidence of about 0.40 to 0.80 and the owner sets a
minimum (0.55 at the time of writing). The dispatcher drops what is under it,
but two things had already happened by then:

* the weak signal had claimed the stock's direction for an hour
  (alert_rules.claim), so an opposite alert on that stock was held back;
* its key, symbol and direction, was recorded as seen for the day, so a
  stronger signal on the same stock and direction later that day was never
  sent, and a weak signal that persisted could hold the key for days.
"""

import inspect

import pytest

import src.main as main


class Sig:
    def __init__(self, symbol, action="BUY", confidence=0.7):
        self.symbol, self.confidence = symbol, confidence
        self.action = type("A", (), {"value": action})()


def keys(signals):
    return [f"{s.symbol}:{s.action.value}@{s.confidence}" for s in signals]


FLOOR = 0.55


class TestDailyKeys:
    def test_a_weak_signal_is_recorded_apart(self):
        got = main._daily_keys([Sig("AMD", confidence=0.45), Sig("NVDA", confidence=0.72), Sig("MU", "SELL", 0.55)], FLOOR)
        assert got == {"weak:AMD:BUY", "NVDA:BUY", "MU:SELL"}

    def test_exactly_at_the_floor_is_sendable_like_the_dispatcher(self):
        """dispatch_alerts keeps `confidence >= min_confidence`."""
        assert main._sendable(Sig("X", confidence=0.55), 0.55) is True
        assert main._sendable(Sig("X", confidence=0.5499), 0.55) is False
        src = inspect.getsource(__import__("src.notifications.dispatcher", fromlist=["x"]).dispatch_alerts)
        assert "s.confidence >= config.min_confidence" in src

    def test_both_a_weak_and_a_strong_signal_on_one_stock(self):
        got = main._daily_keys([Sig("AMD", confidence=0.45), Sig("AMD", confidence=0.80)], FLOOR)
        assert got == {"weak:AMD:BUY", "AMD:BUY"}

    def test_no_floor_records_every_signal_under_its_own_key(self):
        assert main._daily_keys([Sig("AMD", confidence=0.1), Sig("NVDA", confidence=None)]) == {"AMD:BUY", "NVDA:BUY"}

    def test_a_missing_confidence_counts_as_zero(self):
        assert main._daily_keys([Sig("AMD", confidence=None)], FLOOR) == {"weak:AMD:BUY"}

    def test_nothing(self):
        assert main._daily_keys([], FLOOR) == set()


class TestNewDailySignals:
    def test_the_stronger_signal_later_in_the_day_is_new(self):
        """The reported case: 0.45 at 10:05 (recorded weak), 0.80 at 13:00."""
        seen = {"weak:AMD:BUY", "OTHER:BUY"}
        got = main._new_daily_signals([Sig("AMD", confidence=0.80)], seen, True, FLOOR)
        assert keys(got) == ["AMD:BUY@0.8"]

    def test_before_the_fix_that_key_was_already_seen(self):
        """The control: recorded under its own key, as every signal was."""
        assert main._new_daily_signals([Sig("AMD", confidence=0.80)], {"AMD:BUY", "OTHER:BUY"}, True, FLOOR) == []

    def test_a_weak_signal_is_new_once(self):
        first = main._new_daily_signals([Sig("AMD", confidence=0.45)], {"OTHER:BUY"}, True, FLOOR)
        assert keys(first) == ["AMD:BUY@0.45"]
        again = main._new_daily_signals([Sig("AMD", confidence=0.45)], {"OTHER:BUY", "weak:AMD:BUY"}, True, FLOOR)
        assert again == []

    def test_a_signal_already_sent_is_not_new_when_it_weakens(self):
        assert main._new_daily_signals([Sig("AMD", confidence=0.40)], {"AMD:BUY"}, True, FLOOR) == []

    def test_a_signal_already_sent_is_not_new_when_it_strengthens_further(self):
        assert main._new_daily_signals([Sig("AMD", confidence=0.95)], {"AMD:BUY", "weak:AMD:BUY"}, True, FLOOR) == []

    def test_the_other_direction_is_its_own_key(self):
        got = main._new_daily_signals([Sig("AMD", "SELL", 0.7)], {"AMD:BUY", "weak:AMD:BUY"}, True, FLOOR)
        assert keys(got) == ["AMD:SELL@0.7"]

    def test_lowering_the_floor_sends_what_was_too_weak(self):
        """The owner lowers the minimum from 0.55 to 0.40 during the day."""
        seen = {"weak:AMD:BUY", "OTHER:BUY"}
        assert main._new_daily_signals([Sig("AMD", confidence=0.45)], seen, True, 0.55) == []
        assert keys(main._new_daily_signals([Sig("AMD", confidence=0.45)], seen, True, 0.40)) == ["AMD:BUY@0.45"]

    @pytest.mark.parametrize("seen, known", [(set(), True), ({"AMD:BUY"}, False), (set(), False)])
    def test_no_record_or_an_unreadable_one_still_means_none(self, seen, known):
        assert main._new_daily_signals([Sig("AMD", confidence=0.9), Sig("NVDA", confidence=0.3)], seen, known, FLOOR) == []

    def test_without_a_floor_it_is_the_plain_rule(self):
        got = main._new_daily_signals([Sig("AMD", confidence=0.1), Sig("NVDA", confidence=0.9)], {"NVDA:BUY"})
        assert keys(got) == ["AMD:BUY@0.1"]

    def test_order_is_kept(self):
        live = [Sig("C"), Sig("A"), Sig("B", confidence=0.2)]
        assert [s.symbol for s in main._new_daily_signals(live, {"OTHER:BUY"}, True, FLOOR)] == ["C", "A", "B"]


class TestAboveFloor:
    def test_split(self):
        live = [Sig("AMD", confidence=0.45), Sig("NVDA", confidence=0.72), Sig("MU", confidence=0.55), Sig("X", confidence=None)]
        keep, weak = main._above_floor(live, FLOOR)
        assert [s.symbol for s in keep] == ["NVDA", "MU"] and [s.symbol for s in weak] == ["AMD", "X"]

    def test_empty_and_no_floor(self):
        assert main._above_floor([], FLOOR) == ([], [])
        live = [Sig("AMD", confidence=0.01)]
        assert main._above_floor(live, 0.0) == (live, [])

    def test_a_weak_signal_no_longer_holds_back_an_opposite_alert(self, monkeypatch):
        """End to end with the real claim: before, the unsent 0.45 BUY claimed
        AMD for an hour and the SELL that followed was held back."""
        from src.notifications import alert_rules
        monkeypatch.setattr(alert_rules, "_redis", lambda: None)
        monkeypatch.setattr(alert_rules, "_recent", {})
        monkeypatch.setattr(alert_rules, "_loaded", False)
        weak_buy = Sig("AMD", "BUY", 0.45)
        to_send, _ = main._above_floor([weak_buy], FLOOR)
        sent, held = alert_rules.claim(to_send, now_ts=1000.0)
        assert sent == [] and held == []
        sell = Sig("AMD", "SELL", 0.8)
        sent, held = alert_rules.claim([sell], now_ts=1900.0)                  # 15 minutes later
        assert sent == [sell] and held == []

    def test_before_the_fix_it_did(self, monkeypatch):
        """The control: the weak BUY goes through the claim, as it used to."""
        from src.notifications import alert_rules
        monkeypatch.setattr(alert_rules, "_redis", lambda: None)
        monkeypatch.setattr(alert_rules, "_recent", {})
        monkeypatch.setattr(alert_rules, "_loaded", False)
        alert_rules.claim([Sig("AMD", "BUY", 0.45)], now_ts=1000.0)
        sell = Sig("AMD", "SELL", 0.8)
        sent, held = alert_rules.claim([sell], now_ts=1900.0)
        assert sent == [] and held == [sell]


class TestMinConfidence:
    def test_from_the_settings(self, monkeypatch):
        from src.notifications import dispatcher
        monkeypatch.setattr(dispatcher, "load_config", lambda: dispatcher.NotificationConfig(min_confidence=0.55))
        assert main._min_confidence() == 0.55

    def test_unreadable_settings_mean_no_floor_here(self, monkeypatch):
        from src.notifications import dispatcher
        monkeypatch.setattr(dispatcher, "load_config", lambda: 1 / 0)
        assert main._min_confidence() == 0.0


class TestTheLoopsUseIt:
    def test_the_daily_loop(self):
        src = inspect.getsource(main._refresh_loop)
        floor = src.index("floor = _min_confidence()")
        assert floor < src.index("current_keys = _daily_keys(all_signals, floor)")
        assert "_new_daily_signals(all_signals, _seen_signal_keys, _seen_known, floor)" in src
        # the floor is applied before the claim
        split = src.index("to_send, too_weak = _above_floor(new_signals, floor)")
        assert split < src.index("to_send, held = alert_rules.claim(to_send)")
        # what the leaderboard gets is worked out before a new day replaces the record
        track = src.index("to_track = [s for s in new_signals if WEAK_KEY + signal_key(s) not in _seen_signal_keys]")
        assert track < src.index("_seen_signal_keys = set(current_keys)")
        assert "track_signals(to_track)" in src

    def test_the_movers_alerts(self):
        src = inspect.getsource(main._intraday_scan_loop)
        split = src.index("to_alert, _ = _above_floor(to_alert, _min_confidence())")
        assert split < src.index("to_alert, held = alert_rules.claim(to_alert)")


class TestADayOfScans:
    """The daily loop's bookkeeping, replayed with its own helpers in its own order."""

    def _scan(self, live, seen, floor=FLOOR):
        current = main._daily_keys(live, floor)
        new = main._new_daily_signals(live, seen, True, floor)
        track = [s for s in new if main.WEAK_KEY + main.signal_key(s) not in seen]
        send, _ = main._above_floor(new, floor)
        seen |= current
        return keys(send), keys(track)

    def test_weak_in_the_morning_strong_in_the_afternoon(self):
        seen = {"OLD:BUY"}
        assert self._scan([Sig("AMD", confidence=0.45)], seen) == ([], ["AMD:BUY@0.45"])       # 10:05
        assert self._scan([Sig("AMD", confidence=0.45)], seen) == ([], [])                     # 10:15, unchanged
        assert self._scan([Sig("AMD", confidence=0.80)], seen) == (["AMD:BUY@0.8"], [])        # 13:00: sent, tracked once
        assert self._scan([Sig("AMD", confidence=0.80)], seen) == ([], [])                     # and only once
        assert self._scan([Sig("AMD", confidence=0.30)], seen) == ([], [])

    def test_two_setups_on_one_stock_in_one_scan(self):
        seen = {"OLD:BUY"}
        send, track = self._scan([Sig("AMD", confidence=0.45), Sig("AMD", confidence=0.80)], seen)
        assert send == ["AMD:BUY@0.8"] and track == ["AMD:BUY@0.45", "AMD:BUY@0.8"]
        assert self._scan([Sig("AMD", confidence=0.45), Sig("AMD", confidence=0.80)], seen) == ([], [])

    def test_a_strong_signal_is_sent_once(self):
        seen = {"OLD:BUY"}
        assert self._scan([Sig("NVDA", confidence=0.9)], seen) == (["NVDA:BUY@0.9"], ["NVDA:BUY@0.9"])
        assert self._scan([Sig("NVDA", confidence=0.9)], seen) == ([], [])
