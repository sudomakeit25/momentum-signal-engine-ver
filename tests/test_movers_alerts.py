"""The movers screen's alert step (main._movers_alerts) and the dispatcher's
confidence floor (dispatcher.dispatch_alerts), run for real.

These replace assertions on the intraday loop's source text. A cold review
showed that such assertions pass with the behaviour undone: with the split
by confidence removed from the loop, every test still passed.
"""

import pytest

import src.main as main
from src.notifications import alert_mute, alert_rules, dispatcher

FLOOR = 0.55


class Setup:
    def __init__(self, symbol, action="BUY", setup="higher_low", confidence=0.7):
        self.symbol, self.confidence = symbol, confidence
        self.action = type("A", (), {"value": action})()
        self.setup_type = type("S", (), {"value": setup})()

    def __repr__(self):
        return f"{self.symbol}:{self.action.value}:{self.setup_type.value}@{self.confidence}"


def names(setups):
    return [f"{s.symbol}:{s.action.value}" for s in setups]


class World:
    def __init__(self, monkeypatch):
        from src.scanner import chop
        self.sent, self.floors, self.labels, self.muted, self.skips = [], [], [], set(), []
        self.floor, self.dispatch_fails = FLOOR, False
        monkeypatch.setattr(main, "_min_confidence", lambda: self.floor)
        monkeypatch.setattr(main.settings, "alerts_skip_choppy", True)
        monkeypatch.setattr(chop, "log_skips", lambda rows: self.skips.extend(rows))
        monkeypatch.setattr(alert_mute, "split", self._mute)
        monkeypatch.setattr(alert_rules, "_redis", lambda: None)
        monkeypatch.setattr(alert_rules, "_recent", {})
        monkeypatch.setattr(alert_rules, "_loaded", False)
        monkeypatch.setattr(dispatcher, "dispatch_alerts", self._dispatch)

    def _mute(self, items, type_of):
        keep = [it for it in items if type_of(it) not in self.muted]
        return keep, [it for it in items if type_of(it) in self.muted]

    def _dispatch(self, signals, floor=None):
        if self.dispatch_fails:
            raise RuntimeError("telegram down")
        self.sent.append(names(signals))
        self.floors.append(floor)
        self.labels.append(dispatcher._header_suffix.get())
        return {"telegram": True, "webhook": False, "sms": False}


@pytest.fixture
def world(monkeypatch):
    return World(monkeypatch)


class TestMoversAlerts:
    def test_a_new_setup_is_sent_with_the_delay_label(self, world):
        got = main._movers_alerts([Setup("AMD"), Setup("NVDA", "SELL")], {}, False, " (15m delayed)")
        assert names(got) == ["AMD:BUY", "NVDA:SELL"]
        assert world.sent == [["AMD:BUY", "NVDA:SELL"]] and world.labels == [" (15m delayed)"]
        assert dispatcher._header_suffix.get() == ""                      # the label does not leak out

    def test_nothing_new_sends_nothing(self, world):
        assert main._movers_alerts([], {}, False) == [] and world.sent == []

    def test_a_setup_on_a_choppy_tape_is_not_sent_and_the_skip_is_logged(self, world):
        chop = {"AMD": {"score": 80, "choppy": True, "efficiency": 0.1}, "NVDA": {"score": 20, "choppy": False}}
        got = main._movers_alerts([Setup("AMD"), Setup("NVDA"), Setup("MU")], chop, False)
        assert names(got) == ["NVDA:BUY", "MU:BUY"]                       # MU has no reading: sent
        assert [(r["symbol"], r["setup"], r["direction"], r["where"]) for r in world.skips] == [
            ("AMD", "higher_low", "up", "alert")]

    def test_with_the_choppy_filter_off_it_is_sent(self, world, monkeypatch):
        monkeypatch.setattr(main.settings, "alerts_skip_choppy", False)
        got = main._movers_alerts([Setup("AMD")], {"AMD": {"score": 80, "choppy": True}}, False)
        assert names(got) == ["AMD:BUY"]

    def test_a_muted_kind_is_not_sent(self, world):
        world.muted = {("higher_low", "up")}
        got = main._movers_alerts([Setup("AMD"), Setup("NVDA", "SELL"), Setup("MU", setup="vwap_reclaim")], {}, False)
        assert names(got) == ["NVDA:SELL", "MU:BUY"]

    def test_only_v_alerts_sends_none_of_them(self, world):
        assert main._movers_alerts([Setup("AMD")], {}, True) == [] and world.sent == []

    def test_a_setup_under_the_minimum_confidence_is_not_sent(self, world):
        got = main._movers_alerts([Setup("AMD", confidence=0.5), Setup("NVDA", confidence=0.55)], {}, False)
        assert names(got) == ["NVDA:BUY"]                                 # exactly at the floor is sent

    def test_the_dispatcher_is_given_the_floor_the_step_used(self, world):
        """Read twice, the two could differ when the setting changed in
        between: the step let a 0.60 through, the dispatcher dropped it, and
        it was recorded as sent."""
        world.floor = 0.6
        main._movers_alerts([Setup("AMD", confidence=0.6)], {}, False)
        assert world.floors == [0.6]

    def test_an_opposite_alert_within_the_hour_is_held_back(self, world):
        main._movers_alerts([Setup("AMD", "BUY")], {}, False)
        assert main._movers_alerts([Setup("AMD", "SELL"), Setup("NVDA", "SELL")], {}, False) and \
            world.sent == [["AMD:BUY"], ["NVDA:SELL"]]

    @pytest.mark.parametrize("unsent", ["weak", "choppy", "muted", "only_v"])
    def test_a_setup_that_is_not_sent_holds_back_no_other_alert(self, world, unsent):
        """Dropped before the claim: an AMD BUY that never went out must not
        stop an AMD SELL for an hour."""
        buy = Setup("AMD", "BUY", confidence=0.5 if unsent == "weak" else 0.7)
        chop = {"AMD": {"score": 80, "choppy": True}} if unsent == "choppy" else {}
        if unsent == "muted":
            world.muted = {("higher_low", "up")}
        assert main._movers_alerts([buy], chop, unsent == "only_v") == []
        got = main._movers_alerts([Setup("AMD", "SELL", setup="vwap_rejection")], {}, False)
        assert names(got) == ["AMD:SELL"]

    def test_a_failed_send_does_not_raise(self, world):
        """The loop marks the setups seen after this step either way."""
        world.dispatch_fails = True
        assert names(main._movers_alerts([Setup("AMD")], {}, False)) == ["AMD:BUY"]


class TestTheLoopUsesIt:
    def test_the_loop_hands_its_new_setups_to_the_step_after_the_paper_trader(self):
        import inspect
        src = inspect.getsource(main._intraday_scan_loop)
        trader = src.index("auto_trader.handle_new_setups(")
        assert trader < src.index("_movers_alerts(new_setups, row_chop, v_only, delay_suffix)")
        assert src.index("**scorecard.from_signal(s)") < trader           # every setup is scored, sent or not
        assert "dispatch_alerts(" not in src                              # nothing sends them around the step


# ------------------------------------------------------------- the dispatcher

class Sig:
    def __init__(self, symbol, confidence):
        self.symbol, self.confidence = symbol, confidence


class TestTheDispatchersFloor:
    @pytest.fixture
    def sent(self, monkeypatch):
        got = []
        cfg = type("C", (), {"auto_alerts_enabled": True, "min_confidence": 0.55, "sms_to": "", "sms_consent": False,
                             "sms_method": "", "sms_carrier": "", "webhook_url": "", "webhook_platform": ""})()
        monkeypatch.setattr(dispatcher, "load_config", lambda *a, **k: cfg)
        monkeypatch.setattr(dispatcher, "_format_telegram_signals", lambda signals: [s.symbol for s in signals])
        monkeypatch.setattr(dispatcher, "_send_telegram", lambda kind, body: got.append(body) or True)
        from src.data import redis_store
        monkeypatch.setattr(redis_store, "get_push_tokens", lambda: {})
        return got, cfg

    def test_without_a_floor_the_setting_is_used(self, sent):
        got, _ = sent
        dispatcher.dispatch_alerts([Sig("A", 0.5), Sig("B", 0.55), Sig("C", 0.9)])
        assert got == [["B", "C"]]

    def test_the_callers_floor_replaces_the_setting(self, sent):
        """The setting was raised to 0.8 after the caller read 0.55: what the
        caller let through is still sent."""
        got, cfg = sent
        cfg.min_confidence = 0.8
        dispatcher.dispatch_alerts([Sig("A", 0.5), Sig("B", 0.6)], 0.55)
        assert got == [["B"]]

    def test_a_higher_floor_from_the_caller_is_used_too(self, sent):
        got, _ = sent
        assert dispatcher.dispatch_alerts([Sig("A", 0.6)], 0.8)["telegram"] is False and got == []

    def test_a_floor_of_zero_is_a_floor(self, sent):
        got, _ = sent
        dispatcher.dispatch_alerts([Sig("A", 0.1)], 0.0)
        assert got == [["A"]]
