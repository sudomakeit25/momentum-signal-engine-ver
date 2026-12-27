"""One reader for the free public feeds (the SEC's filings, Nasdaq's trading
halts, mempool.space's mining figures, Cboe's daily closes): no key, no
account, a size limit and a limit on the whole read.

The name sent with each request is a plain one. It says nothing about who runs
this server. (data.sec.gov answers it; www.sec.gov refuses a program that
gives no contact address, so nothing here reads that host.)

The library's own time limits are for each wait, not for the whole read: a
server that sends a byte every few seconds never runs into them. So each read
has a thread of its own that is waited for only as long as the read may take.
One left behind ends itself at its next piece of data. (A host that drips its
headers, or packed data with nothing in it, can hold one for as long as it
keeps sending.) While READERS of them hang, no other is started.
"""

from __future__ import annotations

import threading
import time

import requests

HEADERS = {"User-Agent": "stock-feed-reader/1.0", "Accept-Encoding": "gzip, deflate"}
CONNECT_SECONDS, READ_SECONDS = 5, 10
WHOLE_SECONDS = 20              # one read, start to end
READERS = 8                     # reads under way at once, the ones left behind among them
PIECE = 64 * 1024
WAIT_SECONDS = 5.0              # for another caller's read, when there is nothing to show meanwhile

_free = threading.BoundedSemaphore(READERS)


class FeedError(Exception):
    """The feed did not answer, or not with something usable."""


def my_turn(lock: threading.Lock, there) -> bool:
    """Whether this caller is to read, with the lock taken: one reads at a
    time. The others go on with what is there; when `there()` says that is
    nothing, they wait for it, but not for long: requests that wait out a slow
    source would hold every thread of the server."""
    return lock.acquire(blocking=False) or (not there() and lock.acquire(timeout=WAIT_SECONDS))


def _read(url: str, max_bytes: int, whole_seconds: float, until: float) -> bytes:
    # A redirect is refused: the library would read its body to the end, with no limit.
    with requests.get(url, headers=HEADERS, timeout=(CONNECT_SECONDS, READ_SECONDS), stream=True, allow_redirects=False) as r:
        if r.status_code != 200:
            raise FeedError(f"HTTP {r.status_code}")
        body = bytearray()
        # read1 gives what has come; iter_content waits until it has a whole piece
        while piece := r.raw.read1(PIECE, decode_content=True):
            body += piece
            if len(body) > max_bytes:
                raise FeedError(f"over {max_bytes // 1024} KB")
            if time.monotonic() > until:
                raise FeedError(f"took over {whole_seconds:g} s")
        return bytes(body)


def get_bytes(url: str, max_bytes: int, whole_seconds: float = WHOLE_SECONDS) -> bytes:
    """The body of one GET, or FeedError after whole_seconds at the latest:
    for anything but a complete HTTP 200 within the limits."""
    until, box = time.monotonic() + whole_seconds, {}

    def go():
        try:
            box["body"] = _read(url, max_bytes, whole_seconds, until)
        except FeedError as e:
            box["error"] = e
        except Exception as e:
            box["error"] = FeedError(f"{type(e).__name__}: {str(e)[:120]}")
        finally:
            _free.release()

    if not _free.acquire(blocking=False):
        raise FeedError(f"{READERS} earlier reads have not ended")
    worker = threading.Thread(target=go, name="public-feed", daemon=True)
    try:
        worker.start()
    except RuntimeError as e:           # no thread to be had: go() will not give the place back
        _free.release()
        raise FeedError(str(e)[:120]) from None
    worker.join(whole_seconds)
    if "body" in box:
        return box["body"]
    raise box.get("error") or FeedError(f"took over {whole_seconds:g} s")
