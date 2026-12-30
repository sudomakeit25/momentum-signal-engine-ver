"""Shared test setup.

Telegram credentials are blanked for every test, so a TELEGRAM_BOT_TOKEN in a
local .env can never make the suite post to a real chat. Tests that exercise
Telegram set their own fake credentials and a fake HTTP client. The same goes
for Redis, SMS, the broker's keys and the data keys.

Beyond the keys, a test may not reach another machine. From before the first
test file is read until the process ends:

* a lookup by name (getaddrinfo, gethostbyname, gethostbyname_ex), a
  connection (connect, connect_ex) and a send to an address (sendto) made
  through Python's socket module is refused unless it is to this machine;
* so is a request through curl_cffi, which brings network code of its own
  that does not pass through that module (yfinance reads through it);
* a proxy set on the machine is not used, so what is refused, and named, is
  the service itself.

Every attempt is put on record and the test it was made in fails, also when
the code swallowed the refusal; a run with an attempt that no failed test
answers for (made while the files were read, after the last test, or in a
test expected to fail) fails itself. One made by a thread that outlives the
run is refused and said, but the exit code is given by then. Outside this, so
not to be counted on: a subprocess, a reverse lookup (gethostbyaddr,
getnameinfo), sendmsg, a redirect curl follows by itself from a server on this
machine, and any other library that brings network code of its own.

And no test may leave the app's background work running after it.
"""

import errno
import ipaddress
import os
import socket
import threading
import time
from urllib.parse import urlsplit

import pytest

# The background threads the app starts by name (tests/test_suite_guards.py
# checks this list against the source, and that the only threads without a
# name are the loops started in main.lifespan). One left running after its
# test goes on with the real settings once the test's stand-ins are undone.
APP_THREADS = ("btc-open-redis", "btc-open-refresh", "morning-message", "morning-part", "news-line", "next-green", "overnight-refresh", "public-feed",
               "v-bottoms", "what-followed", "whole-market")
LEFT_RUNNING_WAIT = 2.0     # seconds a thread started in a test is given to finish

# Every attempt to reach another machine that was refused in this run:
# (host, the thread that tried). The first `_answered_for` of them have been
# put to a test already.
NETWORK_TRIED: list[tuple[str, str]] = []
_answered_for = 0
_real_getaddrinfo = socket.getaddrinfo
_real_gethostbyname = socket.gethostbyname
_real_gethostbyname_ex = socket.gethostbyname_ex
_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex
_real_sendto = socket.socket.sendto
_real_curl_setopt = None      # curl_cffi's Curl.setopt and its option for a request's address,
_CURL_URL = None              # where curl_cffi is installed (set when the run starts)
_run: dict = {}               # how far this run is: "in_place", "in_tests", "over", "tried"


def _text(host) -> str:
    return host.decode("ascii", "replace") if isinstance(host, (bytes, bytearray)) else str(host)


def is_this_machine(host) -> bool:
    """A name or address that stays on this machine: no host at all, the
    loopback name and addresses, the "any" address a server binds to, and the
    loopback interface's own link-local address (some hosts files give
    localhost that one too). Another spelling of this machine (its own name,
    127.1) counts as another machine: refused, which is the safe side."""
    if host is None:
        return True
    name = _text(host)
    if name == "" or name.lower().rstrip(".") == "localhost":
        return True
    try:
        address = ipaddress.ip_address(name)
    except ValueError:
        return False
    if address.is_loopback or address.is_unspecified:
        return True
    return address.is_link_local and getattr(address, "scope_id", None) in ("lo0", "lo")


def _refused(host) -> str:
    name = _text(host)
    NETWORK_TRIED.append((name, threading.current_thread().name))
    if _run.get("over"):            # no test and no summary will name it any more
        line = f"the network was tried after the run ended (refused): {name} [{threading.current_thread().name}]\n"
        try:                        # straight to the screen: a print from a thread while Python shuts down can crash it
            os.write(2, line.encode("utf-8", "replace"))
        except OSError:
            pass
    return f"tests may not use the network: {name}"


def refuse_lookup(host, *args, **kwargs):
    """socket.getaddrinfo for a test run: only this machine is looked up."""
    if is_this_machine(host):
        return _real_getaddrinfo(host, *args, **kwargs)
    raise socket.gaierror(socket.EAI_NONAME, _refused(host))


def refuse_host_by_name(host):
    """socket.gethostbyname for a test run."""
    if is_this_machine(host):
        return _real_gethostbyname(host)
    raise socket.gaierror(socket.EAI_NONAME, _refused(host))


def refuse_host_by_name_ex(host):
    """socket.gethostbyname_ex for a test run."""
    if is_this_machine(host):
        return _real_gethostbyname_ex(host)
    raise socket.gaierror(socket.EAI_NONAME, _refused(host))


def refuse_connect(sock, address):
    """socket.connect for a test run. An address that is not (host, port, ...)
    is a path on this machine."""
    if isinstance(address, tuple) and not is_this_machine(address[0]):
        raise ConnectionRefusedError(errno.ECONNREFUSED, _refused(address[0]))
    return _real_connect(sock, address)


def refuse_connect_ex(sock, address):
    if isinstance(address, tuple) and not is_this_machine(address[0]):
        _refused(address[0])
        return errno.ECONNREFUSED
    return _real_connect_ex(sock, address)


def refuse_sendto(sock, data, *rest):
    """socket.sendto for a test run: sendto(data, address) or
    sendto(data, flags, address), on a socket that was not connected first."""
    address = rest[-1] if rest else None
    if isinstance(address, tuple) and not is_this_machine(address[0]):
        raise OSError(errno.ENETUNREACH, _refused(address[0]))
    return _real_sendto(sock, data, *rest)


def host_of(url) -> str | None:
    """The host a URL names; with no scheme, its first part. One that names
    no host this can read stands for itself, and so is refused: curl may still
    find one in it (http:///name/ is http://name/ to curl)."""
    text = _text(url)
    try:
        return urlsplit(text if "://" in text else "//" + text.lstrip("/")).hostname or text
    except ValueError:
        return text


def refuse_curl_request(curl, option, value):
    """curl_cffi's Curl.setopt for a test run. Every request of its sessions
    sets its address through it, and that is where one to another machine
    stops: libcurl looks names up and connects by itself, past the socket
    module."""
    if option == _CURL_URL and not is_this_machine(host_of(value)):
        raise ConnectionRefusedError(errno.ECONNREFUSED, _refused(host_of(value)))
    return _real_curl_setopt(curl, option, value)


def pytest_configure(config):
    """The refusals go in when the run starts, before any test file is read,
    and are never taken away: a file that tries while it is imported and a
    thread a test left behind are refused too, whenever they try. (Python
    waits for such threads, and runs what is still queued in a pool, after
    pytest has ended, when the keys are no longer blank either.) Blank keys
    stop what needs a key; this stops the rest (the broker's crypto bars and
    other reads that need none, a key nobody thought to blank, a new service)."""
    global _real_curl_setopt, _CURL_URL
    if _run.get("in_place"):
        return
    patches = pytest.MonkeyPatch()          # for its checks only: it is not undone
    patches.setattr(socket, "getaddrinfo", refuse_lookup)
    patches.setattr(socket, "gethostbyname", refuse_host_by_name)
    patches.setattr(socket, "gethostbyname_ex", refuse_host_by_name_ex)
    patches.setattr(socket.socket, "connect", refuse_connect)
    patches.setattr(socket.socket, "connect_ex", refuse_connect_ex)
    patches.setattr(socket.socket, "sendto", refuse_sendto)
    try:
        import curl_cffi
    except ImportError:             # not installed: nothing of its kind to refuse
        pass
    else:
        _real_curl_setopt, _CURL_URL = curl_cffi.Curl.setopt, curl_cffi.CurlOpt.URL
        patches.setattr(curl_cffi.Curl, "setopt", refuse_curl_request)
    # A proxy would be handed the request, and the lookup refused would be the
    # proxy's, or none at all with the proxy on this machine.
    patches.setenv("NO_PROXY", "*")
    patches.setenv("no_proxy", "*")
    _run["in_place"] = True


def pytest_sessionstart(session):
    """A second run in the same process (pytest.main called twice) answers
    for its own attempts only."""
    for of_the_last_run in ("in_tests", "over", "tried"):
        _run.pop(of_the_last_run, None)


def not_yet_answered_for() -> list[str]:
    """The refused attempts no test has been held to yet, each as
    "host [the thread that tried]"; they count as answered for from here."""
    global _answered_for
    fresh = NETWORK_TRIED[_answered_for:]
    _answered_for = len(NETWORK_TRIED)
    return sorted({f"{host} [{thread}]" for host, thread in fresh})


def pytest_collection_finish(session):
    """A test file that tried the network while it was read stops the run
    there: no test would answer for it."""
    tried = not_yet_answered_for()
    if tried:
        pytest.exit(f"the network was tried while the test files were read (refused): {', '.join(tried)}", returncode=1)


@pytest.fixture(autouse=True)
def _no_network(request):
    """Code that swallows the refusal and goes on would hide the attempt, so
    the test it was made in fails; the thread that tried is named with the
    host. (An attempt between two tests, by a thread the first left behind,
    goes to the second.) Stand in for the read instead."""
    yield
    tried = not_yet_answered_for()
    if tried:
        _run.setdefault("in_tests", []).append(f"in {request.node.nodeid} (refused): {', '.join(tried)}")
    assert not tried, f"the test tried the network (refused): {', '.join(tried)}"


def pytest_sessionfinish(session, exitstatus):
    """An attempt after the last test ended fails the run: no test is left to
    answer for it. So does one in a test marked as expected to fail, where the
    failure it caused was taken for the expected one."""
    _run["over"] = True             # from here an attempt says so itself
    late = not_yet_answered_for()
    _run["tried"] = _run.get("in_tests", []) + ([f"after the last test (refused): {', '.join(late)}"] if late else [])
    if _run["tried"] and session.exitstatus == 0:
        session.exitstatus = 1


def pytest_terminal_summary(terminalreporter):
    for line in _run.get("tried", []):
        terminalreporter.write_line(f"the network was tried {line}", red=True)


@pytest.fixture
def mse_logs(caplog):
    """caplog for the app's own loggers. src/main.py stops "mse" and
    "mse.notifications" from propagating to the root logger, where caplog
    listens, so without this a test that checks something is NOT logged
    passes without seeing any log at all. Pair every absence check with a
    presence check. Each line is seen once, whether main.py was imported or
    not: a logger that still propagates gets no handler of its own."""
    import logging
    loggers = [logging.getLogger(n) for n in ("mse", "mse.notifications")]
    levels = [lg.level for lg in loggers]
    for lg in loggers:
        if not lg.propagate:
            lg.addHandler(caplog.handler)
        lg.setLevel(logging.DEBUG)
    caplog.set_level(logging.DEBUG)
    try:
        yield caplog
    finally:
        for lg, level in zip(loggers, levels):
            lg.removeHandler(caplog.handler)
            lg.setLevel(level)


@pytest.fixture(autouse=True)
def _no_real_most_actives(monkeypatch):
    """The movers screen adds Alpaca's most-active list; no test may fetch
    it for real. Tests of that list replace _fetch themselves."""
    from src.data import most_actives
    monkeypatch.setattr(most_actives, "_fetch", lambda top: [])
    monkeypatch.setattr(most_actives, "_cache", {"at": 0.0, "symbols": [], "failed_at": 0.0})
    # Nor the gainers and losers lists the pattern scan adds.
    monkeypatch.setattr(most_actives, "_fetch_movers", lambda top: [])
    monkeypatch.setattr(most_actives, "_movers_cache", {"at": 0.0, "rows": [], "failed_at": 0.0})


@pytest.fixture(autouse=True)
def _no_real_extended_trades(monkeypatch):
    """The open estimate reads each stock's latest trade outside the session
    from Alpaca; no test may fetch it for real. Tests of it set their own."""
    from src.scanner import btc_open
    monkeypatch.setattr(btc_open, "_ext_trades", lambda symbols: {})


@pytest.fixture(autouse=True)
def _no_real_calendar(monkeypatch):
    """No exchange-calendar lookups over the network in tests: every weekday
    is a session closing at 16:00 unless a test sets its own (use the
    `calendar` fixture)."""
    from datetime import time as _t, timedelta
    from src.data import sessions

    def weekdays(start, end):
        out, d = {}, start
        while d <= end:
            if d.weekday() < 5:
                out[d] = _t(16, 0)
            d += timedelta(days=1)
        return out

    monkeypatch.setattr(sessions, "_read", weekdays)
    monkeypatch.setattr(sessions, "_closes", {})
    monkeypatch.setattr(sessions, "_known", None)
    monkeypatch.setattr(sessions, "_retry_at", 0.0)


@pytest.fixture
def calendar(monkeypatch):
    """Set the exchange calendar for a test: calendar({date: close time or
    None for a holiday}); every other weekday closes at 16:00. Returns the
    list of (start, end) ranges the code asked for."""
    from datetime import time as _t, timedelta
    from src.data import sessions
    asked = []

    def install(special):
        def read(start, end):
            asked.append((start, end))
            out, d = {}, start
            while d <= end:
                if d in special:
                    if special[d] is not None:
                        out[d] = special[d]
                elif d.weekday() < 5:
                    out[d] = _t(16, 0)
                d += timedelta(days=1)
            return out

        monkeypatch.setattr(sessions, "_read", read)
        monkeypatch.setattr(sessions, "_closes", {})
        monkeypatch.setattr(sessions, "_known", None)
        monkeypatch.setattr(sessions, "_retry_at", 0.0)
        return asked

    return install


@pytest.fixture(autouse=True)
def _no_real_telegram(monkeypatch):
    from config.settings import settings
    from src.notifications import dispatcher
    monkeypatch.setattr(settings, "telegram_bot_token", "")
    monkeypatch.setattr(settings, "telegram_chat_id", "")
    monkeypatch.setattr(dispatcher, "_tg_pending", [])


@pytest.fixture(autouse=True)
def _no_real_redis(monkeypatch):
    """A local .env may hold the production Upstash address; no test may
    read or write it. Code then uses its in-memory fallbacks."""
    from config.settings import settings
    monkeypatch.setattr(settings, "upstash_redis_rest_url", "")
    monkeypatch.setattr(settings, "upstash_redis_rest_token", "")


@pytest.fixture(autouse=True)
def _no_real_broker(monkeypatch):
    """A local .env may hold real Alpaca keys; no test may read the broker
    with them (the exchange calendar, bars, the screener, orders). The
    clients that need keys are built from these two settings when they are
    needed and cannot be built without them, so code takes its fallbacks.
    The crypto data client needs no key: a read through it is stopped by the
    refusal of every lookup that is not this machine, like any other. Tests
    of those paths put in their own stand-ins."""
    from config.settings import settings
    monkeypatch.setattr(settings, "alpaca_api_key", "")
    monkeypatch.setattr(settings, "alpaca_secret_key", "")


@pytest.fixture(autouse=True)
def _no_real_data_keys(monkeypatch):
    """Nor the keys of the fundamentals and news services: with one set, a
    read a test did not stand in for is tried (and refused, and the test
    fails), where without it the read is skipped. Tests of those reads set
    their own key and their own answers."""
    from config.settings import settings
    monkeypatch.setattr(settings, "fmp_api_key", "")
    monkeypatch.setattr(settings, "polygon_api_key", "")


def app_threads_left(before: set, wait: float | None = None) -> list[str]:
    """The names of the app's background threads that are not among `before`
    (the threads alive at the start) and are still running after up to `wait`
    seconds. `before` holds the threads themselves: an ident is handed to a
    later thread once its own thread has ended, so a thread that took an
    ended one's ident would pass for one that was already there."""
    started = [t for t in threading.enumerate() if t not in before and t.name in APP_THREADS]
    give_up = time.monotonic() + (LEFT_RUNNING_WAIT if wait is None else wait)
    for t in started:
        t.join(max(0.0, give_up - time.monotonic()))
    return sorted(t.name for t in started if t.is_alive())


@pytest.fixture(autouse=True)
def _no_background_work_left_running(monkeypatch, _no_network):
    """A test that starts one of the app's background threads for real and
    ends while it runs has let it loose: it goes on after the test's
    stand-ins are undone, with whatever a local .env holds. (The intraday
    loop's tests once started the real "What followed" warm-up, which went on
    reading 16 stocks' bars from the broker while the tests after it ran.)
    Stand in for the step that starts the thread, or for threading.Thread.

    The check ends before the two fixtures it asks for do. `monkeypatch`: the
    test's stand-ins are still in place while a thread is waited for.
    `_no_network`: what a thread tries while it is waited for still counts
    against this test, not the next. It knows the threads by name: the loops
    the app starts when it starts up have none, and no test starts the app
    up."""
    before = set(threading.enumerate())
    yield
    left = app_threads_left(before)
    assert not left, f"the test left the app's background work running: {', '.join(left)}"


@pytest.fixture(autouse=True)
def _fresh_map_record(monkeypatch):
    """The probability map's live record keeps module state; start each test clean."""
    from src.scanner import map_record
    monkeypatch.setattr(map_record, "_mem", {})
    monkeypatch.setattr(map_record, "_failed_at", 0.0)
    monkeypatch.setattr(map_record, "_done_for", None)
    monkeypatch.setattr(map_record, "_report_cache", None)


@pytest.fixture(autouse=True)
def _fresh_next_green(monkeypatch):
    """So does the record behind Next Green Day."""
    from src.scanner import next_green_record
    monkeypatch.setattr(next_green_record, "_mem", next_green_record._start())


@pytest.fixture(autouse=True)
def _fresh_opening_trap(monkeypatch):
    """And the one of the opening trap."""
    from src.scanner import opening_trap
    monkeypatch.setattr(opening_trap, "_mem", opening_trap._start())


@pytest.fixture(autouse=True)
def _fresh_breadth_thrust(monkeypatch):
    """And the counts of the breadth thrust."""
    from src.scanner import breadth_thrust
    monkeypatch.setattr(breadth_thrust, "_mem", breadth_thrust._start())


@pytest.fixture(autouse=True)
def _no_real_sms(monkeypatch, tmp_path):
    """A local .env may hold real Gmail, Twilio or Brevo credentials, and
    .notification_config.json the owner's phone number; no test may text
    anyone. Tests of the SMS path set fakes themselves."""
    from config.settings import settings
    from src.notifications import dispatcher
    for name in ("smtp_email", "smtp_password", "twilio_account_sid", "twilio_auth_token",
                 "twilio_from_number", "brevo_api_key", "brevo_sender_email"):
        monkeypatch.setattr(settings, name, "")
    monkeypatch.setattr(dispatcher, "_CONFIG_PATH", tmp_path / "no_notification_config.json")
    monkeypatch.setattr(dispatcher, "_last_config", None)      # the settings one test read are not another's


@pytest.fixture(autouse=True)
def _fresh_map_alerts(monkeypatch):
    """The probability map alerts keep module state; start each test clean."""
    from src.notifications import map_alerts
    monkeypatch.setattr(map_alerts, "_mem", {})
    monkeypatch.setattr(map_alerts, "_digest_done_for", None)
    monkeypatch.setattr(map_alerts, "_open_done", {})
    # No calendar lookups over the network in tests: a normal 16:00 close
    # unless a test sets its own.
    from datetime import time as _t
    monkeypatch.setattr(map_alerts, "session_close", lambda day: _t(16, 0))
