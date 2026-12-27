"""The reader every free feed goes through (src/data/public_feeds.py), against
a real server on this machine: what the library does with slow, short, packed
and endless answers is what is in question, so nothing stands in for it."""

import gzip
import http.server
import socket
import threading
import time

import pytest

from src.data import public_feeds as pf
from src.data.public_feeds import FeedError, get_bytes


@pytest.fixture
def serve(monkeypatch):
    """serve(answer): the address of a server whose GET is answer(handler). stop is set when the test ends."""
    servers, stop = [], threading.Event()

    def start(answer):
        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                try:
                    answer(self)
                except OSError:                 # the reader hung up
                    pass
                self.close_connection = True

            def log_message(self, *a):
                pass
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        servers.append(server)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        return f"http://127.0.0.1:{server.server_address[1]}/feed"
    start.stop = stop
    monkeypatch.setattr(pf, "_free", threading.BoundedSemaphore(pf.READERS))
    yield start
    stop.set()
    for server in servers:
        server.shutdown()
        server.server_close()


def body(content, status=200, **headers):
    def answer(h):
        h.send_response(status)
        for name, value in {"Content-Length": str(len(content)), **{k.replace("_", "-"): v for k, v in headers.items()}}.items():
            h.send_header(name, value)
        h.end_headers()
        h.wfile.write(content)
    return answer


def drip(stop, start=b"", piece=b"x", every=0.02):
    """Sends `start`, then a little for as long as anybody listens."""
    def answer(h):
        h.wfile.write(start)
        while not stop.wait(every):
            h.wfile.write(piece)
            h.wfile.flush()
    return answer


def test_a_whole_answer_and_what_is_sent_to_get_it(serve):
    seen = {}

    def answer(h):
        seen.update(h.headers.items())
        body(b"hello")(h)
    assert get_bytes(serve(answer), 100) == b"hello"
    assert set(seen) == {"Host", "User-Agent", "Accept-Encoding", "Accept", "Connection"}
    assert seen["User-Agent"] == "stock-feed-reader/1.0"                # no person, no project, no address


def test_a_packed_answer_and_one_in_chunks(serve):
    text = b"a filing, " * 50_000
    packed = gzip.compress(text)
    assert get_bytes(serve(body(packed, Content_Encoding="gzip")), len(text)) == text

    def chunks(content, **headers):
        def answer(h):
            h.send_response(200)
            for name, value in {"Transfer-Encoding": "chunked", **headers}.items():
                h.send_header(name, value)
            h.end_headers()
            for at in range(0, len(content), 7_001):
                part = content[at:at + 7_001]
                h.wfile.write(b"%x\r\n%s\r\n" % (len(part), part))
            h.wfile.write(b"0\r\n\r\n")
        return answer
    assert get_bytes(serve(chunks(text)), len(text)) == text
    assert get_bytes(serve(chunks(packed, **{"Content-Encoding": "gzip"})), len(text)) == text


def test_the_size_limit_is_on_what_is_unpacked(serve):
    exact = b"x" * 200_000
    assert get_bytes(serve(body(exact)), 200_000) == exact
    with pytest.raises(FeedError, match="over 195 KB"):
        get_bytes(serve(body(exact)), 199_999)
    bomb = gzip.compress(b"\0" * 30_000_000)
    assert len(bomb) < 100_000
    with pytest.raises(FeedError, match="over 1024 KB"):
        get_bytes(serve(body(bomb, Content_Encoding="gzip")), 1024 * 1024)


@pytest.mark.parametrize("status", [204, 301, 403, 404, 429, 500, 503])
def test_anything_but_a_200_is_refused(serve, status):
    with pytest.raises(FeedError, match=f"HTTP {status}"):
        get_bytes(serve(body(b"" if status == 204 else b"busy", status)), 100)


def test_a_redirect_is_not_followed(serve):
    """The library reads a redirect's own body to the end, however long, before it follows it."""
    asked = []

    def elsewhere(h):
        asked.append(h.path)
        body(b"ok")(h)
    there = serve(elsewhere)
    with pytest.raises(FeedError, match="HTTP 302"):
        get_bytes(serve(body(b"moved", 302, Location=there)), 100)
    assert asked == []


def test_an_answer_cut_short_is_refused(serve):
    def answer(h):
        h.send_response(200)
        h.send_header("Content-Length", "1000")
        h.end_headers()
        h.wfile.write(b"x" * 400)
    with pytest.raises(FeedError, match="IncompleteRead|ProtocolError|ConnectionError"):
        get_bytes(serve(answer), 5000)


def test_nobody_there():
    with socket.socket() as s:                  # a port nobody listens on
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with pytest.raises(FeedError, match="ConnectionError"):
        get_bytes(f"http://127.0.0.1:{port}/", 100)


@pytest.mark.parametrize("start,piece", [
    (b"HTTP/1.1 200 OK\r\nContent-Length: 90000\r\n\r\n", b"x"),                                  # the body
    (b"HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\nContent-Length: 90000\r\n\r\n" + gzip.compress(b"")[:10], b"\0\0\0\xff\xff"),    # one that unpacks to nothing
    (b"HTTP/1.1 200 OK\r\nX-Slow: ", b"x"),                                                         # the headers
    (b"", b"")], ids=["body", "packed", "headers", "silence"])
def test_a_server_that_drips_is_given_up_in_time(serve, start, piece):
    """The library's own limits are for each wait, so none of these ever runs into them."""
    began = time.monotonic()
    with pytest.raises(FeedError, match="took over 0.4 s"):
        get_bytes(serve(drip(serve.stop, start, piece)), 100_000, whole_seconds=0.4)
    assert 0.35 < time.monotonic() - began < 1.5


def test_a_read_left_behind_ends_itself_at_its_next_piece(serve):
    before = set(threading.enumerate())
    with pytest.raises(FeedError):
        get_bytes(serve(drip(serve.stop, b"HTTP/1.1 200 OK\r\nContent-Length: 90000\r\n\r\n")), 100_000, whole_seconds=0.2)
    left = [t for t in threading.enumerate() if t not in before and t.name == "public-feed"]
    for t in left:
        t.join(1.0)
    assert not [t for t in left if t.is_alive()] and not serve.stop.is_set()


def test_reads_that_hang_are_limited_and_their_places_come_back(serve, monkeypatch):
    monkeypatch.setattr(pf, "_free", threading.BoundedSemaphore(2))
    slow, good = serve(drip(serve.stop, b"HTTP/1.1 200 OK\r\nX-Slow: ")), serve(body(b"ok"))
    for _ in range(2):
        with pytest.raises(FeedError, match="took over"):
            get_bytes(slow, 100, whole_seconds=0.1)
    began = time.monotonic()
    with pytest.raises(FeedError, match="earlier reads have not ended"):
        get_bytes(good, 100)
    assert time.monotonic() - began < 0.1
    serve.stop.set()                            # the slow server hangs up
    give_up = time.monotonic() + 3
    while time.monotonic() < give_up:
        try:
            assert [get_bytes(good, 100) for _ in range(5)] == [b"ok"] * 5
            return
        except FeedError:
            time.sleep(0.02)
    pytest.fail("the places of the reads that ended were not given back")


def test_a_feed_that_hangs_holds_up_neither_the_others_nor_the_end_of_the_program(serve):
    slow, good = serve(drip(serve.stop, b"HTTP/1.1 200 OK\r\nX-Slow: ")), serve(body(b"ok"))
    before = set(threading.enumerate())
    for _ in range(3):
        with pytest.raises(FeedError, match="took over"):
            get_bytes(slow, 100, whole_seconds=0.05)
    left = [t for t in threading.enumerate() if t not in before and t.name == "public-feed"]
    assert len(left) == 3 and all(t.daemon for t in left)           # the program does not wait for them when it ends
    assert get_bytes(good, 100) == b"ok"


def test_one_reads_and_the_others_go_on(monkeypatch):
    """my_turn: with something to show nobody waits; with nothing they wait, for WAIT_SECONDS and no longer."""
    assert 2 <= pf.WAIT_SECONDS <= 8                    # long enough for a whole reading, short enough to be held by many
    lock, asked = threading.Lock(), []
    there = lambda: asked.append(1) or False
    assert pf.my_turn(lock, there) is True and lock.locked() and asked == []             # the lock was free
    assert pf.my_turn(lock, lambda: True) is False                                       # taken, and there is something
    monkeypatch.setattr(pf, "WAIT_SECONDS", 0.05)
    assert pf.my_turn(lock, there) is False and asked == [1]
    monkeypatch.setattr(pf, "WAIT_SECONDS", 20)
    threading.Timer(0.05, lock.release).start()
    assert pf.my_turn(lock, there) is True and lock.locked()                             # it came free meanwhile
    lock.release()


def test_a_place_is_given_back_when_no_thread_can_be_started(serve, monkeypatch):
    monkeypatch.setattr(pf, "_free", threading.BoundedSemaphore(1))
    good = serve(body(b"ok"))
    with monkeypatch.context() as m:
        def refuse(self):
            raise RuntimeError("can't start new thread")
        m.setattr(threading.Thread, "start", refuse)
        with pytest.raises(FeedError, match="can't start new thread"):
            get_bytes(good, 100)
    assert get_bytes(good, 100) == b"ok"
