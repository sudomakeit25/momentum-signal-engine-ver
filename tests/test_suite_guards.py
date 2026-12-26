"""The suite must not reach another machine. Not the broker, even when real
Alpaca keys sit in a local .env (tests/conftest.py blanks them for every
test); not anything else that goes through Python's socket module or through
curl_cffi (refused from the start of the run to its end, and the test it was
tried in fails). And no test may leave the app's background work running
after it ends."""

import ast
import errno
import os
import pathlib
import socket
import subprocess
import sys
import textwrap
import threading
import time
from datetime import date, datetime, time as dtime

import pytest

from config.settings import settings
from tests import conftest

ROOT = pathlib.Path(__file__).resolve().parent.parent


@pytest.fixture
def refused():
    """The hosts this test has been refused so far, taken off its account:
    here they are deliberate, any other test fails for them."""
    start = len(conftest.NETWORK_TRIED)

    def hosts():
        out = [host for host, _ in conftest.NETWORK_TRIED[start:]]
        del conftest.NETWORK_TRIED[start:]
        return out

    return hosts


@pytest.fixture
def nothing_leaves(monkeypatch):
    """Whatever the refusal lets through ends here and not on the network,
    so a test of the refusal cannot leak when the refusal is broken. Returns
    what was let through."""
    let_through = []

    def stop(*args, **kwargs):
        let_through.append(args[0] if isinstance(args[0], (str, bytes, type(None))) else args[-1])
        raise OSError("stopped by the test")

    for real in ("_real_getaddrinfo", "_real_gethostbyname", "_real_gethostbyname_ex", "_real_connect",
                 "_real_connect_ex", "_real_sendto"):
        monkeypatch.setattr(conftest, real, stop)
    curl_setopt = conftest._real_curl_setopt

    def stop_a_request(curl, option, value):          # only a request's address: its other settings go nowhere
        return stop(curl, option, value) if option == conftest._CURL_URL else curl_setopt(curl, option, value)

    if curl_setopt is not None:
        monkeypatch.setattr(conftest, "_real_curl_setopt", stop_a_request)
    return let_through


# What a child test file starts with: whatever the refusal lets through ends
# here and not on the network, so a child run cannot leak when the refusal is
# broken. (Where the refusal is not in place at all, each child looks first.)
CHILD_STOPS = textwrap.dedent("""
    import socket
    from tests import conftest


    def _stopped(*args, **kwargs):
        raise OSError("stopped by the child test")


    def _stopped_request(curl, option, value, real=conftest._real_curl_setopt):
        return _stopped() if option == conftest._CURL_URL else real(curl, option, value)


    for _real in ("_real_getaddrinfo", "_real_gethostbyname", "_real_gethostbyname_ex", "_real_connect",
                  "_real_connect_ex", "_real_sendto"):
        setattr(conftest, _real, _stopped)
    if conftest._real_curl_setopt is not None:
        conftest._real_curl_setopt = _stopped_request
""")


def child_run(tmp_path, source, stops=True, **environment):
    """A test file of its own, run by a child pytest with this suite's
    shared setup loaded: (exit code, output). The child is not told to
    pass a proxy by: its own setup has to say so. Nor is it handed what the
    machine asks of pytest's output, which the tests read."""
    (tmp_path / "test_child.py").write_text((CHILD_STOPS if stops else "") + textwrap.dedent(source))
    not_handed_on = ("NO_PROXY", "PYTEST_ADDOPTS", "PY_COLORS", "FORCE_COLOR")
    inherited = {name: value for name, value in os.environ.items() if name.upper() not in not_handed_on}
    r = subprocess.run(
        [sys.executable, "-m", "pytest", str(tmp_path / "test_child.py"), "-q", "-p", "no:cacheprovider",
         "-p", "tests.conftest", "--rootdir", str(tmp_path), "-c", "/dev/null"],
        cwd=ROOT, env={**inherited, **environment}, capture_output=True, text=True, timeout=120)
    return r.returncode, r.stdout + r.stderr


# ---------------------------------------------------------------- the broker's keys

def test_the_brokers_keys_are_blank_inside_tests():
    assert settings.alpaca_api_key == "" and settings.alpaca_secret_key == ""


def test_keys_that_are_set_on_the_machine_are_not_the_ones_a_test_sees(tmp_path):
    """On a machine with no keys the test above passes with or without the
    guard. Here stand-in keys are in the environment: the settings read them,
    and inside a test they are blank and no client can be built. (A client
    built from stand-ins sends nothing until it is asked for something.)"""
    code, out = child_run(tmp_path, """
        import pytest
        from config.settings import settings
        from src.data import client

        KEYS = ("alpaca_api_key", "alpaca_secret_key", "fmp_api_key", "polygon_api_key")
        READ_AT_THE_START = [getattr(settings, key) for key in KEYS]

        def test_inside_a_test():
            assert READ_AT_THE_START == ["PKSTANDINFORTEST", "standinfortest", "fmpstandin", "polygonstandin"]
            assert [getattr(settings, key) for key in KEYS] == ["", "", "", ""]
            for build in (client._get_data_client, client._get_trading_client):
                with pytest.raises(ValueError):
                    build()
    """, ALPACA_API_KEY="PKSTANDINFORTEST", ALPACA_SECRET_KEY="standinfortest", FMP_API_KEY="fmpstandin",
        POLYGON_API_KEY="polygonstandin")
    assert code == 0 and "1 passed" in out, out[-1500:]


def test_no_client_that_needs_keys_can_be_built_without_them(refused):
    """Each is built from the settings when it is needed, so with the keys
    blank none of them can send a request."""
    from src.data import client, news
    from src.trading import paper
    for build in (client._get_data_client, client._get_trading_client, news._client, paper._get_trading_client):
        with pytest.raises(ValueError):
            build()
    assert refused() == []


def test_the_crypto_client_needs_no_key_and_its_read_is_refused(refused, nothing_leaves):
    """Blank keys do not stop this one: it is built without any. What stops
    its read is the refusal of every lookup that is not this machine."""
    from alpaca.data.requests import CryptoBarsRequest
    from alpaca.data.timeframe import TimeFrame
    from src.data import client
    # in place first: were the refusal missing, the read below would be a real one
    assert socket.getaddrinfo is conftest.refuse_lookup and socket.socket.connect is conftest.refuse_connect
    assert os.environ["NO_PROXY"] == "*"                 # the lookup is the broker's own name, not a proxy's
    crypto = client._get_crypto_client()                 # no ValueError
    assert refused() == []
    with pytest.raises(Exception):
        crypto.get_crypto_bars(CryptoBarsRequest(symbol_or_symbols="BTC/USD", timeframe=TimeFrame.Day,
                                                 start=datetime(2026, 12, 1)))
    assert set(refused()) == {"data.alpaca.markets"} and nothing_leaves == []


def test_without_their_keys_the_fundamentals_and_news_reads_are_skipped(refused):
    from src.data import fmp_client, polygon_client
    assert settings.fmp_api_key == "" and settings.polygon_api_key == ""
    assert fmp_client.get_cash_flow("AAPL") == [] and fmp_client.get_company_profile("AAPL") in (None, {})
    assert polygon_client._get("/v2/reference/news") is None
    assert refused() == []


def test_the_exchange_calendar_is_not_read_from_the_broker(refused, monkeypatch):
    """The V bottoms' calendar, which the "What followed" warm-up asks, goes
    to the broker's calendar; in tests it falls back to weekdays at 16:00."""
    from src.scanner import overnight_picks, v_bottoms
    monkeypatch.setattr(v_bottoms, "_state", {**v_bottoms._state, "calendar": None})
    with pytest.raises(ValueError):
        overnight_picks._calendar(date(2026, 12, 14), date(2026, 12, 18))
    days = v_bottoms._calendar(date(2026, 12, 18))
    assert days[-5:] == [(date(2026, 12, d), dtime(16, 0)) for d in (14, 15, 16, 17, 18)]
    assert refused() == []


# ---------------------------------------------------------------- the "What followed" warm-up

AFTER_THE_CLOSE = datetime(2026, 12, 23, 20, 0)


def fresh_warm_up(monkeypatch):
    """The real warm-up with nothing remembered and its thread stood in for,
    so nothing runs: (the module, the names of the threads it started)."""
    from src.scanner import what_followed as wf
    started = []

    class Thread:
        def __init__(self, target=None, args=(), name=None, daemon=None):
            self.name = name

        def start(self):
            started.append(self.name)

    monkeypatch.setattr(wf, "_warm", {**wf._warm, "running": False, "failed_at": 0.0, "session": None})
    monkeypatch.setattr(wf.threading, "Thread", Thread)
    return wf, started


def test_the_real_warm_up_would_have_started_a_thread_now(monkeypatch):
    """Why the loop's tests stand in for it: asked for real after a session's
    bars are final, the warm-up starts its thread."""
    from src.scanner import recent_performance as rp
    wf, started = fresh_warm_up(monkeypatch)
    assert wf.maybe_warm(AFTER_THE_CLOSE.replace(tzinfo=rp.ET)) is True
    assert started == ["what-followed"]


def test_the_real_warm_up_first_asks_whether_the_v_bottoms_are_busy(monkeypatch):
    """What the loop's test watches to know the real one did not run."""
    from src.scanner import recent_performance as rp, v_bottoms
    wf, started = fresh_warm_up(monkeypatch)
    asked = []
    monkeypatch.setattr(v_bottoms, "is_busy", lambda now: asked.append(now) or True)
    assert wf.maybe_warm(AFTER_THE_CLOSE.replace(tzinfo=rp.ET)) is False       # busy: nothing is started
    assert len(asked) == 1 and started == []


# ---------------------------------------------------------------- nothing leaves this machine

class TestNothingLeavesThisMachine:
    @pytest.mark.parametrize("host", [None, "", "localhost", "127.0.0.1", "127.0.0.53", "::1", "0.0.0.0", "::",
                                      b"localhost", b"127.0.0.1", "::1%lo0", "LOCALHOST", "localhost.", "Localhost.",
                                      "fe80::1%lo0", "fe80::1%lo", b"fe80::1%lo0"])
    def test_this_machine(self, host):
        assert conftest.is_this_machine(host) is True

    @pytest.mark.parametrize("host", [
        "data.alpaca.markets", "api.telegram.org", b"example.com", "8.8.8.8", "192.168.1.10", "10.0.0.5",
        "169.254.169.254", "2001:db8::1", "localhost.example.com", "127.example.com", "127.0.0.1.example.com",
        "0", "notlocalhost", "localhost.localdomain", ".", "127.1", "fe80::1", "fe80::1%en0", "fe80::2%eth0",
        "2001:db8::1%lo0",
    ])
    def test_another_machine(self, host):
        assert conftest.is_this_machine(host) is False

    def test_a_lookup_elsewhere_is_refused_and_put_on_record(self, refused, nothing_leaves):
        with pytest.raises(socket.gaierror) as e:
            conftest.refuse_lookup("data.alpaca.markets", 443)
        assert e.value.errno == socket.EAI_NONAME and "tests may not use the network: data.alpaca.markets" in str(e.value)
        with pytest.raises(socket.gaierror):
            conftest.refuse_lookup(b"example.com", 80, proto=socket.IPPROTO_TCP)
        assert conftest.NETWORK_TRIED[-2:] == [("data.alpaca.markets", threading.current_thread().name),
                                               ("example.com", threading.current_thread().name)]
        assert refused() == ["data.alpaca.markets", "example.com"] and nothing_leaves == []
        with pytest.raises(OSError, match="stopped by the test"):       # this machine: handed on to the real lookup
            conftest.refuse_lookup("localhost", 80)
        assert nothing_leaves == ["localhost"] and refused() == []

    @pytest.mark.parametrize("lookup, real", [("refuse_host_by_name", "_real_gethostbyname"),
                                              ("refuse_host_by_name_ex", "_real_gethostbyname_ex")])
    def test_the_older_lookups_by_name_are_refused_too(self, refused, nothing_leaves, monkeypatch, lookup, real):
        with pytest.raises(socket.gaierror) as e:
            getattr(conftest, lookup)("data.alpaca.markets")
        assert e.value.errno == socket.EAI_NONAME and "tests may not use the network: data.alpaca.markets" in str(e.value)
        assert refused() == ["data.alpaca.markets"] and nothing_leaves == []
        with pytest.raises(OSError, match="stopped by the test"):
            getattr(conftest, lookup)(b"localhost")
        assert nothing_leaves == [b"localhost"] and refused() == []
        monkeypatch.setattr(conftest, real, lambda host: ("its own answer", host))      # and to its own real one
        assert getattr(conftest, lookup)("localhost") == ("its own answer", "localhost")

    def test_a_send_on_this_machine_is_handed_on_whole(self, refused, monkeypatch):
        monkeypatch.setattr(conftest, "_real_sendto", lambda *args: args)
        here = ("127.0.0.1", 9)
        assert conftest.refuse_sendto("a socket", b"x", here) == ("a socket", b"x", here)
        assert conftest.refuse_sendto("a socket", b"x", 64, here) == ("a socket", b"x", 64, here)      # with its flags
        assert refused() == []

    def test_a_send_to_an_address_elsewhere_is_refused_and_put_on_record(self, refused, nothing_leaves):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            for send in (lambda: conftest.refuse_sendto(sock, b"x", ("192.0.2.1", 53)),
                         lambda: conftest.refuse_sendto(sock, b"x", 0, ("standin.invalid", 53))):
                with pytest.raises(OSError) as e:
                    send()
                assert e.value.errno == errno.ENETUNREACH
            assert refused() == ["192.0.2.1", "standin.invalid"] and nothing_leaves == []
            for rest in ((("127.0.0.1", 9),), (0, ("127.0.0.1", 9))):
                with pytest.raises(OSError, match="stopped by the test"):
                    conftest.refuse_sendto(sock, b"x", *rest)               # this machine: handed on, flags and all
        assert nothing_leaves == [("127.0.0.1", 9)] * 2 and refused() == []

    @pytest.mark.parametrize("url, host", [
        (b"https://query1.finance.yahoo.com/v8/finance/chart/AAPL", "query1.finance.yahoo.com"),
        ("http://127.0.0.1:8000/x", "127.0.0.1"), ("http://[::1]:8000/", "::1"), ("HTTPS://Example.COM", "example.com"),
        ("https://someone:word@example.com:8443/x", "example.com"),
        ("example.com/path", "example.com"), ("localhost:8000/x", "localhost"), ("//example.com/x", "example.com"),
        ("", ""), ("http://[not-an-address", "http://[not-an-address"),
        (b"http:///standin.invalid:80/x", "http:///standin.invalid:80/x"), ("https://", "https://"),
    ])
    def test_the_host_a_request_names(self, url, host):
        assert conftest.host_of(url) == host

    def test_a_request_through_curl_cffi_is_refused_and_put_on_record(self, refused, nothing_leaves):
        """curl_cffi (yfinance reads through it) looks names up and connects
        by itself, past the socket module: its requests stop where each sets
        its address."""
        curl_cffi = pytest.importorskip("curl_cffi")
        assert curl_cffi.Curl.setopt is conftest.refuse_curl_request          # in place first, then tried
        curl = curl_cffi.Curl()
        try:
            for url in (b"https://query1.finance.yahoo.com/v8/x", "http://192.0.2.1/", b"example.com/path",
                        "http:///standin.invalid/"):
                with pytest.raises(ConnectionRefusedError) as e:
                    curl.setopt(curl_cffi.CurlOpt.URL, url)
                assert e.value.errno == errno.ECONNREFUSED
            # the last names no host to Python, and standin.invalid to curl
            assert refused() == ["query1.finance.yahoo.com", "192.0.2.1", "example.com", "http:///standin.invalid/"]
            assert nothing_leaves == []
            with pytest.raises(OSError, match="stopped by the test"):
                curl.setopt(curl_cffi.CurlOpt.URL, b"http://127.0.0.1:9/")    # this machine: handed on
            assert nothing_leaves == [b"http://127.0.0.1:9/"]
            curl.setopt(curl_cffi.CurlOpt.TIMEOUT_MS, 500)                    # a setting that is no address: curl's own
        finally:
            curl.close()
        with pytest.raises(ConnectionRefusedError):
            curl_cffi.requests.Session().get("https://standin.invalid/quote", timeout=2)
        assert refused() == ["standin.invalid"] and len(nothing_leaves) == 1

    def test_curl_cffi_can_still_reach_this_machine(self, refused):
        curl_cffi = pytest.importorskip("curl_cffi")
        import http.server

        class Hello(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"hi")

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Hello)
        serving = threading.Thread(target=server.handle_request, name="a-local-server", daemon=True)
        serving.start()
        try:
            answer = curl_cffi.requests.get(f"http://127.0.0.1:{server.server_address[1]}/", timeout=5)
            assert (answer.status_code, answer.text) == (200, "hi")
        finally:
            serving.join(5)
            server.server_close()
        assert refused() == []

    def test_a_connection_elsewhere_is_refused_and_put_on_record(self, refused, nothing_leaves):
        with socket.socket() as sock:
            with pytest.raises(ConnectionRefusedError) as e:
                conftest.refuse_connect(sock, ("192.0.2.1", 443))
            assert e.value.errno == errno.ECONNREFUSED
            assert conftest.refuse_connect_ex(sock, ("192.0.2.2", 443)) == errno.ECONNREFUSED
            assert refused() == ["192.0.2.1", "192.0.2.2"] and nothing_leaves == []
            for call in (conftest.refuse_connect, conftest.refuse_connect_ex):
                with pytest.raises(OSError, match="stopped by the test"):
                    call(sock, ("127.0.0.1", 9))                        # this machine: handed on
                with pytest.raises(OSError, match="stopped by the test"):
                    call(sock, "/tmp/a-socket-file")                    # a path is on this machine
        assert nothing_leaves == [("127.0.0.1", 9), "/tmp/a-socket-file"] * 2 and refused() == []

    def test_the_thread_that_tried_is_on_record(self, refused, nothing_leaves):
        def go():
            try:
                conftest.refuse_lookup("standin.invalid", 443)
            except OSError:
                pass

        t = threading.Thread(target=go, name="a-worker")
        t.start()
        t.join(5)
        assert conftest.NETWORK_TRIED[-1] == ("standin.invalid", "a-worker")
        assert refused() == ["standin.invalid"]

    def test_the_refusal_is_in_place_for_the_whole_run(self, refused, nothing_leaves):
        """In place first, then tried: were it missing, nothing below runs."""
        assert socket.getaddrinfo is conftest.refuse_lookup
        assert socket.gethostbyname is conftest.refuse_host_by_name
        assert socket.gethostbyname_ex is conftest.refuse_host_by_name_ex
        assert socket.socket.connect is conftest.refuse_connect
        assert socket.socket.connect_ex is conftest.refuse_connect_ex
        assert socket.socket.sendto is conftest.refuse_sendto
        assert (os.environ["NO_PROXY"], os.environ["no_proxy"]) == ("*", "*")
        with pytest.raises(socket.gaierror):
            socket.create_connection(("standin.invalid", 443), timeout=1)
        for lookup in (socket.gethostbyname, socket.gethostbyname_ex):
            with pytest.raises(socket.gaierror):
                lookup("standin.invalid")
        with socket.socket() as sock:
            with pytest.raises(ConnectionRefusedError):
                sock.connect(("192.0.2.1", 443))
            assert sock.connect_ex(("192.0.2.2", 443)) == errno.ECONNREFUSED
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            with pytest.raises(OSError):
                sock.sendto(b"x", ("192.0.2.3", 53))
        assert refused() == ["standin.invalid"] * 3 + ["192.0.2.1", "192.0.2.2", "192.0.2.3"] and nothing_leaves == []

    def test_set_up_twice_nothing_is_wrapped_twice(self):
        conftest.pytest_configure(None)
        assert socket.getaddrinfo is conftest.refuse_lookup and conftest._real_getaddrinfo is not conftest.refuse_lookup
        assert conftest._real_curl_setopt is not conftest.refuse_curl_request

    def test_an_address_of_the_newer_kind_is_refused_too(self, refused, nothing_leaves):
        """An IPv6 address comes with two parts more than (host, port)."""
        there, here = ("2001:db8::1", 443, 0, 0), ("::1", 9, 0, 0)
        with socket.socket() as sock:
            with pytest.raises(ConnectionRefusedError):
                conftest.refuse_connect(sock, there)
            assert conftest.refuse_connect_ex(sock, there) == errno.ECONNREFUSED
            with pytest.raises(OSError):
                conftest.refuse_sendto(sock, b"x", there)
            assert refused() == ["2001:db8::1"] * 3 and nothing_leaves == []
            for call in (lambda: conftest.refuse_connect(sock, here), lambda: conftest.refuse_connect_ex(sock, here),
                         lambda: conftest.refuse_sendto(sock, b"x", here)):
                with pytest.raises(OSError, match="stopped by the test"):
                    call()
        assert nothing_leaves == [here] * 3 and refused() == []

    def test_this_machine_can_still_be_reached(self, refused):
        with socket.create_server(("127.0.0.1", 0)) as server:
            port = server.getsockname()[1]
            with socket.create_connection(("localhost", port), timeout=5) as there:
                here, _ = server.accept()
                with here:
                    there.sendall(b"ping")
                    assert here.recv(4) == b"ping"
        assert refused() == []

    def test_a_test_that_tries_the_network_fails_even_when_it_swallows_the_refusal(self, tmp_path):
        """The check itself, on a test file of its own run by a child pytest
        with this suite's setup loaded (a check that cannot fail checks
        nothing). The child looks first that the refusal is in place."""
        code, out = child_run(tmp_path, """
            def test_it_swallows_the_refusal():
                assert socket.getaddrinfo is conftest.refuse_lookup
                try:
                    socket.create_connection(("standin.invalid", 443), timeout=1)
                except OSError:
                    pass

            def test_the_one_after_it_tries_nothing():
                pass
        """)
        assert code == 1, out[-1500:]
        assert "the test tried the network (refused): standin.invalid [MainThread]" in out
        assert "ERROR at teardown of test_it_swallows_the_refusal" in out
        # both tests passed; the ending of the first did not, and the second is not held to the first's attempt
        assert "2 passed, 1 error" in out
        assert "the network was tried in test_child.py::test_it_swallows_the_refusal (refused): standin.invalid" in out
        assert "after the run ended" not in out and "after the last test" not in out          # said of later attempts only

    def test_a_test_that_stays_on_this_machine_passes(self, tmp_path):
        code, out = child_run(tmp_path, """
            import socket

            def test_it_talks_to_itself():
                with socket.create_server(("127.0.0.1", 0)) as server:
                    with socket.create_connection(("127.0.0.1", server.getsockname()[1]), timeout=5):
                        pass
        """, stops=False)
        assert code == 0 and "1 passed" in out, out[-1500:]

    def test_what_a_thread_tries_while_it_is_waited_for_counts_against_its_own_test(self, tmp_path):
        """One of the app's threads, started by a test that then ends, tries
        while the test's ending waits for it. The network check ends after
        that wait: it once ended before it, and the attempt failed no test."""
        code, out = child_run(tmp_path, """
            import threading, time

            def go():
                time.sleep(0.3)                  # the test has ended by now, and its thread is being waited for
                try:
                    socket.getaddrinfo("standin.invalid", 443)
                except OSError:
                    pass

            def test_it_starts_a_thread_and_ends():
                assert socket.getaddrinfo is conftest.refuse_lookup
                threading.Thread(target=go, name="btc-open-refresh", daemon=True).start()

            def test_the_one_after_it_tries_nothing():
                pass
        """)
        assert code == 1, out[-1500:]
        assert "ERROR at teardown of test_it_starts_a_thread_and_ends" in out
        assert "the test tried the network (refused): standin.invalid [btc-open-refresh]" in out
        assert "2 passed, 1 error" in out

    def test_what_a_thread_left_behind_tries_later_goes_to_the_test_then_running_and_names_the_thread(self, tmp_path):
        """A thread that is not one of the app's is not waited for. What it
        tries during the next test is not dropped: that test fails, and the
        thread's name with the host says where to look."""
        code, out = child_run(tmp_path, """
            import threading, time

            def go():
                time.sleep(0.4)
                try:
                    socket.getaddrinfo("standin.invalid", 443)
                except OSError:
                    pass

            def test_it_leaves_a_thread_of_its_own():
                assert socket.getaddrinfo is conftest.refuse_lookup
                threading.Thread(target=go, name="a-worker", daemon=True).start()

            def test_the_one_after_it():
                time.sleep(0.9)
        """)
        assert code == 1, out[-1500:]
        assert "ERROR at teardown of test_the_one_after_it" in out
        assert "the test tried the network (refused): standin.invalid [a-worker]" in out
        assert "2 passed, 1 error" in out

    def test_a_test_file_that_tries_while_it_is_read_stops_the_run(self, tmp_path):
        """The refusals are in place before the first test file is read, and
        an attempt made then has no test to answer for it."""
        code, out = child_run(tmp_path, """
            assert socket.getaddrinfo is conftest.refuse_lookup
            try:
                socket.getaddrinfo("standin.invalid", 443)           # while the file is read, before any test
            except OSError:
                pass

            def test_it_would_have_passed():
                pass
        """)
        assert code == 1, out[-1500:]
        assert "the network was tried while the test files were read (refused): standin.invalid [MainThread]" in out
        assert "passed" not in out

    def test_an_attempt_after_the_last_test_fails_the_run(self, tmp_path):
        code, out = child_run(tmp_path, """
            import pytest

            @pytest.fixture(scope="session", autouse=True)
            def tries_when_the_run_ends():
                yield
                try:
                    socket.getaddrinfo("standin.invalid", 443)
                except OSError:
                    pass

            def test_it_passes():
                assert socket.getaddrinfo is conftest.refuse_lookup
        """)
        assert code == 1, out[-1500:]
        assert "the network was tried after the last test (refused): standin.invalid [MainThread]" in out
        assert "1 passed" in out and "error" not in out.splitlines()[-1]

    def test_a_thread_that_outlives_the_run_is_still_refused(self, tmp_path):
        """Python waits for a thread and for a pool's queue after pytest has
        ended. The refusals were once taken away before that, and what a test
        had left behind then reached the network with nothing said."""
        code, out = child_run(tmp_path, """
            import sys, threading, time
            from concurrent.futures import ThreadPoolExecutor

            def go(host):
                give_up = time.monotonic() + 20
                while not conftest._run.get("over") and time.monotonic() < give_up:
                    time.sleep(0.02)
                time.sleep(0.7)                                       # pytest has ended by now
                if socket.getaddrinfo is not conftest.refuse_lookup:  # looked at first: nothing is tried without it
                    print("NOT REFUSED ANY MORE", host, file=sys.__stderr__, flush=True)
                    return
                try:
                    socket.getaddrinfo(host, 443)
                except OSError:
                    pass

            def test_it_leaves_a_thread():
                threading.Thread(target=go, args=("thread.invalid",), name="a-worker").start()

            def test_it_leaves_a_pool_with_one_at_work_and_one_waiting():
                pool = ThreadPoolExecutor(1, thread_name_prefix="a-pool")
                pool.submit(go, "at-work.invalid")
                pool.submit(go, "waiting.invalid")
        """)
        assert "2 passed" in out and "NOT REFUSED ANY MORE" not in out, out[-1500:]
        said = "the network was tried after the run ended (refused): "
        assert sorted(line for line in out.splitlines() if line.startswith(said)) == [
            said + "at-work.invalid [a-pool_0]", said + "thread.invalid [a-worker]", said + "waiting.invalid [a-pool_0]"]
        assert code == 0                    # given before they tried: this is all that can be said by then

    def test_two_runs_in_one_process_each_answer_for_their_own_attempts(self, tmp_path):
        (tmp_path / "test_tries.py").write_text(CHILD_STOPS + textwrap.dedent("""
            import pytest

            @pytest.mark.parametrize("host", ["one.invalid", "two.invalid"])
            def test_it_tries(host):
                assert socket.getaddrinfo is conftest.refuse_lookup
                with pytest.raises(OSError):
                    socket.getaddrinfo(host, 443)
        """))
        (tmp_path / "test_clean.py").write_text("def test_it_tries_nothing():\n    pass\n")
        (tmp_path / "runs.py").write_text(textwrap.dedent("""
            import sys
            import pytest
            for name in ("test_clean.py", "test_tries.py", "test_clean.py"):
                print("RUN", name, flush=True)
                code = pytest.main([name, "-q", "-p", "no:cacheprovider", "-p", "tests.conftest", "--rootdir", ".", "-c", "/dev/null"])
                print("CODE", int(code), flush=True)
        """))
        r = subprocess.run([sys.executable, "runs.py"], cwd=tmp_path, env={**os.environ, "PYTHONPATH": str(ROOT)},
                           capture_output=True, text=True, timeout=120)
        before, tries, after = (r.stdout + r.stderr).split("RUN ")[1:4]
        assert "CODE 0" in before and "CODE 1" in tries and "CODE 0" in after, r.stdout[-2500:]
        for host in ("one.invalid", "two.invalid"):                # each test that tried is named, not the last alone
            assert f"the network was tried in test_tries.py::test_it_tries[{host}] (refused): {host} [MainThread]" in tries
        assert "the network was tried" not in before and "the network was tried" not in after
        assert "after the run ended" not in r.stdout + r.stderr

    def test_an_attempt_in_a_test_expected_to_fail_fails_the_run(self, tmp_path):
        """The failure the attempt causes is taken for the expected one."""
        code, out = child_run(tmp_path, """
            import pytest

            @pytest.mark.xfail(reason="not done yet")
            def test_not_done_yet():
                assert socket.getaddrinfo is conftest.refuse_lookup
                try:
                    socket.getaddrinfo("standin.invalid", 443)
                except OSError:
                    pass
                assert False
        """)
        assert code == 1, out[-1500:]
        assert "xfailed" in out and "failed," not in out
        assert "the network was tried in test_child.py::test_not_done_yet (refused): standin.invalid [MainThread]" in out

    def test_a_child_run_is_read_the_same_whatever_the_machine_asks_of_pytest(self, tmp_path, monkeypatch):
        for name, value in {"FORCE_COLOR": "1", "PY_COLORS": "1", "PYTEST_ADDOPTS": "--color=yes --tb=no"}.items():
            monkeypatch.setenv(name, value)
        code, out = child_run(tmp_path, """
            def test_it_fails():
                assert 1 == 2
        """)
        assert code == 1 and "assert 1 == 2" in out and "\x1b[" not in out

    def test_a_proxy_set_on_the_machine_is_not_handed_the_request(self, tmp_path):
        """With a proxy the request would go to the proxy (here an address on
        this machine where nothing listens), and the service's own name
        would never be looked up, refused or put on record."""
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", 0))
            proxy = f"http://127.0.0.1:{taken.getsockname()[1]}"          # closed again below: nothing listens there
        code, out = child_run(tmp_path, """
            import os
            import requests

            def test_a_read_that_swallows_what_went_wrong():
                assert socket.getaddrinfo is conftest.refuse_lookup
                assert os.environ["HTTPS_PROXY"].startswith("http://127.0.0.1:")
                try:
                    requests.get("https://standin.invalid/quote", timeout=2)
                except Exception:
                    pass
        """, HTTPS_PROXY=proxy, HTTP_PROXY=proxy, https_proxy=proxy, http_proxy=proxy)
        assert code == 1, out[-1500:]
        assert "the test tried the network (refused): standin.invalid [MainThread]" in out
        assert "1 passed, 1 error" in out

    def test_the_apps_own_read_through_yfinance_is_refused_and_fails_its_test(self, tmp_path):
        """The profile screener reads yfinance with no key, and yfinance
        sends through curl_cffi. The app swallows what goes wrong there, so
        only the record says a read was tried."""
        pytest.importorskip("curl_cffi")
        pytest.importorskip("yfinance")
        code, out = child_run(tmp_path, """
            import curl_cffi
            import yfinance

            def test_the_profile_screener_reads(tmp_path):
                assert curl_cffi.Curl.setopt is conftest.refuse_curl_request
                yfinance.set_tz_cache_location(str(tmp_path / "yfinance"))     # its own files, not the user's
                from src.scanner import profile_screener
                assert isinstance(profile_screener._fetch_all(["AAPL"]), list)
        """)
        assert code == 1, out[-1500:]
        assert "the test tried the network (refused): " in out and ".yahoo.com [" in out
        assert "1 passed, 1 error" in out


# ---------------------------------------------------------------- background work left running

def held(name):
    """A thread of that name, running until `release` is set."""
    release = threading.Event()
    t = threading.Thread(target=release.wait, name=name, daemon=True)
    t.start()
    return t, release


class TestBackgroundWorkLeftRunning:
    @pytest.mark.parametrize("name", conftest.APP_THREADS)
    def test_a_thread_of_the_apps_still_running_is_named(self, name):
        before = set(threading.enumerate())
        loose, release = held(name)
        other, release_other = held("AnyIO worker thread")
        try:
            assert conftest.app_threads_left(before, wait=0.05) == [name]
            assert conftest.app_threads_left({*before, loose}, wait=0.05) == []        # it was there before the test
        finally:
            release.set()
            release_other.set()
            loose.join(5)
            other.join(5)
        assert conftest.app_threads_left(before, wait=0.05) == []

    def test_a_thread_given_the_ident_of_one_that_ended_is_still_seen(self):
        """A thread's ident is handed to a later thread once its own thread
        has ended. Told apart by ident, a thread left running passed for one
        that was already there whenever some other thread ended during the
        test: so the threads are remembered themselves."""
        reused = False
        for _ in range(20):
            gone = [held("somebody-elses") for _ in range(8)]
            before = set(threading.enumerate())
            idents = {t.ident for t, _ in gone}
            for t, release_gone in gone:
                release_gone.set()
                t.join(5)
            loose, release = held("what-followed")
            try:
                reused = loose.ident in idents
                assert conftest.app_threads_left(before, wait=0.01) == ["what-followed"]
            finally:
                release.set()
                loose.join(5)
            if reused:
                break
        if not reused:
            pytest.skip("no thread was given an ended thread's ident in 20 rounds on this machine")

    def test_several_left_running_are_named_in_order_within_one_wait(self):
        before = set(threading.enumerate())
        threads = [held(name) for name in ("v-bottoms", "btc-open-refresh", "whole-market", "btc-open-refresh")]
        try:
            started = time.monotonic()
            left = conftest.app_threads_left(before, wait=0.3)
            took = time.monotonic() - started
        finally:
            for t, release in threads:
                release.set()
                t.join(5)
        assert left == ["btc-open-refresh", "btc-open-refresh", "v-bottoms", "whole-market"]
        assert 0.3 <= took < 1.0, took               # the wait is for all of them together, not for each (1.2 s)

    def test_a_thread_that_ends_in_time_is_waited_for(self):
        before = set(threading.enumerate())
        brief, release = held("btc-open-redis")
        threading.Timer(0.1, release.set).start()
        assert conftest.app_threads_left(before, wait=5) == []
        assert not brief.is_alive()

    def test_every_thread_the_app_names_is_on_the_list(self):
        """A new background thread with a name must be added to the list, or
        the check would not see it; one with no name (a Timer has none) is
        not seen at all, so the only ones allowed are the loops started in
        main.lifespan (no test starts the app up). This reads the source for
        calls spelled Thread(...) or Timer(...): a thread class under
        another name is not seen."""
        def thread_calls(tree):                        # by spelling: Thread(...) or Timer(...), with or without `threading.`
            return [n for n in ast.walk(tree) if isinstance(n, ast.Call)
                    and getattr(n.func, "attr", getattr(n.func, "id", "")) in ("Thread", "Timer")]

        named, unnamed, at_startup = set(), set(), set()
        for path in sorted((ROOT / "src").rglob("*.py")):
            file, tree = path.relative_to(ROOT).as_posix(), ast.parse(path.read_text())
            for call in thread_calls(tree):
                names = [kw.value for kw in call.keywords if kw.arg == "name"]
                if not names:
                    unnamed.add((file, call.lineno))
                for value in names:
                    assert isinstance(value, ast.Constant), f"{file}: a thread named by an expression"
                    named.add(value.value)
            if file == "src/main.py":
                lifespan = [n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "lifespan"]
                assert len(lifespan) == 1
                at_startup = {(file, call.lineno) for call in thread_calls(lifespan[0])}
        assert named == set(conftest.APP_THREADS)
        assert list(conftest.APP_THREADS) == sorted(conftest.APP_THREADS)
        assert unnamed and unnamed == at_startup

    def test_no_test_starts_the_app_up(self):
        """The startup loops have no name, so the check above cannot see
        them: nothing in the tests may run the app's lifespan. This reads
        the test files for `with TestClient(...)`, the usual way to run it."""
        for path in sorted((ROOT / "tests").glob("*.py")):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, (ast.With, ast.AsyncWith)):
                    for item in node.items:
                        call = item.context_expr
                        name = getattr(getattr(call, "func", None), "id", getattr(getattr(call, "func", None), "attr", ""))
                        assert name != "TestClient", f"{path.name}:{node.lineno}: `with TestClient(...)` runs the lifespan"

    @pytest.mark.parametrize("name, sleeps, wait, passes", [
        ("what-followed", 30, 0.3, False),         # one of the app's, still running: the test fails
        ("overnight-refresh", 30, 0.3, False),     # whichever of them it is
        ("what-followed", 0, None, True),          # one that has ended
        ("btc-open-redis", 0.4, None, True),       # one that ends while it is waited for (the wait as it is set)
        ("somebody-elses", 30, 0.3, True),         # not one of the app's
    ])
    def test_a_test_that_leaves_one_running_fails(self, tmp_path, name, sleeps, wait, passes):
        """The check itself, on a test file of its own run by a child pytest
        with this suite's setup loaded. Where the thread never ends the wait
        is cut short to keep this quick."""
        shorter = f"conftest.LEFT_RUNNING_WAIT = {wait!r}" if wait is not None else ""
        code, out = child_run(tmp_path, f"""
            import threading, time
            from tests import conftest

            {shorter}

            def test_it_starts_a_thread_and_ends():
                threading.Thread(target=time.sleep, args=({sleeps},), name={name!r}, daemon=True).start()
        """)
        if passes:
            assert code == 0 and "1 passed" in out, out[-1500:]
        else:
            assert code == 1, out[-1500:]
            assert f"the test left the app's background work running: {name}" in out
            assert "1 passed, 1 error" in out                      # the test itself passed; its ending did not
