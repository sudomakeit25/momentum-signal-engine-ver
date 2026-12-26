"""The trading halts feed (src/data/trade_halts.py). No network: Nasdaq's own
feed as read on 2026-12-26, cut to a few rows and its count with them."""

import pathlib
import threading
import time
import tracemalloc
from datetime import datetime

import pytest

from src.data import trade_halts as th
from src.data.public_feeds import FeedError

REAL = (pathlib.Path(__file__).parent / "fixtures" / "halts_2026-12-26.xml").read_bytes()


def feed(*items, says=None):
    """A feed from (symbol, code, halt date, halt time, resume date, quote time, trade time). `says`: its own count."""
    names = ("IssueSymbol", "ReasonCode", "HaltDate", "HaltTime", "ResumptionDate", "ResumptionQuoteTime", "ResumptionTradeTime")
    body = "".join("<item>" + "".join(f"<ndaq:{n}>{v}</ndaq:{n}>" for n, v in zip(names, it)) + "</item>" for it in items)
    count = "" if says is None else f"<ndaq:numItems>{says}</ndaq:numItems>"
    return f'<rss version="2.0" xmlns:ndaq="http://www.nasdaqtrader.com/"><channel>{count}{body}</channel></rss>'.encode()


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(th, "_mem", {"at": 0.0, "rows": None, "unread": [], "whole": False, "read_at": None, "error": None})


def test_the_real_feed():
    rows = th.parse(REAL)["rows"]
    assert len(rows) == 5 and [r["halted_at"] for r in rows] == sorted((r["halted_at"] for r in rows), reverse=True)
    varonis = next(r for r in rows if r["symbol"] == "VRNS")
    assert varonis == {"symbol": "VRNS", "name": "Varonis Systems Inc", "market": "NASDAQ", "code": "T12", "kind": "other",
                       "why": "the exchange asked the company for more information", "halted_at": "2026-12-24T16:50:00-05:00",
                       "quotes_at": None, "resumes_at": None}


def test_a_volatility_pause_with_its_times():
    row, = th.parse(feed(("CLSK", "LUDP", "12/28/2026", "10:32:15.123", "12/28/2026", "10:32:15", "10:37:15")))["rows"]
    assert (row["kind"], row["halted_at"], row["resumes_at"]) == ("volatility", "2026-12-28T10:32:15-05:00", "2026-12-28T10:37:15-05:00")
    now = datetime(2026, 12, 28, 10, 37, 14, tzinfo=th.ET)
    assert th.halted_now(row, now) and not th.halted_now(row, now.replace(second=15))
    assert th.halted_now({**row, "resumes_at": None}, now)


def test_codes():
    kinds = {r["code"]: (r["kind"], r["why"]) for r in th.parse(feed(
        *[(f"AA{n}", c, "12/28/2026", "10:00:00", "", "", "") for n, c in enumerate(("MWC1", "MWC3", "LUDS", "T1", "ZZ9", ""))]))["rows"]}
    assert kinds["MWC1"][0] == kinds["MWC3"][0] == "market" and kinds["LUDS"][0] == "volatility"
    assert kinds["T1"] == ("other", "news from the company is on its way")
    assert kinds["ZZ9"] == ("other", "reason code ZZ9") and kinds[""] == ("other", "no reason given")


@pytest.mark.parametrize("code,word", [
    ("T1", "news from the company"), ("T2", "news is out"), ("T3", "time to resume is set"), ("T5", "volatility"), ("T6", "unusual market activity"),
    ("T7", "no trading yet"), ("T8", "fund"), ("T12", "asked the company"), ("H4", "rules"), ("H9", "behind with its reports"), ("H10", "suspended by the SEC"),
    ("H11", "regulator"), ("O1", "operational"), ("M1", "corporate action"), ("M2", "no quotation"), ("LUDP", "volatility"), ("LUDS", "volatility"),
    ("M", "volatility"), ("MWC0", "from the day before"), ("MWC1", "7% fall"), ("MWC2", "13% fall"), ("MWC3", "20% fall"), ("MWCQ", "is ending"),
    ("D", "removed"), ("R4", "is to resume"), ("R9", "is to resume"), ("C3", "is to resume"), ("C4", "is to resume"), ("C9", "is to resume"),
    ("C11", "is to resume"), ("R1", "can be traded"), ("R2", "can be traded"), ("IPO1", "new listing"), ("IPOQ", "new listing"), ("IPOE", "new listing")])
def test_every_code_nasdaq_lists_is_in_words(code, word):
    """Against nasdaqtrader.com's own table of the codes, read on 2026-12-26."""
    assert word in th.REASONS[code] and len(th.REASONS) == 35
    assert (th._kind(code) == "market") == code.startswith("MWC") and (th._kind(code) == "volatility") == (code in ("LUDP", "LUDS", "M", "T5", "T7"))


@pytest.mark.parametrize("order", [(0, 1, 2), (2, 1, 0), (1, 0, 2)])
def test_a_halt_on_two_rows_counts_once_with_its_latest_time_to_resume(order):
    day, rows = "12/28/2026", [("T1", ""), ("T3", "11:30:00"), ("T3", "11:00:00")]
    got = th.parse(feed(*[("CLSK", rows[i][0], day, "10:15:00", day if rows[i][1] else "", rows[i][1], rows[i][1]) for i in order],
                        ("CLSK", "T1", day, "12:00:00", "", "", ""), ("MARA", "T1", day, "10:15:00", "", "", ""), says=5))
    assert [(r["symbol"], r["halted_at"][11:16], r["code"], r["resumes_at"] and r["resumes_at"][11:16]) for r in got["rows"]] == [
        ("CLSK", "12:00", "T1", None), ("MARA", "10:15", "T1", None), ("CLSK", "10:15", "T3", "11:30")]
    assert got["whole"] is True                         # five rows, as it says


def test_the_end_of_a_whole_market_halt_is_a_row_of_its_own():
    day = "12/28/2026"
    got = th.parse(feed(("AAPL", "MWC1", day, "10:00:00", "", "", ""), ("AAPL", "MWCQ", day, "10:00:00", day, "10:15:00", "10:15:00")))
    assert sorted(r["code"] for r in got["rows"]) == ["MWC1", "MWCQ"]


def test_a_list_that_is_not_as_it_should_be_is_logged(mse_logs):
    th.parse(feed(("AAA", "T1", "12/28/2026", "10:00:00", "", "", ""), says=1))
    assert "Trading halts" not in mse_logs.text
    th.parse(feed(("AAA", "T1", "12/28/2026", "10:00:00", "", "", ""), says=2))
    th.parse(feed(("AAA", "T1", "soon", "10:00:00", "", "", "")))
    assert "1 rows of the 2 it says, 0 with a time that could not be read" in mse_logs.text
    assert "1 rows of the ? it says, 1 with a time that could not be read" in mse_logs.text


def test_an_empty_feed_is_no_halts_and_a_spoiled_row_costs_only_itself():
    assert th.parse(feed()) == {"rows": [], "unread": [], "whole": True}
    got = th.parse(feed(("", "T1", "12/28/2026", "10:00:00", "", "", ""), ("BAD SYMBOL", "T1", "12/28/2026", "10:00:00", "", "", ""),
                        ("AAA", "T1", "yesterday", "10:00:00", "", "", ""), ("CCC", "T1", "12/28/2026", "", "", "", ""),
                        ("BBB", "T1", "12/28/2026", "10:00:00", "", "", "")))
    assert [r["symbol"] for r in got["rows"]] == ["BBB"] and got["unread"] == ["AAA", "CCC"]      # listed, though not when


@pytest.mark.parametrize("says,whole", [(None, True), (2, True), (1, True), (3, False), (" 3 ", False), ("many", True), ("", True), ("-3", True)])
def test_a_list_shorter_than_it_says_is_not_whole(says, whole):
    """The rows it has count all the same. A count that is no number says nothing."""
    got = th.parse(feed(("AAA", "T1", "12/28/2026", "10:00:00", "", "", ""), ("", "T1", "", "", "", "", ""), says=says))
    assert [r["symbol"] for r in got["rows"]] == ["AAA"] and got["whole"] is whole


def test_a_halt_of_every_stock_is_read_whole():
    """11,000 rows of the real size are 14 MB. As one tree they would take over 100 MB more."""
    item = REAL[REAL.index(b"<item>"):REAL.index(b"</item>") + 7]
    symbol = item[item.index(b"<ndaq:IssueSymbol>") + 18:item.index(b"</ndaq:IssueSymbol>")]
    letters = [f"{chr(65 + n // 676)}{chr(65 + n // 26 % 26)}{chr(65 + n % 26)}A".encode() for n in range(11_000)]
    body = REAL[:REAL.index(b"<item>")] + b"".join(item.replace(b">" + symbol + b"<", b">" + name + b"<") for name in letters) + REAL[REAL.rindex(b"</item>") + 7:]
    assert len(body) < th.MAX_BYTES
    tracemalloc.start()
    try:
        assert len(th.parse(body)["rows"]) == 11_000
        assert tracemalloc.get_traced_memory()[1] < 20_000_000
    finally:
        tracemalloc.stop()


def test_rows_outside_the_list_are_not_read():
    one = feed(("AAA", "T1", "12/28/2026", "10:00:00", "", "", ""))
    assert len(th.parse(one)["rows"]) == 1
    assert th.parse(one.replace(b"<item>", b"<note><item>").replace(b"</item>", b"</item></note>"))["rows"] == []


@pytest.mark.parametrize("body", [b"", b"<html><body>Service unavailable</body></html>", b"{}", b"<rss></rss>", REAL[:900],
                                  b"<html><channel></channel></html>", b"<html><rss><channel></channel></rss></html>"])
def test_what_is_not_the_feed_is_refused(body):
    """An error page must not read as "nothing is halted"."""
    with pytest.raises(FeedError):
        th.parse(body)["rows"]


def test_the_feed_is_read_once_a_minute_whoever_asks(monkeypatch):
    reads = []
    monkeypatch.setattr(th, "get_bytes", lambda url, *limits: reads.append(url) or REAL)
    first = th.current(now_mono=1000.0)
    assert first["ok"] and len(first["rows"]) == 5 and first["read_at"] and first["whole"] is True and first["unread"] == []
    first["rows"].clear()                                               # the caller's copy
    assert len(th.current(now_mono=1059.9)["rows"]) == 5 and len(reads) == 1
    th.current(now_mono=1060.0)
    assert reads == [th.URL] * 2


def test_what_the_list_lacks_goes_with_every_answer(monkeypatch):
    """Without it a halt whose row was lost would be taken for over."""
    body = feed(("AAA", "T1", "soon", "10:00:00", "", "", ""), ("BBB", "T1", "12/28/2026", "10:00:00", "", "", ""), says=3)
    monkeypatch.setattr(th, "get_bytes", lambda url, *limits: body)
    first = th.current(now_mono=1000.0)
    first["unread"].clear()                                             # the caller's copy
    again = th.current(now_mono=1030.0)
    assert (again["ok"], again["unread"], again["whole"], len(again["rows"])) == (True, ["AAA"], False, 1)


def test_two_that_ask_at_once_cause_one_reading_and_it_is_a_short_one(monkeypatch):
    limits, got = [], []

    def slow(url, most, seconds):
        limits.append((most, seconds))
        time.sleep(0.1)
        return REAL
    monkeypatch.setattr(th, "get_bytes", slow)
    askers = [threading.Thread(target=lambda: got.append(len(th.current(now_mono=1000.0)["rows"]))) for _ in range(4)]
    for t in askers:
        t.start()
    for t in askers:
        t.join()
    assert got == [5] * 4 and limits == [(th.MAX_BYTES, 10)]            # a page waits for it


def test_a_failed_reading_shows_no_old_list_and_waits_its_minute_too(monkeypatch):
    monkeypatch.setattr(th, "get_bytes", lambda url, *limits: REAL)
    th.current(now_mono=1000.0)
    tries = []

    def down(url, *limits):
        tries.append(1)
        raise FeedError("HTTP 503")
    monkeypatch.setattr(th, "get_bytes", down)
    got = th.current(now_mono=1070.0)
    assert (got["ok"], got["rows"], got["unread"], got["whole"], got["error"]) == (False, [], [], False, "HTTP 503")
    assert not th.current(now_mono=1100.0)["ok"] and len(tries) == 1
    monkeypatch.setattr(th, "get_bytes", lambda url, *limits: REAL)
    assert th.current(now_mono=1130.0)["ok"]
