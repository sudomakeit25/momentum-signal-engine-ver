"""Alert history times carry their zone (src/data/redis_store.log_alert,
get_alert_history).

They were written as the server's clock (UTC) with no zone. A browser reads a
time without a zone as its own local time, so an alert sent at 09:35 in New
York (14:35 UTC) showed as "02:35 PM" there. No network.
"""

import json
from datetime import datetime, timezone

import pytest

from src.data import redis_store


class Store:
    def __init__(self):
        self.d = {}

    def get(self, k):
        return self.d.get(k)

    def set(self, k, v, **kw):
        self.d[k] = v


@pytest.fixture
def store(monkeypatch):
    s = Store()
    monkeypatch.setattr(redis_store, "_get_redis", lambda: s)
    return s


def test_a_new_alert_is_stamped_with_its_zone(store):
    before = datetime.now(timezone.utc)
    assert redis_store.log_alert({"symbol": "AMD", "action": "BUY"}) is True
    (stored,) = json.loads(store.d[redis_store._ALERT_HISTORY_KEY])
    when = datetime.fromisoformat(stored["timestamp"])
    assert when.tzinfo is not None and when.utcoffset().total_seconds() == 0
    assert abs((when - before).total_seconds()) < 5


def test_an_alert_stored_without_a_zone_is_read_as_utc(store):
    """The reviewed case: 14:35 on a UTC server is 09:35 in New York."""
    store.d[redis_store._ALERT_HISTORY_KEY] = json.dumps([{"symbol": "AMD", "timestamp": "2026-12-23T14:35:00.123456"}])
    (alert,) = redis_store.get_alert_history()
    assert alert["timestamp"] == "2026-12-23T14:35:00.123456+00:00"
    from zoneinfo import ZoneInfo
    shown = datetime.fromisoformat(alert["timestamp"]).astimezone(ZoneInfo("America/New_York"))
    assert (shown.hour, shown.minute) == (9, 35)


def test_an_alert_that_already_has_a_zone_is_left_as_it_is(store):
    stamps = ["2026-12-23T14:35:00+00:00", "2026-12-23T09:35:00-05:00"]
    store.d[redis_store._ALERT_HISTORY_KEY] = json.dumps([{"timestamp": s} for s in stamps])
    assert [a["timestamp"] for a in redis_store.get_alert_history()] == list(reversed(stamps))


@pytest.mark.parametrize("stamp", ["", None, "yesterday", 5, "2026-13-45T99:00:00"])
def test_a_time_that_cannot_be_read_is_passed_through(store, stamp):
    store.d[redis_store._ALERT_HISTORY_KEY] = json.dumps([{"symbol": "AMD", "timestamp": stamp}])
    assert redis_store.get_alert_history()[0]["timestamp"] == stamp


def test_entries_without_a_time_or_of_another_shape_do_not_break_the_list(store):
    store.d[redis_store._ALERT_HISTORY_KEY] = json.dumps(
        [{"symbol": "A"}, "odd", 5, None, {"symbol": "B", "timestamp": "2026-12-23T14:35:00"}])
    got = redis_store.get_alert_history()
    assert got[0]["timestamp"].endswith("+00:00") and got[1:4] == [None, 5, "odd"] and got[4] == {"symbol": "A"}


def test_newest_first_and_the_limit_still_hold(store):
    store.d[redis_store._ALERT_HISTORY_KEY] = json.dumps([{"n": n, "timestamp": f"2026-12-23T14:{n:02d}:00"} for n in range(10)])
    got = redis_store.get_alert_history(limit=3)
    assert [a["n"] for a in got] == [9, 8, 7] and all(a["timestamp"].endswith("+00:00") for a in got)


def test_old_and_new_entries_sort_by_time_together(store):
    """The page sorts by the time: mixed stamps must compare as the same clock."""
    store.d[redis_store._ALERT_HISTORY_KEY] = json.dumps([{"n": "old", "timestamp": "2026-12-23T14:35:00"}])
    redis_store.log_alert({"n": "new"})
    got = redis_store.get_alert_history()
    times = [datetime.fromisoformat(a["timestamp"]) for a in got]
    assert [a["n"] for a in got] == ["new", "old"] and times[0] > times[1]
