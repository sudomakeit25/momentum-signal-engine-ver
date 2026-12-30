"""Every Redis request has a time limit.

upstash_redis builds its HTTP client with no timeout, so a request that is
accepted and never answered used to hang its thread for good. The auto-trader
holds a lock across its Redis calls, so one hung call stopped the end-of-day
close. These run a real client against a local server that never answers.
"""

import base64
import gzip
import json
import socket
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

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


# ---- what the requests move

@pytest.fixture()
def answering_server(monkeypatch):
    """A stand-in for the store: SET and GET, answers in base64 as asked, on this machine only."""
    class Store(BaseHTTPRequestHandler):
        kept, stall = {}, False

        def do_POST(self):
            command, key, *value = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if command == "SET":
                self.kept[key] = value[0]
            got = "OK" if command == "SET" else self.kept.get(key)
            body = json.dumps({"result": None if got is None else base64.b64encode(got.encode()).decode()}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body[:len(body) // 2] if self.stall else body)
            self.wfile.flush()
            if self.stall:
                threading.Event().wait(1.0)                                  # half an answer, then nothing

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), Store)
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    t.start()
    _configured(monkeypatch, f"http://127.0.0.1:{srv.server_port}")
    monkeypatch.setattr(redis_store, "_moved", {})
    yield Store
    srv.shutdown()
    srv.server_close()
    t.join(2)


def test_the_health_page_says_what_the_requests_moved(answering_server):
    """7 of the month's 10 GB were gone by 2026-12-29, and nothing here could say what had used them."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.api.routes import router
    app = FastAPI()
    app.include_router(router)
    redis, big = redis_store._get_redis(), "x" * 600_000
    redis.set("mse:scorecard:packed", big)
    assert redis_store._get_redis().get("mse:scorecard:packed") == big       # a new client for every use: one count for all
    assert redis.get("mse:alert_history") is None
    said = TestClient(app).get("/health/memory").json()["redis"]
    since = datetime.fromisoformat(said.pop("since"))
    assert timedelta(0) <= datetime.now(timezone.utc) - since < timedelta(days=1)
    small = {"requests": 1, "sent_mb": 0.0, "received_mb": 0.0}
    assert said == {"requests": 3, "sent_mb": 0.6, "received_mb": 0.8,       # it comes back in base64
                    "most": {"mse:scorecard": {"requests": 2, "sent_mb": 0.6, "received_mb": 0.8}, "mse:alert_history": small}}
    assert list(said["most"]) == ["mse:scorecard", "mse:alert_history"]


def test_a_public_page_shows_nobodys_name(answering_server):
    redis = redis_store._get_redis()
    for key in ("mse:login_attempts:someone@example.com", "mse:user:someone@example.com:watchlist", "mse:share:s3cret",
                "mse:someone@example.com", "someone@example.com"):
        redis.get(key)
    said = redis_store.traffic()
    assert said["requests"] == 5 and set(said["most"]) == {"mse:login_attempts", "mse:user", "mse:share", "other"}
    assert "someone" not in json.dumps(said) and "s3cret" not in json.dumps(said)


def test_only_the_five_that_moved_most_are_named(answering_server):
    redis = redis_store._get_redis()
    for n in range(8):
        redis.set(f"mse:kind{n}", "x" * (n * 10_000))
    said = redis_store.traffic()
    assert said["requests"] == 8 and said["sent_mb"] == 0.28 and list(said["most"]) == [f"mse:kind{n}" for n in (7, 6, 5, 4, 3)]


@pytest.mark.parametrize("status, body, headers", [
    (200, gzip.compress(b"x" * 50_000), {"Content-Encoding": "gzip"}), (429, b'{"error": "limit"}', {}), (200, b"", {}),
], ids=["gzip counts as it came", "a refusal", "nothing"])
def test_what_came_over_the_wire_is_counted(monkeypatch, status, body, headers):
    monkeypatch.setattr(redis_store, "_moved", {})
    asked = httpx.Request("POST", "http://127.0.0.1", content=b'["GET", "mse:x"]')
    redis_store._count(httpx.Response(status, headers=headers, stream=httpx.ByteStream(body), request=asked))
    assert redis_store._moved == {"mse:x": [1, 16, len(body)]}


def test_counting_never_costs_a_request(answering_server, monkeypatch):
    monkeypatch.setattr(redis_store, "_moved", None)
    redis = redis_store._get_redis()
    assert redis.set("mse:x", "kept") and redis.get("mse:x") == "kept"


def test_an_answer_that_stops_halfway_gives_up(answering_server, monkeypatch):
    """The body is read while it is counted: under the same limit."""
    monkeypatch.setattr(redis_store, "REDIS_READ_SECONDS", 0.2)
    monkeypatch.setattr("upstash_redis.http.time.sleep", lambda s: None)
    answering_server.kept["mse:x"], answering_server.stall = "x" * 1000, True
    with pytest.raises(httpx.TimeoutException):
        redis_store._get_redis().get("mse:x")
