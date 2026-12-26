"""Telegram status messages: the morning check before the open and the
restart notice. On 2026-11-11 the server ran out of memory a dozen times and
was down for the last two hours of the session without anyone being told."""

import json
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from src.notifications import heartbeat as hb

ET = ZoneInfo("America/New_York")


def at(h, m=0, day=12):
    """2026-11-12 is a Thursday."""
    return datetime(2026, 11, day, h, m, tzinfo=ET)


class _Redis:
    def __init__(self):
        self.d = {}

    def get(self, k):
        return self.d.get(k)

    def set(self, k, v):
        self.d[k] = v


@pytest.fixture(autouse=True)
def wire(monkeypatch):
    redis = _Redis()
    sent = []
    monkeypatch.setattr(hb, "_redis", lambda: redis)
    monkeypatch.setattr(hb, "_telegram_ready", lambda: True)
    monkeypatch.setattr(hb, "_send", lambda text: sent.append(text) or True)
    monkeypatch.setattr(hb, "_trading_day", lambda day: True)
    monkeypatch.setattr(hb, "_state", {"last_alive_write": 0.0, "heartbeat_date": "",
                                       "next_try": 0.0, "restarts_today": 2})
    monkeypatch.setattr(hb, "_boot_checked", threading.Event())
    monkeypatch.setattr(hb.settings, "heartbeat_enabled", True)
    monkeypatch.setattr(hb.settings, "heartbeat_et", "09:25")
    monkeypatch.setattr(hb.settings, "restart_notice_enabled", True)
    monkeypatch.setattr(hb.settings, "keep_alive_start_et", "04:00")
    monkeypatch.setattr(hb.settings, "keep_alive_end_et", "16:15")
    monkeypatch.delenv("RENDER_GIT_COMMIT", raising=False)
    # Parts of the morning message, so no test reads the network.
    from src import heavy
    from src.data import freshness
    from src.notifications import dispatcher
    from src.trading import auto_trader
    monkeypatch.setattr(heavy, "rss_mb", lambda: 186.0)
    monkeypatch.setattr(heavy, "peak_mb", lambda: 257.0)
    monkeypatch.setattr(freshness, "data_delay", lambda now=None: {"session_active": False})
    monkeypatch.setattr(auto_trader, "status", lambda: {"mode": "running", "paper": True, "trades": []})
    monkeypatch.setattr(dispatcher, "load_config",
                        lambda: dispatcher.NotificationConfig(auto_alerts_enabled=True, min_confidence=0.55))
    return redis, sent


class TestMorningCheck:
    def test_sent_once_at_9_25_on_a_trading_day(self, wire):
        redis, sent = wire
        assert hb.heartbeat_tick(at(9, 24)) is None
        text = hb.heartbeat_tick(at(9, 25))
        assert text and len(sent) == 1
        assert hb.heartbeat_tick(at(9, 26)) is None and len(sent) == 1
        assert redis.d[hb.HEARTBEAT_KEY] == "2026-11-12"

    def test_a_restart_does_not_send_it_twice(self, wire, monkeypatch):
        redis, sent = wire
        hb.heartbeat_tick(at(9, 25))
        monkeypatch.setattr(hb, "_state", {"last_alive_write": 0.0, "heartbeat_date": "",
                                           "next_try": 0.0, "restarts_today": 3})
        assert hb.heartbeat_tick(at(9, 40)) is None and len(sent) == 1

    def test_message_says_what_matters(self, wire):
        text = hb.heartbeat_tick(at(9, 25))
        assert text.splitlines()[0].startswith("MSE morning check, Thu Nov 12 9:25am ET")
        assert "memory 186 of 512 MB (peak 257)" in text
        assert "Starts today: 2" in text
        assert "Auto-trader: running (paper), 0 trades so far" in text
        assert "Alerts: on, minimum confidence 55%" in text
        assert "late" not in text

    def test_delay_and_alerts_off_are_reported(self, wire, monkeypatch):
        from src.data import freshness
        from src.notifications import dispatcher
        monkeypatch.setattr(freshness, "data_delay",
                            lambda now=None: {"session_active": True, "delayed": True, "delay_minutes": 15})
        monkeypatch.setattr(dispatcher, "load_config",
                            lambda: dispatcher.NotificationConfig(auto_alerts_enabled=False))
        text = hb.heartbeat_tick(at(9, 30))
        assert "Prices: about 15 min behind" in text and "Alerts: OFF" in text

    def test_late_when_the_server_was_down_at_the_set_time(self, wire):
        text = hb.heartbeat_tick(at(10, 41))
        assert "(late: the server was not running earlier)" in text

    def test_one_broken_part_does_not_stop_the_message(self, wire, monkeypatch):
        from src.trading import auto_trader

        def boom():
            raise RuntimeError("broker down")

        monkeypatch.setattr(auto_trader, "status", boom)
        text = hb.heartbeat_tick(at(9, 25))
        assert "Auto-trader: unknown" in text and "memory 186" in text

    @pytest.mark.parametrize("when", [at(9, 25, day=14), at(9, 25, day=15)])   # Saturday, Sunday
    def test_not_on_weekends(self, wire, when):
        assert hb.heartbeat_tick(when) is None and wire[1] == []

    @pytest.mark.parametrize("when", [at(16, 0), at(19, 0), at(3, 0)])
    def test_not_after_the_close_or_before_the_set_time(self, wire, when):
        assert hb.heartbeat_tick(when) is None and wire[1] == []

    def test_market_holiday_is_skipped_and_not_asked_again(self, wire, monkeypatch):
        asked = []
        monkeypatch.setattr(hb, "_trading_day", lambda day: asked.append(day) or False)
        assert hb.heartbeat_tick(at(9, 25)) is None
        assert hb.heartbeat_tick(at(9, 30)) is None
        assert wire[1] == [] and len(asked) == 1

    def test_needs_telegram_and_the_switch(self, wire, monkeypatch):
        monkeypatch.setattr(hb, "_telegram_ready", lambda: False)
        assert hb.heartbeat_tick(at(9, 25)) is None
        monkeypatch.setattr(hb, "_telegram_ready", lambda: True)
        monkeypatch.setattr(hb.settings, "heartbeat_enabled", False)
        assert hb.heartbeat_tick(at(9, 25)) is None
        assert wire[1] == []
        monkeypatch.setattr(hb.settings, "heartbeat_enabled", True)
        assert hb.heartbeat_tick(at(9, 26))                 # not marked as sent while off

    def test_failed_send_is_retried_after_a_wait(self, wire, monkeypatch):
        attempts = []
        monkeypatch.setattr(hb, "_send", lambda text: attempts.append(text) and False)
        assert hb.heartbeat_tick(at(9, 25)) is None
        assert hb.heartbeat_tick(at(9, 26)) is None
        assert len(attempts) == 1                          # waiting before the next try
        monkeypatch.setattr(hb, "_state", {**hb._state, "next_try": time.time() - 1})
        monkeypatch.setattr(hb, "_send", lambda text: attempts.append(text) or True)
        assert hb.heartbeat_tick(at(9, 31)) and len(attempts) == 2

    @pytest.mark.parametrize("setting,before,on", [("09:00", (8, 59), (9, 0)), ("bad", (9, 24), (9, 25))])
    def test_time_setting_and_bad_values(self, wire, monkeypatch, setting, before, on):
        monkeypatch.setattr(hb.settings, "heartbeat_et", setting)
        assert hb.heartbeat_tick(at(*before)) is None
        assert hb.heartbeat_tick(at(*on))

    def test_never_raises(self, wire, monkeypatch):
        def boom(*a):
            raise RuntimeError("redis exploded")

        monkeypatch.setattr(hb, "_redis", boom)
        hb.heartbeat_tick(at(9, 25))                       # must not raise


class TestRestartNotice:
    def _boot(self, redis, **kw):
        redis.d[hb.BOOT_KEY] = json.dumps({"commit": "abc1234", "date": "2026-11-12",
                                           "restarts": 0, "last_notice": 0, **kw})

    def test_crash_while_running(self, wire, monkeypatch):
        redis, sent = wire
        monkeypatch.setenv("RENDER_GIT_COMMIT", "abc1234ffff")
        self._boot(redis)
        redis.d[hb.ALIVE_KEY] = str(int(at(10, 58).timestamp()))
        text = hb.restart_notice(at(11, 0))
        assert "restarted at 11:00am ET unexpectedly (Render's Events tab says why)" in text
        assert "out of memory" not in text                     # a cause it does not know
        assert text.endswith("1st start today. Alerts resume within about 5 minutes.") and sent == [text]
        assert json.loads(redis.d[hb.BOOT_KEY])["restarts"] == 1

    def test_deploy(self, wire, monkeypatch):
        redis, _ = wire
        monkeypatch.setenv("RENDER_GIT_COMMIT", "def5678aaaa")
        self._boot(redis)
        redis.d[hb.ALIVE_KEY] = str(int(at(10, 59).timestamp()))
        assert " ET after a deploy (commit def5678). " in hb.restart_notice(at(11, 0))
        assert json.loads(redis.d[hb.BOOT_KEY])["commit"] == "def5678"

    def test_wake_after_being_down(self, wire):
        redis, _ = wire
        redis.d[hb.ALIVE_KEY] = str(int(at(8, 24).timestamp()))
        text = hb.restart_notice(at(10, 18))
        assert "after being down since 8:24am ET" in text

    @pytest.mark.parametrize("seen,starts,told", [
        (at(16, 58, 11), at(4, 31), False),             # the start of every morning
        (at(22, 10, 11), at(4, 1), False),              # the app was looked at in the evening
        (at(3, 36), at(4, 31), False),                  # winter: the first call comes at 3:xx too, and it fell asleep again
        (at(16, 58, 11), at(5, 10), False),
        (at(16, 58, 11), at(5, 11), True),              # late: more than an hour was missed
        (at(16, 15, 11), at(4, 31), False),             # the window ends at 16:15 here, as set
        (at(16, 14, 11), at(4, 31), True),              # gone before the last window ended at 16:15
        (at(16, 58, 10), at(4, 31), True),              # down all of the day before
        (at(4, 0), at(4, 25), True),                    # awake this morning, and then down
        (at(16, 58, 13), at(4, 31, 16), False),         # over a weekend
        (at(11, 0, 15), at(4, 31, 16), False),          # looked at on the Sunday
        (at(16, 58, 12), at(4, 31, 16), True),          # down all of the Friday
    ])
    def test_the_start_that_begins_the_day_is_not_told(self, wire, seen, starts, told):
        redis, sent = wire
        redis.d[hb.ALIVE_KEY] = str(seen.timestamp())
        text = hb.restart_notice(starts)
        assert (text is not None, len(sent)) == (told, int(told))
        assert json.loads(redis.d[hb.BOOT_KEY])["restarts"] == 1                # counted either way
        redis.d[hb.ALIVE_KEY] = str(starts.timestamp() + 60)
        assert told or "unexpectedly" in hb.restart_notice(datetime.fromtimestamp(starts.timestamp() + 180, tz=ET))     # a crash right after it is

    @pytest.mark.parametrize("seen,starts,since", [
        (at(14, 2), at(20, 15), "2:02pm"),              # looked at in the evening
        (at(14, 2, 11), at(3, 20), "Nov 11, 2:02pm"),   # called in the night
        (at(16, 58, 11), at(20, 15), "Nov 11, 4:58pm"), # asleep the whole day
        (at(11, 0, 13), at(9, 0, 14), "Nov 13, 11:00am"),    # a Friday's, told on the Saturday
        (at(11, 0, 13), at(3, 20, 16), "Nov 13, 11:00am"),   # and on the Monday, before four
        (at(16, 9), at(16, 40), "4:09pm"),
        (at(16, 10), at(16, 40), None),                 # up until the window closed at 16:15, or as good as
        (at(16, 28), at(20, 15), None),                 # asleep when it may be
        (at(20, 30, 11), at(3, 20), None),
        (at(16, 28, 13), at(9, 0, 14), None),
        (at(9, 15, 14), at(22, 0, 15), None),           # a weekend
        (at(16, 28, 13), at(3, 20, 16), None),
    ])
    def test_an_outage_that_nobody_was_told_of_is_told_at_any_hour(self, wire, seen, starts, since):
        """The next start in the window would not know of it: this one is "last seen" by then."""
        redis, sent = wire
        redis.d[hb.ALIVE_KEY] = str(seen.timestamp())
        text = hb.restart_notice(starts)
        assert sent == ([text] if since else [])
        assert since is None or (f"after being down since {since} ET" in text and text.endswith("1st start today."))
        redis.d[hb.ALIVE_KEY] = str(starts.timestamp() + 900)
        again = hb.restart_notice(datetime.fromtimestamp(starts.timestamp() + 5400, tz=ET))
        assert again is None and len(sent) == int(since is not None)                                            # and once

    def test_a_deploy_that_begins_the_day_is_not_told_either(self, wire, monkeypatch):
        redis, sent = wire
        self._boot(redis)
        monkeypatch.setenv("RENDER_GIT_COMMIT", "def5678aaaa")
        redis.d[hb.ALIVE_KEY] = str(at(16, 58, 11).timestamp())
        assert hb.restart_notice(at(4, 31)) is None and sent == []
        assert json.loads(redis.d[hb.BOOT_KEY])["commit"] == "def5678"

    def test_a_deploy_that_ends_an_outage_says_since_when(self, wire, monkeypatch):
        """The start after it knows nothing of the outage, and "after a deploy" sounds as if all was well."""
        redis, sent = wire
        self._boot(redis)
        monkeypatch.setenv("RENDER_GIT_COMMIT", "def5678aaaa")
        redis.d[hb.ALIVE_KEY] = str(at(14, 2).timestamp())
        assert hb.restart_notice(at(20, 5)).endswith(" at 8:05pm ET after a deploy (commit def5678), down before it since 2:02pm ET. 1st start today.")
        self._boot(redis)
        del redis.d[hb.ALIVE_KEY]
        assert " ET after a deploy (commit def5678). " in hb.restart_notice(at(11, 0))                          # not known when it was last up

    def test_outside_the_awake_hours_it_is_counted_but_not_sent(self, wire):
        redis, sent = wire
        assert hb.restart_notice(at(20, 0)) is None
        assert sent == [] and json.loads(redis.d[hb.BOOT_KEY])["restarts"] == 1

    def test_a_crash_loop_sends_one_notice_per_half_hour(self, wire):
        redis, sent = wire
        assert hb.restart_notice(at(11, 0))
        assert hb.restart_notice(at(11, 10)) is None
        text = hb.restart_notice(at(11, 31))
        assert len(sent) == 2 and "3rd start today" in text

    def test_count_starts_over_each_day(self, wire):
        redis, _ = wire
        self._boot(redis, date="2026-11-11", restarts=12)
        assert "1st start today" in hb.restart_notice(at(9, 0))

    @pytest.mark.parametrize("junk", ["not json", "[]", "7"])
    def test_unreadable_history_is_treated_as_none(self, wire, junk):
        redis, _ = wire
        redis.d[hb.BOOT_KEY] = junk
        assert "1st start today" in hb.restart_notice(at(11, 0))

    def test_without_redis_it_still_says_it_restarted(self, wire, monkeypatch):
        monkeypatch.setattr(hb, "_redis", lambda: None)
        assert hb.restart_notice(at(11, 0)).startswith("MSE server restarted at 11:00am ET. 1st")

    def test_needs_telegram_and_the_switch(self, wire, monkeypatch):
        monkeypatch.setattr(hb.settings, "restart_notice_enabled", False)
        assert hb.restart_notice(at(11, 0)) is None
        monkeypatch.setattr(hb.settings, "restart_notice_enabled", True)
        monkeypatch.setattr(hb, "_telegram_ready", lambda: False)
        assert hb.restart_notice(at(11, 40)) is None
        assert wire[1] == []

    def test_unblocks_alive_marks_even_if_it_fails(self, wire, monkeypatch):
        monkeypatch.setattr(hb, "_ordinal", lambda n: 1 / 0)
        assert hb.restart_notice(at(11, 0)) is None
        assert hb._boot_checked.is_set()

    @pytest.mark.parametrize("n,want", [(1, "1st"), (2, "2nd"), (3, "3rd"), (4, "4th"), (11, "11th"),
                                        (12, "12th"), (13, "13th"), (21, "21st"), (22, "22nd"), (111, "111th")])
    def test_ordinals(self, n, want):
        assert hb._ordinal(n) == want


class TestAlive:
    def test_not_written_before_the_restart_check_read_the_old_value(self, wire):
        redis, _ = wire
        assert hb.mark_alive(1000.0) is False and hb.ALIVE_KEY not in redis.d
        hb._boot_checked.set()
        assert hb.mark_alive(1000.0) is True and redis.d[hb.ALIVE_KEY] == "1000"

    def test_written_at_most_every_two_minutes(self, wire):
        redis, _ = wire
        hb._boot_checked.set()
        assert hb.mark_alive(1000.0)
        assert hb.mark_alive(1000.0 + hb.ALIVE_EVERY - 1) is False
        assert hb.mark_alive(1000.0 + hb.ALIVE_EVERY)

    def test_stop_before_the_check_still_unblocks(self, wire):
        stop = threading.Event()
        stop.set()
        hb.run(stop)
        assert hb._boot_checked.is_set()


class TestWiring:
    def test_started_with_the_app(self):
        import inspect
        from src import main
        assert "heartbeat.run" in inspect.getsource(main.lifespan)

    def test_settings_are_declared(self):
        from config.settings import Settings
        f = Settings.model_fields
        assert f["heartbeat_enabled"].default is True
        assert f["heartbeat_et"].default == "09:25"
        assert f["restart_notice_enabled"].default is True
