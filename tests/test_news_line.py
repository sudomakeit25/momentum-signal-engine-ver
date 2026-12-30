"""The line of important news at the top of every page: the dates that move the
market, days without a session, and the headlines about the market. No network."""

import json
import threading
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.data import market_dates, sessions
from src.scanner import news_line as nl
from src.scanner import news_sentiment

ET = ZoneInfo("America/New_York")


def at(year, month, day, hh=9, mm=0):
    return datetime(year, month, day, hh, mm, tzinfo=ET)


@pytest.fixture(autouse=True)
def feeds(monkeypatch):
    """What the feeds hold, and how often they were read."""
    state = {"articles": [], "reads": 0, "fail": None}

    def fetch(symbols=None, max_age=None):
        assert max_age < nl.READ_EVERY          # else every second look would find what the first one stored
        state["reads"] += 1
        if state["fail"]:
            raise state["fail"]
        return [dict(a) for a in state["articles"]]

    monkeypatch.setattr(news_sentiment, "fetch_news", fetch)
    monkeypatch.setattr(nl, "_read_at", float("-inf"))
    monkeypatch.setattr(nl, "_reader", None)
    monkeypatch.setattr(nl, "_kept", [])
    return state


def article(title, when="Wed, 30 Dec 2026 14:00:00 GMT", link="https://www.cnbc.com/a", source="CNBC"):
    return {"source": source, "title": title, "description": "", "link": link, "pub_date": when, "sentiment_score": 0.0, "sentiment": "neutral"}


class TestTheDates:
    """src/data/market_dates.py against the official schedules."""

    def of(self, words):
        return [d for d in market_dates.DATES if words in d.title]

    # Copied from the schedules a second time, by a second reader: a day typed wrong in one of the two places stands out.
    @pytest.mark.parametrize("words,days", [
        ("Jobs report", "1/8 2/5 3/5 4/2 5/7 6/4 7/2 8/6 9/3 10/8 11/5 12/3"),
        ("(CPI)", "1/13 2/11 3/10 4/13 5/12 6/10 7/14 8/11 9/14 10/14 11/10 12/10"),
        ("(PPI)", "1/14 2/12 3/12 4/14 5/13 6/11 7/15 8/10 9/10 10/15 11/12 12/15"),
        ("Retail sales", "1/15 2/17 3/16 4/16 5/14 6/16 7/16 8/16 9/16 10/15 11/16 12/15"),
        ("GDP and PCE", "1/28 2/25 3/31 4/29 5/27 6/25 7/29 8/25 9/30 10/28 11/24 12/22"),
        ("interest rate decision", "12/9 1/27 3/17 4/28 6/9 7/28 9/15 11/17"),
        ("minutes", "12/30 2/17 4/7 5/19 6/30 8/18 10/6 12/8"),
    ])
    def test_every_day(self, words, days):
        got = [d.at for d in self.of(words)]
        assert [f"{t.month}/{t.day}" for t in got] == days.split()
        assert [t.year for t in got] == ([2026] + [2027] * 7 if "/" in days and len(got) == 8 else [2027] * 12)

    def test_as_many_as_the_schedules_have(self):
        assert [len(self.of(w)) for w in ("Jobs report", "(CPI)", "(PPI)", "Retail sales", "GDP and PCE", "interest rate decision", "minutes")] == [12, 12, 12, 12, 12, 8, 8]
        assert len(market_dates.DATES) == 76 == len({(d.at, d.title) for d in market_dates.DATES})
        assert list(market_dates.DATES) == sorted(market_dates.DATES)

    @pytest.mark.parametrize("words,when", [
        # by hand from the schedule and, where they list it, the agencies' own calendars
        ("Jobs report for December", at(2027, 1, 8, 8, 30)), ("Jobs report for January", at(2027, 2, 5, 8, 30)), ("Jobs report for September", at(2027, 10, 8, 8, 30)),
        ("(CPI) for December", at(2027, 1, 13, 8, 30)), ("(CPI) for January", at(2027, 2, 11, 8, 30)), ("(CPI) for June", at(2027, 7, 14, 8, 30)),
        ("(CPI) for October", at(2027, 11, 10, 8, 30)), ("(PPI) for December", at(2027, 1, 14, 8, 30)), ("(PPI) for May", at(2027, 6, 11, 8, 30)),
        ("(PPI) for July", at(2027, 8, 10, 8, 30)), ("(PPI) for August", at(2027, 9, 10, 8, 30)), ("Retail sales for November", at(2027, 12, 15, 8, 30)),
        ("minutes of the December 8-9 meeting", at(2026, 12, 30, 14)), ("minutes of the January 26-27 meeting", at(2027, 2, 17, 14)),
        ("minutes of the April 27-28 meeting", at(2027, 5, 19, 14)), ("minutes of the November 16-17 meeting", at(2027, 12, 8, 14)),
    ])
    def test_by_hand(self, words, when):
        assert [d.at for d in self.of(words)] == [when]

    def test_the_fed_decides_on_wednesdays_and_not_in_october(self):
        days = [d.at.date() for d in self.of("interest rate decision")]
        assert {d.weekday() for d in days} == {2} and {d.month for d in days if d.year == 2027} == {1, 3, 4, 6, 7, 9, 11}
        assert {d.at.time() for d in self.of("Fed ")} == {time(14)}

    def test_reports_come_before_the_open_on_weekdays(self):
        reports = [d for d in market_dates.DATES if "Fed" not in d.title]
        assert {d.at.time() for d in reports} == {time(8, 30)} and max(d.at.weekday() for d in reports) == 4
        assert {d.at.weekday() for d in self.of("Jobs report")} == {4}
        assert [d.at.month for d in self.of("(CPI)")] == list(range(1, 13))

    def test_new_york_s_clock_in_winter_and_summer(self):
        assert [d.at.isoformat() for d in self.of("Jobs report")][0] == "2027-01-08T08:30:00-05:00"
        assert [d.at.isoformat() for d in self.of("Jobs report")][6] == "2027-07-02T08:30:00-04:00"

    def test_every_one_has_its_official_page(self):
        hosts = {d.url.split("/")[2] for d in market_dates.DATES}
        assert hosts == {"www.bls.gov", "www.census.gov", "www.bea.gov", "www.federalreserve.gov"} and all(d.url.startswith("https://") for d in market_dates.DATES)

    def test_the_list_is_known_to_its_last_day(self):
        assert market_dates.DATES[-1].at.date() <= market_dates.KNOWN_UNTIL == date(2027, 12, 31)


class TestComing:
    def titles(self, now):
        return [i["title"] for i in nl.dates(now)]

    def test_the_day_the_owner_asked_for_it(self, calendar):
        calendar({date(2027, 1, 1): None})
        assert nl.dates(at(2026, 12, 30, 9, 50)) == [
            {"kind": "date", "title": "Fed minutes of the December 8-9 meeting", "day": "2026-12-30", "at": "2026-12-30T14:00:00-05:00",
             "url": "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm", "source": None},
            {"kind": "closed", "title": "US stock market closed", "day": "2027-01-01", "at": None, "url": None, "source": None},
            {"kind": "date", "title": "Jobs report for December", "day": "2027-01-08", "at": "2027-01-08T08:30:00-05:00",
             "url": "https://www.bls.gov/news.release/empsit.nr0.htm", "source": None},
            {"kind": "date", "title": "Inflation report (CPI) for December", "day": "2027-01-13", "at": "2027-01-13T08:30:00-05:00",
             "url": "https://www.bls.gov/news.release/cpi.nr0.htm", "source": None},
        ]

    def test_a_date_stays_through_its_day_in_new_york_and_no_longer(self):
        for now in (at(2026, 12, 30, 0, 0), at(2026, 12, 30, 23, 59), datetime(2026, 12, 31, 4, 59, tzinfo=timezone.utc)):
            assert self.titles(now)[0].startswith("Fed minutes")
        for now in (at(2026, 12, 31, 0, 0), datetime(2026, 12, 31, 5, 0, tzinfo=timezone.utc)):
            assert self.titles(now)[0] == "Jobs report for December"

    def test_a_week_with_many_and_one_with_none(self):
        assert self.titles(at(2027, 1, 11)) == ["Inflation report (CPI) for December", "Producer prices (PPI) for December", "Retail sales for December"]
        busy = self.titles(at(2027, 4, 27))                    # decision, GDP; the next one is 10 days off
        assert busy == ["Fed interest rate decision", "GDP and PCE inflation", "Jobs report for April"]
        assert len(self.titles(at(2027, 2, 11))) == 4          # CPI 11th, PPI 12th, retail sales and minutes on the 17th: the seventh day
        assert self.titles(at(2027, 2, 10))[-1] == "Retail sales for January" and len(self.titles(at(2027, 2, 10))) == 3     # the 17th is a week off: only to make three
        for i in range(366):
            now = at(2026, 12, 30) + timedelta(days=i)
            got = [i["day"] for i in nl.dates(now) if i["kind"] == "date"]
            assert got == sorted(got) and got[:1] >= [str(now.date())][:len(got)]

    def test_days_without_a_full_session(self, calendar):
        calendar({date(2027, 1, 18): None, date(2027, 1, 22): time(13)})
        got = nl.dates(at(2027, 1, 16))                        # a Saturday
        assert [(i["kind"], i["title"], i["day"], i["at"]) for i in got if i["kind"] == "closed"] == [
            ("closed", "US stock market closed", "2027-01-18", None), ("closed", "US stock market closes early", "2027-01-22", "2027-01-22T13:00:00-05:00")]
        assert not [i for i in nl.dates(at(2027, 1, 19)) if i["title"] == "US stock market closed"]
        assert not [i for i in nl.dates(at(2027, 1, 11)) if i["kind"] == "closed"]                # the 18th is the eighth day

    def test_a_calendar_that_cannot_be_read_closes_nothing(self, monkeypatch):
        def down(start, end):
            raise ConnectionError("no calendar")
        monkeypatch.setattr(sessions, "_read", down)
        got = nl.dates(at(2026, 12, 30))
        assert [i["kind"] for i in got] == ["date"] * 3

    def test_a_list_that_runs_out_says_so(self):
        note = "Fed and report dates after December 31, 2027 are not in the app yet"
        assert note not in self.titles(at(2027, 11, 30)) and self.titles(at(2027, 12, 1))[-1] == note
        assert self.titles(at(2027, 12, 31))[-1] == note and self.titles(at(2028, 1, 1)) == [note] == self.titles(at(2029, 6, 1))


class TestHeadlines:
    NOW = datetime(2026, 12, 30, 14, 30, tzinfo=timezone.utc)

    def news(self, now=NOW):
        return [i for i in nl.view(now)["items"] if i["kind"] == "news"]

    def titles(self, now=NOW):
        return [i["title"] for i in self.news(now)]

    # the page's own feeds on the morning of 2026-12-30
    ABOUT_THE_MARKET = ["Stocks seesaw as traders brace for Fed minutes: Live updates", "Our top 10 things to watch in the stock market Wednesday",
                        "Treasury yields edge higher ahead of Fed minutes, as traders weigh a January hike", "Bombshell court ruling takes down one of crypto’s hottest trades",
                        "Wall Street faces two ‘death crosses.’ Can Santa Claus still deliver a rally?", "The boldest bitcoin predictions for 2027 are in — from $25,000 to $150,000",
                        "What the Fed’s next move means", "FED HOLDS", "Federal Reserve names a new vice chair", "How the FOMC voted",
                        "Interest rates may stay high", "Mortgage rate falls", "The case for a rate cut", "ECB plans rate hikes", "Before the rate decision",
                        "Why inflation is back", "CPI rises 0.3% in December", "PPI falls", "The PCE index in charts", "U.S. consumer prices dip in November", "Producer prices rise",
                        "Wholesale prices jumped 6.3% annually in September", "Retail sales growth hits 18-month low", "What the jobs report says", "Payrolls grow by 90,000",
                        "The unemployment rate rises", "Jobless claims fall", "GDP grows 2.1%", "Is a recession near?", "Tariff ruling due", "Treasuries rally", "Treasury sells $70 billion of notes", "A bond yield to fear", "The bond market is calm",
                        "S&P 500 hits a record", "Nasdaq falls 2%", "Dow rises more than 500 points", "A good week for the stock market", "What stock futures say this morning",
                        "Global markets after Iran strikes", "Threat jolts world stocks", "Asian markets fall", "How European stocks closed",
                        "Why oil prices matter", "Saudi crude gets cheaper", "OPEC meets", "Bitcoin falls", "Crypto slides", "Is a government shutdown coming?", "The debt ceiling is back",
                        "Stocks close higher", "US stocks close higher", "U.S. stock rally fades", "Markets dip", "Bonds sell off", "Oil surges", "Yields climb",
                        "CNBC Daily Open: Bonds sell-off, markets dip", "The 2027 chart outlook: Markets show signs of improvement"]
    ABOUT_SOMETHING_ELSE = ["The year’s most popular Moneyist letter came from a Walmart worker in his 70s", "NRG Energy to build $3.2 billion Texas plant under 15-year AI hyperscaler deal",
                            "Should I dip into my 401(k) to pay my credit-card debt? What happens if I lose my job?", "Trump's Cuba strikes raise stakes for Rubio in 2028",
                            "6 stocks that look attractive because they are beaten down by tax-loss selling", "Oracle lines up to $15.7 billion from Broadcom for OpenAI chips, report says",
                            "The Saver’s Match starts in 2027. Here's who can get up to $1,000 for retirement", "I'm buying Ferrari stock for a competitive edge few companies can match",
                            "FedEx raises its outlook", "Dowdy decor is back", "Cryptocat is a new game", "A federal judge rules on a merger",
                            "I’m fed up with my brother", "How she fed a family of six on $40 a week", "Fed Up With Your Bank? Here is what to do", "Stocks to buy now: 5 names", "Our picks: stocks to own in 2027", "Dow Inc. cuts 800 jobs",
                            "A dividend stock that yields 8%", "How I split my money between bonds, oil and cash", "Asian bank cyberattacks led to $20 million in unauthorized transfers", ""]

    @pytest.mark.parametrize("title", ABOUT_THE_MARKET)
    def test_about_the_market(self, feeds, title):
        feeds["articles"] = [article(title)]
        assert self.titles() == [title]

    @pytest.mark.parametrize("title", ABOUT_SOMETHING_ELSE)
    def test_about_something_else(self, feeds, title):
        feeds["articles"] = [article(title)]
        assert self.titles() == []

    def test_what_is_sent(self, feeds):
        feeds["articles"] = [article("  Fed  minutes\nare out ", when="2026-12-30T14:22:00Z", link="https://www.marketwatch.com/x?a=1&b=2", source="MarketWatch")]
        assert self.news() == [{"kind": "news", "title": "Fed minutes are out", "day": None, "at": "2026-12-30T14:22:00+00:00",
                                "url": "https://www.marketwatch.com/x?a=1&b=2", "source": "MarketWatch"}]

    def test_the_newest_five_whatever_order_the_feeds_have(self, feeds):
        feeds["articles"] = [article(f"Fed story {m}", when=f"Wed, 30 Dec 2026 13:{m:02d}:00 GMT") for m in (10, 50, 20, 40, 30, 59, 0)]
        assert self.titles() == [f"Fed story {m}" for m in (59, 50, 40, 30, 20)]

    def test_the_same_headline_once_at_its_newest(self, feeds):
        feeds["articles"] = [article("Fed holds", when="Wed, 30 Dec 2026 12:00:00 GMT", source="CNBC"), article("FED HOLDS", when="Wed, 30 Dec 2026 13:00:00 GMT", source="MarketWatch")]
        assert [(i["title"], i["source"]) for i in self.news()] == [("FED HOLDS", "MarketWatch")]

    def test_nothing_older_than_a_day_and_nothing_from_tomorrow(self, feeds):
        feeds["articles"] = [article("Fed a", when="Tue, 29 Dec 2026 14:30:00 GMT"), article("Fed b", when="Tue, 29 Dec 2026 14:29:59 GMT"),
                             article("Fed c", when="Wed, 30 Dec 2026 15:30:00 GMT"), article("Fed d", when="Wed, 30 Dec 2026 15:30:01 GMT"),
                             article("Fed e", when="Wed, 30 Dec 2026 09:00:00 -0500")]
        assert self.titles() == ["Fed c", "Fed e", "Fed a"]

    @pytest.mark.parametrize("when", ["", None, "yesterday", "32 Dec 2026", 5])
    def test_one_without_a_date_is_left_out(self, feeds, when):
        feeds["articles"] = [article("Fed x", when=when), article("Fed y")]
        assert self.titles() == ["Fed y"]

    def test_a_date_without_a_zone_is_read_as_utc(self, feeds):
        feeds["articles"] = [article("Fed x", when="2026-12-30T14:00:00")]
        assert self.news()[0]["at"] == "2026-12-30T14:00:00+00:00"

    @pytest.mark.parametrize("link", ["javascript:alert(1)", "", None, "//evil.example", "ftp://x", "data:text/html,x"])
    def test_only_a_web_address_becomes_a_link(self, feeds, link):
        feeds["articles"] = [article("Fed x", link=link)]
        assert self.news()[0]["url"] is None

    def test_a_very_long_one_is_cut(self, feeds):
        feeds["articles"] = [article("Fed " + "x" * 500)]
        assert len(self.titles()[0]) == 200

    def test_the_feeds_are_read_every_five_minutes_at_most(self, feeds, monkeypatch):
        clock = [1000.0]
        monkeypatch.setattr(nl.time, "monotonic", lambda: clock[0])
        feeds["articles"] = [article("Fed x")]
        for later, reads in ((0, 1), (1, 1), (298.9, 1), (0.1, 2), (299, 2), (1, 3)):
            clock[0] += later
            assert self.titles() == ["Fed x"] and feeds["reads"] == reads, clock

    @pytest.mark.parametrize("how", ["raise", "empty"])
    def test_feeds_that_fail_leave_the_last_ones_until_they_are_old(self, feeds, monkeypatch, how):
        clock = [0.0]
        monkeypatch.setattr(nl.time, "monotonic", lambda: clock[0])
        feeds["articles"] = [article("Fed x")]
        assert self.titles() == ["Fed x"]
        feeds["articles"], feeds["fail"] = [], ConnectionError("down") if how == "raise" else None
        clock[0] = 400.0
        assert self.titles() == ["Fed x"] and feeds["reads"] == 2
        assert self.titles() == ["Fed x"] and feeds["reads"] == 2              # and they are not asked again at once
        assert self.titles(self.NOW + timedelta(days=1)) == []

    def test_feeds_that_fail_from_the_start_are_not_asked_by_every_request(self, feeds):
        feeds["fail"] = ConnectionError("down")
        assert [self.titles() for _ in range(3)] == [[]] * 3 and feeds["reads"] == 1

    @pytest.fixture
    def slow(self, monkeypatch):
        """Feeds that answer when they are let go."""
        begun, go = threading.Event(), threading.Event()

        def fetch(symbols=None, max_age=None):
            begun.set()
            assert go.wait(10)
            return [article("Fed x")]
        monkeypatch.setattr(news_sentiment, "fetch_news", fetch)
        yield begun, go
        go.set()
        for t in threading.enumerate():
            if t.name == "news-line":
                t.join(10)

    def test_only_one_request_waits_for_the_feeds(self, slow):
        begun, go = slow
        got = []
        first = threading.Thread(target=lambda: got.append(self.titles()))
        first.start()
        assert begun.wait(10)
        assert nl.view(self.NOW)["reading"] and self.titles() == []     # at once, with what there is
        go.set()
        first.join(10)
        assert got == [["Fed x"]] and self.titles() == ["Fed x"]

    def test_feeds_that_hang_do_not_hold_the_dates_up(self, slow, monkeypatch):
        begun, go = slow
        assert nl.WAIT <= 5
        monkeypatch.setattr(nl, "WAIT", 0.05)
        first = nl.view(self.NOW)
        assert [i["kind"] for i in first["items"]] == ["date"] * 3 and first["reading"] and begun.wait(10)
        [reader] = [t for t in threading.enumerate() if t.name == "news-line"]
        assert reader.daemon                                    # nor the server, when it stops
        go.set()
        reader.join(10)
        assert self.titles() == ["Fed x"]                       # what came after all is there for the next one
        assert not nl.view(self.NOW)["reading"]

    def test_headlines_that_come_in_while_the_answer_is_made_are_asked_for_again(self, slow, monkeypatch):
        """The page asks again in five minutes otherwise, and would show none until then."""
        begun, go = slow
        monkeypatch.setattr(nl, "WAIT", 0.05)
        taken = nl.headlines

        def just_too_early(now):
            out = taken(now)
            go.set()
            [t.join(10) for t in threading.enumerate() if t.name == "news-line"]
            return out
        monkeypatch.setattr(nl, "headlines", just_too_early)
        first, second = nl.view(self.NOW), nl.view(self.NOW)
        assert [first["reading"], len(first["items"]), second["reading"], len(second["items"])] == [True, 3, False, 4]


class TestTheWholeLine:
    def test_dates_first_then_headlines(self, feeds):
        feeds["articles"] = [article("Fed x")]
        line = nl.view(at(2026, 12, 30, 9, 50))
        assert [i["kind"] for i in line["items"]] == ["date"] * 3 + ["news"] and line["reading"] is False

    def test_feeds_that_fail_cost_no_date(self, feeds):
        feeds["fail"] = ConnectionError("down")
        line = nl.view(at(2026, 12, 30, 9, 50))
        assert [i["kind"] for i in line["items"]] == ["date"] * 3 and line["reading"] is False

    def test_the_route(self, feeds):
        from src.api.routes import router
        feeds["articles"] = [article("Fed x", when=datetime.now(timezone.utc).isoformat())]
        app = FastAPI()
        app.include_router(router)
        r = TestClient(app).get("/market/news-line")
        items = r.json()["items"]
        assert r.status_code == 200 and items[-1]["title"] == "Fed x" and r.json() == json.loads(json.dumps(nl.view()))
        assert all(set(i) == {"kind", "title", "day", "at", "url", "source"} for i in items)
