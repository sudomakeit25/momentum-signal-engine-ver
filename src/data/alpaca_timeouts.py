"""A time limit on every request the Alpaca SDK makes.

alpaca-py (0.43) sends each request with no timeout, so when Alpaca does not
answer, a call waits for the operating system to give up on the connection:
about two minutes per request on Render. On 2026-12-12 Alpaca's data service
stopped answering; every probability-map request hung for 135 seconds before
failing, and a hung call inside the intraday loop would hold up everything
after it (the movers screen, the paper auto-trader, the end-of-day close).

`install()` gives every Alpaca client, wherever it is created, a connect
limit of CONNECT_SECONDS and a read limit of READ_SECONDS, unless a call sets
its own. It wraps the SDK's one request method, so a new client needs nothing
extra. If a later SDK version renames that method, the wrapper is not
installed and a warning says so; nothing else changes.
"""

from __future__ import annotations

import logging

logger = logging.getLogger("mse.alpaca_timeouts")

CONNECT_SECONDS = 10    # a healthy connection opens in well under a second
READ_SECONDS = 60       # the largest bars request (200 symbols x 200 days) answers in a few seconds
TIMEOUT = (CONNECT_SECONDS, READ_SECONDS)

_MARK = "_mse_timeout_installed"


def install() -> bool:
    """Add the default timeout to alpaca-py's requests. Safe to call more
    than once. Returns whether the wrapper is in place."""
    try:
        from alpaca.common import rest
    except Exception as e:                       # the SDK is not installed
        logger.warning("Alpaca timeouts not installed: %s", e)
        return False
    original = getattr(rest.RESTClient, "_one_request", None)
    if original is None:
        logger.warning("Alpaca timeouts not installed: RESTClient._one_request not found")
        return False
    if getattr(original, _MARK, False):
        return True

    def _one_request(self, method, url, opts, *args, **kwargs):
        opts = dict(opts or {})
        opts.setdefault("timeout", TIMEOUT)
        return original(self, method, url, opts, *args, **kwargs)

    setattr(_one_request, _MARK, True)
    _one_request.__wrapped__ = original
    rest.RESTClient._one_request = _one_request
    return True
