"""Alerts older than 40 days have a list of their own (src/scanner/scorecard.py,
_put_away and history).

The list in use goes back and forth some 200 times a session. With all 90 days
in it, it would have been full by about 2027-01-08 and lost its oldest day with
every new one. Whatever fails while alerts are moved, none may be lost, and
none counted twice. No network.
"""

import random
import threading
from datetime import date, datetime, time, timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.scanner import scorecard as sc
from tests.test_scorecard import FakeRedis, alert, upstash

MAIN, OLDER = "mse:scorecard:packed", "mse:scorecard_older:packed"
TODAY = date(2026, 12, 30)
DAMAGED = {"no base64": "%%%", "cut short": sc._pack([{"id": "x", "date": "2026-11-11"}] * 9)[:-12], "no list": sc._pack({"id": "x"}), "a text": sc._pack("x")}


class Store(FakeRedis):
    """Notes every request. `fails` says how the next ones go: None well, "lost" before the store has it, "unanswered" after,
    "nothing" answered with nothing: a wrong "nothing there", or the client's own second try of a SET NX that had worked."""

    def __init__(self):
        super().__init__()
        self.asked, self.fails = [], []

    def one(self, command, key, do):
        self.asked.append((command, key))
        how = self.fails.pop(0) if self.fails else "lost" if self.fail_get and command == "GET" else None
        if how == "lost":
            raise TimeoutError(how)
        got = do()
        if how == "unanswered":
            raise TimeoutError(how)
        return None if how == "nothing" else got

    def get(self, key):
        return self.one("GET", key, lambda: self.data.get(key))

    def set(self, key, value, nx=None):
        return self.one("SET NX" if nx else "SET", key, lambda: FakeRedis.set(self, key, value, nx))


@pytest.fixture
def world(monkeypatch):
    store, clock = Store(), SimpleNamespace(day=TODAY, seconds=1_000_000.0)

    class Now(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.combine(clock.day, time(12), tzinfo=tz)

    def restart():
        """What a new process knows."""
        for name, value in (("_mem", None), ("_older_packed", None), ("_loaded_at", 0.0), ("_read_ok", False), ("_last_refresh", 0.0)):
            monkeypatch.setattr(sc, name, value)

    def put(main, older=None):
        store.data = {MAIN: sc._pack(main), **({} if older is None else {OLDER: sc._pack(older)})}

    def wait():
        clock.seconds += sc.FRESH_SECONDS + 1

    restart()
    monkeypatch.setattr(sc, "datetime", Now)
    monkeypatch.setattr(sc.time, "time", lambda: clock.seconds)
    monkeypatch.setattr(sc, "_get_redis", lambda: store)
    monkeypatch.setattr(sc, "_spy_data", lambda: None)
    monkeypatch.setattr(sc, "_regrade_old", lambda records, today: set())
    return SimpleNamespace(store=store, clock=clock, restart=restart, put=put, wait=wait,
                           main=lambda: sc._unpack(store.data[MAIN]), older=lambda: sc._unpack(store.data[OLDER]))


def aged(*ages, today=TODAY, kind="breakout"):
    """Two alerts for each of these ages in days, as they look once they are graded."""
    out = []
    for age in ages:
        day = (today - timedelta(days=age)).isoformat()
        out += [{"id": f"{day}:{symbol}:{kind}:up", "ts": f"{day}T10:3{i}:00-05:00", "date": day, "symbol": symbol, "kind": kind, "direction": "up",
                 "price": 10.0 + i, "stop": 9.5, "target": None, "outcome": {"eod": 1.0 - i, "night": 0.5}, "final": True} for i, symbol in enumerate(("CLSK", "NVDA"))]
    return out


def whole(days=None):
    """The history, which has to be all of it."""
    records, complete = sc.history(days)
    assert complete
    return records


def test_older_than_forty_days_moves_and_ninety_stay_readable(world):
    world.put(aged(90, 89, 41, 40, 39, 0))
    assert sc._put_away(TODAY) == 6
    assert world.main() == aged(40, 39, 0) and world.older() == aged(90, 89, 41)
    for days, ages in ((None, (90, 89, 41, 40, 39, 0)), (90, (90, 89, 41, 40, 39, 0)), (89, (89, 41, 40, 39, 0)), (41, (41, 40, 39, 0)), (40, (40, 39, 0)), (30, (0,))):
        assert whole(days) == aged(*ages), days
    world.restart()
    assert whole(90) == aged(90, 89, 41, 40, 39, 0)


def test_past_ninety_days_they_leave_the_older_list(world):
    world.put(aged(41, 5), older=aged(120, 91, 90))
    assert whole(90) == aged(90, 41, 5)                # not shown before that either
    assert sc._put_away(TODAY) == 2 and world.older() == aged(90, 41)


def test_after_months_asleep_the_older_list_starts_again(world):
    """It is empty then, and still there: that must not be taken for "there is one after all"."""
    world.put(aged(55, 3), older=aged(80))
    world.clock.day += timedelta(days=200)
    assert sc._put_away(world.clock.day) == 4 and world.older() == world.main() == []
    world.wait()
    sc.log_alerts([alert(symbol="NEW")])
    world.clock.day += timedelta(days=41)
    assert sc._put_away(world.clock.day) == 1 and [r["symbol"] for r in world.older()] == ["NEW"]


@pytest.mark.parametrize("restarted", [False, True], ids=["running on", "restarted"])
@pytest.mark.parametrize("before", [(), (80, 60)], ids=["no older list yet", "an older list"])
@pytest.mark.parametrize("how", ["lost", "unanswered", "nothing"])
@pytest.mark.parametrize("step", range(4), ids=["reading the list", "reading the older one", "writing the older one", "writing the list"])
def test_whatever_fails_none_is_lost_or_there_twice(world, step, how, before, restarted):
    everything = aged(*before, 55, 41, 40, 3)
    world.put(aged(55, 41, 40, 3), older=aged(*before) if before else None)
    world.store.fails = [None] * step + [how]
    sc._put_away(TODAY)
    assert not world.store.fails                            # it did get that far
    if restarted:
        world.restart()
    world.wait()
    assert whole() == everything == whole(90)
    sc._put_away(TODAY)                                     # the next pass finishes it
    assert world.main() == aged(40, 3) and world.older() == aged(*before, 55, 41)
    world.restart()
    assert whole() == everything


@pytest.mark.parametrize("step", range(4))
def test_an_alert_logged_after_a_failed_move_is_kept_too(world, step):
    world.put(aged(55, 41, 3), older=aged(60))
    world.store.fails = [None] * step + ["lost"]
    sc._put_away(TODAY)
    assert sc.log_alerts([alert(symbol="NEW")]) == 1
    sc._put_away(TODAY)
    world.restart()
    got = whole()
    assert got[:8] == aged(60, 55, 41, 3) and [r["symbol"] for r in got[8:]] == ["NEW"]


def test_nothing_is_written_while_the_list_has_not_been_read(world):
    world.put(aged(55, 3))
    kept = dict(world.store.data)
    for how in ("lost", "unanswered", "nothing"):
        world.restart()
        world.store.fails = [how]
        assert sc._put_away(TODAY) == 0
    assert world.store.data == kept and {command for command, _ in world.store.asked} == {"GET"}


@pytest.mark.parametrize("damage", DAMAGED)
def test_a_damaged_older_list_is_not_written_over(world, damage, mse_logs):
    world.put(aged(55, 41, 3))
    world.store.data[OLDER] = DAMAGED[damage]
    assert sc._put_away(TODAY) == 0 and world.store.data == {MAIN: sc._pack(aged(55, 41, 3)), OLDER: DAMAGED[damage]}
    assert "4 older alerts not put away" in mse_logs.text
    assert sc.history(90) == (aged(55, 41, 3), False) and sc.history(40) == (aged(3), True)


def test_an_alert_without_an_id_stops_the_move_and_is_not_dropped(world):
    spoiled = [{k: v for k, v in r.items() if k != "id"} for r in aged(50)]
    world.put(aged(55) + spoiled + aged(3), older=[{**aged(60)[0]}])
    assert sc._put_away(TODAY) == 0 and world.main() == aged(55) + spoiled + aged(3)


def test_without_a_store_all_stay_in_memory(world, monkeypatch):
    monkeypatch.setattr(sc, "_get_redis", lambda: None)
    monkeypatch.setattr(sc, "_mem", aged(55, 3))
    assert sc._put_away(TODAY) == 0 and whole(90) == aged(55, 3)


ORDERS = {"empty": [], "newest first": aged(90, 55, 41, 40, 3)[::-1], "in no order": random.Random(3).sample(aged(90, 55, 41, 40, 3), 10),
          "all old": aged(88, 60), "none old": aged(40, 1)}


@pytest.mark.parametrize("name", ORDERS)
def test_in_whatever_order_they_stand(world, name):
    records = ORDERS[name]
    world.put(records)
    old = [r for r in records if r["date"] < "2026-11-20"]
    assert sc._put_away(TODAY) == len(old)
    assert world.main() == [r for r in records if r not in old] and (world.older() if old else []) == old
    assert sorted(whole(), key=lambda r: r["id"]) == sorted(records, key=lambda r: r["id"])


def test_one_that_is_there_twice_is_moved_once(world):
    world.put(aged(55, 55, 41, 3))
    sc._put_away(TODAY)
    assert world.older() == aged(55, 41) and world.main() == aged(3)


def test_the_older_list_is_written_once_a_day_and_read_when_asked_for(world):
    world.put(aged(55, 41, 40, 3))
    sc._put_away(TODAY)
    assert world.store.asked == [("GET", MAIN), ("GET", OLDER), ("SET NX", OLDER), ("SET", MAIN)]
    world.store.asked.clear()
    for _ in range(20):                                     # the other passes of the day, and the pages
        world.wait()
        sc._put_away(TODAY)
        whole(90)
        whole(30)
    assert {key for _, key in world.store.asked} == {MAIN}
    world.restart()
    whole(40)
    assert ("GET", OLDER) not in world.store.asked
    whole(41), whole(90), whole()
    assert world.store.asked.count(("GET", OLDER)) == 1
    world.clock.day += timedelta(days=1)                    # the next day: 40 has become 41
    world.store.asked.clear()
    assert sc._put_away(world.clock.day) == 2 and ("SET", OLDER) in world.store.asked


def test_a_page_read_while_they_are_moved_misses_none(world, monkeypatch):
    world.put(aged(55, 41, 3), older=aged(60))
    read, moved = sc._older, []

    def older(fresh=False):
        if not fresh:
            moved.append(sc._put_away(TODAY))               # between the two readings of the page
        return read(fresh)
    monkeypatch.setattr(sc, "_older", older)
    assert whole(90) == aged(60, 55, 41, 3) and moved == [4]


@pytest.mark.parametrize("seed", range(6))
def test_half_a_year_with_failures_and_restarts(world, seed):
    """Every evening the last 90 days are there as they were logged, whatever happened that day."""
    draw, logged = random.Random(seed), []
    for n in range(180):
        world.clock.day = TODAY + timedelta(days=n)
        world.wait()
        if world.clock.day.weekday() < 5 and draw.random() < 0.9:
            sc.log_alerts([alert(symbol=f"S{i}") for i in range(draw.randrange(1, 6))])
            logged += [r for r in sc._load() if r["date"] == world.clock.day.isoformat()]
        for _ in range(draw.randrange(3)):
            world.store.fails = [draw.choice([None, None, "lost", "unanswered", "nothing"]) for _ in range(draw.randrange(6))]
            sc._put_away(world.clock.day)
            world.store.fails = []
            world.wait()
            if draw.random() < 0.3:
                world.restart()
        assert whole(90) == [r for r in logged if r["date"] >= (world.clock.day - timedelta(days=90)).isoformat()], (seed, n)
    sc._put_away(world.clock.day)
    assert len(world.main()) < len(world.older()) < len(logged)


def test_with_twice_as_many_alerts_as_now_the_whole_ninety_days_are_kept(world, monkeypatch, mse_logs):
    """217 a session in December 2026, twice as many as in November. The list was cut to its 7,000 newest: about 32 sessions."""
    monkeypatch.setattr(sc, "_pack", lambda records: [dict(r) for r in records])           # only to be quick
    monkeypatch.setattr(sc, "_unpack", lambda kept: [dict(r) for r in kept])
    sessions = 0
    for n in range(100):
        world.clock.day = TODAY + timedelta(days=n)
        if world.clock.day.weekday() < 5:
            sc.log_alerts([alert(symbol=f"S{i}") for i in range(2 * 217)])
            sc._put_away(world.clock.day)
            sessions += world.clock.day >= TODAY + timedelta(days=9)
    kept = whole(90)
    assert len(kept) == 2 * 217 * sessions and sessions == 65
    assert "are lost" not in mse_logs.text and "put away" in mse_logs.text


def test_what_the_limit_cuts_off_is_said(world, monkeypatch, mse_logs):
    monkeypatch.setattr(sc, "_MAX_RECORDS", 4)
    world.put(aged(5, 3))
    sc.log_alerts([alert(symbol="NEW")])
    said = [(r.levelname, r.getMessage()) for r in mse_logs.records if "are lost" in r.getMessage()]
    assert said == [("ERROR", "Scorecard: over its limit of 4, the 1 oldest alerts are lost")] and len(world.main()) == 4
    mse_logs.clear()
    other = sc.Store("mse:other", 2, 90)                    # these are lists of the newest so many, and made to roll
    sc.log_alerts([alert(symbol=s) for s in ("A", "B", "C")], store=other)
    assert len(sc._load(other)) == 2 and "are lost" not in mse_logs.text


# ---- who moves them, and when

@pytest.mark.parametrize("calendar_known", [True, False])
def test_every_refresh_pass_moves_them(world, monkeypatch, calendar_known):
    """Also when no result is waiting, and while the exchange calendar cannot be read."""
    from src.data import sessions
    monkeypatch.setattr(sessions, "known", lambda day: calendar_known)
    world.put(aged(55, 3))
    assert sc.refresh_outcomes() == 0 and world.older() == aged(55)
    world.put(aged(56, 3), older=aged(55))
    assert sc.refresh_outcomes() == 0 and world.older() == aged(55)     # not twice within five minutes


def test_the_other_lists_are_left_alone(world):
    other = sc.Store("mse:buy_check_shadow", 3000, 30)
    world.put(aged(55, 3))
    world.store.data["mse:buy_check_shadow:packed"] = sc._pack(aged(55, 3))
    sc.refresh_outcomes(store=other)
    assert OLDER not in world.store.data and world.main() == aged(55, 3)


def test_what_changes_or_judges_an_alert_does_not_need_the_older_ones():
    from src.notifications import alert_mute
    from src.scanner import buy_check
    assert sc.RECENT_DAYS >= max(sc.REGRADE_DAYS, sc.SPY_DAYS, alert_mute.LOOKBACK_DAYS, buy_check.RECORD_DAYS)


def test_through_the_client_the_server_uses(world, monkeypatch):
    kept, seen = {MAIN: sc._pack(aged(55, 41, 3))}, []
    client = upstash(kept, seen)
    monkeypatch.setattr(sc, "_get_redis", lambda: client)
    assert sc._put_away(TODAY) == 4 and sc._unpack(kept[OLDER]) == aged(55, 41) and sc._unpack(kept[MAIN]) == aged(3)
    world.clock.day += timedelta(days=38)                   # 3 has become 41
    assert sc._put_away(world.clock.day) == 2 and sc._unpack(kept[OLDER]) == aged(41, 3) and sc._unpack(kept[MAIN]) == []
    assert [(c, key) for c, key, _ in seen if c == "SET"] == [("SET", OLDER), ("SET", MAIN)] * 2
    world.restart()
    kept[MAIN] = sc._pack(aged(2))
    with monkeypatch.context() as m:                        # a wrong "nothing there", as the server words a refused SET NX
        m.setattr(client, "get", lambda key, ask=client.get: None if key == OLDER else ask(key))
        assert sc._put_away(world.clock.day + timedelta(days=9)) == 0
    assert whole() == aged(41, 3, 2)


# ---- who reads them

@pytest.fixture
def web():
    from src.api import routes
    app = FastAPI()
    app.include_router(routes.router)
    return TestClient(app)


def test_every_reader_has_the_older_ones(world, web):
    from src.scanner import overnight_picks, v_page
    world.put(aged(5) + aged(3, kind="v_reversal") + aged(2, kind="overnight_pick"),
              older=aged(60) + aged(55, kind="v_reversal") + aged(50, kind="overnight_pick"))
    assert [r["id"] for r in web.get("/scorecard/records?days=90").json()] == [r["id"] for r in sorted(whole(), key=lambda r: r["ts"], reverse=True)]
    assert len(web.get("/scorecard/records?days=90").json()) == 12 and len(web.get("/scorecard/records").json()) == 6
    card = web.get("/scorecard?days=90&refresh=false").json()
    assert (card["total_alerts"], card["first_date"], card["whole"]) == (12, "2026-10-31", True)
    assert (sc.report(30, refresh=False)["total_alerts"], sc.report(30, refresh=False)["whole"]) == (6, True)
    assert len(web.get("/scorecard/alerts").json()["alerts"]) == 12
    assert v_page.view(90)["record"]["v_reversal"]["alerts"] == 4 and v_page.view(30)["record"]["v_reversal"]["alerts"] == 2
    assert overnight_picks.record()["nights"] == 4


@pytest.mark.parametrize("how", ["lost", "damaged"])
def test_when_the_older_ones_cannot_be_read_nobody_passes_the_rest_off_as_all(world, web, how):
    from src.scanner import overnight_picks, v_page
    world.put(aged(5) + aged(3, kind="v_reversal") + aged(2, kind="overnight_pick"), older=aged(60))
    if how == "damaged":
        world.store.data[OLDER] = DAMAGED["cut short"]

    def ask(path):
        world.wait()
        world.store.fails = [None, "lost"] if how == "lost" else []
        return web.get(path)
    for path in ("/scorecard/records?days=90", "/scorecard/alerts"):
        got = ask(path)
        assert got.status_code == 503 and got.json() == {"detail": "Not all alerts could be read just now"}
    card = ask("/scorecard?days=90&refresh=false").json()
    assert (card["total_alerts"], card["first_date"], card["whole"]) == (6, "2026-12-25", False)
    for read, unknown in ((lambda: overnight_picks.record()["nights"], 0), (lambda: v_page.view(90)["record"]["v_reversal"], None)):
        world.wait()
        world.store.fails = [None, "lost"] if how == "lost" else []
        assert read() == unknown
    assert v_page.view(30)["record"]["v_reversal"] is not None                 # these are all there
    world.store.fails = []
    assert len(web.get("/scorecard/records?days=40").json()) == 6            # what does not need them goes on
    if how == "lost":
        world.wait()
        assert len(web.get("/scorecard/records?days=90").json()) == 8


def test_a_start_at_which_the_list_cannot_be_read_does_not_pass_the_older_ones_off_as_all(world, web):
    """The first request after a start fails and the next one works. The Journal page took what it got for all alerts, and
    kept "no alert" for every trade of the last 40 days."""
    from src.scanner import overnight_picks
    world.put(aged(5) + aged(3, kind="overnight_pick"), older=aged(60) + aged(55, kind="overnight_pick"))

    def after_a_start(read):
        world.restart()
        world.store.fails = ["lost"]
        return read()
    for path in ("/scorecard/records?days=90", "/scorecard/records?days=30", "/scorecard/alerts"):
        got = after_a_start(lambda: web.get(path))
        assert got.status_code == 503 and got.json() == {"detail": "Not all alerts could be read just now"}, path
        assert web.get(path).status_code == 200                              # the next request has them
    for days, total in ((90, 8), (30, 4)):
        card = after_a_start(lambda: web.get(f"/scorecard?days={days}&refresh=false").json())
        assert (card["total_alerts"], card["whole"]) == (0, False), days
        card = web.get(f"/scorecard?days={days}&refresh=false").json()
        assert (card["total_alerts"], card["whole"]) == (total, True), days
    assert after_a_start(lambda: overnight_picks.record()["nights"]) == 0 and overnight_picks.record()["nights"] == 4


def test_while_the_store_does_not_answer_the_alerts_since_the_start_are_shown(world, web):
    from src.scanner import v_page
    world.put(aged(5), older=aged(60))
    world.store.fail_get = True
    assert sc.log_alerts([alert(symbol="NEW", kind="v_reversal")]) == 1
    card = web.get("/scorecard?days=90&refresh=false").json()
    assert ([r["symbol"] for r in card["recent"]], card["whole"]) == (["NEW"], False)
    seen = v_page.view(30)
    assert [r["symbol"] for r in seen["latest"]] == ["NEW"] and seen["record"]["v_reversal"] is None
    world.store.fail_get = False
    card = web.get("/scorecard?days=90&refresh=false").json()
    assert (card["total_alerts"], card["whole"]) == (5, True)


def test_a_read_that_works_in_another_thread_does_not_make_a_failed_one_whole(world, monkeypatch):
    world.put(aged(5), older=aged(60))
    world.restart()
    world.store.fails = ["lost"]
    load, others = sc._load, []

    def then_the_other_thread(*store):
        got = load(*store)
        if not others:
            others.append(threading.Thread(target=load))
            others[0].start()
            others[0].join(0.3)                             # it has to wait until the answer is complete
        return got
    monkeypatch.setattr(sc, "_load", then_the_other_thread)
    assert sc.history(90) == ([], False)
    others[0].join()
    assert sc.history(90) == (aged(60) + aged(5), True)
