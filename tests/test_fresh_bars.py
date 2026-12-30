"""Bars no older than the caller needs.

* The daily scan comes round every ten minutes and the bar cache keeps a
  fetched frame fifteen, so every second "refresh" read the previous cycle's
  bars and worked out the same answer again (src/main.py).
* The evening digest (from 16:25) took whatever frame a page view had stored:
  one fetched at 16:10 has the 15:55 price as "the close"
  (src/notifications/map_alerts.py).
`max_age` on Cache.get, client.get_bars and client.get_multi_bars lets a
caller say how old a frame may be. No network.
"""

import pickle
import time
from datetime import date, datetime, time as dtime
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from src import main
from src.data import cache as cache_mod
from src.data import client
from src.notifications import map_alerts as ma

ET = ZoneInfo("America/New_York")


@pytest.fixture
def disk(tmp_path, monkeypatch):
    from config.settings import settings
    monkeypatch.setattr(settings, "cache_dir", str(tmp_path))
    monkeypatch.setattr(settings, "cache_ttl_minutes", 15)
    c = cache_mod.Cache()

    def store(key, value, age):
        """Store `value` as if it had been written `age` seconds ago."""
        c.set(key, value)
        path = c._path(key)
        with open(path, "wb") as f:
            pickle.dump((time.time() - age, value), f)
        return path

    c.store = store
    return c


class TestCacheMaxAge:
    def test_without_a_limit_the_usual_keep_time_applies(self, disk):
        disk.store("k", "v", age=600)
        assert disk.get("k") == "v"

    @pytest.mark.parametrize("limit, got", [(540, None), (599, None), (601, "v"), (900, "v"), (0, None)])
    def test_a_value_older_than_the_callers_limit_is_not_given(self, disk, limit, got):
        disk.store("k", "v", age=600)
        assert disk.get("k", max_age=limit) == got

    def test_it_stays_for_callers_with_no_limit(self, disk):
        path = disk.store("k", "v", age=600)
        assert disk.get("k", max_age=60) is None
        assert path.exists() and disk.get("k") == "v"

    def test_past_the_keep_time_it_is_gone_whatever_the_limit(self, disk):
        path = disk.store("k", "v", age=16 * 60)
        assert disk.get("k", max_age=10_000) is None and not path.exists()

    def test_a_fresh_value_passes_any_limit(self, disk):
        disk.store("k", "v", age=1)
        assert disk.get("k", max_age=60) == "v"


class FakeCache:
    def __init__(self):
        self.values, self.asked = {}, []

    def get(self, key, max_age=None):
        self.asked.append((key, max_age))
        value, age = self.values.get(key, (None, 0))
        return None if value is None or (max_age is not None and age > max_age) else value

    def set(self, key, value):
        self.values[key] = (value, 0)


def frame():
    idx = pd.to_datetime(["2026-12-22 05:00", "2026-12-23 05:00"], utc=True)
    return pd.DataFrame({"open": [1.0, 2.0], "high": [1.0, 2.0], "low": [1.0, 2.0], "close": [1.0, 2.0],
                         "volume": [10, 20]}, index=idx)


class TestTheClient:
    @pytest.fixture
    def world(self, monkeypatch):
        fake = FakeCache()
        fetched = []
        monkeypatch.setattr(client, "_cache", fake)

        def stock_bars(data_client, symbols, **fields):
            fetched.append(tuple(symbols))
            df = pd.concat({s: frame() for s in symbols}, names=["symbol", "timestamp"])
            return list(symbols), df

        class DataClient:                       # what the single-symbol fetch calls directly
            def get_stock_bars(self, request):
                fetched.append((request.symbol_or_symbols,))
                return type("Barset", (), {"df": frame()})()

        monkeypatch.setattr(client, "_stock_bars", stock_bars)
        monkeypatch.setattr(client, "_get_data_client", lambda: DataClient())
        return fake, fetched

    def test_multi_bars_reads_the_cache_when_no_limit_is_given(self, world):
        fake, fetched = world
        key = "multi_bars_AAA_1Day_200"
        fake.values[key] = ({"AAA": frame()}, 600)
        assert list(client.get_multi_bars(["AAA"], days=200)) == ["AAA"] and fetched == []

    def test_multi_bars_fetches_again_when_the_cached_frame_is_too_old(self, world):
        fake, fetched = world
        fake.values["multi_bars_AAA_1Day_200"] = ({"AAA": frame()}, 600)
        got = client.get_multi_bars(["AAA"], days=200, max_age=540)
        assert fetched == [("AAA",)] and list(got) == ["AAA"]
        assert fake.values["multi_bars_AAA_1Day_200"][1] == 0                  # and the new frame replaced it

    def test_multi_bars_uses_a_frame_inside_the_limit(self, world):
        fake, fetched = world
        fake.values["multi_bars_AAA_1Day_200"] = ({"AAA": frame()}, 500)
        client.get_multi_bars(["AAA"], days=200, max_age=540)
        assert fetched == []

    def test_single_bars_take_the_limit_too(self, world):
        fake, fetched = world
        fake.values["bars_AAA_1Day_200"] = (frame(), 600)
        client.get_bars("AAA", days=200)
        assert fetched == []
        client.get_bars("AAA", days=200, max_age=540)
        assert fetched == [("AAA",)]


class TestTheDailyScan:
    def test_what_the_pages_show_of_it_is_no_older_than_a_scan_of_their_own(self):
        """That one is made from bars of up to 15 minutes and kept for two. The loop took bars of up to nine minutes, which
        a page's scan had fetched while the loop was late, and /scan then gave its ranking out for 15 more: 24."""
        from src.api import routes
        assert 0 < main._BARS_MAX_AGE < main._REFRESH_INTERVAL
        assert main._BARS_MAX_AGE + routes._LOOP_SCAN_AGE <= 15 * 60 + routes._SCAN_CACHE_TTL

    def test_the_loop_asks_for_its_own_bars(self):
        """The two fetches of the daily scan carry the limit (a cycle is too
        long to run here: this reads the loop's own two calls)."""
        import inspect
        src = inspect.getsource(main)
        assert 'client.get_bars("SPY", days=200, max_age=_BARS_MAX_AGE)' in src
        assert "client.get_multi_bars(symbols, days=200, max_age=_BARS_MAX_AGE)" in src


class TestTheDigest:
    DAY = date(2026, 12, 23)

    @pytest.mark.parametrize("hh, mm, want", [
        (16, 25, 9 * 60),        # the digest's first minute: only a frame fetched after 16:16 will do
        (16, 16, 0), (16, 10, 0),   # before the feed has the close: nothing kept is good enough
        (17, 16, 3600),
    ])
    def test_how_old_a_frame_may_be(self, hh, mm, want):
        now = datetime(2026, 12, 23, hh, mm, tzinfo=ET)
        assert ma._fresh_enough(self.DAY, now) == want

    def test_a_half_day_counts_from_its_own_close(self, calendar):
        calendar({date(2026, 12, 24): dtime(13, 0)})
        assert ma._fresh_enough(date(2026, 12, 24), datetime(2026, 12, 24, 13, 26, tzinfo=ET)) == 10 * 60

    def test_an_earlier_session_accepts_any_kept_frame(self):
        now = datetime(2026, 12, 24, 9, 0, tzinfo=ET)
        assert ma._fresh_enough(self.DAY, now) > 15 * 60

    def test_the_digest_reads_bars_with_that_limit(self, monkeypatch):
        seen = {}

        def fake(symbols, days=200, max_age=None, **kw):
            seen["max_age"] = max_age
            return {}

        monkeypatch.setattr(client, "get_multi_bars", fake)
        monkeypatch.setattr(ma, "_fresh_enough", lambda until, now=None: 123.0)
        ma._daily("AAA", self.DAY)
        assert seen["max_age"] == 123.0
