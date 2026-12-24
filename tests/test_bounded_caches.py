"""Caches that could grow without limit (src/data/cache.py): the in-memory
caches keyed by callers' parameters, and the pickle files on disk.

From outside: 500 requests with different parameters pinned 111 MB of a
512 MB host, and about 1,500 requests with made-up tickers left 108 MB of
files that nothing removed. No network.
"""

import os
import pickle
import time

import pytest

from src.data import cache as cache_mod
from src.data.cache import BoundedCache, Cache


def _put(c, key, age=0.0, value="v"):
    c[key] = (time.time() - age, value)


# ------------------------------------------------------------ BoundedCache

class TestBoundedCache:
    def test_it_is_used_like_the_dict_it_replaces(self):
        c = BoundedCache()
        _put(c, "a", value=[1, 2])
        assert c.get("a")[1] == [1, 2] and "a" in c and len(c) == 1 and c.get("b") is None
        assert c.pop("a")[1] == [1, 2] and c == {}
        assert isinstance(c, dict)

    def test_a_key_per_parameter_value_no_longer_grows_for_ever(self):
        """The reviewed case: 500 requests, 500 entries, 111 MB."""
        c = BoundedCache(max_entries=128)
        for n in range(500):
            _put(c, f"alert_history_enriched_{n}", value="x" * 100)
        assert len(c) == 128
        assert sorted(c, key=lambda k: int(k.rsplit("_", 1)[1])) == [f"alert_history_enriched_{n}" for n in range(372, 500)]

    def test_the_oldest_go_first_whatever_the_order_they_were_stored_in(self):
        c = BoundedCache(max_entries=3)
        _put(c, "new", age=1)
        _put(c, "oldest", age=300)
        _put(c, "old", age=200)
        _put(c, "fresh")
        assert set(c) == {"new", "old", "fresh"}

    def test_storing_a_key_again_does_not_push_anything_out(self):
        c = BoundedCache(max_entries=2)
        _put(c, "a", age=40)
        _put(c, "b", age=50)                # the older of the two
        _put(c, "a")                        # a is already there: b must not make room for it
        assert set(c) == {"a", "b"}

    def test_entries_past_the_keep_time_are_dropped_when_something_is_stored(self):
        c = BoundedCache(max_entries=10, max_age=3600)
        _put(c, "stale", age=3601)
        _put(c, "edge", age=3599)
        _put(c, "new")
        assert set(c) == {"edge", "new"}

    KEEP = {"instr_trans_": 7 * 86400.0, "agent_": 86400.0}

    def test_costly_answers_are_kept_as_long_as_their_reader_uses_them(self):
        """The AI answers: each is a paid request. A transcript summary is
        read for a week, an agent answer for a day."""
        c = BoundedCache(max_entries=10, max_age=3600, keep=self.KEEP)
        _put(c, "instr_trans_AAPL_2026_1", age=5 * 86400)        # five days: still read
        _put(c, "agent_AAPL_outlook", age=20 * 3600)             # twenty hours: still read
        _put(c, "scan_1", age=3601)                              # an ordinary entry past its hour
        _put(c, "x")
        assert set(c) == {"instr_trans_AAPL_2026_1", "agent_AAPL_outlook", "x"}

    def test_a_costly_answer_nobody_reads_any_more_is_dropped(self):
        """An agent answer is read for a day. Kept for a week it was dead
        weight that still pushed live entries out."""
        c = BoundedCache(keep=self.KEEP)
        _put(c, "agent_AAPL_outlook", age=25 * 3600)
        _put(c, "instr_trans_AAPL_2026_1", age=8 * 86400)
        _put(c, "agent_MSFT_outlook", age=23 * 3600)
        _put(c, "x")
        assert set(c) == {"agent_MSFT_outlook", "x"}

    def test_an_ordinary_entry_never_pushes_out_a_paid_answer(self):
        """The reviewed case: the cache full of agent answers an hour old,
        and one cheap insert evicted one, to be paid for again."""
        c = BoundedCache(max_entries=3, keep=self.KEEP, max_kept=50)
        for n in range(20):
            _put(c, f"agent_S{n}_outlook", age=3000 + n)
        for n in range(10):
            _put(c, f"scan_{n}")
        assert sum(k.startswith("agent_") for k in c) == 20
        assert sorted(k for k in c if k.startswith("scan_")) == ["scan_7", "scan_8", "scan_9"]

    def test_paid_answers_do_not_take_the_ordinary_entries_places(self):
        """A hundred agent answers left the ordinary entries 28 places of 128."""
        c = BoundedCache(max_entries=5, keep=self.KEEP, max_kept=50)
        for n in range(40):
            _put(c, f"agent_S{n}_outlook", age=100)
        for n in range(5):
            _put(c, f"scan_{n}")
        assert len(c) == 45 and all(f"scan_{n}" in c for n in range(5))

    def test_past_their_own_limit_the_oldest_paid_answers_go(self):
        c = BoundedCache(max_entries=5, keep=self.KEEP, max_kept=3)
        _put(c, "scan_1", age=3000)                              # older than any of them: not the one to go
        _put(c, "agent_A", age=300)
        _put(c, "instr_trans_B_2026_1", age=200)
        _put(c, "agent_C", age=100)
        _put(c, "agent_D")
        assert set(c) == {"scan_1", "instr_trans_B_2026_1", "agent_C", "agent_D"}

    def test_a_pinned_slot_is_never_dropped(self):
        """The last daily scan is read at any age (the intraday universe is
        built from it). If the data source is down for two hours it is not
        rewritten, and it must still be there."""
        c = BoundedCache(max_entries=2, max_age=3600, pinned=("scan_full",))
        _put(c, "scan_full", age=7200)
        for n in range(10):
            _put(c, f"other_{n}")
        assert "scan_full" in c and len(c) == 3                    # the limit is for the others
        _put(c, "scan_full")                                       # rewriting it pushes nothing out
        assert len(c) == 3

    def test_a_value_without_a_time_counts_as_the_oldest(self):
        c = BoundedCache(max_entries=2, max_age=3600)
        c["odd"] = "not a pair"
        _put(c, "a")
        assert set(c) == {"a"}                                     # past any keep time

    def test_two_stores_at_once_cannot_both_take_the_last_place(self):
        """One store at a time: without that, two threads each see one free
        place, each drop the same oldest entry, and both go in."""
        import threading

        class Slow(BoundedCache):
            def _kept(self, key):
                time.sleep(0.0005)          # widen the window between the count and the store
                return super()._kept(key)

        c = Slow(max_entries=5)

        def work(t):
            for n in range(25):
                _put(c, f"k{t}_{n}")

        threads = [threading.Thread(target=work, args=(t,)) for t in range(6)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        assert len(c) == 5

    def test_many_threads_storing_at_once(self):
        import threading
        c = BoundedCache(max_entries=50)

        def work(t):
            for n in range(300):
                _put(c, f"k{t}_{n}")

        threads = [threading.Thread(target=work, args=(t,)) for t in range(8)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        assert len(c) == 50


class TestWhereItIsUsed:
    def test_the_routes_cache(self):
        from src.api import routes
        c = routes._scan_cache
        assert isinstance(c, BoundedCache) and c.max_entries == 128 and c.max_age == 3600
        assert c.keep == {"instr_trans_": 7 * 86400, "agent_": 86400} and c.max_kept == 200
        assert c.pinned == {"scan_full", "scan_20_5.0_500.0_500000", "cyclicals", "leaderboard_stats",
                            "earnings_whisper_14_0"}
        import src.main as main
        assert main._scan_cache is c                               # the loops write the same one

    def test_every_slot_read_without_an_age_check_is_pinned(self):
        """A slot read at any age must not be aged out. This finds the reads
        `_scan_cache.get("fixed name")` that are not followed by a time check."""
        import inspect
        import re
        from src.api import routes
        import src.main as main
        unchecked = set()
        for mod in (routes, main):
            lines = inspect.getsource(mod).splitlines()
            for i, line in enumerate(lines):
                m = re.search(r'(\w+) = _scan_cache\.get\("([^"{]+)"\)', line)
                if m and f"{m.group(1)}[0] <" not in " ".join(lines[i + 1:i + 3]):
                    unchecked.add(m.group(2))
        assert unchecked and unchecked <= routes._scan_cache.pinned, unchecked - routes._scan_cache.pinned

    def test_each_paid_answer_is_kept_exactly_as_long_as_its_route_reads_it(self):
        """Longer is dead weight; shorter pays for the same answer twice."""
        import inspect
        import re
        from src.api import routes
        src = inspect.getsource(routes)
        for prefix, seconds in routes._scan_cache.keep.items():
            at = src.index(f'cache_key = f"{prefix}')
            window = src[at:at + 300]
            m = re.search(r"cached\[0\] < ([0-9* ]+):", window)
            assert m, prefix
            assert eval(m.group(1)) == seconds, prefix

    def test_the_scanners_caches(self):
        from src.scanner import premarket, spike_reversal
        assert isinstance(premarket._cache, BoundedCache) and premarket._cache.max_entries == 16
        assert premarket._cache.max_age == premarket._CACHE_TTL
        assert isinstance(spike_reversal._cache, BoundedCache) and spike_reversal._cache.max_entries == 8
        assert spike_reversal._cache.max_age == spike_reversal._CACHE_TTL


class TestAlertHistoryIsCachedOnce:
    @pytest.fixture
    def api(self, monkeypatch):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from src.api import routes
        history = [{"symbol": f"S{n % 7}", "action": "BUY", "entry": 10.0, "n": n} for n in range(300)]
        calls = {"history": [], "bars": 0}

        def get_history(limit=100):
            calls["history"].append(limit)
            return [dict(a) for a in history[:limit]]

        def bars(symbols, days=5):
            calls["bars"] += 1
            import pandas as pd
            return {s: pd.DataFrame({"close": [11.0]}) for s in symbols}

        cache = BoundedCache(max_entries=128)
        monkeypatch.setattr(routes, "_scan_cache", cache)
        monkeypatch.setattr(routes, "get_alert_history", get_history)
        monkeypatch.setattr(routes.client, "get_multi_bars", bars)
        app = FastAPI()
        app.include_router(routes.router)
        return TestClient(app), cache, calls

    def test_one_entry_whatever_limits_are_asked_for(self, api):
        """A copy per limit was up to 500 entries of the same list."""
        client, cache, calls = api
        for limit in (1, 7, 50, 100, 250, 500):
            got = client.get("/alerts/history", params={"limit": limit, "enrich": "true"}).json()
            assert len(got) == min(limit, 300) and [a["n"] for a in got] == list(range(min(limit, 300)))
            assert got[0]["current_price"] == 11.0 and got[0]["pnl_pct"] == 10.0
        assert list(cache) == ["alert_history_enriched"] and calls["bars"] == 1

    def test_without_prices_nothing_is_cached_and_the_limit_is_passed_on(self, api):
        client, cache, calls = api
        got = client.get("/alerts/history", params={"limit": 5}).json()
        assert len(got) == 5 and "current_price" not in got[0]
        assert calls["history"] == [5] and len(cache) == 0

    def test_an_empty_history(self, api, monkeypatch):
        from src.api import routes
        client, cache, _ = api
        monkeypatch.setattr(routes, "get_alert_history", lambda limit=100: [])
        assert client.get("/alerts/history", params={"enrich": "true"}).json() == [] and len(cache) == 0


# ------------------------------------------------------------------- disk

@pytest.fixture
def disk(tmp_path, monkeypatch):
    monkeypatch.setattr(cache_mod.settings, "cache_dir", str(tmp_path))
    monkeypatch.setattr(cache_mod.settings, "cache_ttl_minutes", 15)
    monkeypatch.setattr(Cache, "_last_sweep", {})
    monkeypatch.setattr(Cache, "_last_warning", 0.0)
    return Cache(), tmp_path


def _age(path, seconds):
    t = time.time() - seconds
    os.utime(path, (t, t))


class TestDiskCache:
    def test_a_value_comes_back(self, disk):
        c, d = disk
        c.set("k", {"a": [1, 2]})
        assert c.get("k") == {"a": [1, 2]} and c.get("other") is None
        assert [p.suffix for p in d.iterdir()] == [".pkl"]            # no temporary file left

    def test_a_value_past_the_keep_time_is_not_returned(self, disk):
        c, d = disk
        c.set("k", 1)
        (path,) = d.iterdir()
        with open(path, "wb") as f:
            pickle.dump((time.time() - 16 * 60, 1), f)
        assert c.get("k") is None and list(d.iterdir()) == []

    def test_files_nobody_reads_again_are_swept(self, disk):
        """A made-up ticker was asked for once: its file stayed for ever."""
        c, d = disk
        for n in range(20):
            c.set(f"old{n}", n)
        for p in d.iterdir():
            _age(p, 16 * 60)
        c.set("fresh", 1)                                             # stored now
        assert c.sweep() == 20
        assert len(list(d.iterdir())) == 1 and c.get("fresh") == 1

    def test_storing_sweeps_now_and_then_by_itself(self, disk, monkeypatch):
        c, d = disk
        c.set("old", 1)                                               # the first store sweeps (nothing to remove yet)
        for p in d.iterdir():
            _age(p, 16 * 60)
        c.set("a", 1)                                                 # within PRUNE_EVERY: no sweep
        assert len(list(d.iterdir())) == 2
        monkeypatch.setattr(Cache, "_last_sweep", {str(d): time.time() - Cache.PRUNE_EVERY - 1})
        c.set("b", 1)
        assert sorted(c.get(k) is not None for k in ("old", "a", "b")) == [False, True, True]
        assert len(list(d.iterdir())) == 2

    def test_a_file_inside_the_keep_time_is_left(self, disk):
        c, d = disk
        c.set("k", 1)
        (p,) = d.iterdir()
        _age(p, 14 * 60)
        assert c.sweep() == 0 and c.get("k") == 1

    def test_temporary_files_left_by_a_crash_are_swept(self, disk):
        c, d = disk
        (d / "abc.123.456.tmp").write_bytes(b"half")
        _age(d / "abc.123.456.tmp", 120)
        (d / "def.123.456.tmp").write_bytes(b"being written")
        assert c.sweep() == 1 and [p.name for p in d.iterdir()] == ["def.123.456.tmp"]

    def test_other_files_in_the_directory_are_left_alone(self, disk):
        c, d = disk
        (d / "notes.txt").write_text("mine")
        _age(d / "notes.txt", 10 * 86400)
        assert c.sweep() == 0 and (d / "notes.txt").exists()

    def test_past_the_file_limit_the_oldest_go(self, disk, monkeypatch):
        c, d = disk
        monkeypatch.setattr(Cache, "MAX_FILES", 5)
        for n in range(8):
            c.set(f"k{n}", n)
        for n, p in enumerate(sorted(d.iterdir(), key=lambda p: p.name)):
            _age(p, 60 + n)                                           # all inside the keep time
        oldest = sorted(d.iterdir(), key=lambda p: p.stat().st_mtime)[:3]
        assert c.sweep() == 3
        assert len(list(d.iterdir())) == 5 and not any(p.exists() for p in oldest)

    def test_a_write_that_fails_does_not_raise(self, disk, monkeypatch, mse_logs):
        """A full disk used to fail every price fetch: callers have no guard around set."""
        c, d = disk

        def full(*a, **k):
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(cache_mod.pickle, "dump", full)
        c.set("k", 1)
        c.set("k2", 1)
        assert c.get("k") is None and list(d.iterdir()) == []         # and no temporary file left behind
        said = {id(r) for r in mse_logs.records if "Cache write failed" in r.getMessage()}
        assert len(said) == 1                                          # said once, not per write

    def test_a_reader_never_sees_half_a_file(self, disk, monkeypatch):
        """The value is written beside its place and moved in."""
        c, d = disk
        c.set("k", "old value")
        seen = []
        real_dump = pickle.dump

        def dump(obj, f):
            real_dump(obj, f)
            seen.append(c.get("k"))                                   # read while the new one is being written

        monkeypatch.setattr(cache_mod.pickle, "dump", dump)
        c.set("k", "new value")
        assert seen == ["old value"] and c.get("k") == "new value"

    def test_a_sweep_that_fails_does_not_fail_the_store(self, disk, monkeypatch):
        c, d = disk
        monkeypatch.setattr(Cache, "sweep", lambda self, now=None: (_ for _ in ()).throw(OSError("unreadable")))
        c.set("k", 1)
        assert c.get("k") == 1

    def test_clear_still_empties_it(self, disk):
        c, d = disk
        c.set("a", 1)
        c.set("b", 2)
        c.clear()
        assert c.get("a") is None and list(d.iterdir()) == []
