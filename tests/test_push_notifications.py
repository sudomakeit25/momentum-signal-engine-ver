"""Tests for Expo push: token store + dispatcher integration."""

import json

from src.data import redis_store
from src.notifications import dispatcher


class _FakeRedis:
    def __init__(self):
        self.store: dict[str, str] = {}

    def get(self, key):
        return self.store.get(key)

    def set(self, key, value):
        self.store[key] = value


class _Signal:
    """Minimal signal stand-in matching the attributes the dispatcher reads."""

    class _A:
        def __init__(self, v):
            self.value = v

    class _ST:
        def __init__(self, v):
            self.value = v

    def __init__(self, sym, action, setup, entry, conf):
        self.symbol = sym
        self.action = self._A(action)
        self.setup_type = self._ST(setup)
        self.entry = entry
        self.confidence = conf


class TestTokenStore:
    def test_add_valid_token(self, monkeypatch):
        fake = _FakeRedis()
        monkeypatch.setattr(redis_store, "_get_redis", lambda: fake)
        ok = redis_store.add_push_token("ExponentPushToken[abc123abc123abc123abcd]", "ios")
        assert ok is True
        tokens = redis_store.get_push_tokens()
        assert "ExponentPushToken[abc123abc123abc123abcd]" in tokens
        assert tokens["ExponentPushToken[abc123abc123abc123abcd]"]["platform"] == "ios"

    def test_reject_invalid_token(self, monkeypatch):
        fake = _FakeRedis()
        monkeypatch.setattr(redis_store, "_get_redis", lambda: fake)
        assert redis_store.add_push_token("not-an-expo-token") is False
        assert redis_store.get_push_tokens() == {}

    def test_remove_token(self, monkeypatch):
        fake = _FakeRedis()
        monkeypatch.setattr(redis_store, "_get_redis", lambda: fake)
        redis_store.add_push_token("ExponentPushToken[xxxxxxxxxxxxxxxxxxxxxx]", "android")
        assert redis_store.remove_push_token("ExponentPushToken[xxxxxxxxxxxxxxxxxxxxxx]") is True
        assert redis_store.get_push_tokens() == {}

    def test_no_redis_returns_empty(self, monkeypatch):
        monkeypatch.setattr(redis_store, "_get_redis", lambda: None)
        assert redis_store.get_push_tokens() == {}
        assert redis_store.add_push_token("ExponentPushToken[xxxxxxxxxxxxxxxxxxxxxx]") is False


class TestExpoPushSend:
    def test_empty_tokens_returns_false(self):
        assert dispatcher.send_expo_push([], [_Signal("AAPL", "BUY", "brk", 200, 0.8)]) is False

    def test_empty_signals_returns_false(self):
        assert dispatcher.send_expo_push(["ExponentPushToken[xxxxxxxxxxxxxxxxxxxxxx]"], []) is False

    def test_posts_to_expo_and_suppresses_duplicate(self, monkeypatch):
        fake = _FakeRedis()
        monkeypatch.setattr(redis_store, "_get_redis", lambda: fake)
        # Also patch the dispatcher's _get_redis (different module)
        from src.data.redis_store import _get_redis as real
        monkeypatch.setattr("src.data.redis_store._get_redis", lambda: fake)

        calls: list[dict] = []

        class _Resp:
            status_code = 200
            text = ""

        def _fake_post(url, json=None, headers=None, timeout=None):
            calls.append({"url": url, "json": json})
            return _Resp()

        monkeypatch.setattr(dispatcher.http_requests, "post", _fake_post)

        sigs = [_Signal("AAPL", "BUY", "brk", 200.0, 0.8)]
        ok1 = dispatcher.send_expo_push(["ExponentPushToken[xxxxxxxxxxxxxxxxxxxxxx]"], sigs)
        ok2 = dispatcher.send_expo_push(["ExponentPushToken[xxxxxxxxxxxxxxxxxxxxxx]"], sigs)
        assert ok1 is True
        # Second call with same body is suppressed by the fingerprint window.
        assert ok2 is False
        assert len(calls) == 1
        # Body format sanity
        msg = calls[0]["json"][0]
        assert msg["to"] == "ExponentPushToken[xxxxxxxxxxxxxxxxxxxxxx]"
        assert "AAPL" in msg["body"]

    def test_propagates_http_failure(self, monkeypatch):
        fake = _FakeRedis()
        monkeypatch.setattr(redis_store, "_get_redis", lambda: fake)
        monkeypatch.setattr("src.data.redis_store._get_redis", lambda: fake)

        class _Resp:
            status_code = 400
            text = "bad request"

        monkeypatch.setattr(
            dispatcher.http_requests, "post",
            lambda *a, **kw: _Resp(),
        )
        ok = dispatcher.send_expo_push(
            ["ExponentPushToken[xxxxxxxxxxxxxxxxxxxxxx]"],
            [_Signal("AAPL", "BUY", "brk", 200.0, 0.8)],
        )
        assert ok is False


# ---------------------------------------------------------------------------
# Registration is open to anyone (the phone app has no secret to send), and
# every alert is pushed to every stored token.

def _token(n) -> str:
    return f"ExponentPushToken[{n:022d}]"


class _Redis:
    def __init__(self):
        self.store, self.writes, self.fail_set = {}, 0, False

    def get(self, key):
        return self.store.get(key)

    def set(self, key, value, **kw):
        if self.fail_set:
            raise TimeoutError("write timed out")
        self.writes += 1
        self.store[key] = value


import pytest


@pytest.fixture
def tokens(monkeypatch):
    fake = _Redis()
    monkeypatch.setattr(redis_store, "_get_redis", lambda: fake)
    return fake


class TestTokenShape:
    @pytest.mark.parametrize("token", ["ExponentPushToken[xxxxxxxxxxxxxxxxxxxxxx]", _token(7), "ExponentPushToken[abc_DEF-123456]"])
    def test_a_real_token_is_stored(self, tokens, token):
        assert redis_store.push_token_ok(token) and redis_store.add_push_token(token, "ios") is True

    @pytest.mark.parametrize("token", [
        "ExponentPushToken", "ExponentPushToken[x]", "ExponentPushToken[]", "ExponentPushTokenAnything at all",
        "ExponentPushToken[" + "x" * 81 + "]", "ExponentPushToken[has space inside it]", "ExponentPushToken[abc$%^&*()1234]",
        "ExponentPushToken[xxxxxxxxxxxxxxxxxxxxxx] trailing", " ExponentPushToken[xxxxxxxxxxxxxxxxxxxxxx]",
        "exponentpushtoken[xxxxxxxxxxxxxxxxxxxxxx]", "", None, 5, ["ExponentPushToken[xxxxxxxxxxxxxxxxxxxxxx]"],
    ])
    def test_anything_else_is_refused(self, tokens, token):
        """Any text starting with "ExponentPushToken" used to be stored."""
        assert redis_store.push_token_ok(token) is False
        assert redis_store.add_push_token(token, "ios") is False and tokens.store == {}

    def test_the_endpoint_refuses_it_too(self, tokens):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from src.api.routes import router
        app = FastAPI()
        app.include_router(router)
        api = TestClient(app)
        r = api.post("/mobile/register-token", params={"token": "ExponentPushTokenAnything", "platform": "ios"})
        assert r.status_code == 400 and tokens.store == {}
        r = api.post("/mobile/register-token", params={"token": _token(1), "platform": "ios"})
        assert r.status_code == 200 and r.json() == {"status": "registered"}

    def test_a_registration_that_did_not_happen_is_not_a_200(self, tokens):
        """The app looks only at the HTTP status (mobile/src/lib/push.ts): a
        200 with "error" in it read as registered, and Settings said so."""
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from src.api.routes import router
        app = FastAPI()
        app.include_router(router)
        api = TestClient(app)
        tokens.fail_set = True
        assert api.post("/mobile/register-token", params={"token": _token(1)}).status_code == 503
        tokens.fail_set = False
        for n in range(redis_store.MAX_PUSH_TOKENS):
            assert api.post("/mobile/register-token", params={"token": _token(n)}).status_code == 200
        redis_store.confirm_push_tokens([_token(n) for n in range(redis_store.MAX_PUSH_TOKENS)])
        r = api.post("/mobile/register-token", params={"token": _token(99)})
        assert r.status_code == 409 and "10" in r.json()["detail"]
        assert _token(99) not in redis_store.get_push_tokens()

    def test_the_platform_text_is_cut(self, tokens):
        redis_store.add_push_token(_token(1), "p" * 500)
        assert len(redis_store.get_push_tokens()[_token(1)]["platform"]) == 20


class TestTokenCap:
    def test_only_the_newest_are_kept(self, tokens):
        """Hundreds of made-up registrations used to be stored and sent to;
        past 100 Expo refuses the whole request."""
        for n in range(redis_store.MAX_PUSH_TOKENS + 25):
            assert redis_store.add_push_token(_token(n), "ios") is True
        kept = list(redis_store.get_push_tokens())
        assert len(kept) == redis_store.MAX_PUSH_TOKENS == 10
        assert kept == [_token(n) for n in range(25, 35)]

    def test_a_phone_expo_delivers_to_is_never_pushed_out(self, tokens):
        """The reviewed case: ten made-up tokens of the right shape removed
        the owner's phone, which registers only when the app starts, so its
        pushes stopped without a word."""
        owner = _token(999)
        redis_store.add_push_token(owner, "ios")
        assert redis_store.confirm_push_tokens([owner]) is True          # an alert went out to it
        for n in range(200):
            assert redis_store.add_push_token(_token(n), "ios") is True
        kept = redis_store.get_push_tokens()
        assert owner in kept and kept[owner]["ok"] is True
        assert len(kept) == redis_store.MAX_PUSH_TOKENS
        assert [t for t in kept if t != owner] == [_token(n) for n in range(191, 200)]   # the newest nine others

    def test_the_oldest_unproven_registration_makes_room(self, tokens):
        proven = [_token(n) for n in (0, 3, 6)]
        for n in range(10):
            redis_store.add_push_token(_token(n), "ios")
        redis_store.confirm_push_tokens(proven)
        redis_store.add_push_token(_token(50), "ios")
        kept = list(redis_store.get_push_tokens())
        assert _token(1) not in kept                                     # the oldest one Expo had not accepted
        assert all(t in kept for t in proven) and _token(50) in kept and len(kept) == 10

    def test_ten_phones_that_all_receive_alerts_leave_no_room(self, tokens):
        ten = [_token(n) for n in range(10)]
        for t in ten:
            redis_store.add_push_token(t, "ios")
        redis_store.confirm_push_tokens(ten)
        with pytest.raises(redis_store.PushTokensFull):
            redis_store.add_push_token(_token(99), "ios")
        assert list(redis_store.get_push_tokens()) == ten
        assert redis_store.add_push_token(ten[4], "android") is True     # one of the ten opening its app is fine
        assert redis_store.remove_push_token(ten[0]) is True
        assert redis_store.add_push_token(_token(99), "ios") is True     # room again

    def test_opening_the_app_again_keeps_the_mark(self, tokens):
        owner = _token(999)
        redis_store.add_push_token(owner, "ios")
        redis_store.confirm_push_tokens([owner])
        redis_store.add_push_token(owner, "android")
        info = redis_store.get_push_tokens()[owner]
        assert info["ok"] is True and info["platform"] == "android"

    def test_marking_is_one_write_and_only_for_stored_tokens(self, tokens):
        for n in range(3):
            redis_store.add_push_token(_token(n), "ios")
        writes = tokens.writes
        assert redis_store.confirm_push_tokens([_token(0), _token(2), _token(77)]) is True
        assert tokens.writes == writes + 1
        kept = redis_store.get_push_tokens()
        assert kept[_token(0)].get("ok") is True and kept[_token(2)].get("ok") is True
        assert "ok" not in kept[_token(1)] and _token(77) not in kept
        assert redis_store.confirm_push_tokens([_token(0), _token(2)]) is True
        assert tokens.writes == writes + 1                               # nothing new to mark: no write
        assert redis_store.confirm_push_tokens([]) is False

    def test_a_mark_that_is_not_true_does_not_count(self, tokens):
        """Only the server's own mark: a stored "ok": "yes" protects nothing."""
        stored = {_token(n): {"added_at": "x", "platform": "ios", "ok": "yes"} for n in range(10)}
        tokens.store[redis_store._PUSH_TOKENS_KEY] = json.dumps(stored)
        assert redis_store.add_push_token(_token(99), "ios") is True
        assert _token(0) not in redis_store.get_push_tokens()

    def test_tokens_stored_before_the_shape_was_checked_are_not_sent_to(self, tokens):
        old = {"ExponentPushTokenAnything": {"platform": "ios"}, "junk": {}, _token(1): {"platform": "ios"},
               _token(2): "not a record"}
        tokens.store[redis_store._PUSH_TOKENS_KEY] = json.dumps(old)
        assert redis_store.get_push_tokens() == {_token(1): {"platform": "ios"}, _token(2): {}}
        redis_store.add_push_token(_token(3), "ios")                     # the next registration drops them for good
        assert sorted(json.loads(tokens.store[redis_store._PUSH_TOKENS_KEY])) == [_token(1), _token(2), _token(3)]

    def test_an_unproven_phone_is_only_kept_while_it_is_among_the_newest(self, tokens):
        """Before its first alert a phone is one registration among others."""
        owner = _token(999)
        redis_store.add_push_token(owner, "ios")
        for n in range(9):
            redis_store.add_push_token(_token(n), "ios")
        redis_store.add_push_token(owner, "ios")                         # the app opens again
        for n in range(9, 18):
            redis_store.add_push_token(_token(n), "ios")                 # nine more strangers
        assert owner in redis_store.get_push_tokens()                    # still there: it was the newest of the ten
        redis_store.add_push_token(_token(18), "ios")                    # a tenth pushes it out, until the app opens again
        assert owner not in redis_store.get_push_tokens()

    def test_registering_twice_is_one_token(self, tokens):
        redis_store.add_push_token(_token(1), "ios")
        redis_store.add_push_token(_token(1), "android")
        assert list(redis_store.get_push_tokens()) == [_token(1)]
        assert redis_store.get_push_tokens()[_token(1)]["platform"] == "android"


class _Expo:
    """Expo's push endpoint: refuses more than 100 messages, answers a ticket per message."""

    def __init__(self, dead=()):
        self.dead, self.requests = set(dead), []

    def __call__(self, url, json=None, headers=None, timeout=None):
        messages = list(json)                  # (a class body below defines its own `json`)
        self.requests.append(messages)
        dead = self.dead

        class Resp:
            status_code = 200 if len(messages) <= 100 else 400
            text = "" if len(messages) <= 100 else "PUSH_TOO_MANY_NOTIFICATIONS"

            def json(self):
                return {"data": [{"status": "error", "details": {"error": "DeviceNotRegistered"}} if m["to"] in dead
                                 else {"status": "ok", "id": "x"} for m in messages]}

        return Resp()


class TestSending:
    def _messages(self, n):
        return [{"to": _token(i), "title": "t", "body": "b"} for i in range(n)]

    def test_at_most_a_hundred_a_request(self, monkeypatch):
        expo = _Expo()
        assert expo("url", json=self._messages(122)).status_code == 400      # what one request of them all got back
        expo.requests.clear()
        monkeypatch.setattr(dispatcher.http_requests, "post", expo)
        assert dispatcher._post_expo(self._messages(250)) is True
        assert [len(r) for r in expo.requests] == [100, 100, 50]
        assert [m["to"] for r in expo.requests for m in r] == [_token(i) for i in range(250)]

    def test_nothing_to_send(self, monkeypatch):
        expo = _Expo()
        monkeypatch.setattr(dispatcher.http_requests, "post", expo)
        assert dispatcher._post_expo([]) is False and expo.requests == []

    def test_a_refused_request_is_false_and_a_later_batch_still_goes(self, monkeypatch):
        calls = []

        def post(url, json=None, headers=None, timeout=None):
            calls.append(len(json))

            class Resp:
                status_code = 500 if len(calls) == 1 else 200
                text = "down"

                def json(self):
                    return {"data": []}

            return Resp()

        monkeypatch.setattr(dispatcher.http_requests, "post", post)
        assert dispatcher._post_expo(self._messages(150)) is True and calls == [100, 50]
        calls.clear()
        monkeypatch.setattr(dispatcher.http_requests, "post",
                            lambda *a, **k: type("R", (), {"status_code": 500, "text": "down", "json": lambda s: {}})())
        assert dispatcher._post_expo(self._messages(3)) is False

    def test_a_token_expo_no_longer_knows_is_removed(self, tokens, monkeypatch):
        for n in range(3):
            redis_store.add_push_token(_token(n), "ios")
        expo = _Expo(dead={_token(1)})
        monkeypatch.setattr(dispatcher.http_requests, "post", expo)
        assert dispatcher._post_expo(self._messages(3)) is True
        assert list(redis_store.get_push_tokens()) == [_token(0), _token(2)]

    def test_a_token_expo_accepts_a_message_for_is_marked_once(self, tokens, monkeypatch):
        for n in range(3):
            redis_store.add_push_token(_token(n), "ios")
        expo = _Expo(dead={_token(1)})
        monkeypatch.setattr(dispatcher.http_requests, "post", expo)
        dispatcher._post_expo(self._messages(3))
        kept = redis_store.get_push_tokens()
        assert kept[_token(0)]["ok"] is True and kept[_token(2)]["ok"] is True
        writes = tokens.writes
        dispatcher._post_expo([m for m in self._messages(3) if m["to"] != _token(1)])
        dispatcher._post_expo([m for m in self._messages(3) if m["to"] != _token(1)])
        assert tokens.writes == writes                                   # already marked: the store is left alone

    @pytest.mark.parametrize("ticket", [
        {"status": "error", "details": {"error": "MessageRateExceeded"}},
        {"status": "error", "message": "something else"},
        {"id": "x"},
    ])
    def test_only_an_accepted_message_marks_its_token(self, tokens, monkeypatch, ticket):
        """A refusal of another kind proves nothing about the token and removes nothing."""
        redis_store.add_push_token(_token(0), "ios")

        def post(url, json=None, headers=None, timeout=None):
            return type("R", (), {"status_code": 200, "text": "", "json": lambda s: {"data": [ticket]}})()

        monkeypatch.setattr(dispatcher.http_requests, "post", post)
        dispatcher._post_expo(self._messages(1))
        assert redis_store.get_push_tokens() == {_token(0): redis_store.get_push_tokens()[_token(0)]}
        assert "ok" not in redis_store.get_push_tokens()[_token(0)]

    def test_a_phone_that_registers_again_is_marked_again(self, tokens, monkeypatch):
        """The reviewed case. The process kept its own list of tokens
        "already marked"; a phone that unregistered and registered again was
        on it, so the store never got its mark back, and ten made-up
        registrations then pushed it out."""
        owner = _token(0)
        monkeypatch.setattr(dispatcher.http_requests, "post", _Expo())
        redis_store.add_push_token(owner, "ios")
        dispatcher._post_expo(self._messages(1))
        assert redis_store.get_push_tokens()[owner]["ok"] is True
        redis_store.remove_push_token(owner)
        redis_store.add_push_token(owner, "ios")                         # registers again: no mark yet
        assert "ok" not in redis_store.get_push_tokens()[owner]
        dispatcher._post_expo(self._messages(1))                         # the next alert marks it again
        assert redis_store.get_push_tokens()[owner]["ok"] is True
        for n in range(100, 120):
            redis_store.add_push_token(_token(n), "ios")
        assert owner in redis_store.get_push_tokens()

    def test_a_record_that_was_started_again_gets_its_marks_back(self, tokens, monkeypatch):
        owner = _token(0)
        monkeypatch.setattr(dispatcher.http_requests, "post", _Expo())
        redis_store.add_push_token(owner, "ios")
        dispatcher._post_expo(self._messages(1))
        tokens.store[redis_store._PUSH_TOKENS_KEY] = json.dumps({owner: {"platform": "ios"}})    # replaced from outside
        dispatcher._post_expo(self._messages(1))
        assert redis_store.get_push_tokens()[owner]["ok"] is True

    def test_a_mark_that_could_not_be_stored_is_tried_again_at_the_next_alert(self, tokens, monkeypatch):
        redis_store.add_push_token(_token(0), "ios")
        monkeypatch.setattr(dispatcher.http_requests, "post", _Expo())
        tokens.fail_set = True
        assert dispatcher._post_expo(self._messages(1)) is True          # the push itself went
        assert "ok" not in redis_store.get_push_tokens()[_token(0)]
        tokens.fail_set = False
        dispatcher._post_expo(self._messages(1))
        assert redis_store.get_push_tokens()[_token(0)]["ok"] is True

    def test_a_marked_token_expo_later_refuses_is_removed_and_can_be_marked_again(self, tokens, monkeypatch):
        redis_store.add_push_token(_token(0), "ios")
        monkeypatch.setattr(dispatcher.http_requests, "post", _Expo())
        dispatcher._post_expo(self._messages(1))
        monkeypatch.setattr(dispatcher.http_requests, "post", _Expo(dead={_token(0)}))
        dispatcher._post_expo(self._messages(1))
        assert redis_store.get_push_tokens() == {}                       # the app was removed
        redis_store.add_push_token(_token(0), "ios")                     # installed again
        monkeypatch.setattr(dispatcher.http_requests, "post", _Expo())
        dispatcher._post_expo(self._messages(1))
        assert redis_store.get_push_tokens()[_token(0)]["ok"] is True

    @pytest.mark.parametrize("tickets", [
        [{"status": "error", "details": {"error": "DeviceNotRegistered"}}],                      # one ticket, three messages
        [{"status": "ok"}, {"status": "error", "details": {"error": "DeviceNotRegistered"}}],
        [{"status": "ok"}] * 4,
    ])
    def test_tickets_that_do_not_pair_with_the_messages_are_not_acted_on(self, tokens, monkeypatch, tickets):
        """A shorter list used to be paired from the front: the wrong token was removed."""
        for n in range(3):
            redis_store.add_push_token(_token(n), "ios")

        def post(url, json=None, headers=None, timeout=None):
            return type("R", (), {"status_code": 200, "text": "", "json": lambda s: {"data": tickets}})()

        monkeypatch.setattr(dispatcher.http_requests, "post", post)
        assert dispatcher._post_expo(self._messages(3)) is True
        kept = redis_store.get_push_tokens()
        assert len(kept) == 3 and not any(info.get("ok") for info in kept.values())

    @pytest.mark.parametrize("answer", [None, {}, {"data": None}, {"data": "oops"}, {"data": [None, 5, {"status": "error"}]}, []])
    def test_an_odd_answer_from_expo_removes_nothing(self, tokens, monkeypatch, answer):
        for n in range(3):
            redis_store.add_push_token(_token(n), "ios")

        def post(url, json=None, headers=None, timeout=None):
            return type("R", (), {"status_code": 200, "text": "", "json": lambda s: answer})()

        monkeypatch.setattr(dispatcher.http_requests, "post", post)
        assert dispatcher._post_expo(self._messages(3)) is True
        assert len(redis_store.get_push_tokens()) == 3

    def test_an_answer_that_is_not_json_still_counts_as_sent(self, monkeypatch):
        def post(url, json=None, headers=None, timeout=None):
            def boom(self):
                raise ValueError("not json")
            return type("R", (), {"status_code": 200, "text": "ok", "json": boom})()

        monkeypatch.setattr(dispatcher.http_requests, "post", post)
        assert dispatcher._post_expo(self._messages(2)) is True

    def test_all_three_alert_kinds_send_through_it(self):
        import inspect
        src = inspect.getsource(dispatcher)
        assert src.count("_post_expo(messages)") == 3
        assert src.count("_EXPO_PUSH_URL,") == 1                          # the one request, inside _post_expo


class TestOneChangeToTheTokenRecordAtATime:
    """Registering, marking and removing each read the whole record and write
    it back, from request threads and from the scan thread."""

    def _slow(self, tokens):
        import time
        plain = tokens.get

        def slow_get(key):
            value = plain(key)
            time.sleep(0.01)                       # a real store takes time between the read and the write
            return value

        tokens.get = slow_get

    def test_registrations_at_once_are_all_kept(self, tokens):
        """A registration between another's read and write was lost while the app said "registered"."""
        import threading
        self._slow(tokens)
        names = [_token(n) for n in range(8)]
        threads = [threading.Thread(target=redis_store.add_push_token, args=(t, "ios")) for t in names]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        assert sorted(redis_store.get_push_tokens()) == sorted(names)

    def test_a_mark_and_a_registration_at_once_are_both_kept(self, tokens):
        import threading
        redis_store.add_push_token(_token(0), "ios")
        self._slow(tokens)
        a = threading.Thread(target=redis_store.confirm_push_tokens, args=([_token(0)],))
        b = threading.Thread(target=redis_store.add_push_token, args=(_token(1), "ios"))
        c = threading.Thread(target=redis_store.add_push_token, args=(_token(2), "ios"))
        for th in (a, b, c):
            th.start()
        for th in (a, b, c):
            th.join()
        kept = redis_store.get_push_tokens()
        assert sorted(kept) == [_token(0), _token(1), _token(2)] and kept[_token(0)]["ok"] is True

    def test_a_removal_and_a_registration_at_once(self, tokens):
        import threading
        for n in range(3):
            redis_store.add_push_token(_token(n), "ios")
        self._slow(tokens)
        a = threading.Thread(target=redis_store.remove_push_token, args=(_token(0),))
        b = threading.Thread(target=redis_store.add_push_token, args=(_token(9), "ios"))
        for th in (a, b):
            th.start()
        for th in (a, b):
            th.join()
        assert sorted(redis_store.get_push_tokens()) == [_token(1), _token(2), _token(9)]

    def test_marking_does_not_wait_for_ever_behind_registrations(self, tokens, monkeypatch):
        """It runs on the scan thread. With the store slow the lock can be
        held by a queue of registrations: the mark is skipped this time."""
        redis_store.add_push_token(_token(0), "ios")
        monkeypatch.setattr(redis_store, "_MARK_WAIT_SECONDS", 0.05)
        writes = tokens.writes
        with redis_store._push_lock:                                  # a registration in progress
            assert redis_store.confirm_push_tokens([_token(0)]) is False
        assert tokens.writes == writes and "ok" not in redis_store.get_push_tokens()[_token(0)]
        assert redis_store.confirm_push_tokens([_token(0)]) is True   # the next alert marks it
        assert redis_store.get_push_tokens()[_token(0)]["ok"] is True
        assert redis_store._push_lock.acquire(timeout=1)              # and the lock was given back each time
        redis_store._push_lock.release()

    def test_a_failed_mark_gives_the_lock_back(self, tokens):
        redis_store.add_push_token(_token(0), "ios")
        tokens.fail_set = True
        assert redis_store.confirm_push_tokens([_token(0)]) is False
        assert redis_store._push_lock.acquire(timeout=1)
        redis_store._push_lock.release()
