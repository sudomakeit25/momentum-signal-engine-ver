"""Every Redis request has a time limit.

upstash_redis builds its HTTP client with no timeout, so a request that is
accepted and never answered used to hang its thread for good. The auto-trader
holds a lock across its Redis calls, so one hung call stopped the end-of-day
close. These run a real client against a local server that never answers.
"""

import socket
import threading
import time

import httpx
import pytest

from src.data import redis_store


@pytest.fixture()
def silent_server():
    """A server that accepts connections and never sends a byte."""
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(8)
    held, stop = [], threading.Event()

    def accept():
        srv.settimeout(0.1)
        while not stop.is_set():
            try:
                conn, _ = srv.accept()
                held.append(conn)                # kept open, never answered
            except OSError:
                continue

    t = threading.Thread(target=accept, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.getsockname()[1]}"
    stop.set()
    t.join(1)
    for c in held:
        c.close()
    srv.close()


def _configured(monkeypatch, url):
    from config.settings import settings
    monkeypatch.setattr(settings, "upstash_redis_rest_url", url)
    monkeypatch.setattr(settings, "upstash_redis_rest_token", "t")


def test_the_client_carries_the_limit(monkeypatch):
    _configured(monkeypatch, "http://127.0.0.1:9")
    client = redis_store._get_redis()
    timeout = client._http._client.timeout
    assert timeout.connect == redis_store.REDIS_CONNECT_SECONDS == 5.0
    assert timeout.read == timeout.write == redis_store.REDIS_READ_SECONDS == 10.0


def test_a_request_that_is_never_answered_gives_up(monkeypatch, silent_server):
    monkeypatch.setattr(redis_store, "REDIS_READ_SECONDS", 0.3)
    monkeypatch.setattr(redis_store, "REDIS_CONNECT_SECONDS", 0.3)
    monkeypatch.setattr("upstash_redis.http.time.sleep", lambda s: None)     # the library's 3 s pause before its retry
    _configured(monkeypatch, silent_server)
    client = redis_store._get_redis()
    started = time.monotonic()
    with pytest.raises(httpx.TimeoutException):
        client.get("mse:anything")
    assert time.monotonic() - started < 5.0                                 # two attempts of 0.3 s, not for ever


def test_without_the_limit_the_same_request_would_hang(monkeypatch, silent_server):
    """The control: the library's own client has no limit, which is the bug."""
    from upstash_redis import Redis
    bare = Redis(url=silent_server, token="t")
    assert bare._http._client.timeout == httpx.Timeout(None)

    done = threading.Event()

    def call():
        try:
            bare.get("mse:anything")
        except Exception:
            pass
        done.set()

    threading.Thread(target=call, daemon=True).start()
    assert not done.wait(1.5)                                               # still waiting; it would wait for good


def test_writes_are_limited_too(monkeypatch, silent_server):
    monkeypatch.setattr(redis_store, "REDIS_READ_SECONDS", 0.3)
    monkeypatch.setattr("upstash_redis.http.time.sleep", lambda s: None)
    _configured(monkeypatch, silent_server)
    with pytest.raises(httpx.TimeoutException):
        redis_store._get_redis().set("mse:anything", "x" * 10_000)


def test_an_unknown_library_layout_warns_once_and_still_returns_the_client(mse_logs, monkeypatch):
    monkeypatch.setattr(redis_store, "_warned_no_limit", False)

    class Odd:                       # a later version built differently
        pass

    first, second = Odd(), Odd()
    assert redis_store._limit(first) is first
    assert redis_store._limit(second) is second
    # by identity: the same record can reach the capture through two loggers
    assert len({id(r) for r in mse_logs.records if "no time limit" in r.getMessage()}) == 1


def test_no_redis_configured_is_still_none():
    assert redis_store._get_redis() is None


def test_the_dispatchers_client_carries_the_limit_too(monkeypatch):
    """It used to build its own client, with no limit, for the notification
    settings every dispatch reads."""
    from src.notifications import dispatcher
    _configured(monkeypatch, "http://127.0.0.1:9")
    timeout = dispatcher._get_redis()._http._client.timeout
    assert timeout.connect == 5.0 and timeout.read == 10.0
    monkeypatch.undo()


def test_reading_the_notification_settings_gives_up(monkeypatch, silent_server, tmp_path):
    from src.notifications import dispatcher
    monkeypatch.setattr(redis_store, "REDIS_READ_SECONDS", 0.3)
    monkeypatch.setattr(redis_store, "REDIS_CONNECT_SECONDS", 0.3)
    monkeypatch.setattr("upstash_redis.http.time.sleep", lambda s: None)
    monkeypatch.setattr(dispatcher, "_CONFIG_PATH", tmp_path / "none.json")
    _configured(monkeypatch, silent_server)
    started = time.monotonic()
    config = dispatcher.load_config()                       # the failed read is handled inside
    assert time.monotonic() - started < 5.0
    assert config is not None


def test_only_one_place_builds_a_redis_client():
    """Every other module must go through redis_store._get_redis, or its
    requests have no time limit."""
    import pathlib
    import re
    root = pathlib.Path(redis_store.__file__).resolve().parents[1]
    builds = re.compile(r"\bRedis\(|^\s*(from|import)\s+upstash_redis", re.M)       # a call or an import, not a mention
    builders = [str(p.relative_to(root)) for p in root.rglob("*.py") if builds.search(p.read_text())]
    assert builders == ["data/redis_store.py"]
