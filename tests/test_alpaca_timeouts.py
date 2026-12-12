"""Every Alpaca request carries a timeout (src/data/alpaca_timeouts.py)."""

from __future__ import annotations

import socket
import threading
import time

import pytest
import requests
from alpaca.common import rest

import src.data  # noqa: F401  (installs the timeouts)
from src.data import alpaca_timeouts as at


class _Resp:
    status_code = 200
    text = "{}"

    def raise_for_status(self):
        pass

    def json(self):
        return {}


@pytest.fixture
def sent(monkeypatch):
    calls = []

    def request(self, method, url, **kw):
        calls.append(kw)
        return _Resp()

    monkeypatch.setattr(requests.Session, "request", request)
    return calls


def _clients():
    from alpaca.data.historical import StockHistoricalDataClient
    from alpaca.data.historical.screener import ScreenerClient
    from alpaca.trading.client import TradingClient
    return [StockHistoricalDataClient("k", "s"), ScreenerClient("k", "s"), TradingClient("k", "s", paper=True)]


def test_installed_on_import():
    assert getattr(rest.RESTClient._one_request, at._MARK, False)


@pytest.mark.parametrize("client", _clients(), ids=lambda c: type(c).__name__)
def test_every_client_sends_the_timeout(sent, client):
    client.get("/anything", {})
    assert sent and sent[-1]["timeout"] == (10, 60)


def test_a_timeout_set_by_the_caller_is_kept(sent):
    c = _clients()[0]
    rest.RESTClient._one_request(c, "GET", "https://example.invalid/x", {"timeout": 3}, 0)
    assert sent[-1]["timeout"] == 3


def test_the_callers_options_are_not_changed(sent):
    c = _clients()[0]
    opts = {"headers": {"a": "b"}}
    rest.RESTClient._one_request(c, "GET", "https://example.invalid/x", opts, 0)
    assert "timeout" not in opts and sent[-1]["headers"] == {"a": "b"}


def test_installing_twice_does_not_wrap_twice():
    before = rest.RESTClient._one_request
    assert at.install() is True
    assert rest.RESTClient._one_request is before


def test_missing_sdk_method_is_reported_not_raised(monkeypatch):
    said = []
    monkeypatch.setattr(at.logger, "warning", lambda msg, *a: said.append(msg % a))
    monkeypatch.delattr(rest.RESTClient, "_one_request")
    assert at.install() is False
    assert said and "not installed" in said[0]


def test_a_server_that_never_answers_fails_in_seconds_not_minutes(monkeypatch):
    """A local socket that accepts the connection and never replies: the read
    limit ends the call (here shortened to 1 s)."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    held = []
    threading.Thread(target=lambda: held.append(srv.accept()), daemon=True).start()
    monkeypatch.setattr(at, "TIMEOUT", (1, 1))
    monkeypatch.setattr(rest.RESTClient, "_one_request", rest.RESTClient._one_request.__wrapped__)
    assert at.install() is True
    c = _clients()[0]
    t = time.time()
    with pytest.raises(requests.exceptions.Timeout):
        rest.RESTClient._one_request(c, "GET", f"http://127.0.0.1:{port}/v2/stocks/bars", {}, 0)
    assert time.time() - t < 5
    srv.close()
