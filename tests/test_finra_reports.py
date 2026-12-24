"""FINRA reports (src/data/finra_client.py): never part of a report kept as
the whole, a published report kept a day, a failure remembered for minutes.

* A later page that failed left the pages read so far cached as the day's
  report: a symbol on a page never read was then "not in the report".
* A day's report and a short-interest cycle do not change once published,
  but were kept 15 minutes: 55 requests of up to 5,000 rows, all day long.
* With FINRA not answering, every candidate date waited out its own timeout.
No network: requests.post is a fake.
"""

from datetime import datetime

import pytest

from src.data import cache as cache_mod
from src.data import finra_client as fc

DAY = datetime(2026, 11, 10)


def row(sym, short=1, total=2):
    return {"securitiesInformationProcessorSymbolIdentifier": sym, "shortParQuantity": short,
            "shortExemptParQuantity": 0, "totalParQuantity": total}


def si_row(sym, short=100):
    return {"symbolCode": sym, "currentShortPositionQuantity": short, "previousShortPositionQuantity": 90,
            "averageDailyVolumeQuantity": 50, "daysToCoverQuantity": 2.0, "changePercent": 11.1,
            "settlementDate": "2026-10-30"}


class Resp:
    def __init__(self, rows=None, status=200, broken=False):
        self.rows, self.status_code, self.broken = rows, status, broken

    def json(self):
        if self.broken:
            raise ValueError("not JSON")
        return self.rows


class Mem:
    def __init__(self):
        self.d = {}

    def get(self, k):
        return self.d.get(k)

    def set(self, k, v):
        self.d[k] = v


@pytest.fixture
def finra(monkeypatch):
    """world['pages'] is what FINRA answers, in order; an Exception is raised."""
    world = {"pages": [], "sent": [], "reports": Mem(), "cache": Mem(), "slept": []}

    def post(url, json=None, headers=None, timeout=None):
        world["sent"].append((url, json["offset"], json["limit"], timeout))
        answer = world["pages"].pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(fc.requests, "post", post)
    monkeypatch.setattr(fc, "_reports", world["reports"])
    monkeypatch.setattr(fc, "_cache", world["cache"])
    monkeypatch.setattr(fc, "_failed_at", {})
    monkeypatch.setattr(fc.time, "sleep", lambda s: world["slept"].append(s))
    return world


FULL = [row("GME")] * 5000


class TestADailyReport:
    def test_every_page_is_read_and_the_whole_report_kept(self, finra):
        finra["pages"] = [Resp(FULL), Resp([row("AMC", 7, 9)])]
        got = fc._fetch_daily_report(DAY)
        assert got["GME"]["short_volume"] == 5000 and got["AMC"] == {"short_volume": 7, "short_exempt_volume": 0, "total_volume": 9}
        assert [s[1] for s in finra["sent"]] == [0, 5000]
        assert finra["reports"].d["finra_daily_2026-11-10"] == got
        assert finra["cache"].d == {}                         # not in the 15-minute store

    @pytest.mark.parametrize("rest", [[Resp(status=500), Resp(status=500)], [Resp(status=429), Resp(status=503)],
                                      [ConnectionError("reset")], [Resp(broken=True)], [Resp(status=404)]])
    def test_a_report_cut_short_is_not_the_days_report(self, finra, rest):
        """The first 5,000 rows used to be kept as the whole day."""
        finra["pages"] = [Resp(FULL), *rest]
        assert fc._fetch_daily_report(DAY) == {}
        assert finra["reports"].d == {} and finra["cache"].d == {} and finra["pages"] == []
        assert len(finra["sent"]) == 1 + len(rest)            # one more try for a failed page, never a third

    @pytest.mark.parametrize("status", [429, 500, 503])
    def test_a_throttled_or_failed_page_gets_one_more_try(self, finra, status):
        """One throttled page in a 55-request refresh used to cost the whole report."""
        finra["pages"] = [Resp(FULL), Resp(status=status), Resp([row("AMC", 7, 9)])]
        got = fc._fetch_daily_report(DAY)
        assert got["AMC"]["short_volume"] == 7 and got["GME"]["short_volume"] == 5000
        assert [s[1] for s in finra["sent"]] == [0, 5000, 5000] and finra["slept"] == [fc.RETRY_WAIT_SECONDS]

    def test_each_page_has_its_own_one_more_try(self, finra):
        finra["pages"] = [Resp(status=503), Resp(FULL), Resp(status=429), Resp([row("AMC")])]
        assert "AMC" in fc._fetch_daily_report(DAY) and len(finra["slept"]) == 2

    @pytest.mark.parametrize("status", [503, 429])
    def test_a_first_page_that_fails_twice_is_a_failure(self, finra, status):
        """Throttled twice is not "nothing published": it is remembered, so FINRA is not asked again at once."""
        finra["pages"] = [Resp(status=status), Resp(status=status), Resp([row("GME")])]
        assert fc._fetch_daily_report(DAY) == {} and "finra_daily_2026-11-10" in fc._failed_at
        assert len(finra["sent"]) == 2 and len(finra["slept"]) == 1
        assert fc._fetch_daily_report(DAY) == {} and len(finra["sent"]) == 2

    def test_a_report_that_ends_on_a_full_page(self, finra):
        finra["pages"] = [Resp(FULL), Resp([])]
        assert fc._fetch_daily_report(DAY)["GME"]["short_volume"] == 5000
        assert "finra_daily_2026-11-10" in finra["reports"].d

    def test_no_content_after_a_full_page_ends_the_report_too(self, finra):
        finra["pages"] = [Resp(FULL), Resp(status=204)]
        assert fc._fetch_daily_report(DAY)["GME"]["short_volume"] == 5000
        assert "finra_daily_2026-11-10" in finra["reports"].d

    @pytest.mark.parametrize("first", [Resp([]), Resp(status=204), Resp(status=400)])
    def test_a_day_with_no_report_is_empty_and_not_a_failure(self, finra, first):
        finra["pages"] = [first, Resp([row("GME")])]
        assert fc._fetch_daily_report(DAY) == {}
        assert finra["reports"].d == {} and fc._failed_at == {}
        assert fc._fetch_daily_report(DAY) == {"GME": {"short_volume": 1, "short_exempt_volume": 0, "total_volume": 2}}

    def test_a_kept_report_is_not_asked_for_again(self, finra):
        finra["pages"] = [Resp([row("GME")])]
        first = fc._fetch_daily_report(DAY)
        assert fc._fetch_daily_report(DAY) == first and len(finra["sent"]) == 1


class TestAFailureIsRemembered:
    def test_the_same_report_is_not_tried_again_at_once(self, finra):
        finra["pages"] = [ConnectionError("timed out"), Resp([row("GME")])]
        assert fc._fetch_daily_report(DAY) == {}
        assert fc._fetch_daily_report(DAY) == {} and len(finra["sent"]) == 1

    def test_it_is_tried_again_after_five_minutes(self, finra, monkeypatch):
        finra["pages"] = [ConnectionError("timed out"), Resp([row("GME")])]
        fc._fetch_daily_report(DAY)
        real = fc.time.time()
        monkeypatch.setattr(fc.time, "time", lambda: real + fc.FAILURE_MEMORY_SECONDS + 1)
        assert "GME" in fc._fetch_daily_report(DAY) and len(finra["sent"]) == 2

    def test_another_day_is_still_asked(self, finra):
        finra["pages"] = [ConnectionError("timed out"), Resp([row("GME")])]
        fc._fetch_daily_report(DAY)
        assert "GME" in fc._fetch_daily_report(datetime(2026, 11, 9))

    def test_old_failures_do_not_pile_up(self, finra, monkeypatch):
        fc._failed_at.update({f"old{i}": 0.0 for i in range(50)})
        finra["pages"] = [ConnectionError("timed out")]
        fc._fetch_daily_report(DAY)
        assert list(fc._failed_at) == ["finra_daily_2026-11-10"]


class TestAShortInterestCycle:
    def test_the_whole_cycle_is_kept_for_the_day(self, finra):
        finra["pages"] = [Resp([si_row("GME")] * 5000), Resp([si_row("AMC", 7)])]
        got = fc._fetch_short_interest_cycle("2026-10-30")
        assert got["AMC"]["shares_short"] == 7 and got["GME"]["days_to_cover"] == 2.0
        assert finra["reports"].d["finra_si_2026-10-30"] == got and finra["cache"].d == {}
        assert fc._fetch_short_interest_cycle("2026-10-30") == got and len(finra["sent"]) == 2

    @pytest.mark.parametrize("rest", [[Resp(status=500), Resp(status=500)], [ConnectionError("reset")]])
    def test_a_cycle_cut_short_is_not_the_cycle(self, finra, rest):
        finra["pages"] = [Resp([si_row("GME")] * 5000), *rest]
        assert fc._fetch_short_interest_cycle("2026-10-30") == {}
        assert finra["reports"].d == {} and "finra_si_2026-10-30" in fc._failed_at

    def test_a_cycle_not_published_yet(self, finra):
        finra["pages"] = [Resp([])]
        assert fc._fetch_short_interest_cycle("2026-11-14") == {} and fc._failed_at == {}


class TestOnlyASettledReportIsKeptTheDay:
    """A report read while FINRA was still loading it would otherwise stay short for a day."""

    @pytest.fixture
    def today(self, monkeypatch):
        class Fixed(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 11, 12, 1, 30)        # the server's clock (UTC): the evening of the 11th in New York

        monkeypatch.setattr(fc, "datetime", Fixed)

    @pytest.mark.parametrize("day, long_kept", [
        (datetime(2026, 11, 12), False),     # today by the server's clock
        (datetime(2026, 11, 11), False),     # the newest day asked for: FINRA may still be publishing it
        (datetime(2026, 11, 10), True),
        (datetime(2026, 11, 3), True),
    ])
    def test_a_daily_report(self, finra, today, day, long_kept):
        finra["pages"] = [Resp([row("GME")])]
        fc._fetch_daily_report(day)
        key = f"finra_daily_{day:%Y-%m-%d}"
        assert (key in finra["reports"].d) is long_kept and (key in finra["cache"].d) is (not long_kept)
        assert fc._fetch_daily_report(day) and len(finra["sent"]) == 1        # read back from where it was put

    @pytest.mark.parametrize("settled, long_kept", [("2026-10-30", False), ("2026-10-29", True), ("2026-10-15", True)])
    def test_a_short_interest_cycle(self, finra, today, settled, long_kept):
        """14 days after its settlement date; the 30th is 13 days before the 12th."""
        finra["pages"] = [Resp([si_row("GME")])]
        fc._fetch_short_interest_cycle(settled)
        key = f"finra_si_{settled}"
        assert (key in finra["reports"].d) is long_kept and (key in finra["cache"].d) is (not long_kept)

    def test_a_date_that_is_not_a_date_goes_to_the_short_store(self, finra, today):
        finra["pages"] = [Resp([si_row("GME")])]
        fc._fetch_short_interest_cycle("not-a-date")
        assert "finra_si_not-a-date" in finra["cache"].d


class TestTheReportsStore:
    def test_it_keeps_a_day_in_its_own_folder(self):
        assert fc.REPORT_KEEP_SECONDS == 24 * 60 * 60

    def test_a_cache_with_its_own_keep_time_has_its_own_folder(self, tmp_path, monkeypatch):
        from config.settings import settings
        monkeypatch.setattr(settings, "cache_dir", str(tmp_path))
        long_lived = cache_mod.Cache(ttl_seconds=3600, subdir="reports")
        shared = cache_mod.Cache()
        long_lived.set("k", "a report")
        shared.set("k", "bars")
        assert long_lived.get("k") == "a report" and shared.get("k") == "bars"
        assert sorted(p.name for p in tmp_path.iterdir() if p.is_dir()) == ["reports"]

    def test_the_shared_folders_sweep_leaves_it_alone(self, tmp_path, monkeypatch):
        """Files are swept by their folder's keep time: in the shared folder a
        report would be removed after 15 minutes."""
        import os
        import time
        from config.settings import settings
        monkeypatch.setattr(settings, "cache_dir", str(tmp_path))
        long_lived = cache_mod.Cache(ttl_seconds=24 * 3600, subdir="reports")
        shared = cache_mod.Cache()
        long_lived.set("k", "a report")
        (path,) = (tmp_path / "reports").iterdir()
        an_hour_ago = time.time() - 3600
        os.utime(path, (an_hour_ago, an_hour_ago))
        shared.sweep()
        long_lived.sweep()
        assert path.exists()

    def test_a_keep_time_without_a_folder_is_refused(self):
        with pytest.raises(ValueError):
            cache_mod.Cache(ttl_seconds=3600)
