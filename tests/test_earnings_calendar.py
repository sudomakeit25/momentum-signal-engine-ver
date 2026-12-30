"""Tests for the earnings sources: Nasdaq calendar (primary), FMP per symbol
(fallback), and the FMP stable-API migration. No network: requests.get is
replaced in every test."""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from src.data import earnings_calendar as ec
from src.data import fmp_client as fmp

ET = ZoneInfo("America/New_York")
TUE = datetime(2026, 11, 10, 11, 0, tzinfo=ET)


class Resp:
    def __init__(self, status=200, body=None, text=""):
        self.status_code = status
        self._body = body
        self.text = text

    def json(self):
        if self._body is None:
            raise ValueError("not json")
        return self._body


def nasdaq_body(symbols, code=200):
    rows = None if symbols is None else [{"symbol": s, "time": "time-after-hours"} for s in symbols]
    return {"data": {"rows": rows}, "status": {"rCode": code}}


class NoCache:
    def __init__(self):
        self.store = {}
    def get(self, key):
        return self.store.get(key)
    def set(self, key, value):
        self.store[key] = value


class Limiter:
    def __init__(self, allow=True):
        self.allow, self.used = allow, 0
    def try_acquire(self):
        self.used += 1
        return self.allow


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    from config.settings import settings
    ec._day_cache.clear()
    ec._history_cache.clear()
    history.clear()
    ec._last.update(source="", nasdaq={}, at="")
    ec._down.update(dates=set(), wait=0, until=0.0)
    fmp._outcomes.clear()
    fmp._symbol_refused.clear()
    monkeypatch.setattr(fmp, "_universe_cache", None)
    monkeypatch.setattr(fmp, "_universe_failed", (0.0, 0.0), raising=False)
    monkeypatch.setattr(fmp, "_cache", NoCache())
    monkeypatch.setattr(fmp, "_limiter", Limiter())
    monkeypatch.setattr(settings, "fmp_api_key", "test-key-123")
    yield


history: dict = {}


def route(monkeypatch, nasdaq=None, fmp_handler=None):
    """Install a fake requests.get for both modules. `nasdaq` maps a date
    string to a Resp (or raises if it is an Exception)."""
    calls = {"nasdaq": [], "fmp": []}

    # Both modules use the same `requests` object, so one fake dispatches on
    # the host.
    def fake_get(url, params=None, headers=None, timeout=None):
        if "/api/company/" in url:
            calls.setdefault("history", []).append(url)
            assert "Mozilla" in headers["User-Agent"]
            out = history.get(url.split("/api/company/")[1].split("/")[0], Resp(500))
            if isinstance(out, Exception):
                raise out
            return out
        if "api.nasdaq.com" in url:
            calls["nasdaq"].append(params["date"])
            assert "Mozilla" in headers["User-Agent"]
            out = (nasdaq or {}).get(params["date"], Resp(500))
            if isinstance(out, Exception):
                raise out
            return out
        assert "financialmodelingprep.com" in url, url
        calls["fmp"].append((url, dict(params)))
        return fmp_handler(url, params) if fmp_handler else Resp(500)

    assert ec.requests is fmp.requests
    monkeypatch.setattr(ec.requests, "get", fake_get)
    return calls


# ------------------------------------------------------------------- Nasdaq

class TestNasdaq:
    def test_reporting_today_or_tomorrow_and_everything_is_known(self, monkeypatch):
        route(monkeypatch, {"2026-11-10": Resp(body=nasdaq_body(["asts", "TDG"])),
                            "2026-11-11": Resp(body=nasdaq_body(["CSCO"]))})
        reporting, known = ec.reporting_soon(["ASTS", "CSCO", "NVDA"], now=TUE)
        assert reporting == {"ASTS", "CSCO"}
        assert known == {"ASTS", "CSCO", "NVDA"}
        assert ec.status()["source"] == "nasdaq"

    def test_no_earnings_on_a_date_is_a_real_answer(self, monkeypatch):
        route(monkeypatch, {"2026-11-10": Resp(body=nasdaq_body(None)),
                            "2026-11-11": Resp(body=nasdaq_body([]))})
        assert ec.reporting_soon(["NVDA"], now=TUE) == (set(), {"NVDA"})

    def test_symbols_are_compared_case_insensitively(self, monkeypatch):
        route(monkeypatch, {"2026-11-10": Resp(body=nasdaq_body(["NVDA"])),
                            "2026-11-11": Resp(body=nasdaq_body([]))})
        assert ec.reporting_soon(["nvda"], now=TUE)[0] == {"NVDA"}

    def test_empty_symbol_list_makes_no_request(self, monkeypatch):
        calls = route(monkeypatch)
        assert ec.reporting_soon([], now=TUE) == (set(), set())
        assert calls["nasdaq"] == []

    @pytest.mark.parametrize("bad", [
        Resp(403), Resp(500), Resp(200, body=None), Resp(200, body=["not", "a", "dict"]),
        Resp(200, body={"data": None, "status": {"rCode": 200}}),
        Resp(200, body=nasdaq_body(["X"], code=400)),
        Resp(200, body={"data": {"rows": "oops"}, "status": {"rCode": 200}}),
        TimeoutError("timed out"),
    ])
    def test_any_failure_is_unknown_not_clear(self, monkeypatch, bad):
        route(monkeypatch, {"2026-11-10": bad, "2026-11-11": Resp(body=nasdaq_body([]))})
        assert ec.nasdaq_day(TUE.date()) is None
        reporting, known = ec.reporting_soon(["NVDA"], now=TUE)   # FMP fallback also down
        assert reporting == set() and known == set()
        per_day = ec.status()["nasdaq"]
        assert per_day["2026-11-10"]["ok"] is False and per_day["2026-11-11"]["ok"] is True

    def test_one_bad_day_is_enough_to_distrust_the_calendar(self, monkeypatch):
        route(monkeypatch, {"2026-11-10": Resp(body=nasdaq_body([])), "2026-11-11": Resp(503)})
        assert ec.reporting_soon(["NVDA"], now=TUE) == (set(), set())

    def test_success_is_cached_and_failure_is_retried_later(self, monkeypatch):
        calls = route(monkeypatch, {"2026-11-10": Resp(body=nasdaq_body(["A"])),
                                    "2026-11-11": Resp(503)})
        clock = {"t": 1_000_000.0}
        monkeypatch.setattr(ec.time, "time", lambda: clock["t"])
        ec.reporting_soon(["A"], now=TUE)
        ec.reporting_soon(["A"], now=TUE)
        assert calls["nasdaq"] == ["2026-11-10", "2026-11-11"]         # both cached
        clock["t"] += ec._FAIL_TTL + 1
        ec.reporting_soon(["A"], now=TUE)
        assert calls["nasdaq"] == ["2026-11-10", "2026-11-11", "2026-11-11"]   # only the failed day


DAYS = [date(2026, 11, 2 + n) for n in range(10)]


class TestPause:
    """Nasdaq has never answered the live server. Every date asked for waited out its 10 seconds, ten dates in every
    round of the catalyst watch, while the alert checks stood in line behind it (2026-12-29)."""

    @pytest.fixture
    def clock(self, monkeypatch):
        clock = {"minute": 0}
        monkeypatch.setattr(ec.time, "time", lambda: 1_000_000.0 + 60 * clock["minute"])
        return clock

    @pytest.mark.parametrize("bad", [Resp(500), TimeoutError("timed out")])
    def test_two_failures_in_a_row_stop_the_asking(self, monkeypatch, clock, bad):
        calls = route(monkeypatch, {d.isoformat(): bad for d in DAYS})
        assert [ec.nasdaq_day(d) for d in DAYS] == [None] * 10
        assert calls["nasdaq"] == ["2026-11-02", "2026-11-03"]

    def test_it_is_tried_again_ever_later_and_then_every_hour(self, monkeypatch, clock):
        calls, tried = route(monkeypatch), []
        for clock["minute"] in range(400):
            before = len(calls["nasdaq"])
            for day in DAYS:
                ec.nasdaq_day(day)
            tried += [clock["minute"]] * (len(calls["nasdaq"]) - before)
        assert tried == [m for m in (0, 10, 30, 70, 130, 190, 250, 310, 370) for _ in range(2)]

    def test_an_answer_ends_it(self, monkeypatch, clock):
        answers = {}
        calls = route(monkeypatch, answers)
        for clock["minute"] in range(200):                              # an hour between two tries by now
            [ec.nasdaq_day(d) for d in DAYS]
        answers.update({d.isoformat(): Resp(body=nasdaq_body(["ACM"])) for d in DAYS[:8]})
        clock["minute"] = 260
        calls["nasdaq"].clear()
        assert [r and r[0]["symbol"] for r in (ec.nasdaq_day(d) for d in DAYS)] == ["ACM"] * 8 + [None] * 2
        assert len(calls["nasdaq"]) == 10
        clock["minute"] += 9
        assert ec.nasdaq_day(date(2026, 11, 20)) is None and len(calls["nasdaq"]) == 10
        clock["minute"] += 1                                            # counted from the start again: 10 minutes
        assert ec.nasdaq_day(date(2026, 11, 20)) is None and len(calls["nasdaq"]) == 11

    def test_an_answer_that_was_under_way_ends_it_too(self, monkeypatch, clock):
        route(monkeypatch, {DAYS[9].isoformat(): Resp(body=nasdaq_body(["ACM"]))})
        [ec.nasdaq_day(d) for d in DAYS[:2]]
        assert ec.status()["nasdaq_paused_until"]
        assert ec._nasdaq_fetch(DAYS[9]) and ec.status()["nasdaq_paused_until"] is None

    @pytest.mark.parametrize("unusable", [
        Resp(body={"data": None, "status": {"rCode": 400}}), Resp(body=["?"]), Resp(body={"data": {"rows": "?"}, "status": {"rCode": 200}}),
        Resp(),
    ], ids=["refused", "a list", "no rows", "not JSON"])
    def test_an_answer_that_cannot_be_used_counts_neither_way(self, monkeypatch, clock, unusable):
        """It costs no waiting, and may be this date's own: the others are asked for as ever. But it is no sign either that
        the calendar is back: with some of them among the timeouts there was no pause to speak of."""
        calls = route(monkeypatch, {d.isoformat(): Resp(body=nasdaq_body(["ACM"])) if d.day % 2 else unusable for d in DAYS})
        for clock["minute"] in range(0, 24 * 60, 10):
            assert [ec.nasdaq_day(d) is not None for d in DAYS] == [bool(d.day % 2) for d in DAYS]
        assert ec.status()["nasdaq_paused_until"] is None and len(calls["nasdaq"]) == 5 * 24 * 6 + 5 * 4
        clock["minute"] += 6 * 60
        calls = route(monkeypatch, {DAYS[1].isoformat(): unusable, DAYS[3].isoformat(): unusable, **{d.isoformat(): TimeoutError() for d in (DAYS[0], DAYS[2])}})
        assert [ec.nasdaq_day(d) for d in DAYS] == [None] * 10 and calls["nasdaq"] == [d.isoformat() for d in DAYS[:3]]
        ec.ask_again()
        assert ec.nasdaq_day(DAYS[3]) is None and ec._down["wait"] == 600        # the next pause is still the longer one

    def test_a_day_on_which_nobody_reports_is_an_answer(self, monkeypatch, clock):
        calls = route(monkeypatch, {DAYS[1].isoformat(): Resp(body=nasdaq_body(None)), DAYS[3].isoformat(): Resp(body=nasdaq_body([]))})
        assert [ec.nasdaq_day(d) for d in DAYS[:5]] == [None, [], None, [], None] and len(calls["nasdaq"]) == 5
        assert ec.status()["nasdaq_paused_until"] is None

    def test_a_failure_between_answers_does_not_start_one(self, monkeypatch, clock):
        good = {d.isoformat(): Resp(body=nasdaq_body(["ACM"])) for d in DAYS[::2]}
        calls = route(monkeypatch, good)
        assert [ec.nasdaq_day(d) is not None for d in DAYS] == [True, False] * 5
        assert len(calls["nasdaq"]) == 10 and ec.status()["nasdaq_paused_until"] is None

    def test_one_date_that_always_fails_holds_up_no_other(self, monkeypatch, clock):
        """The others are kept six hours, so for long only this one is asked for, and fails again and again."""
        answers = {d.isoformat(): Resp(body=nasdaq_body(["ACM"])) for d in DAYS if d != DAYS[3]}
        calls = route(monkeypatch, answers)
        for clock["minute"] in range(0, 48 * 60, 10):
            assert [ec.nasdaq_day(d) is not None for d in DAYS] == [d != DAYS[3] for d in DAYS], clock["minute"]
        assert calls["nasdaq"].count(DAYS[3].isoformat()) == 48 * 6 and ec.status()["nasdaq_paused_until"] is None
        answers.clear()                                                 # and when all of it stops answering
        calls["nasdaq"].clear()
        for clock["minute"] in range(60 * 60, 72 * 60, 10):
            assert [ec.nasdaq_day(d) for d in DAYS] == [None] * 10
        assert len(calls["nasdaq"]) <= 2 * 14                           # at 0, 10, 30 and 70 minutes and then every hour

    def test_with_such_a_date_another_that_fails_once_is_soon_back(self, monkeypatch, clock):
        """The two started a pause, and after it the first asked for was the one that always fails, and started the next: the
        good dates were gone for a day and longer."""
        good, missing = Resp(body=nasdaq_body(["ACM"])), []
        answers = {d.isoformat(): good for d in DAYS[1:]}
        route(monkeypatch, answers)
        for clock["minute"] in range(0, 48 * 60, 10):
            answers[DAYS[1].isoformat()] = TimeoutError("timed out") if clock["minute"] == 12 * 60 else good
            missing += [clock["minute"]] * [ec.nasdaq_day(d) for d in DAYS][1:].count(None)
        assert missing == [12 * 60] * 9                                 # the round it failed in, when all were due, and no other

    def test_a_clock_that_is_set_back_does_not_make_it_longer(self, monkeypatch, clock):
        calls = route(monkeypatch)
        clock["minute"] = 300
        assert [ec.nasdaq_day(d) for d in DAYS[:3]] == [None] * 3 and len(calls["nasdaq"]) == 2
        clock["minute"] = 120
        ec.nasdaq_day(DAYS[5])
        assert len(calls["nasdaq"]) == 3

    def test_days_on_which_nobody_reports_are_answers(self, monkeypatch, clock):
        calls = route(monkeypatch, {d.isoformat(): Resp(body=nasdaq_body(None if d.day % 2 else [])) for d in DAYS})
        assert [ec.nasdaq_day(d) for d in DAYS] == [[]] * 10 and len(calls["nasdaq"]) == 10
        assert ec.status()["nasdaq_paused_until"] is None

    def test_what_was_read_is_still_given_meanwhile(self, monkeypatch, clock):
        calls = route(monkeypatch, {"2026-11-02": Resp(body=nasdaq_body(["ACM"]))})
        [ec.nasdaq_day(d) for d in DAYS]
        assert len(calls["nasdaq"]) == 3
        clock["minute"] = 5
        assert ec.nasdaq_day(DAYS[0])[0]["symbol"] == "ACM" and ec.nasdaq_day(DAYS[5]) is None and len(calls["nasdaq"]) == 3

    def test_the_health_page_says_until_when(self, monkeypatch, clock):
        route(monkeypatch)
        ec.nasdaq_day(DAYS[0])
        assert ec.status()["nasdaq_paused_until"] is None
        ec.nasdaq_day(DAYS[1])
        assert ec.status()["nasdaq_paused_until"] == datetime.fromtimestamp(1_000_600, tz=ET).isoformat()
        clock["minute"] = 10
        assert ec.status()["nasdaq_paused_until"] is None and set(ec.status()["nasdaq"]) == {"2026-11-02", "2026-11-03"}

    def test_the_catalyst_watch_waits_for_two_dates_and_not_for_ten(self, monkeypatch):
        """Nothing else is asked for either: a request to FINRA or for a price would fail this test."""
        from src.scanner import catalyst_watch
        catalyst_watch._cache.clear()
        calls = route(monkeypatch)
        for _ in range(3):
            r = catalyst_watch.scan_catalyst_watch()
            assert (r["data_ok"], r["upcoming"], r["reacting"], len(r["notes"])) == (False, [], [], 1)
        assert len(calls["nasdaq"]) == 2 and calls["fmp"] == []

    @pytest.mark.parametrize("read", ["the morning message", "tonight's picks"])
    def test_what_goes_out_once_a_day_asks_all_the_same(self, monkeypatch, read):
        """With a calendar that came back during the pause they would otherwise go out without it."""
        from src.notifications import morning_message
        from src.scanner import overnight_picks
        answers = {}
        calls = route(monkeypatch, answers)
        [ec.nasdaq_day(d) for d in DAYS]
        answers.update({d.isoformat(): Resp(body=nasdaq_body(["ACM"])) for d in DAYS})
        assert ec.nasdaq_day(DAYS[5]) is None
        if read == "the morning message":
            assert morning_message._calendar(DAYS[5])[0]["symbol"] == "ACM"
        else:
            assert overnight_picks._reporting_through(["ACM", "NVDA"], DAYS[5], DAYS[7]) == ({"ACM"}, {"ACM", "NVDA"})
        assert ec.nasdaq_day(DAYS[9])[0]["symbol"] == "ACM"             # and it is over for everybody
        assert calls["fmp"] == []


# ------------------------------------------------------------- FMP fallback

def fmp_symbol_handler(table):
    """table: symbol -> Resp"""
    def handler(url, params):
        assert url.endswith("/stable/earnings")
        return table.get(params["symbol"], Resp(500))
    return handler


class TestFmpFallback:
    def test_used_only_when_nasdaq_is_down_and_known_is_per_symbol(self, monkeypatch):
        calls = route(
            monkeypatch,
            nasdaq={},   # every date 500
            fmp_handler=fmp_symbol_handler({
                "NVDA": Resp(body=[{"date": "2026-11-11", "epsActual": None},
                                   {"date": "2026-08-20", "epsActual": 1.0}]),
                "AAPL": Resp(body=[{"date": "2027-02-04", "epsActual": None}]),
                "ASTS": Resp(402, body={"Error Message": "Premium Query Parameter"}),
            }),
        )
        reporting, known = ec.reporting_soon(["NVDA", "AAPL", "ASTS"], now=TUE)
        assert reporting == {"NVDA"}
        assert known == {"NVDA", "AAPL"}            # ASTS refused: unknown, not clear
        assert ec.status()["source"].startswith("fmp")
        assert len(calls["fmp"]) == 3

    def test_not_called_when_nasdaq_answers(self, monkeypatch):
        calls = route(monkeypatch, {"2026-11-10": Resp(body=nasdaq_body([])),
                                    "2026-11-11": Resp(body=nasdaq_body([]))})
        ec.reporting_soon(["NVDA"], now=TUE)
        assert calls["fmp"] == []

    def test_fallback_is_capped(self, monkeypatch):
        calls = route(monkeypatch, nasdaq={},
                      fmp_handler=lambda url, params: Resp(body=[]))
        many = [f"S{i}" for i in range(80)]
        _, known = ec.reporting_soon(many, now=TUE)
        assert len(calls["fmp"]) == ec._MAX_FMP_FALLBACK and len(known) == ec._MAX_FMP_FALLBACK


class TestFmpSymbolEarnings:
    def _today(self):
        return datetime.now().strftime("%Y-%m-%d")

    def test_next_unreported_date(self, monkeypatch):
        route(monkeypatch, fmp_handler=lambda u, p: Resp(body=[
            {"date": "2099-05-01", "epsActual": None}, {"date": "2099-02-01", "epsActual": None},
            {"date": "2000-01-01", "epsActual": None},      # stale row with no actual
            {"date": "2099-01-01", "epsActual": 2.0},       # already reported
        ]))
        assert fmp.get_symbol_next_earnings("nvda") == (True, "2099-02-01")

    def test_no_upcoming_date_is_still_known(self, monkeypatch):
        route(monkeypatch, fmp_handler=lambda u, p: Resp(body=[]))
        assert fmp.get_symbol_next_earnings("NVDA") == (True, None)

    def test_upcoming_is_judged_from_the_given_day_not_the_clock(self, monkeypatch):
        # Found on 2026-11-12: the fallback used the machine's clock, so a
        # check for 2026-11-10 missed a 2026-11-11 report once the date rolled.
        route(monkeypatch, fmp_handler=lambda u, p: Resp(body=[
            {"date": "2026-11-11", "epsActual": None}, {"date": "2027-02-04", "epsActual": None}]))
        assert fmp.get_symbol_next_earnings("NVDA", today="2026-11-10") == (True, "2026-11-11")
        assert fmp.get_symbol_next_earnings("NVDA", today="2026-11-12") == (True, "2027-02-04")

    def test_default_day_is_new_york_not_utc(self, monkeypatch):
        from datetime import datetime as real_dt, timezone as tz

        class LateEvening(real_dt):
            @classmethod
            def now(cls, tzinfo=None):
                # 20:30 New York on Nov 11 is already Nov 12 in UTC.
                t = real_dt(2026, 11, 12, 1, 30, tzinfo=tz.utc)
                return t.astimezone(tzinfo) if tzinfo else t.replace(tzinfo=None)

        monkeypatch.setattr(fmp, "datetime", LateEvening)
        route(monkeypatch, fmp_handler=lambda u, p: Resp(body=[{"date": "2026-11-11", "epsActual": None}]))
        assert fmp.get_symbol_next_earnings("AMC") == (True, "2026-11-11")

    def test_plan_refusal_is_remembered_for_the_day(self, monkeypatch):
        calls = route(monkeypatch, fmp_handler=lambda u, p: Resp(
            402, body={"Error Message": "not available under your current subscription"}))
        assert fmp.get_symbol_next_earnings("ASTS") == (False, None)
        assert fmp.get_symbol_next_earnings("ASTS") == (False, None)
        assert len(calls["fmp"]) == 1               # second call cost nothing

    def test_transient_error_is_not_remembered(self, monkeypatch):
        calls = route(monkeypatch, fmp_handler=lambda u, p: Resp(500))
        fmp.get_symbol_next_earnings("NVDA")
        fmp.get_symbol_next_earnings("NVDA")
        assert len(calls["fmp"]) == 2

    def test_no_key_or_rate_limit_is_unknown(self, monkeypatch):
        from config.settings import settings
        calls = route(monkeypatch, fmp_handler=lambda u, p: Resp(body=[]))
        monkeypatch.setattr(fmp, "_limiter", Limiter(allow=False))
        assert fmp.get_symbol_next_earnings("NVDA") == (False, None)
        monkeypatch.setattr(settings, "fmp_api_key", "")
        assert fmp.get_symbol_next_earnings("NVDA") == (False, None)
        assert calls["fmp"] == []


# ------------------------------------------------- FMP stable-API migration

class TestFmpStable:
    def test_earnings_calendar_uses_stable_and_normalizes(self, monkeypatch):
        calls = route(monkeypatch, fmp_handler=lambda u, p: Resp(body=[
            {"symbol": "nvda", "date": "2026-11-17", "epsActual": None, "epsEstimated": 2.47,
             "revenueActual": None, "revenueEstimated": 5.0e10, "lastUpdated": "2026-11-09"},
            {"symbol": "OLD", "date": "2026-11-18 00:00:00", "eps": 1.0, "revenue": 9.0,
             "time": "amc"},                                   # legacy field names
            {"date": "2026-11-18"}, "junk", {"symbol": "X"},   # unusable rows
        ]))
        rows = fmp.get_earnings_calendar(days_ahead=14)
        url, params = calls["fmp"][0]
        assert url == "https://financialmodelingprep.com/stable/earnings-calendar"
        assert set(params) == {"from", "to", "apikey"}
        assert rows == [
            {"symbol": "NVDA", "date": "2026-11-17", "eps": None, "epsEstimated": 2.47,
             "revenue": None, "revenueEstimated": 5.0e10, "time": ""},
            {"symbol": "OLD", "date": "2026-11-18", "eps": 1.0, "epsEstimated": None,
             "revenue": 9.0, "revenueEstimated": None, "time": "amc"},
        ]

    def test_calendar_rows_feed_the_existing_earnings_page_parser(self, monkeypatch):
        from src.scanner.earnings_whisper import get_upcoming_earnings
        route(monkeypatch, fmp_handler=lambda u, p: Resp(body=[
            {"symbol": "NVDA", "date": "2026-11-17", "epsEstimated": 2.47}]))
        events = get_upcoming_earnings(["NVDA", "AMD"], days_ahead=14)
        assert [(e.symbol, e.date.strftime("%Y-%m-%d"), e.eps_estimate, e.time) for e in events] == \
            [("NVDA", "2026-11-17", 2.47, "unknown")]

    @pytest.mark.parametrize("resp", [
        Resp(402, body={"Error Message": "Restricted Endpoint"}),
        Resp(403, body={"Error Message": "legacy users only"}),
        Resp(200, body={"Error Message": "Invalid API KEY."}),      # error with HTTP 200
        Resp(200, body={"unexpected": "object"}),
        Resp(500, body=None, text="<html>bad gateway</html>"),
    ])
    def test_refusals_return_empty_and_are_recorded(self, monkeypatch, resp):
        route(monkeypatch, fmp_handler=lambda u, p: resp)
        assert fmp.get_earnings_calendar(days_ahead=1) == []
        seen = fmp.status()["endpoints"]["/earnings-calendar"]
        if resp.status_code != 200 or (isinstance(resp._body, dict) and "Error Message" in resp._body):
            assert seen["ok"] is False

    def test_status_never_contains_the_key(self, monkeypatch):
        route(monkeypatch, fmp_handler=lambda u, p: Resp(
            401, body={"Error Message": "Invalid API KEY test-key-123 supplied"}))
        fmp.get_earnings_calendar(days_ahead=1)
        s = fmp.status()
        assert s["configured"] is True
        assert "test-key-123" not in str(s) and "***" in s["endpoints"]["/earnings-calendar"]["message"]

    def test_network_error_is_recorded(self, monkeypatch):
        def boom(u, p):
            raise ConnectionError("dns")
        route(monkeypatch, fmp_handler=boom)
        assert fmp.get_earnings_calendar(days_ahead=1) == []
        assert fmp.status()["endpoints"]["/earnings-calendar"]["status"] == 0

    def test_screener_pages_and_dedupes(self, monkeypatch):
        monkeypatch.setattr(fmp, "_SCREEN_PAGE", 3)
        pages = {0: ["A", "B", "C"], 1: ["C", "D", "E"], 2: ["F"]}
        calls = route(monkeypatch, fmp_handler=lambda u, p: Resp(
            body=[{"symbol": s} for s in pages.get(p["page"], [])]))
        rows = fmp.screen_companies({"exchange": "NASDAQ"})
        assert [r["symbol"] for r in rows] == ["A", "B", "C", "D", "E", "F"]
        assert calls["fmp"][0][0].endswith("/stable/company-screener")
        assert [c[1]["page"] for c in calls["fmp"]] == [0, 1, 2]

    def test_screener_that_ignores_paging_cannot_loop(self, monkeypatch):
        monkeypatch.setattr(fmp, "_SCREEN_PAGE", 2)
        calls = route(monkeypatch, fmp_handler=lambda u, p: Resp(
            body=[{"symbol": "A"}, {"symbol": "B"}]))        # same page every time
        assert len(fmp.screen_companies({})) == 2
        assert len(calls["fmp"]) == 2

    def test_screener_refused_returns_none_and_universe_falls_back(self, monkeypatch):
        route(monkeypatch, fmp_handler=lambda u, p: Resp(
            402, body={"Error Message": "Restricted Endpoint"}))
        assert fmp.screen_companies({"exchange": "NYSE"}) is None
        monkeypatch.setattr(fmp, "_universe_cache", None)
        assert fmp.get_liquid_universe(force_refresh=True) == []   # caller uses its hardcoded list
        assert "Restricted" in fmp.status()["endpoints"]["/company-screener"]["message"]

    def test_universe_merges_exchanges_and_filters_odd_symbols(self, monkeypatch):
        by_exchange = {"NYSE": ["JPM", "BRK.B"], "NASDAQ": ["NVDA", "aapl"], "AMEX": ["SPY", "X-Y"]}
        route(monkeypatch, fmp_handler=lambda u, p: Resp(
            body=[{"symbol": s} for s in by_exchange[p["exchange"]]] if p["page"] == 0 else []))
        monkeypatch.setattr(fmp, "_universe_cache", None)
        assert fmp.get_liquid_universe(force_refresh=True) == ["AAPL", "JPM", "NVDA", "SPY"]


# ------------------------------------------------- a list the plan refuses
REFUSED = Resp(402, body={"Error Message": "Restricted Endpoint: This endpoint is not available under your current subscription"})
ROUND = 11 * 60         # seconds from one round of the server's loop to the next
DAY = 24 * 3600


class TestRefusedList:
    """Found on 2026-12-30: the server asked for the list of liquid stocks three
    times in every round, the free plan refused it every time, and that made up
    to 375 requests a day of the 250 it has, which the company pages then lacked."""

    @pytest.fixture
    def clock(self, monkeypatch):
        now = [1_798_600_000.0]
        monkeypatch.setattr(fmp.time, "time", lambda: now[0])
        return now

    def rounds(self, clock, seconds):
        """What the loop gets in each round of so many seconds."""
        end, got = clock[0] + seconds, []
        while clock[0] < end:
            got.append(fmp.get_liquid_universe())
            clock[0] += ROUND
        return got

    @pytest.mark.parametrize("status", [401, 402, 403])
    def test_it_is_asked_for_again_a_day_later(self, monkeypatch, clock, status):
        calls = route(monkeypatch, fmp_handler=lambda u, p: Resp(status, body={"Error Message": "no"}))
        start = clock[0]
        assert self.rounds(clock, DAY) == [[]] * 131 and len(calls["fmp"]) == 3      # one per exchange, 393 before
        clock[0] = start + DAY
        assert fmp.get_liquid_universe() == [] and len(calls["fmp"]) == 6
        assert self.rounds(clock, DAY - 60) and len(calls["fmp"]) == 6

    @pytest.mark.parametrize("answer", [
        Resp(500, text="bad gateway"), Resp(429, body={"Error Message": "Limit Reach"}), ConnectionError("dns"),
        Resp(200, body={"Error Message": "something"}), Resp(200, body=[]),
    ], ids=["server error", "limit used up", "no connection", "error with 200", "empty"])
    def test_what_may_be_over_soon_is_tried_again_in_an_hour(self, monkeypatch, clock, answer):
        def handler(url, params):
            if isinstance(answer, Exception):
                raise answer
            return answer
        calls, start = route(monkeypatch, fmp_handler=handler), clock[0]
        assert self.rounds(clock, 3600) == [[]] * 6 and len(calls["fmp"]) == 3
        clock[0] = start + 3600
        assert fmp.get_liquid_universe() == [] and len(calls["fmp"]) == 6

    def test_a_day_on_which_nothing_answers_stays_within_the_free_plan(self, monkeypatch, clock):
        calls = route(monkeypatch, fmp_handler=lambda u, p: Resp(429, body={"Error Message": "Limit Reach"}))
        self.rounds(clock, DAY)
        assert len(calls["fmp"]) <= 72                                      # of 250

    def test_our_own_limit_counts_as_no_answer(self, monkeypatch, clock):
        calls, limiter = route(monkeypatch), Limiter(allow=False)
        monkeypatch.setattr(fmp, "_limiter", limiter)
        assert self.rounds(clock, 3600) == [[]] * 6 and calls["fmp"] == [] and limiter.used == 3

    def test_the_last_list_is_used_meanwhile(self, monkeypatch, clock):
        answer = [Resp(body=[{"symbol": "NVDA"}, {"symbol": "JPM"}])]
        calls = route(monkeypatch, fmp_handler=lambda u, p: answer[0])
        assert fmp.get_liquid_universe() == ["JPM", "NVDA"]
        asked, answer[0] = len(calls["fmp"]), REFUSED
        clock[0] += DAY
        assert self.rounds(clock, DAY - 60) == [["JPM", "NVDA"]] * 131 and len(calls["fmp"]) == asked + 3

    def test_a_plan_that_covers_it_later_is_noticed_within_the_day(self, monkeypatch, clock):
        answer = [REFUSED]
        calls = route(monkeypatch, fmp_handler=lambda u, p: answer[0])
        assert fmp.get_liquid_universe() == []
        answer[0] = Resp(body=[{"symbol": "NVDA"}])
        clock[0] += DAY - 60
        assert fmp.get_liquid_universe() == []
        clock[0] += 60
        assert fmp.get_liquid_universe() == ["NVDA"]
        asked = len(calls["fmp"])
        assert self.rounds(clock, DAY - 60) == [["NVDA"]] * 131 and len(calls["fmp"]) == asked        # kept as before

    def test_one_exchange_without_an_answer_does_not_hide_the_others(self, monkeypatch, clock):
        route(monkeypatch, fmp_handler=lambda u, p: REFUSED if p["exchange"] in ("NYSE", "AMEX") else Resp(body=[{"symbol": "NVDA"}]))
        assert fmp.get_liquid_universe() == ["NVDA"]
        clock[0] += ROUND
        assert fmp.get_liquid_universe() == ["NVDA"]

    def test_a_forced_refresh_asks_all_the_same(self, monkeypatch, clock):
        calls = route(monkeypatch, fmp_handler=lambda u, p: REFUSED)
        fmp.get_liquid_universe()
        fmp.get_liquid_universe(force_refresh=True)
        assert len(calls["fmp"]) == 6

    def test_a_clock_that_is_set_back_does_not_make_it_longer(self, monkeypatch, clock):
        calls = route(monkeypatch, fmp_handler=lambda u, p: REFUSED)
        fmp.get_liquid_universe()
        clock[0] -= 30 * DAY
        fmp.get_liquid_universe()
        assert len(calls["fmp"]) == 6
        assert self.rounds(clock, DAY - 60) and len(calls["fmp"]) == 6

    def test_another_question_that_is_refused_says_nothing_about_the_list(self, monkeypatch, clock):
        calls = route(monkeypatch, fmp_handler=lambda u, p: REFUSED if u.endswith("/earnings") else Resp(500))
        fmp.get_liquid_universe()
        fmp.get_symbol_next_earnings("ASTS")
        clock[0] += 3600
        fmp.get_liquid_universe()
        assert sum(u.endswith("/company-screener") for u, _ in calls["fmp"]) == 6

    def test_the_server_ranks_the_same_stocks_in_every_round(self, monkeypatch, clock):
        from src import main
        from src.data import redis_store
        from src.scanner.screener import get_default_universe
        monkeypatch.setattr(redis_store, "get_watchlist", lambda *a, **k: ["CLSK", "ZZZZ"])
        calls = route(monkeypatch, fmp_handler=lambda u, p: REFUSED)
        for _ in range(132):
            assert main._build_scan_universe() == sorted(set(get_default_universe()) | {"CLSK", "ZZZZ"})
            clock[0] += ROUND
        assert len(calls["fmp"]) == 6                                       # a day and a minute: twice

    def test_the_industry_page_still_asks_and_says_why(self, monkeypatch, clock):
        calls = route(monkeypatch, fmp_handler=lambda u, p: REFUSED)
        fmp.get_liquid_universe()
        assert fmp.screen_companies({"industry": "Semiconductors"}, max_rows=500) is None and len(calls["fmp"]) == 4
        assert "Restricted" in fmp.status()["endpoints"]["/company-screener"]["message"]


class TestHealthRoute:
    def _client(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from src.api import routes
        routes._data_probe_at = 0.0
        app = FastAPI()
        app.include_router(routes.router)
        return TestClient(app)

    def test_reports_sources_without_probing(self, monkeypatch):
        calls = route(monkeypatch)
        r = self._client().get("/health/data")
        assert r.status_code == 200 and r.json()["probed"] is None
        assert calls["nasdaq"] == [] and calls["fmp"] == []
        assert "test-key-123" not in r.text

    def test_probe_runs_once_a_minute(self, monkeypatch):
        today = datetime.now(tz=ET).date()
        calls = route(monkeypatch, {d.isoformat(): Resp(body=nasdaq_body(["MU"]))
                                    for d in (today, today.fromordinal(today.toordinal() + 1))})
        c = self._client()
        first = c.get("/health/data?probe=true").json()
        assert first["probed"] == {"asked": ["NVDA", "AAPL", "MU"],
                                   "known": ["AAPL", "MU", "NVDA"], "reporting": ["MU"]}
        assert first["earnings"]["source"] == "nasdaq"
        assert c.get("/health/data?probe=true").json()["probed"] is None    # throttled
        assert len(calls["nasdaq"]) == 2

    def test_a_probe_asks_nasdaq_also_during_a_pause(self, monkeypatch):
        """It is there to find out whether the calendar is back, and the live server is in a pause most of the time."""
        today = datetime.now(tz=ET).date()
        answers = {}
        calls = route(monkeypatch, answers)
        [ec.nasdaq_day(d) for d in DAYS]
        assert ec.status()["nasdaq_paused_until"] and calls["nasdaq"]
        calls["nasdaq"].clear()
        assert self._client().get("/health/data").json()["probed"] is None and calls["nasdaq"] == []
        assert ec.status()["nasdaq_paused_until"]                       # a look alone does not end it
        answers.update({(today + timedelta(days=n)).isoformat(): Resp(body=nasdaq_body(["MU"])) for n in (0, 1)})
        got = self._client().get("/health/data?probe=true").json()
        assert got["probed"]["known"] == ["AAPL", "MU", "NVDA"] and got["earnings"]["source"] == "nasdaq"
        assert len(calls["nasdaq"]) == 2 and calls["fmp"] == []


class TestEarningsHistory:
    BODY = {"status": {"rCode": 200}, "data": {"earningsSurpriseTable": {"rows": [
        {"fiscalQtrEnd": "Mar 2026", "dateReported": "5/11/2026", "eps": 1.59,
         "consensusForecast": "1.58", "percentageSurprise": "0.63"},
        {"fiscalQtrEnd": "Jun 2026", "dateReported": "8/10/2026", "eps": -0.5,
         "consensusForecast": "1.49", "percentageSurprise": "-133.56"},
        {"fiscalQtrEnd": "bad", "dateReported": "N/A", "eps": "N/A"},
        "junk",
    ]}}}

    def test_parsed_newest_first(self, monkeypatch):
        calls = route(monkeypatch)
        history["ACM"] = Resp(body=self.BODY)
        rows = ec.earnings_history("acm")
        assert rows == [
            {"date": "2026-08-10", "eps": -0.5, "forecast": 1.49, "surprise_pct": -133.56},
            {"date": "2026-05-11", "eps": 1.59, "forecast": 1.58, "surprise_pct": 0.63},
        ]
        ec.earnings_history("ACM")
        assert len(calls["history"]) == 1                       # cached

    def test_no_table_is_an_empty_history_not_a_failure(self, monkeypatch):
        route(monkeypatch)
        history["NEWCO"] = Resp(body={"status": {"rCode": 200}, "data": {"earningsSurpriseTable": None}})
        assert ec.earnings_history("NEWCO") == []

    @pytest.mark.parametrize("bad", [
        Resp(403), Resp(200, body=None), Resp(200, body=[]),
        Resp(200, body={"status": {"rCode": 400}, "data": None}), TimeoutError("slow"),
    ])
    def test_failures_are_none_and_retried_after_a_while(self, monkeypatch, bad):
        calls = route(monkeypatch)
        history["ACM"] = bad
        clock = {"t": 5_000.0}
        monkeypatch.setattr(ec.time, "time", lambda: clock["t"])
        assert ec.earnings_history("ACM") is None
        assert ec.earnings_history("ACM") is None and len(calls["history"]) == 1
        clock["t"] += ec._FAIL_TTL + 1
        ec.earnings_history("ACM")
        assert len(calls["history"]) == 2
