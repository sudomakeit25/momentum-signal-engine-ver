"""A failed Redis read is not "nothing stored".

Readers answered a failed read (a timeout, an error) with an empty list or
the defaults, which is fine for showing a page. But code that then changed
the value and wrote it back replaced the stored data with almost nothing:

* a delete during one failed read emptied the journal; a registration left
  one user; a new push token removed the others;
* the scan loops took an unreadable sent-list for "nothing sent today",
  saved an empty one over it, and sent the day's alerts again;
* the notification settings read as the defaults (alerts off), so every alert
  during a Redis hiccup was skipped and still marked as sent, and a save from
  the page dropped the phone number;
* after a restart, one failed first read of the Scorecard and the next write
  replaced its whole history with the newest alert.
"""

import json

import pytest

from src.data import redis_store
from src.data.redis_store import ReadFailed


class FlakyRedis:
    """An in-memory Redis whose reads and writes can be made to fail."""

    def __init__(self, data=None):
        self.data = dict(data or {})
        self.fail_get = self.fail_set = False
        self.fail_next_gets = 0
        self.gets, self.sets = [], []

    def get(self, key):
        self.gets.append(key)
        if self.fail_get or self.fail_next_gets > 0:
            self.fail_next_gets -= 1
            raise TimeoutError("read timed out")
        return self.data.get(key)

    def set(self, key, value, **kwargs):
        if self.fail_set:
            raise TimeoutError("write timed out")
        if kwargs.get("nx") and key in self.data:
            return False
        self.sets.append(key)
        self.data[key] = value
        return True


@pytest.fixture
def redis(monkeypatch):
    r = FlakyRedis()
    monkeypatch.setattr(redis_store, "_get_redis", lambda: r)
    return r


# ------------------------------------------------------------------ the strict reader

class TestReadForUpdate:
    def test_nothing_stored_is_the_default(self, redis):
        assert redis_store._read_for_update(redis, "k", []) == []
        redis.data["k"] = ""
        assert redis_store._read_for_update(redis, "k", {}) == {}

    def test_stored_json_and_an_already_decoded_value(self, redis):
        redis.data["k"] = '[{"id": 1}]'
        assert redis_store._read_for_update(redis, "k", []) == [{"id": 1}]
        redis.data["k"] = {"a": 1}
        assert redis_store._read_for_update(redis, "k", {}) == {"a": 1}

    def test_a_failed_read_raises(self, redis):
        redis.fail_get = True
        with pytest.raises(ReadFailed):
            redis_store._read_for_update(redis, "k", [])

    @pytest.mark.parametrize("stored, default", [("{not json", []), ('{"a": 1}', []), ("[1, 2]", {}), ("5", []), ('"text"', {})])
    def test_a_value_of_the_wrong_kind_raises(self, redis, stored, default):
        """Never written over: it may be all there is."""
        redis.data["k"] = stored
        with pytest.raises(ReadFailed):
            redis_store._read_for_update(redis, "k", default)

    @pytest.mark.parametrize("stored, default", [("{not json", []), ('{"a": 1}', []), ("[1, 2]", {}), ("5", []), ('"text"', {})])
    def test_with_heal_such_a_value_reads_as_the_default_and_is_logged(self, redis, mse_logs, stored, default):
        """For data the server makes for itself: it will not decode next time
        either, so refusing it would stop its writer for good."""
        redis.data["k"] = stored
        assert redis_store._read_for_update(redis, "k", default, heal=True) == default
        assert any("cannot be decoded" in r.getMessage() and r.levelname == "ERROR" for r in mse_logs.records)

    def test_heal_does_not_forgive_a_failed_read(self, redis):
        redis.data["k"] = "[1]"
        redis.fail_get = True
        with pytest.raises(ReadFailed):
            redis_store._read_for_update(redis, "k", [], heal=True)

    def test_heal_changes_nothing_for_a_good_value(self, redis, mse_logs):
        redis.data["k"] = '[{"id": 1}]'
        assert redis_store._read_for_update(redis, "k", [], heal=True) == [{"id": 1}]
        assert not mse_logs.records

    def test_only_server_made_data_heals(self):
        """What people entered is refused, never started again: the journal,
        the accounts, the watchlist, each user's lists, the order plans."""
        import inspect
        from src.auth import users
        from src.trading import order_tools
        for fn in (redis_store.save_trade, redis_store.update_trade, redis_store.delete_trade,
                   redis_store.watchlist_for_update, redis_store.user_list_for_update,
                   users._users_for_update, order_tools._for_update):
            assert "heal" not in inspect.getsource(fn), fn.__name__


# ----------------------------------------------------------------------------- journal

THREE = json.dumps([{"id": "t1", "symbol": "NVDA"}, {"id": "t2", "symbol": "AMD"}, {"id": "t3", "symbol": "MU"}])


class TestJournal:
    def test_a_delete_during_a_failed_read_deletes_nothing(self, redis):
        """It used to answer "deleted" and leave an empty journal."""
        redis.data[redis_store._TRADES_KEY] = THREE
        redis.fail_next_gets = 1
        assert redis_store.delete_trade("t_does_not_exist") is False
        assert redis.data[redis_store._TRADES_KEY] == THREE and redis.sets == []

    def test_an_update_during_a_failed_read_changes_nothing(self, redis):
        redis.data[redis_store._TRADES_KEY] = THREE
        redis.fail_next_gets = 1
        assert redis_store.update_trade("t2", {"status": "closed"}) is False
        assert redis.data[redis_store._TRADES_KEY] == THREE

    def test_a_new_trade_during_a_failed_read_is_refused(self, redis):
        redis.data[redis_store._TRADES_KEY] = THREE
        redis.fail_next_gets = 1
        assert redis_store.save_trade({"symbol": "TSLA"}) is False
        assert redis.data[redis_store._TRADES_KEY] == THREE

    def test_with_a_working_store_they_all_work(self, redis):
        redis.data[redis_store._TRADES_KEY] = THREE
        assert redis_store.delete_trade("t1") is True
        assert redis_store.update_trade("t2", {"status": "closed"}) is True
        assert redis_store.save_trade({"symbol": "TSLA"}) is True
        trades = redis_store.get_trades()
        assert [t["symbol"] for t in trades] == ["AMD", "MU", "TSLA"] and trades[0]["status"] == "closed"

    def test_a_journal_that_is_not_a_list_is_not_written_over(self, redis):
        redis.data[redis_store._TRADES_KEY] = '{"oops": true}'
        assert redis_store.save_trade({"symbol": "TSLA"}) is False
        assert redis_store.delete_trade("t1") is False
        assert redis.data[redis_store._TRADES_KEY] == '{"oops": true}'

    def test_the_endpoint_says_error(self, redis):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from src.api.routes import router
        app = FastAPI()
        app.include_router(router)
        redis.data[redis_store._TRADES_KEY] = THREE
        api = TestClient(app)
        redis.fail_next_gets = 1
        assert api.delete("/journal/trades/t1").status_code == 503
        assert redis.data[redis_store._TRADES_KEY] == THREE

    def test_a_change_that_was_not_stored_is_a_503_not_a_200(self, redis):
        """These answered 200 with {"status": "error"}, and the web and phone
        pages clear their form on any 200: the trade vanished without a word."""
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from src.api.routes import router
        app = FastAPI()
        app.include_router(router)
        api = TestClient(app)
        redis.data[redis_store._TRADES_KEY] = THREE
        new = {"symbol": "TSLA", "shares": "5", "entry_price": "400"}
        redis.fail_next_gets = 1
        assert api.post("/journal/trades", params=new).status_code == 503
        redis.fail_set = True
        assert api.post("/journal/trades", params=new).status_code == 503
        assert api.post("/journal/trades/t1/close", params={"exit_price": "10"}).status_code == 503
        assert api.delete("/journal/trades/t1").status_code == 503
        assert redis.data[redis_store._TRADES_KEY] == THREE
        redis.fail_set = False
        assert api.post("/journal/trades", params=new).json() == {"status": "saved"}
        assert api.delete("/journal/trades/t1").json() == {"status": "deleted"}


# -------------------------------------------------------------------------- push tokens

class TestPushTokens:
    TOKENS = json.dumps({"ExponentPushToken[owner-phone-0000000000]": {"platform": "ios"}, "ExponentPushToken[tablet-000000000000000]": {"platform": "ios"}})

    def test_registering_during_a_failed_read_keeps_the_others(self, redis):
        """It used to leave only the new token."""
        redis.data[redis_store._PUSH_TOKENS_KEY] = self.TOKENS
        redis.fail_next_gets = 1
        assert redis_store.add_push_token("ExponentPushToken[new-phone-000000000000]", "ios") is False
        assert redis.data[redis_store._PUSH_TOKENS_KEY] == self.TOKENS

    def test_removing_during_a_failed_read_changes_nothing(self, redis):
        redis.data[redis_store._PUSH_TOKENS_KEY] = self.TOKENS
        redis.fail_next_gets = 1
        assert redis_store.remove_push_token("ExponentPushToken[owner-phone-0000000000]") is False
        assert redis.data[redis_store._PUSH_TOKENS_KEY] == self.TOKENS

    def test_with_a_working_store(self, redis):
        redis.data[redis_store._PUSH_TOKENS_KEY] = self.TOKENS
        assert redis_store.add_push_token("ExponentPushToken[new-phone-000000000000]", "android") is True
        assert redis_store.remove_push_token("ExponentPushToken[tablet-000000000000000]") is True
        assert sorted(redis_store.get_push_tokens()) == ["ExponentPushToken[new-phone-000000000000]", "ExponentPushToken[owner-phone-0000000000]"]

    @pytest.mark.parametrize("stored", ["{not json", '["a"]', "5"])
    def test_a_stored_map_that_cannot_be_decoded_is_started_again(self, redis, stored):
        """Refused, no phone could ever register again. Devices register at
        each launch, so starting again loses nothing that does not come back."""
        redis.data[redis_store._PUSH_TOKENS_KEY] = stored
        assert redis_store.add_push_token("ExponentPushToken[new-phone-000000000000]", "ios") is True
        assert list(redis_store.get_push_tokens()) == ["ExponentPushToken[new-phone-000000000000]"]

    def test_showing_the_tokens_still_answers_empty_on_a_failed_read(self, redis):
        redis.data[redis_store._PUSH_TOKENS_KEY] = self.TOKENS
        redis.fail_get = True
        assert redis_store.get_push_tokens() == {}


# -------------------------------------------------------------------------------- users

class TestUsers:
    @pytest.fixture
    def users(self, redis, monkeypatch):
        from src.auth import users as mod
        monkeypatch.setattr(mod, "_get_redis", lambda: redis)
        for n in range(4):
            assert "error" not in mod.register(f"user{n}@example.com", "secret1")
        return mod

    def test_registering_during_a_failed_read_keeps_every_account(self, users, redis):
        """Four accounts, one registration during a timeout: one was left."""
        before = redis.data[users._USERS_KEY]
        redis.fail_next_gets = 1
        got = users.register("new@example.com", "secret1")
        assert got == {"error": users.STORE_DOWN}
        assert redis.data[users._USERS_KEY] == before
        assert "token" in users.login("user0@example.com", "secret1")

    def test_registering_works_again_afterwards(self, users, redis):
        redis.fail_next_gets = 1
        users.register("new@example.com", "secret1")
        assert "error" not in users.register("new@example.com", "secret1")
        assert len(json.loads(redis.data[users._USERS_KEY])) == 5

    def _api(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from src.api.routes import router
        app = FastAPI()
        app.include_router(router)
        return TestClient(app)

    def test_a_password_change_during_a_failed_read_is_a_503_and_keeps_every_account(self, users, redis):
        token = users.login("user1@example.com", "secret1")["token"]
        before = redis.data[users._USERS_KEY]
        redis.fail_next_gets = 1
        r = self._api().post("/auth/change-password", json={"current_password": "secret1", "new_password": "another1"},
                             headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 503 and redis.data[users._USERS_KEY] == before

    def test_a_name_change_during_a_failed_read_is_a_503_and_keeps_every_account(self, users, redis):
        token = users.login("user1@example.com", "secret1")["token"]
        before = redis.data[users._USERS_KEY]
        redis.fail_next_gets = 1
        r = self._api().post("/auth/update-name", json={"name": "New Name"}, headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 503 and redis.data[users._USERS_KEY] == before

    def test_a_change_that_cannot_be_saved_says_so(self, users, redis):
        token = users.login("user1@example.com", "secret1")["token"]
        redis.fail_set = True
        api = self._api()
        r = api.post("/auth/update-name", json={"name": "New Name"}, headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 503
        r = api.post("/auth/change-password", json={"current_password": "secret1", "new_password": "another1"},
                     headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 503

    def test_both_work_with_a_working_store(self, users, redis):
        token = users.login("user1@example.com", "secret1")["token"]
        api = self._api()
        assert api.post("/auth/update-name", json={"name": "New Name"}, headers={"Authorization": f"Bearer {token}"}).json() == \
            {"status": "ok", "name": "New Name"}
        r = api.post("/auth/change-password", json={"current_password": "secret1", "new_password": "another1"},
                     headers={"Authorization": f"Bearer {token}"})
        assert r.json()["status"] == "ok" and "token" in users.login("user1@example.com", "another1")
        assert len(json.loads(redis.data[users._USERS_KEY])) == 4


# -------------------------------------------------------------------------- order tools

class TestOrderTools:
    @pytest.fixture
    def tools(self, redis, monkeypatch):
        from src.trading import order_tools
        monkeypatch.setattr(order_tools, "_get_redis", lambda: redis)
        return order_tools

    def test_adding_during_a_failed_read_keeps_the_list(self, tools, redis):
        tools.add_dca_schedule("SPY", 100.0)
        tools.add_dca_schedule("QQQ", 50.0)
        tools.add_trailing_stop("NVDA", 5.0, 140.0)
        dca, stops = redis.data[tools._DCA_KEY], redis.data[tools._TRAILING_KEY]
        redis.fail_next_gets = 1
        with pytest.raises(ReadFailed):
            tools.add_dca_schedule("IWM", 25.0)
        redis.fail_next_gets = 1
        with pytest.raises(ReadFailed):
            tools.add_trailing_stop("AMD", 5.0, 100.0)
        assert redis.data[tools._DCA_KEY] == dca and redis.data[tools._TRAILING_KEY] == stops

    def test_removing_during_a_failed_read_keeps_the_list(self, tools, redis):
        first = tools.add_dca_schedule("SPY", 100.0)
        before = redis.data[tools._DCA_KEY]
        redis.fail_next_gets = 1
        assert tools.remove_dca_schedule(first["id"]) is False
        assert redis.data[tools._DCA_KEY] == before
        assert tools.remove_dca_schedule(first["id"]) is True and tools.get_dca_schedules() == []

    def test_the_endpoints_answer_503(self, tools, redis):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from src.api.routes import router
        app = FastAPI()
        app.include_router(router)
        api = TestClient(app)
        assert api.post("/trading/dca", params={"symbol": "SPY", "amount": "100"}).status_code == 200
        before = redis.data[tools._DCA_KEY]
        redis.fail_next_gets = 1
        assert api.post("/trading/dca", params={"symbol": "QQQ", "amount": "50"}).status_code == 503
        redis.fail_next_gets = 1
        assert api.post("/trading/trailing-stop", params={"symbol": "QQQ", "trail_pct": "5", "entry_price": "10"}).status_code == 503
        assert redis.data[tools._DCA_KEY] == before


# ------------------------------------------------------------------------ the sent-lists

class TestSentLists:
    LOADERS = [(redis_store.load_seen_signals, redis_store._SEEN_SIGNALS_KEY, redis_store._SEEN_SIGNALS_DATE_KEY),
               (redis_store.load_intraday_seen, redis_store._INTRADAY_SEEN_KEY, redis_store._INTRADAY_SEEN_DATE_KEY)]

    @pytest.mark.parametrize("load, key, date_key", LOADERS)
    def test_a_failed_read_is_none_not_an_empty_day(self, redis, load, key, date_key):
        redis.data[key], redis.data[date_key] = '["AMD:BUY", "WS:NVDA"]', "2026-12-23"
        assert load() == ({"AMD:BUY", "WS:NVDA"}, "2026-12-23")
        redis.fail_get = True
        assert load() is None

    @pytest.mark.parametrize("load, key, date_key", LOADERS)
    def test_nothing_stored_and_no_redis_are_empty_not_none(self, redis, monkeypatch, load, key, date_key):
        assert load() == (set(), "")
        redis.data[date_key] = "2026-12-23"
        assert load() == (set(), "2026-12-23")
        monkeypatch.setattr(redis_store, "_get_redis", lambda: None)
        assert load() == (set(), "")

    @pytest.mark.parametrize("stored", ["{not json", '{"a": 1}', "5", '"text"'])
    @pytest.mark.parametrize("load, key, date_key", LOADERS)
    def test_a_stored_list_that_cannot_be_decoded_reads_as_empty_not_as_failed(self, redis, mse_logs, load, key, date_key, stored):
        """It will not decode next time either. Read as failed, the loop
        would wait for it for good; read as empty, the loop goes on and
        writes a good list over it."""
        redis.data[key], redis.data[date_key] = stored, "2026-12-23"
        assert load() == (set(), "2026-12-23")
        assert any("cannot be decoded" in r.getMessage() for r in mse_logs.records)

    def test_seen_record(self, redis):
        import src.main as main
        redis.data[redis_store._INTRADAY_SEEN_KEY] = '["AMD:v_reversal"]'
        redis.data[redis_store._INTRADAY_SEEN_DATE_KEY] = "2026-12-23"
        assert main._seen_record(redis_store.load_intraday_seen) == (True, {"AMD:v_reversal"}, "2026-12-23")
        redis.fail_get = True
        assert main._seen_record(redis_store.load_intraday_seen) == (False, set(), "")
        assert main._seen_record(lambda: (_ for _ in ()).throw(RuntimeError("boom"))) == (False, set(), "")
        assert main._seen_record(lambda: (set(), "")) == (True, set(), "")

    # The loops' use of it is run for real in tests/test_daily_alerts.py.


class _Sig:
    def __init__(self, symbol, action="BUY"):
        self.symbol = symbol
        self.action = type("A", (), {"value": action})()


class TestNewDailySignals:
    def _keys(self, signals):
        return [f"{s.symbol}:{s.action.value}" for s in signals]

    def test_the_ones_the_record_does_not_hold(self):
        import src.main as main
        live = [_Sig("AMD"), _Sig("NVDA"), _Sig("MU", "SELL"), _Sig("AMD", "SELL")]
        got = main._new_daily_signals(live, {"AMD:BUY", "MU:SELL", "OLD:BUY"})
        assert self._keys(got) == ["NVDA:BUY", "AMD:SELL"]

    def test_an_unreadable_record_means_none(self):
        import src.main as main
        assert main._new_daily_signals([_Sig("AMD"), _Sig("NVDA")], {"AMD:BUY"}, known=False) == []
        assert main._new_daily_signals([_Sig("AMD")], set(), known=False) == []

    def test_no_record_at_all_means_none(self):
        """A first start records every live signal without sending it."""
        import src.main as main
        assert main._new_daily_signals([_Sig("AMD"), _Sig("NVDA")], set()) == []

    def test_everything_already_recorded_and_nothing_live(self):
        import src.main as main
        assert main._new_daily_signals([_Sig("AMD")], {"AMD:BUY"}) == []
        assert main._new_daily_signals([], {"AMD:BUY"}) == []

    def test_a_late_first_start_sends_what_is_new_since_the_last_record(self):
        """The server slept through the morning: yesterday's record against
        today's signals. They used to be recorded as seen, unsent."""
        import src.main as main
        yesterday = {"AMD:BUY", "NVDA:BUY"}
        today = [_Sig("AMD"), _Sig("TSLA"), _Sig("NVDA", "SELL")]
        assert self._keys(main._new_daily_signals(today, yesterday)) == ["TSLA:BUY", "NVDA:SELL"]

    # The first scan of a new day is run for real in tests/test_daily_alerts.py
    # (TestTheFirstScanOfADay).


# ------------------------------------------------------------------ notification settings

class TestNotificationSettings:
    SAVED = {"webhook_url": "https://hooks.example/abc", "webhook_platform": "discord", "sms_to": "+15551234507",
             "sms_method": "email_gateway", "sms_carrier": "tmobile", "sms_consent": True,
             "sms_consent_timestamp": "2026-04-05T01:32:31+00:00", "auto_alerts_enabled": True,
             "min_confidence": 0.55, "v_only": True}

    @pytest.fixture
    def d(self, redis, monkeypatch):
        from src.notifications import dispatcher
        monkeypatch.setattr(dispatcher, "_get_redis", lambda: redis)
        redis.data[dispatcher._REDIS_KEY] = json.dumps(self.SAVED)
        return dispatcher

    def test_a_failed_read_uses_the_settings_last_read(self, d, redis):
        """Not the defaults: with alerts off every alert was skipped and marked sent."""
        assert d.load_config().auto_alerts_enabled is True
        redis.fail_get = True
        got = d.load_config()
        assert got.to_dict() == self.SAVED
        assert got.auto_alerts_enabled is True and got.v_only is True and got.min_confidence == 0.55

    def test_only_v_stays_on_through_a_failed_read(self, d, redis, monkeypatch):
        import src.main as main
        assert main._v_only() is True
        redis.fail_get = True
        assert main._v_only() is True

    def test_the_copy_handed_out_cannot_change_the_remembered_one(self, d, redis):
        d.load_config()
        redis.fail_get = True
        d.load_config().auto_alerts_enabled = False
        assert d.load_config().auto_alerts_enabled is True

    def test_before_any_good_read_there_is_nothing_to_fall_back_on(self, d, redis):
        redis.fail_get = True
        assert d.load_config().auto_alerts_enabled is False              # the defaults, as before
        with pytest.raises(d.ConfigUnavailable):
            d.load_config(strict=True)

    def test_nothing_stored_is_the_defaults_and_not_an_error(self, d, redis):
        del redis.data[d._REDIS_KEY]
        assert d.load_config(strict=True).auto_alerts_enabled is False

    def test_a_newer_stored_value_replaces_the_remembered_one(self, d, redis):
        d.load_config()
        redis.data[d._REDIS_KEY] = json.dumps({**self.SAVED, "min_confidence": 0.7})
        assert d.load_config().min_confidence == 0.7
        redis.fail_get = True
        assert d.load_config().min_confidence == 0.7

    def test_a_save_that_redis_did_not_take_says_so(self, d, redis):
        """The endpoint answered "saved" and the next read undid the change."""
        redis.fail_set = True
        assert d.save_config(d.NotificationConfig(auto_alerts_enabled=False)) is False
        assert not d._CONFIG_PATH.exists()                               # nor a disk copy that disagrees
        redis.fail_set = False
        assert d.load_config().auto_alerts_enabled is True               # the stored settings stand

    def test_a_save_is_what_later_failed_reads_use(self, d, redis):
        assert d.save_config(d.NotificationConfig(auto_alerts_enabled=True, min_confidence=0.9)) is True
        d._CONFIG_PATH.unlink()                    # the host loses the disk copy; memory must not depend on it
        redis.fail_get = True
        assert d.load_config().min_confidence == 0.9

    def test_without_redis_the_disk_copy_is_the_store(self, monkeypatch):
        from src.notifications import dispatcher
        monkeypatch.setattr(dispatcher, "_get_redis", lambda: None)
        assert dispatcher.save_config(dispatcher.NotificationConfig(min_confidence=0.8)) is True
        assert dispatcher.load_config(strict=True).min_confidence == 0.8

    def test_an_alert_still_goes_out_while_the_settings_cannot_be_read(self, d, redis, monkeypatch):
        """End to end through the dispatcher: an earlier cycle read the
        settings, Redis then fails, and the pattern alert still reaches
        Telegram. It used to be skipped as "alerts disabled"."""
        from datetime import datetime, timezone
        import src.data.redis_store as rs
        from src.notifications import telegram
        from src.scanner.intraday_patterns import IntradayPattern
        posts = []

        class Ok:
            status_code = 200
            text = ""

            def json(self):
                return {"ok": True}

        monkeypatch.setattr(telegram.settings, "telegram_bot_token", "123:abc")
        monkeypatch.setattr(telegram.settings, "telegram_chat_id", "42")
        monkeypatch.setattr(telegram.requests, "post", lambda url, json=None, timeout=None, **kw: posts.append(json) or Ok())
        monkeypatch.setattr(telegram.time, "sleep", lambda s: None)
        for name in ("send_email_sms", "send_sms", "_send_text_sms", "send_webhook"):
            monkeypatch.setattr(d, name, lambda *a, **k: False)
        seen = {}
        monkeypatch.setattr(d, "_recent_sms_fingerprints", lambda: dict(seen))
        monkeypatch.setattr(d, "_record_sms_fingerprint", lambda fp: seen.__setitem__(fp, "now"))
        monkeypatch.setattr(rs, "get_push_tokens", lambda: {})
        monkeypatch.setattr(rs, "log_alert", lambda *a, **k: None)

        def pattern(sym):
            return IntradayPattern(symbol=sym, pattern_type="v_reversal", action="BUY", trigger_price=250.5,
                                   extreme_price=248.0, move_pct=1.2, recovery_pct=0.8, volume_confirmed=True,
                                   detected_at=datetime(2026, 12, 23, 15, 0, tzinfo=timezone.utc))

        assert d.load_config().auto_alerts_enabled is True                # an earlier cycle
        redis.fail_get = True
        result = d.dispatch_intraday_patterns([pattern("AMD")])
        assert result["telegram"] is True and len(posts) == 1 and "AMD" in posts[0]["text"]
        # the control: had the settings never been read, the same alert is skipped
        monkeypatch.setattr(d, "_last_config", None)
        result = d.dispatch_intraday_patterns([pattern("NVDA")])
        assert not result.get("telegram") and len(posts) == 1


class TestSettingsEndpoints:
    KEY = "k" * 24

    @pytest.fixture
    def api(self, redis, monkeypatch):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from config.settings import settings
        from src.api.routes import router
        from src.notifications import dispatcher
        monkeypatch.setattr(dispatcher, "_get_redis", lambda: redis)
        monkeypatch.setattr(settings, "settings_key", self.KEY)
        redis.data[dispatcher._REDIS_KEY] = json.dumps(TestNotificationSettings.SAVED)
        app = FastAPI()
        app.include_router(router)
        return TestClient(app), dispatcher

    def test_settings_that_cannot_be_read_are_a_503_not_the_defaults(self, api, redis):
        client, _ = api
        redis.fail_get = True
        r = client.get("/notifications/config")
        assert r.status_code == 503 and "could not be read" in r.json()["detail"]

    def test_once_read_they_are_shown_through_a_failed_read(self, api, redis):
        client, _ = api
        assert client.get("/notifications/config").json()["auto_alerts_enabled"] is True
        redis.fail_get = True
        r = client.get("/notifications/config")
        assert r.status_code == 200 and r.json()["min_confidence"] == 0.55

    def test_a_save_while_they_cannot_be_read_changes_nothing(self, api, redis):
        """The page sends the phone number partly hidden; the saved one is
        kept from the stored settings. With those unreadable it was lost."""
        client, d = api
        redis.fail_get = True
        r = client.post("/notifications/config", params={"sms_to": "•••••••07", "auto_alerts_enabled": "true"},
                        headers={"X-Settings-Key": self.KEY})
        assert r.status_code == 503
        assert json.loads(redis.data[d._REDIS_KEY]) == TestNotificationSettings.SAVED

    def test_a_save_keeps_the_hidden_phone_number(self, api, redis):
        client, d = api
        r = client.post("/notifications/config",
                        params={"sms_to": "•••••••07", "webhook_url": "https://hooks.example/…", "sms_consent": "true",
                                "auto_alerts_enabled": "true", "min_confidence": "0.7"},
                        headers={"X-Settings-Key": self.KEY})
        assert r.status_code == 200 and r.json()["status"] == "saved"
        stored = json.loads(redis.data[d._REDIS_KEY])
        assert stored["sms_to"] == "+15551234507" and stored["webhook_url"] == "https://hooks.example/abc"
        assert stored["min_confidence"] == 0.7 and stored["v_only"] is True

    def test_a_save_redis_did_not_take_is_a_503(self, api, redis):
        client, d = api
        redis.fail_set = True
        r = client.post("/notifications/config", params={"auto_alerts_enabled": "false"}, headers={"X-Settings-Key": self.KEY})
        assert r.status_code == 503 and "could not be saved" in r.json()["detail"]
        assert json.loads(redis.data[d._REDIS_KEY])["auto_alerts_enabled"] is True


# --------------------------------------------------------------------------- alert rules

class TestAlertRulesRecord:
    @pytest.fixture
    def ar(self, redis, monkeypatch):
        from src.notifications import alert_rules
        monkeypatch.setattr(alert_rules, "_redis", lambda: redis)
        monkeypatch.setattr(alert_rules, "_recent", {})
        monkeypatch.setattr(alert_rules, "_loaded", False)
        return alert_rules

    def _item(self, symbol, direction):
        return type("P", (), {"symbol": symbol, "direction": direction})()

    def test_a_failed_first_read_is_asked_again_and_not_written_over(self, ar, redis):
        """It used to be given up for the life of the process, and the next
        claim wrote its own short record over the stored hour."""
        import time
        now = time.time()
        stored = {"AMD": [["down", now - 600]], "MU": [["up", now - 300]]}
        redis.data[ar.RECENT_KEY] = json.dumps(stored)
        redis.fail_next_gets = 1
        ar._load()
        assert ar._loaded is False
        ar._recent["TSLA"] = [["up", now]]                                # claimed while it could not be read
        ar._save()
        assert json.loads(redis.data[ar.RECENT_KEY]) == stored            # untouched
        ar._load()                                                        # the next call reads it
        assert ar._loaded is True
        assert set(ar._recent) == {"AMD", "MU", "TSLA"} and ar._recent["AMD"] == [["down", now - 600]]
        ar._save()
        assert set(json.loads(redis.data[ar.RECENT_KEY])) == {"AMD", "MU", "TSLA"}

    def test_a_stored_mark_is_not_doubled_when_memory_has_it(self, ar, redis):
        import time
        now = time.time()
        redis.data[ar.RECENT_KEY] = json.dumps({"AMD": [["down", now - 600]]})
        ar._recent["AMD"] = [["down", now - 600], ["up", now]]
        ar._load()
        assert ar._recent["AMD"] == [["down", now - 600], ["up", now]]

    @pytest.mark.parametrize("stored", ["{not json", "[1, 2", "nonsense"])
    def test_a_stored_record_that_cannot_be_decoded_is_started_again(self, ar, redis, mse_logs, stored):
        """It was asked for again at every call and never read, so nothing
        was saved either: every restart forgot the last hour's alerts."""
        import time
        redis.data[ar.RECENT_KEY] = stored
        ar._load()
        assert ar._loaded is True and ar._recent == {}
        assert any("cannot be decoded" in r.getMessage() for r in mse_logs.records)
        ar._recent["TSLA"] = [["up", time.time()]]
        ar._save()
        assert set(json.loads(redis.data[ar.RECENT_KEY])) == {"TSLA"}

    @pytest.mark.parametrize("stored", ['["a"]', "5", '{"AMD": "x", "MU": [["up", "soon"]], "TSLA": [["sideways", 1]]}'])
    def test_a_stored_record_of_the_wrong_shape_counts_as_read_and_empty(self, ar, redis, stored):
        redis.data[ar.RECENT_KEY] = stored
        ar._load()
        assert ar._loaded is True and ar._recent == {}

    def test_no_redis_counts_as_read(self, ar, monkeypatch):
        monkeypatch.setattr(ar, "_redis", lambda: None)
        ar._load()
        assert ar._loaded is True

    def test_a_good_read_is_done_once(self, ar, redis):
        redis.data[ar.RECENT_KEY] = json.dumps({})
        ar._load()
        ar._load()
        assert redis.gets.count(ar.RECENT_KEY) == 1


# ----------------------------------------------------------------------------- scorecard

def _rec(n, day="2026-12-22"):
    return {"id": f"{day}:S{n}:v_reversal:up", "ts": f"{day}T10:00:00-05:00", "date": day, "symbol": f"S{n}",
            "kind": "v_reversal", "direction": "up", "price": 10.0, "outcome": {}, "final": False}


class TestScorecardStore:
    @pytest.fixture
    def sc(self, redis, monkeypatch):
        from src.scanner import scorecard
        monkeypatch.setattr(scorecard, "_get_redis", lambda: redis)
        monkeypatch.setattr(scorecard, "_mem", None)
        monkeypatch.setattr(scorecard, "_loaded_at", 0.0)
        monkeypatch.setattr(scorecard, "_read_ok", False)
        monkeypatch.setattr(scorecard, "_KEEP_DAYS", 100_000)
        return scorecard

    def _stored(self, redis, sc, key=None):
        """The packed list, or before the first packed write the plain one (what these tests start from)."""
        packed = redis.data.get((key or sc._KEY) + sc.PACKED)
        return json.loads(redis.data[key or sc._KEY]) if packed is None else sc._unpack(packed)

    def test_a_failed_first_read_does_not_replace_the_history(self, sc, redis):
        """5,000 stored records became 1."""
        from datetime import datetime
        from zoneinfo import ZoneInfo
        redis.data[sc._KEY] = json.dumps([_rec(n) for n in range(500)])
        redis.fail_next_gets = 1
        now = datetime(2026, 12, 23, 10, 0, tzinfo=ZoneInfo("America/New_York"))
        assert sc.log_alerts([{"symbol": "NEW", "kind": "v_reversal", "direction": "up", "price": 5.0}], now=now) == 1
        assert len(self._stored(redis, sc)) == 500 and redis.sets == []   # nothing written
        # the next alert reads the store, and both new records join the history
        assert sc.log_alerts([{"symbol": "NEXT", "kind": "v_reversal", "direction": "up", "price": 6.0}], now=now) == 1
        stored = self._stored(redis, sc)
        assert len(stored) == 502 and [r["symbol"] for r in stored[-2:]] == ["NEW", "NEXT"]

    def test_the_new_record_is_visible_meanwhile(self, sc, redis):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        redis.data[sc._KEY] = json.dumps([_rec(1)])
        redis.fail_get = True
        now = datetime(2026, 12, 23, 10, 0, tzinfo=ZoneInfo("America/New_York"))
        sc.log_alerts([{"symbol": "NEW", "kind": "v_reversal", "direction": "up", "price": 5.0}], now=now)
        assert [r["symbol"] for r in sc._load()] == ["NEW"]
        # logged again in the same state: still once
        assert sc.log_alerts([{"symbol": "NEW", "kind": "v_reversal", "direction": "up", "price": 5.0}], now=now) == 0

    @pytest.mark.parametrize("stored", ["{not json", '{"a": 1}', "5"])
    def test_a_stored_value_that_cannot_be_decoded_is_started_again(self, sc, redis, mse_logs, stored):
        """It will not decode next time either: waiting for it would mean
        nothing is ever written again. (A failed request is another matter:
        see the first test.)"""
        from datetime import datetime
        from zoneinfo import ZoneInfo
        redis.data[sc._KEY] = stored
        now = datetime(2026, 12, 23, 10, 0, tzinfo=ZoneInfo("America/New_York"))
        sc.log_alerts([{"symbol": "NEW", "kind": "v_reversal", "direction": "up", "price": 5.0}], now=now)
        assert [r["symbol"] for r in self._stored(redis, sc)] == ["NEW"]
        assert any("cannot be decoded" in r.getMessage() for r in mse_logs.records)

    @pytest.mark.parametrize("stored", ["", "[]", "caf\u00e9", "bm90IHBhY2tlZA==", "cut short", "a dict", "a number"])
    def test_so_is_a_packed_one(self, sc, redis, mse_logs, stored):
        """The plain list from before is not brought back either: it is as old as the change."""
        from datetime import datetime
        from zoneinfo import ZoneInfo
        good = sc._pack([_rec(n) for n in range(50)])
        redis.data[sc._KEY] = json.dumps([_rec(1)])
        redis.data[sc._KEY + sc.PACKED] = {"cut short": good[:len(good) // 2 // 4 * 4], "a dict": sc._pack({"a": 1}), "a number": sc._pack(5)}.get(stored, stored)
        now = datetime(2026, 12, 23, 10, 0, tzinfo=ZoneInfo("America/New_York"))
        sc.log_alerts([{"symbol": "NEW", "kind": "v_reversal", "direction": "up", "price": 5.0}], now=now)
        assert [r["symbol"] for r in self._stored(redis, sc)] == ["NEW"]
        assert any("cannot be decoded" in r.getMessage() for r in mse_logs.records)

    @pytest.mark.parametrize("error", [TimeoutError("read timed out"), json.JSONDecodeError("Expecting value", "<html>", 0)], ids=["no answer", "an error page"])
    @pytest.mark.parametrize("which", ["packed", "plain"])
    def test_a_failed_read_of_either_list_writes_nothing(self, sc, redis, monkeypatch, which, error):
        """No packed list yet, and the plain one does not answer: that is not "nothing stored". Nor is an
        answer that is no JSON a damaged list, although the client raises the same kind of error for it."""
        from datetime import datetime
        from zoneinfo import ZoneInfo
        history, bad = [_rec(n) for n in range(500)], sc._KEY + (sc.PACKED if which == "packed" else "")
        redis.data[bad] = sc._pack(history) if which == "packed" else json.dumps(history)
        now, answer = datetime(2026, 12, 23, 10, 0, tzinfo=ZoneInfo("America/New_York")), redis.get

        def failing(key):
            if key == bad:
                raise error
            return answer(key)
        with monkeypatch.context() as m:
            m.setattr(redis, "get", failing)
            assert sc.log_alerts([{"symbol": "NEW", "kind": "v_reversal", "direction": "up", "price": 5.0}], now=now) == 1
        assert redis.sets == [] and sc._read_ok is False
        assert sc.log_alerts([{"symbol": "NEXT", "kind": "v_reversal", "direction": "up", "price": 6.0}], now=now) == 1
        assert [r["symbol"] for r in self._stored(redis, sc)] == [r["symbol"] for r in history] + ["NEW", "NEXT"]

    def test_nothing_stored_yet_is_a_good_read(self, sc, redis):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        now = datetime(2026, 12, 23, 10, 0, tzinfo=ZoneInfo("America/New_York"))
        sc.log_alerts([{"symbol": "NEW", "kind": "v_reversal", "direction": "up", "price": 5.0}], now=now)
        assert [r["symbol"] for r in self._stored(redis, sc)] == ["NEW"]

    def test_records_from_a_write_that_failed_survive_the_next_read(self, sc, redis, monkeypatch):
        """The copy in memory used to be replaced by the older stored one two
        minutes later, and what was logged meanwhile was gone."""
        from datetime import datetime
        from zoneinfo import ZoneInfo
        redis.data[sc._KEY] = json.dumps([_rec(1), _rec(2)])
        now = datetime(2026, 12, 23, 10, 0, tzinfo=ZoneInfo("America/New_York"))
        assert len(sc._load()) == 2
        redis.fail_set = True
        sc.log_alerts([{"symbol": "NEW", "kind": "v_reversal", "direction": "up", "price": 5.0}], now=now)
        assert len(self._stored(redis, sc)) == 2
        redis.fail_set = False
        monkeypatch.setattr(sc, "_loaded_at", 0.0)                        # FRESH_SECONDS later
        assert [r["symbol"] for r in sc._load()] == ["S1", "S2", "NEW"]
        sc.log_alerts([{"symbol": "NEXT", "kind": "v_reversal", "direction": "up", "price": 6.0}], now=now)
        assert [r["symbol"] for r in self._stored(redis, sc)] == ["S1", "S2", "NEW", "NEXT"]

    def test_a_second_store_has_its_own_read_state(self, sc, redis):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        store = sc.Store("mse:test_store", 1000, 100_000)
        redis.data[store.key] = json.dumps([_rec(n) for n in range(30)])
        redis.fail_next_gets = 1
        now = datetime(2026, 12, 23, 10, 0, tzinfo=ZoneInfo("America/New_York"))
        sc.log_alerts([{"symbol": "NEW", "kind": "buy_check", "direction": "up", "price": 5.0}], now=now, store=store)
        assert len(self._stored(redis, sc, store.key)) == 30 and store.read_ok is False
        sc.log_alerts([{"symbol": "NEXT", "kind": "buy_check", "direction": "up", "price": 5.0}], now=now, store=store)
        assert len(self._stored(redis, sc, store.key)) == 32 and store.read_ok is True
        assert sc._read_ok is False                                       # the main store was never touched

    def test_without_redis_memory_is_the_store(self, sc, monkeypatch):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        monkeypatch.setattr(sc, "_get_redis", lambda: None)
        now = datetime(2026, 12, 23, 10, 0, tzinfo=ZoneInfo("America/New_York"))
        sc.log_alerts([{"symbol": "NEW", "kind": "v_reversal", "direction": "up", "price": 5.0}], now=now)
        assert [r["symbol"] for r in sc._load()] == ["NEW"]


# ------------------------------------------------------------------- auto-trader notices

class TestAutoTraderNotices:
    @pytest.fixture
    def at(self, redis, monkeypatch):
        from src.trading import auto_trader
        monkeypatch.setattr(auto_trader, "_get_redis", lambda: redis)
        monkeypatch.setattr(auto_trader, "_MEM", {})
        monkeypatch.setattr(auto_trader, "_UNSYNCED", set())
        monkeypatch.setattr(auto_trader, "_pending_notices", [])
        return auto_trader

    def _texts(self, at, redis):
        return [n["text"] for n in json.loads(redis.data[at._NOTICE_KEY])]

    def test_a_second_warning_on_the_same_stock_and_day_is_kept(self, at, redis):
        """ "Not filled; cancelled" in the morning hid "no stop from the bot" later."""
        at.add_notice("NVDA", "entry limit 140.1 not filled within 180s; cancelled", "2026-12-23")
        at.add_notice("NVDA", "49 shares are open with no stop from the bot. Check this position yourself.", "2026-12-23")
        assert len(self._texts(at, redis)) == 2
        assert [n["text"][:8] for n in at.load_notices("2026-12-23")] == ["entry li", "49 share"]

    def test_the_same_warning_every_tick_is_kept_once(self, at, redis):
        for _ in range(5):
            at.add_notice("NVDA", "the close failed; retrying", "2026-12-23")
        assert self._texts(at, redis) == ["the close failed; retrying"]
        at.add_notice("NVDA", "the close failed; retrying", "2026-12-24")           # another day is another notice
        at.add_notice("AMD", "the close failed; retrying", "2026-12-23")            # and another stock
        assert len(self._texts(at, redis)) == 3

    def test_a_failed_read_does_not_replace_the_saved_notices(self, at, redis):
        """Every earlier notice, a "no stop" one from Monday included, was
        replaced by the new one."""
        at.add_notice("NVDA", "monday: no stop from the bot", "2026-12-21")
        at.add_notice("AMD", "tuesday: not filled", "2026-12-22")
        before = redis.data[at._NOTICE_KEY]
        redis.fail_next_gets = 1
        at.add_notice("MU", "today: not filled", "2026-12-23")
        assert redis.data[at._NOTICE_KEY] == before                       # untouched
        # it is shown from memory meanwhile, and saved with the next one that can be
        assert [n["symbol"] for n in at.load_notices("2026-12-21")] == ["NVDA", "AMD", "MU"]
        at.add_notice("TSLA", "today: closed", "2026-12-23")
        assert [n["symbol"] for n in json.loads(redis.data[at._NOTICE_KEY])] == ["NVDA", "AMD", "MU", "TSLA"]
        assert at._pending_notices == []

    def test_a_notice_that_waited_and_is_raised_again_is_saved_once(self, at, redis):
        redis.fail_next_gets = 1
        at.add_notice("MU", "the close failed; retrying", "2026-12-23")              # waits in memory
        at.add_notice("MU", "the close failed; retrying", "2026-12-23")              # the next tick, store back
        assert self._texts(at, redis) == ["the close failed; retrying"]

    def test_while_the_store_is_down_the_waiting_notices_are_still_shown(self, at, redis):
        redis.fail_get = True
        at.add_notice("MU", "today: not filled", "2026-12-23")
        at.add_notice("MU", "today: not filled", "2026-12-23")
        assert at.load_notices("2026-12-23") == [{"date": "2026-12-23", "symbol": "MU", "text": "today: not filled"}]

    def test_only_the_newest_are_kept(self, at, redis):
        for n in range(at._MAX_NOTICES + 10):
            at.add_notice("NVDA", f"notice {n}", "2026-12-23")
        texts = self._texts(at, redis)
        assert len(texts) == at._MAX_NOTICES and texts[0] == "notice 10" and texts[-1] == f"notice {at._MAX_NOTICES + 9}"

    def test_a_stored_value_that_is_not_a_list_starts_again(self, at, redis):
        redis.data[at._NOTICE_KEY] = "{not json"
        at.add_notice("NVDA", "x", "2026-12-23")
        assert self._texts(at, redis) == ["x"]

    def test_since_date_filters(self, at, redis):
        at.add_notice("NVDA", "old", "2026-12-01")
        at.add_notice("NVDA", "new", "2026-12-23")
        assert [n["text"] for n in at.load_notices("2026-12-16")] == ["new"]


# ---------------------------------------------------------------- more of the same shape

class TestDuplicateGuard:
    """The 30-minute fingerprints that stop the same text, Telegram message
    or push going out twice."""

    @pytest.fixture
    def d(self, redis, monkeypatch):
        from src.notifications import dispatcher
        return dispatcher

    def _stored(self, redis, d):
        return json.loads(redis.data[d._SMS_FINGERPRINT_KEY])

    def _now(self, minutes_ago=0):
        from datetime import datetime, timedelta, timezone
        return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat()

    def test_recording_during_a_failed_read_keeps_the_other_fingerprints(self, d, redis):
        """It used to write back only the new one: every other message of the
        last half hour could then go out again."""
        redis.data[d._SMS_FINGERPRINT_KEY] = json.dumps({"a": self._now(5), "b": self._now(10)})
        redis.fail_next_gets = 1
        d._record_sms_fingerprint("c")
        assert set(self._stored(redis, d)) == {"a", "b"}                 # untouched
        d._record_sms_fingerprint("c")
        assert set(self._stored(redis, d)) == {"a", "b", "c"}

    def test_old_fingerprints_are_dropped_when_one_is_added(self, d, redis):
        redis.data[d._SMS_FINGERPRINT_KEY] = json.dumps({"old": self._now(45), "recent": self._now(5)})
        d._record_sms_fingerprint("new")
        assert set(self._stored(redis, d)) == {"recent", "new"}

    def test_one_unreadable_time_drops_only_itself(self, d, redis):
        """One such entry made the whole guard read as empty."""
        redis.data[d._SMS_FINGERPRINT_KEY] = json.dumps({"bad": "not a time", "none": None, "good": self._now(5)})
        assert set(d._recent_sms_fingerprints()) == {"good"}
        d._record_sms_fingerprint("new")
        assert set(self._stored(redis, d)) == {"good", "new"}

    @pytest.mark.parametrize("stored", ['["a", "b"]', "{not json", "5", '"text"'])
    def test_a_stored_value_that_cannot_be_decoded_is_replaced(self, d, redis, mse_logs, stored):
        """It reads as "none sent", and the writer used to refuse it: nothing
        else rewrites the key, so the guard stayed empty for good and every
        repeat went out."""
        redis.data[d._SMS_FINGERPRINT_KEY] = stored
        assert d._recent_sms_fingerprints() == {}
        d._record_sms_fingerprint("new")
        assert set(self._stored(redis, d)) == {"new"}
        assert set(d._recent_sms_fingerprints()) == {"new"}                    # the guard works again
        assert any("cannot be decoded" in r.getMessage() for r in mse_logs.records)

    def test_showing_them_is_still_forgiving(self, d, redis):
        redis.data[d._SMS_FINGERPRINT_KEY] = json.dumps({"a": self._now(5)})
        redis.fail_get = True
        assert d._recent_sms_fingerprints() == {}

    def test_nothing_stored_yet(self, d, redis):
        d._record_sms_fingerprint("first")
        assert set(self._stored(redis, d)) == {"first"}


class TestRestartRecord:
    def test_a_failed_read_does_not_replace_the_days_record(self, redis, monkeypatch):
        """The day's restart count and the time of the last notice were
        replaced by this one start."""
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from src.notifications import heartbeat as hb
        monkeypatch.setattr(hb, "_redis", lambda: redis)
        monkeypatch.setattr(hb, "_telegram_ready", lambda: False)
        stored = json.dumps({"commit": "abc1234", "date": "2026-12-23", "restarts": 4, "last_notice": 1798000000.0})
        redis.data[hb.BOOT_KEY] = stored
        redis.fail_next_gets = 1                                          # the first read of the two fails
        hb.restart_notice(datetime(2026, 12, 23, 11, 0, tzinfo=ZoneInfo("America/New_York")))
        assert redis.data[hb.BOOT_KEY] == stored

    @pytest.mark.parametrize("boot, alive", [
        ("{not json", "1798000000"), ('["a"]', "1798000000"), ("5", None),
        ('{"date": "2026-12-23", "restarts": "many", "last_notice": 0}', "1798000000"),
        ('{"date": "2026-12-23", "restarts": 4, "last_notice": "then"}', "1798000000"),
        ('{"date": "2026-12-23", "restarts": 4, "last_notice": 0}', "not a time"),
        # JSON allows these: int(Infinity) raises OverflowError; a NaN time fails every comparison
        ('{"date": "2026-12-23", "restarts": Infinity, "last_notice": 0}', "1798000000"),
        ('{"date": "2026-12-23", "restarts": 4, "last_notice": NaN}', "1798000000"),
        ('{"date": "2026-12-23", "restarts": 4, "last_notice": Infinity}', "1798000000"),
        ('{"date": "2026-12-23", "restarts": -3, "last_notice": 0}', "1798000000"),
        ('{"date": "2026-12-23", "restarts": 4, "last_notice": 0}', "NaN"),
        ('{"date": "2026-12-23", "restarts": 4, "last_notice": 0}', "Infinity"),
    ])
    def test_a_stored_record_that_cannot_be_decoded_is_started_again(self, redis, monkeypatch, boot, alive):
        """Taken for a failed read, it was never written over: every start
        was "the 1st today" and the notice throttle never held."""
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from src.notifications import heartbeat as hb
        monkeypatch.setattr(hb, "_redis", lambda: redis)
        monkeypatch.setattr(hb, "_telegram_ready", lambda: False)
        redis.data[hb.BOOT_KEY] = boot
        if alive is not None:
            redis.data[hb.ALIVE_KEY] = alive
        now = datetime(2026, 12, 23, 11, 0, tzinfo=ZoneInfo("America/New_York"))
        hb.restart_notice(now)
        import math
        first = json.loads(redis.data[hb.BOOT_KEY])
        assert first["date"] == "2026-12-23" and first["restarts"] in (1, 5)      # 5: only the alive time was bad
        assert math.isfinite(first["last_notice"])                                  # nothing unusable is written back
        hb.restart_notice(now)
        assert json.loads(redis.data[hb.BOOT_KEY])["restarts"] == first["restarts"] + 1

    def test_a_nan_time_of_the_last_notice_no_longer_blocks_every_notice(self, redis, monkeypatch):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from src import keepalive
        from src.notifications import heartbeat as hb
        sent = []
        monkeypatch.setattr(hb, "_redis", lambda: redis)
        monkeypatch.setattr(hb, "_telegram_ready", lambda: True)
        monkeypatch.setattr(hb.settings, "restart_notice_enabled", True)
        monkeypatch.setattr(keepalive, "in_window", lambda et: True)
        monkeypatch.setattr(hb, "_send", lambda text: sent.append(text) or True)
        redis.data[hb.BOOT_KEY] = '{"date": "2026-12-23", "restarts": 4, "last_notice": NaN}'
        hb.restart_notice(datetime(2026, 12, 23, 11, 0, tzinfo=ZoneInfo("America/New_York")))
        assert len(sent) == 1

    @pytest.mark.parametrize("alive", ["NaN", "Infinity", "-Infinity", "soon"])
    def test_an_alive_time_that_is_not_a_time_gives_no_reason(self, redis, monkeypatch, alive):
        """NaN is not zero, so it read as "was alive just now": the notice
        then said the server had restarted unexpectedly."""
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from src import keepalive
        from src.notifications import heartbeat as hb
        sent = []
        monkeypatch.setattr(hb, "_redis", lambda: redis)
        monkeypatch.setattr(hb, "_telegram_ready", lambda: True)
        monkeypatch.setattr(hb.settings, "restart_notice_enabled", True)
        monkeypatch.setattr(keepalive, "in_window", lambda et: True)
        monkeypatch.setattr(hb, "_send", lambda text: sent.append(text) or True)
        monkeypatch.delenv("RENDER_GIT_COMMIT", raising=False)
        redis.data[hb.ALIVE_KEY] = alive
        hb.restart_notice(datetime(2026, 12, 23, 11, 0, tzinfo=ZoneInfo("America/New_York")))
        assert sent == ["MSE server restarted at 11:00am ET. 1st start today. Alerts resume within about 5 minutes."]

    def test_no_notice_while_the_history_cannot_be_read(self, redis, monkeypatch):
        """The count and the time of the last notice are unknown then: with
        the store unreachable every start of a crash loop sent "1st start today"."""
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from src import keepalive
        from src.notifications import heartbeat as hb
        sent = []
        monkeypatch.setattr(hb, "_redis", lambda: redis)
        monkeypatch.setattr(hb, "_telegram_ready", lambda: True)
        monkeypatch.setattr(hb.settings, "restart_notice_enabled", True)
        monkeypatch.setattr(keepalive, "in_window", lambda et: True)
        monkeypatch.setattr(hb, "_send", lambda text: sent.append(text) or True)
        now = datetime(2026, 12, 23, 11, 0, tzinfo=ZoneInfo("America/New_York"))
        redis.fail_get = True
        for _ in range(3):
            assert hb.restart_notice(now) is None
        assert sent == [] and hb.BOOT_KEY not in redis.data
        redis.fail_get = False
        assert "1st start today" in hb.restart_notice(now)                          # the store is back: said once
        assert len(sent) == 1
        assert hb.restart_notice(now) is None                                       # and throttled from then on
        assert json.loads(redis.data[hb.BOOT_KEY])["restarts"] == 2

    def test_a_good_read_counts_the_start(self, redis, monkeypatch):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from src.notifications import heartbeat as hb
        monkeypatch.setattr(hb, "_redis", lambda: redis)
        monkeypatch.setattr(hb, "_telegram_ready", lambda: False)
        redis.data[hb.BOOT_KEY] = json.dumps({"commit": "abc1234", "date": "2026-12-23", "restarts": 4, "last_notice": 0})
        hb.restart_notice(datetime(2026, 12, 23, 11, 0, tzinfo=ZoneInfo("America/New_York")))
        assert json.loads(redis.data[hb.BOOT_KEY])["restarts"] == 5


class TestPhoneWatchlist:
    """GET and POST /watchlist/server, the phone app's watchlist.

    The app keeps its own copy of the list and, in the builds installed
    today, sends the whole list back on every tap of the star. A copy that
    had not loaded (or a failed read answered with an empty list) turned one
    tap into "replace every saved name with this one"."""

    SAVED = ["AAPL", "MSFT", "NVDA"]

    @pytest.fixture
    def api(self, redis):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from src.api.routes import router
        app = FastAPI()
        app.include_router(router)
        return TestClient(app)

    def _stored(self, redis):
        return json.loads(redis.data[redis_store._WATCHLIST_KEY])

    def _save(self, redis, names):
        redis.data[redis_store._WATCHLIST_KEY] = json.dumps(names)

    # --- reading

    def test_a_failed_read_is_a_503_not_an_empty_list(self, api, redis):
        """200 [] told the phone that nothing was starred: its star was then
        enabled, and one tap saved a list of one name."""
        self._save(redis, self.SAVED)
        redis.fail_next_gets = 1
        assert api.get("/watchlist/server").status_code == 503
        assert api.get("/watchlist/server").json() == self.SAVED
        assert self._stored(redis) == self.SAVED

    def test_an_empty_list_reads_as_empty(self, api, redis):
        assert api.get("/watchlist/server").json() == []

    # --- add and remove by name (the new phone build)

    def test_add_is_applied_to_the_stored_list(self, api, redis):
        self._save(redis, self.SAVED)
        r = api.post("/watchlist/server", params={"add": "tsla"})
        assert r.status_code == 200 and r.json() == {"status": "saved", "symbols": self.SAVED + ["TSLA"]}
        assert self._stored(redis) == self.SAVED + ["TSLA"]

    def test_remove_is_applied_to_the_stored_list(self, api, redis):
        self._save(redis, self.SAVED)
        r = api.post("/watchlist/server", params={"remove": "msft"})
        assert r.json() == {"status": "saved", "symbols": ["AAPL", "NVDA"]}
        assert self._stored(redis) == ["AAPL", "NVDA"]

    def test_the_first_name_and_the_last_name(self, api, redis):
        assert api.post("/watchlist/server", params={"add": "TSLA"}).json()["symbols"] == ["TSLA"]
        assert api.post("/watchlist/server", params={"remove": "TSLA"}).json()["symbols"] == []
        assert self._stored(redis) == []

    def test_adding_a_saved_name_or_removing_an_absent_one_changes_nothing(self, api, redis):
        self._save(redis, self.SAVED)
        writes = len(redis.sets)
        assert api.post("/watchlist/server", params={"add": "MSFT"}).json() == {"status": "saved", "symbols": self.SAVED}
        assert api.post("/watchlist/server", params={"remove": "TSLA"}).json() == {"status": "saved", "symbols": self.SAVED}
        assert len(redis.sets) == writes and self._stored(redis) == self.SAVED

    @pytest.mark.parametrize("params", [{"add": "$$$"}, {"remove": "A B"}, {"add": ""}, {"add": "AAPL,MSFT"}])
    def test_a_name_that_is_not_a_symbol_is_refused(self, api, redis, params):
        self._save(redis, self.SAVED)
        assert api.post("/watchlist/server", params=params).status_code == 400
        assert self._stored(redis) == self.SAVED

    @pytest.mark.parametrize("params", [
        {}, {"add": "TSLA", "remove": "AAPL"}, {"symbols": "AAPL", "add": "TSLA"}, {"symbols": "AAPL", "remove": "AAPL"},
    ])
    def test_exactly_one_kind_of_change_per_request(self, api, redis, params):
        self._save(redis, self.SAVED)
        assert api.post("/watchlist/server", params=params).status_code == 400
        assert self._stored(redis) == self.SAVED

    def test_a_full_list_refuses_another_name_and_says_so(self, api, redis):
        full = ["".join(chr(65 + (i // 26 ** k) % 26) for k in range(3)) for i in range(redis_store.WATCHLIST_MAX)]
        self._save(redis, full)
        r = api.post("/watchlist/server", params={"add": "TSLA"})
        assert r.status_code == 409 and "full" in r.json()["detail"]
        assert self._stored(redis) == full
        assert api.post("/watchlist/server", params={"add": full[3]}).status_code == 200      # already there
        assert api.post("/watchlist/server", params={"remove": full[0]}).json()["symbols"] == full[1:]
        assert api.post("/watchlist/server", params={"add": "TSLA"}).json()["symbols"] == full[1:] + ["TSLA"]

    @pytest.mark.parametrize("params", [{"add": "TSLA"}, {"remove": "AAPL"}, {"symbols": "AAPL,MSFT"}])
    def test_while_the_list_cannot_be_read_nothing_is_changed(self, api, redis, params):
        self._save(redis, self.SAVED)
        redis.fail_next_gets = 1
        assert api.post("/watchlist/server", params=params).status_code == 503
        assert self._stored(redis) == self.SAVED

    @pytest.mark.parametrize("params", [{"add": "TSLA"}, {"remove": "AAPL"}, {"symbols": "AAPL,MSFT"}])
    def test_a_change_that_was_not_stored_is_a_503_not_a_200(self, api, redis, params):
        """It answered 200 {"status": "error"}: the star showed a change that was not saved."""
        self._save(redis, self.SAVED)
        redis.fail_set = True
        assert api.post("/watchlist/server", params=params).status_code == 503
        assert self._stored(redis) == self.SAVED

    # --- the whole list (the builds installed today)

    def test_one_name_added_or_removed_is_taken_as_sent(self, api, redis):
        self._save(redis, ["AAPL", "MSFT"])
        api.post("/watchlist/server", params={"symbols": "AAPL,MSFT,TSLA"})
        assert self._stored(redis) == ["AAPL", "MSFT", "TSLA"]
        api.post("/watchlist/server", params={"symbols": "AAPL,TSLA"})        # MSFT removed
        assert self._stored(redis) == ["AAPL", "TSLA"]
        api.post("/watchlist/server", params={"symbols": "TSLA"})             # AAPL removed
        assert self._stored(redis) == ["TSLA"]
        api.post("/watchlist/server", params={"symbols": ","})                # the last one removed
        assert self._stored(redis) == []
        r = api.post("/watchlist/server", params={"symbols": "TSLA"})         # the first name
        assert r.json() == {"status": "saved", "symbols": ["TSLA"]}

    def test_the_same_names_in_another_order_are_saved(self, api, redis):
        self._save(redis, self.SAVED)
        r = api.post("/watchlist/server", params={"symbols": "NVDA,AAPL,MSFT"})
        assert r.status_code == 200 and self._stored(redis) == ["NVDA", "AAPL", "MSFT"]

    def test_a_star_tapped_before_the_list_loaded_is_refused(self, api, redis):
        """The app's copy was empty, so it sent a list of one: that replaced
        every saved name. Refused now; the app reloads the list and the next
        tap is right."""
        self._save(redis, self.SAVED)
        r = api.post("/watchlist/server", params={"symbols": "TSLA"})
        assert r.status_code == 409 and "Nothing was saved" in r.json()["detail"]
        assert self._stored(redis) == self.SAVED

    def test_the_same_tap_on_a_stock_that_is_saved(self, api, redis):
        """The reviewed case: saved [AAPL, MSFT, NVDA], the unloaded copy
        shows NVDA unstarred, a tap sends [NVDA]. It used to leave only NVDA."""
        self._save(redis, self.SAVED)
        assert api.post("/watchlist/server", params={"symbols": "NVDA"}).status_code == 409
        assert self._stored(redis) == self.SAVED

    def test_the_same_with_one_saved_name(self, api, redis):
        self._save(redis, ["AAPL"])
        assert api.post("/watchlist/server", params={"symbols": "TSLA"}).status_code == 409
        assert self._stored(redis) == ["AAPL"]

    @pytest.mark.parametrize("stored, sent, why", [
        (["Y", "Z"], "X", "the copy [X, Y] had X, removed elsewhere; removing Y used to bring X back and keep Y"),
        (["A", "B", "C"], "B", "the copy [A, B] lacked C, added elsewhere; removing A used to lose C too"),
        (["A", "B", "C"], "A,B,D", "the copy [A, B] lacked C; adding D would drop C"),
        (["A"], "A,B,C", "the copy [A, B] had B, removed elsewhere; adding C would bring B back"),
        (["A", "B"], "", "the copy [A] lacked B; removing A would empty the list"),
        (["A", "B"], "TSLA,AMD", "another list altogether"),
    ])
    def test_a_list_built_from_an_out_of_date_copy_is_refused(self, api, redis, stored, sent, why):
        self._save(redis, stored)
        assert api.post("/watchlist/server", params={"symbols": sent}).status_code == 409, why
        assert self._stored(redis) == stored

    def test_an_out_of_date_copy_whose_tap_gives_the_stored_list_changes_nothing(self, api, redis):
        """The copy [A, B] had B, removed elsewhere; removing B sends [A]."""
        self._save(redis, ["A"])
        writes = len(redis.sets)
        assert api.post("/watchlist/server", params={"symbols": "A"}).json() == {"status": "saved", "symbols": ["A"]}
        assert len(redis.sets) == writes

    def test_a_first_list_of_several_names_is_saved(self, api, redis):
        """Nothing stored: nothing to lose."""
        r = api.post("/watchlist/server", params={"symbols": "nvda,$$$,NVDA,tsla,amd"})
        assert r.json() == {"status": "saved", "symbols": ["NVDA", "TSLA", "AMD"]}

    def test_a_whole_list_that_adds_a_name_to_a_full_list_is_refused(self, api, redis):
        """The cut dropped the new name, nothing changed, and the answer said "saved"."""
        full = ["".join(chr(65 + (i // 26 ** k) % 26) for k in range(3)) for i in range(redis_store.WATCHLIST_MAX)]
        self._save(redis, full)
        r = api.post("/watchlist/server", params={"symbols": ",".join(full + ["TSLA"])})
        assert r.status_code == 409 and "full" in r.json()["detail"]
        assert self._stored(redis) == full
        # removing one from the full list, and the same full list again, are still fine
        assert api.post("/watchlist/server", params={"symbols": ",".join(full)}).status_code == 200
        assert api.post("/watchlist/server", params={"symbols": ",".join(full[1:])}).json()["symbols"] == full[1:]
        assert api.post("/watchlist/server", params={"symbols": ",".join(full[1:] + ["TSLA"])}).status_code == 200
        assert self._stored(redis) == full[1:] + ["TSLA"]

    def test_the_web_sync_waits_for_a_phone_change_in_progress(self, api, redis):
        """It replaces the list outright; landing between a phone add's read
        and its save, one of the two changes was lost."""
        import threading
        import time
        from src.api import routes
        self._save(redis, self.SAVED)
        done = []
        with routes._watchlist_lock:                       # a phone's add holds it
            th = threading.Thread(target=lambda: done.append(api.post("/watchlist/sync", params={"symbols": "TSLA"})))
            th.start()
            time.sleep(0.15)
            assert done == [] and self._stored(redis) == self.SAVED
        th.join(timeout=5)
        assert done and self._stored(redis) == ["TSLA"]

    def test_clean_watchlist_without_a_limit_shows_what_a_cut_would_lose(self):
        many = [f"S{i}" for i in range(250)]
        assert len(redis_store.clean_watchlist(many)) == redis_store.WATCHLIST_MAX == 200
        assert len(redis_store.clean_watchlist(many, limit=0)) == 250
        assert redis_store.clean_watchlist(many, limit=3) == ["S0", "S1", "S2"]

    def test_the_web_sync_still_replaces(self, api, redis):
        """/watchlist/sync is the web's list, sent whole on purpose."""
        self._save(redis, self.SAVED)
        api.post("/watchlist/sync", params={"symbols": "TSLA"})
        assert self._stored(redis) == ["TSLA"]

    def test_two_adds_at_once_both_land(self, api, redis):
        """One read-change-save at a time: the second add must see the first."""
        import threading
        import time
        self._save(redis, self.SAVED)
        plain_get = redis.get

        def slow_get(key):                       # a real store takes time between the read and the save
            value = plain_get(key)
            time.sleep(0.01)
            return value

        redis.get = slow_get
        names = [f"T{chr(65 + i)}" for i in range(12)]
        threads = [threading.Thread(target=lambda n=n: api.post("/watchlist/server", params={"add": n})) for n in names]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        assert sorted(self._stored(redis)) == sorted(self.SAVED + names)

    def test_watchlist_for_update(self, redis):
        redis.data[redis_store._WATCHLIST_KEY] = json.dumps(["aapl", "$$$", "MSFT"])
        assert redis_store.watchlist_for_update() == ["AAPL", "MSFT"]
        redis.fail_get = True
        with pytest.raises(ReadFailed):
            redis_store.watchlist_for_update()


class TestPerUserTrades:
    """POST /user/trades wrote back a list read through a forgiving reader."""

    @pytest.fixture
    def api(self, redis, monkeypatch):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from src.api.routes import router
        from src.auth import users
        monkeypatch.setattr(users, "_get_redis", lambda: redis)
        users.register("me@example.com", "secret1")
        token = users.login("me@example.com", "secret1")["token"]
        user_id = users.login("me@example.com", "secret1")["user_id"]
        app = FastAPI()
        app.include_router(router)
        return TestClient(app), {"Authorization": f"Bearer {token}"}, f"mse:user:{user_id}:trades"

    def test_a_trade_added_during_a_failed_read_keeps_the_others(self, api, redis):
        """One failed read used to leave only the new trade."""
        client, auth, key = api
        new = {"symbol": "TSLA", "shares": "5", "entry_price": "400"}
        for sym in ("NVDA", "AMD", "MU"):
            assert client.post("/user/trades", params={**new, "symbol": sym}, headers=auth).json() == {"status": "saved"}
        before = redis.data[key]
        redis.fail_next_gets = 1
        assert client.post("/user/trades", params=new, headers=auth).status_code == 503
        assert redis.data[key] == before
        assert client.post("/user/trades", params=new, headers=auth).json() == {"status": "saved"}
        assert [t["symbol"] for t in json.loads(redis.data[key])] == ["NVDA", "AMD", "MU", "TSLA"]

    def test_a_trade_that_was_not_stored_is_a_503(self, api, redis):
        client, auth, key = api
        redis.fail_set = True
        r = client.post("/user/trades", params={"symbol": "TSLA", "shares": "5", "entry_price": "400"}, headers=auth)
        assert r.status_code == 503 and key not in redis.data

    def test_user_list_for_update(self, redis):
        assert redis_store.user_list_for_update("u1", "trades") == []
        redis.data["mse:user:u1:trades"] = json.dumps([{"id": 1}])
        assert redis_store.user_list_for_update("u1", "trades") == [{"id": 1}]
        redis.fail_get = True
        with pytest.raises(ReadFailed):
            redis_store.user_list_for_update("u1", "trades")
