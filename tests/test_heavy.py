"""Memory guard for the background loops (src/heavy.py), the volume profile
built in small pieces and saved, and the intraday bar cache that no longer
grows all day. Found in production on 2026-11-11: Render killed the process
for using over 512 MB a dozen times, because the loops' heavy steps ran at
the same time and the volume profile alone took memory from 88 MB to 479 MB."""

import inspect
import threading
import time
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from src import heavy


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(heavy, "_state", {"steps": {}, "skipped": {}, "waited_out": 0, "allocator": {}})
    monkeypatch.setattr(heavy, "_lock", threading.RLock())


class TestOneAtATime:
    def test_run_returns_the_result_and_records_the_step(self):
        assert heavy.run("adder", lambda a, b=0: a + b, 2, b=3) == 5
        step = heavy.status()["steps"]["adder"]
        assert step["seconds"] >= 0 and "mb_after" in step

    def test_steps_from_different_threads_never_overlap(self):
        running, most = [0], [0]
        guard = threading.Lock()

        def step():
            with guard:
                running[0] += 1
                most[0] = max(most[0], running[0])
            time.sleep(0.02)
            with guard:
                running[0] -= 1

        threads = [threading.Thread(target=heavy.run, args=(f"s{i}", step)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert most[0] == 1

    def test_nested_step_in_the_same_thread_does_not_deadlock(self):
        assert heavy.run("outer", lambda: heavy.run("inner", lambda: "ok")) == "ok"

    def test_a_failing_step_frees_the_slot_and_raises(self):
        def boom():
            raise ValueError("bad data")

        with pytest.raises(ValueError):
            heavy.run("boom", boom)
        done = []
        t = threading.Thread(target=lambda: done.append(heavy.run("next", lambda: 1)))
        t.start()
        t.join(timeout=2)
        assert done == [1]

    def test_a_step_stuck_elsewhere_cannot_block_forever(self, monkeypatch):
        monkeypatch.setattr(heavy, "WAIT_LIMIT", 0.1)
        hold, release = threading.Event(), threading.Event()

        def stuck():
            hold.set()
            release.wait(2)

        t = threading.Thread(target=heavy.run, args=("stuck", stuck))
        t.start()
        hold.wait(1)
        started = time.time()
        assert heavy.run("alerts", lambda: "sent") == "sent"
        assert time.time() - started < 1
        assert heavy.status()["waited_out"] == 1
        release.set()
        t.join()


class TestSkipOptional:
    def test_skips_when_memory_stays_high(self, monkeypatch):
        monkeypatch.setattr(heavy, "rss_mb", lambda: 400.0)
        assert heavy.should_skip("spike watch") is True
        assert heavy.should_skip("spike watch") is True
        assert heavy.status()["skipped"] == {"spike watch": 2}

    def test_runs_when_freeing_memory_is_enough(self, monkeypatch):
        readings = iter([400.0, 200.0])
        monkeypatch.setattr(heavy, "rss_mb", lambda: next(readings, 200.0))
        assert heavy.should_skip("spike watch") is False
        assert heavy.status()["skipped"] == {}

    @pytest.mark.parametrize("mb", [None, 0.0, 359.9, 360.0])
    def test_runs_at_or_below_the_line_or_when_unknown(self, monkeypatch, mb):
        monkeypatch.setattr(heavy, "rss_mb", lambda: mb)
        assert heavy.should_skip("x") is False

    def test_reading_never_raises(self):
        assert heavy.rss_mb() is None or heavy.rss_mb() > 0
        assert heavy.peak_mb() > 0
        heavy.release()


class TestAllocator:
    def test_no_op_off_linux(self, monkeypatch):
        monkeypatch.setattr(heavy.sys, "platform", "darwin")
        assert heavy.configure_allocator() == {}
        assert heavy.status()["allocator"] == {}

    def test_sets_arena_max_and_fixed_thresholds_on_linux(self, monkeypatch):
        calls = []

        class Libc:
            def mallopt(self, param, value):
                calls.append((param, value))
                return 1

        monkeypatch.setattr(heavy.sys, "platform", "linux")
        monkeypatch.setattr(heavy.ctypes, "CDLL", lambda name: Libc())
        applied = heavy.configure_allocator()
        assert applied == {"arena_max": True, "mmap_threshold": True, "trim_threshold": True}
        assert (-8, 2) in calls and (-3, 131072) in calls and (-1, 131072) in calls
        assert heavy.status()["allocator"] == applied

    def test_a_refused_setting_is_reported_and_a_missing_libc_never_raises(self, monkeypatch):
        class Libc:
            def mallopt(self, param, value):
                return 0 if param == -8 else 1

        monkeypatch.setattr(heavy.sys, "platform", "linux")
        monkeypatch.setattr(heavy.ctypes, "CDLL", lambda name: Libc())
        assert heavy.configure_allocator()["arena_max"] is False

        def missing(name):
            raise OSError("libc.so.6: cannot open shared object file")

        monkeypatch.setattr(heavy.ctypes, "CDLL", missing)
        assert heavy.configure_allocator() == {}

    def test_applied_when_the_app_module_loads(self):
        import inspect
        from src import main
        src = inspect.getsource(main)
        assert "heavy.configure_allocator()" in src
        assert src.index("heavy.configure_allocator()") < src.index("def lifespan")


class TestProfileWarmup:
    """The Yahoo Finance warm-up held about 110 MB on the 512 MB host (Render
    step log, 2026-11-11: 115.6 -> 225.3 MB), and Yahoo often refused it."""

    @pytest.fixture
    def calls(self, monkeypatch):
        from src.scanner import profile_screener
        seen = []
        monkeypatch.setattr(profile_screener, "warm_cache", lambda *a, **k: seen.append(1) or 7)
        return seen

    def test_off_by_default(self):
        from config.settings import Settings
        assert Settings.model_fields["profile_warmup_enabled"].default is False

    def test_startup_warmup_does_nothing_when_off(self, monkeypatch, calls):
        from src import main
        monkeypatch.setattr(main.settings, "profile_warmup_enabled", False)
        main._warm_profile_cache_on_startup()
        assert calls == [] and "startup profile warmup" not in heavy.status()["steps"]

    def test_startup_warmup_runs_through_the_guard_when_on(self, monkeypatch, calls):
        from src import main
        monkeypatch.setattr(main.settings, "profile_warmup_enabled", True)
        monkeypatch.setattr(heavy, "rss_mb", lambda: 100.0)
        main._warm_profile_cache_on_startup()
        assert calls == [1] and "startup profile warmup" in heavy.status()["steps"]

    def test_refresh_loop_warmup_is_behind_the_setting(self):
        src = inspect.getsource(__import__("src.main", fromlist=["x"])._refresh_loop)
        assert src.index("if settings.profile_warmup_enabled:") < src.index('"profile warmup", warm_cache')


class TestStockScreenerPage:
    @pytest.fixture
    def client(self, monkeypatch):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from src.api import routes
        self.calls = []
        monkeypatch.setattr(routes, "profile_screen", lambda **k: self.calls.append(k) or [{"ticker": "NVDA"}])
        app = FastAPI()
        app.include_router(routes.router)
        return TestClient(app)

    def test_runs_as_a_heavy_step(self, client, monkeypatch):
        monkeypatch.setattr(heavy, "rss_mb", lambda: 150.0)
        body = client.get("/profile-screener/run?sector=semiconductors").json()
        assert body["count"] == 1 and len(self.calls) == 1
        assert "stock screener page" in heavy.status()["steps"]

    def test_refused_while_memory_is_high(self, client, monkeypatch):
        monkeypatch.setattr(heavy, "rss_mb", lambda: 450.0)
        body = client.get("/profile-screener/run?sector=semiconductors").json()
        assert self.calls == [] and body["count"] == 0 and body["data_ok"] is False
        assert "memory" in body["note"]


class TestWiring:
    def _src(self, fn):
        from src import main
        return inspect.getsource(getattr(main, fn))

    def test_every_heavy_intraday_step_goes_through_the_guard(self):
        src = self._src("_intraday_scan_loop")
        for call in ('heavy.run("intraday patterns"', 'heavy.run("intraday movers"',
                     'heavy.run("volume profile"', 'heavy.run("spike watch"'):
            assert call in src, call
        assert src.index('heavy.should_skip("spike watch")') < src.index('heavy.run("volume profile"')

    def test_alert_and_trading_steps_are_never_skipped(self):
        src = self._src("_intraday_scan_loop")
        assert 'should_skip("intraday patterns")' not in src
        assert 'should_skip("intraday movers")' not in src

    def test_every_heavy_refresh_step_goes_through_the_guard(self):
        src = self._src("_refresh_loop")
        for name in ("daily scan", "cyclical scan", "short squeeze", "catalyst watch",
                     "pre-market gaps", "scorecard outcomes", "profile warmup"):
            assert f'"{name}"' in src, name
        assert 'with heavy.heavy("daily scan")' in src

    def test_startup_warmup_goes_through_the_guard(self):
        assert 'heavy.run("startup profile warmup"' in self._src("_warm_profile_cache_on_startup")

    def test_memory_route(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from src.api.routes import router
        app = FastAPI()
        app.include_router(router)
        r = TestClient(app).get("/health/memory")
        assert r.status_code == 200
        assert {"rss_mb", "peak_mb", "limit_mb", "steps", "skipped", "redis"} <= set(r.json())


# ------------------------------------------------------------ volume profile

ET = __import__("zoneinfo").ZoneInfo("America/New_York")
TODAY = datetime(2026, 11, 11, 11, 0, tzinfo=ET)


def _bars(sessions=6, base=1000.0):
    idx, vol = [], []
    day = TODAY.date()
    done = 0
    while done < sessions:
        day -= timedelta(days=1)
        if day.weekday() >= 5:
            continue
        done += 1
        t = datetime(day.year, day.month, day.day, 9, 30, tzinfo=ET)
        while t.hour < 16:
            idx.append(t.astimezone(timezone.utc))
            vol.append(base)
            t += timedelta(minutes=5)
    return pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": vol},
                        index=pd.DatetimeIndex(idx))


class _Redis:
    def __init__(self):
        self.store = {}

    def get(self, k):
        return self.store.get(k)

    def set(self, k, v):
        self.store[k] = v


class TestVolumeProfile:
    @pytest.fixture(autouse=True)
    def wire(self, monkeypatch):
        from src.scanner import spike_reversal as sr
        from src.data import client, redis_store
        self.sr = sr
        monkeypatch.setattr(sr, "_profile", {})
        monkeypatch.setattr(sr, "_profile_date", "")
        monkeypatch.setattr(sr, "_profile_failed_at", 0.0)
        monkeypatch.setattr(sr, "_profile_asked", set())
        self.redis = _Redis()
        monkeypatch.setattr(redis_store, "_get_redis", lambda: self.redis)
        self.calls = []
        self.fail = set()
        self.no_bars = set()

        def fake_bars(symbols, timeframe=None, days=200):
            self.calls.append(list(symbols))
            if set(symbols) & self.fail:
                raise RuntimeError("alpaca error")
            return {s: _bars() for s in symbols if s not in self.no_bars}

        monkeypatch.setattr(client, "get_multi_bars", fake_bars)

    def syms(self, n):
        return [f"S{chr(65 + i // 26)}{chr(65 + i % 26)}" for i in range(n)]

    def test_built_a_few_symbols_at_a_time(self):
        assert self.sr.ensure_volume_profile(self.syms(30), now=TODAY) is True
        assert all(len(c) <= self.sr._PROFILE_CHUNK for c in self.calls)
        assert sorted(s for c in self.calls for s in c) == sorted(self.syms(30))
        assert len(self.sr._profile) == 30 and self.sr._profile["SAA"]["09:30"] == 1000.0

    def test_second_call_the_same_day_fetches_nothing(self):
        self.sr.ensure_volume_profile(self.syms(10), now=TODAY)
        n = len(self.calls)
        assert self.sr.ensure_volume_profile(self.syms(10), now=TODAY) is True
        assert len(self.calls) == n

    def test_a_restart_loads_the_saved_profile_instead_of_rebuilding(self, monkeypatch):
        self.sr.ensure_volume_profile(self.syms(10), now=TODAY)
        monkeypatch.setattr(self.sr, "_profile", {})          # what a restart loses
        monkeypatch.setattr(self.sr, "_profile_date", "")
        self.calls.clear()
        assert self.sr.ensure_volume_profile(self.syms(10), now=TODAY) is True
        assert self.calls == [] and len(self.sr._profile) == 10

    def test_yesterdays_saved_profile_is_not_used(self, monkeypatch):
        self.sr.ensure_volume_profile(self.syms(4), now=TODAY - timedelta(days=1))
        monkeypatch.setattr(self.sr, "_profile", {})
        monkeypatch.setattr(self.sr, "_profile_date", "")
        self.calls.clear()
        self.sr.ensure_volume_profile(self.syms(4), now=TODAY)
        assert self.calls != []

    @pytest.mark.parametrize("junk", ["not json", '{"date": 5}', '[]', '{"date": "2026-11-11", "profile": 7}'])
    def test_unreadable_saved_profile_is_rebuilt(self, junk):
        self.redis.store[self.sr._PROFILE_KEY] = junk
        assert self.sr.ensure_volume_profile(self.syms(4), now=TODAY) is True
        assert self.calls != []

    def test_a_failed_piece_does_not_lose_the_rest(self):
        self.fail = {"SAA"}
        assert self.sr.ensure_volume_profile(self.syms(20), now=TODAY) is True
        first_chunk = self.syms(20)[:self.sr._PROFILE_CHUNK]          # the piece holding SAA
        assert not any(s in self.sr._profile for s in first_chunk)
        assert len(self.sr._profile) == 20 - self.sr._PROFILE_CHUNK

    def test_total_failure_waits_before_trying_again(self, monkeypatch):
        self.fail = set(self.syms(10))
        assert self.sr.ensure_volume_profile(self.syms(10), now=TODAY) is False
        n = len(self.calls)
        assert self.sr.ensure_volume_profile(self.syms(10), now=TODAY) is False
        assert len(self.calls) == n                           # no new heavy attempt yet
        monkeypatch.setattr(self.sr, "_profile_failed_at", time.time() - self.sr._PROFILE_RETRY - 1)
        self.fail = set()
        assert self.sr.ensure_volume_profile(self.syms(10), now=TODAY) is True

    # --- symbols the day's profile does not cover yet

    def _asked(self):
        return sorted(s for c in self.calls for s in c)

    def test_a_profile_built_from_the_watchlist_alone_is_filled_in_later(self):
        """After a start in market hours the first cycle has only the
        watchlist. The profile was built for it and kept all day: volume
        ignition was silently off for every other stock."""
        assert self.sr.ensure_volume_profile(["WATCH"], now=TODAY) is True
        assert list(self.sr._profile) == ["WATCH"]
        self.calls.clear()
        full = ["WATCH"] + self.syms(30)
        assert self.sr.ensure_volume_profile(full, now=TODAY) is True
        assert len(self.sr._profile) == 1 + self.sr._PROFILE_ADD_PER_CALL          # a bounded piece a call
        assert "WATCH" not in self._asked() and all(len(c) <= self.sr._PROFILE_CHUNK for c in self.calls)
        self.sr.ensure_volume_profile(full, now=TODAY)
        assert sorted(self.sr._profile) == sorted(full)
        import json
        saved = json.loads(self.redis.store[self.sr._PROFILE_KEY])
        assert saved["date"] == TODAY.date().isoformat() and sorted(saved["profile"]) == sorted(full)
        self.calls.clear()
        self.sr.ensure_volume_profile(full, now=TODAY)                              # all there: nothing fetched
        assert self.calls == []

    def test_the_piece_added_per_call_is_bounded(self):
        assert self.sr._PROFILE_ADD_PER_CALL == 24
        self.sr.ensure_volume_profile(["WATCH"], now=TODAY)
        self.calls.clear()
        self.sr.ensure_volume_profile(self.syms(100), now=TODAY)
        assert len(self._asked()) == 24 and self._asked() == sorted(self.syms(100)[:24])

    def test_a_symbol_with_no_bars_is_asked_for_once_a_day(self):
        """A new listing has no history: it must not cost a request every cycle."""
        self.no_bars = {"NEW"}
        self.sr.ensure_volume_profile(["SAA", "NEW"], now=TODAY)
        self.calls.clear()
        for _ in range(3):
            self.sr.ensure_volume_profile(["SAA", "NEW", "SAB"], now=TODAY)
        assert self._asked() == ["SAB"] and "NEW" not in self.sr._profile

    def test_the_symbols_of_a_failed_request_are_asked_for_again(self, monkeypatch):
        """They were never asked for again that day."""
        self.fail = {"SAA"}
        self.sr.ensure_volume_profile(self.syms(20), now=TODAY)
        first_chunk = self.syms(20)[:self.sr._PROFILE_CHUNK]
        self.fail = set()
        self.calls.clear()
        self.sr.ensure_volume_profile(self.syms(20), now=TODAY)
        assert self._asked() == sorted(first_chunk) and len(self.sr._profile) == 20

    def test_a_request_that_fails_while_adding_waits_before_the_next_try(self, monkeypatch):
        self.sr.ensure_volume_profile(["WATCH"], now=TODAY)
        self.fail = {"SAA"}
        self.calls.clear()
        self.sr.ensure_volume_profile(["WATCH"] + self.syms(20), now=TODAY)
        asked_once = len(self.calls)
        assert len(self.sr._profile) == 1 + 20 - self.sr._PROFILE_CHUNK              # the other pieces were added
        self.sr.ensure_volume_profile(["WATCH"] + self.syms(20), now=TODAY)
        assert len(self.calls) == asked_once                                         # waiting
        monkeypatch.setattr(self.sr, "_profile_failed_at", time.time() - self.sr._PROFILE_RETRY - 1)
        self.fail = set()
        self.sr.ensure_volume_profile(["WATCH"] + self.syms(20), now=TODAY)
        assert len(self.sr._profile) == 21

    def test_after_a_restart_the_saved_profile_is_loaded_and_then_filled_in(self, monkeypatch):
        self.sr.ensure_volume_profile(self.syms(10), now=TODAY)
        monkeypatch.setattr(self.sr, "_profile", {})          # what a restart loses
        monkeypatch.setattr(self.sr, "_profile_date", "")
        monkeypatch.setattr(self.sr, "_profile_asked", set())
        self.calls.clear()
        assert self.sr.ensure_volume_profile(self.syms(14), now=TODAY) is True
        assert self._asked() == sorted(self.syms(14)[10:]) and len(self.sr._profile) == 14

    def test_a_restart_does_not_ask_again_for_symbols_with_no_bars(self, monkeypatch):
        """The asked list is saved with the profile."""
        self.no_bars = {"NEW", "NEWER"}
        self.sr.ensure_volume_profile(["SAA", "NEW"], now=TODAY)              # the first build
        self.sr.ensure_volume_profile(["SAA", "NEW", "NEWER"], now=TODAY)     # a later one with nothing to show
        monkeypatch.setattr(self.sr, "_profile", {})          # what a restart loses
        monkeypatch.setattr(self.sr, "_profile_date", "")
        monkeypatch.setattr(self.sr, "_profile_asked", set())
        self.calls.clear()
        assert self.sr.ensure_volume_profile(["SAA", "NEW", "NEWER", "SAB"], now=TODAY) is True
        assert self._asked() == ["SAB"]

    @pytest.mark.parametrize("asked", [["NEW", 5, None, {"x": 1}], "NEW", {"NEW": 1}])
    def test_only_names_are_restored_from_a_stored_asked_list(self, monkeypatch, asked):
        import json
        self.redis.store[self.sr._PROFILE_KEY] = json.dumps(
            {"date": TODAY.date().isoformat(), "profile": {"SAA": {"09:30": 1000.0}}, "asked": asked})
        assert self.sr.ensure_volume_profile(["SAA"], now=TODAY) is True
        assert self.sr._profile_asked == ({"NEW"} if isinstance(asked, list) else set())

    def test_a_profile_saved_before_the_asked_list_was_kept_still_loads(self, monkeypatch):
        import json
        self.redis.store[self.sr._PROFILE_KEY] = json.dumps(
            {"date": TODAY.date().isoformat(), "profile": {"SAA": {"09:30": 1000.0}}})
        assert self.sr.ensure_volume_profile(["SAA"], now=TODAY) is True
        assert self.calls == [] and self.sr._profile_asked == set()

    def test_a_new_day_starts_the_asked_list_again(self):
        self.no_bars = {"NEW"}
        self.sr.ensure_volume_profile(["SAA", "NEW"], now=TODAY - timedelta(days=1))
        self.no_bars = set()
        self.calls.clear()
        self.sr.ensure_volume_profile(["SAA", "NEW"], now=TODAY)
        assert "NEW" in self._asked() and "NEW" in self.sr._profile

    def test_malformed_and_repeated_symbols_are_not_added_either(self):
        self.sr.ensure_volume_profile(["WATCH"], now=TODAY)
        self.calls.clear()
        self.sr.ensure_volume_profile(["WATCH", "BRK-B", "SAA", "btc/usd", "SAA"], now=TODAY)
        assert self._asked() == ["SAA"]

    def test_malformed_and_repeated_symbols_are_not_requested(self):
        self.sr.ensure_volume_profile(["SAA", "BRK-B", "SAA", "btc/usd", "SAB"], now=TODAY)
        assert sorted(s for c in self.calls for s in c) == ["SAA", "SAB"]

    def test_no_redis_still_builds(self, monkeypatch):
        from src.data import redis_store
        monkeypatch.setattr(redis_store, "_get_redis", lambda: None)
        assert self.sr.ensure_volume_profile(self.syms(4), now=TODAY) is True


class TestIntradayCacheDoesNotGrow:
    def test_expired_entries_are_dropped_on_write(self, monkeypatch):
        from src.data import client

        class Fake:
            def get_stock_bars(self, request):
                return type("R", (), {"df": pd.DataFrame()})()

        monkeypatch.setattr(client, "_get_data_client", lambda: Fake())
        monkeypatch.setattr(client, "_intraday_cache", {
            "old-1": (time.time() - 3600, {}),
            "old-2": (time.time() - client._INTRADAY_TTL_SECONDS, {}),
            "fresh": (time.time(), {}),
        })
        client.get_intraday_multi_bars(["AAPL"], minutes_back=60)
        assert "old-1" not in client._intraday_cache and "old-2" not in client._intraday_cache
        assert "fresh" in client._intraday_cache and len(client._intraday_cache) == 2
