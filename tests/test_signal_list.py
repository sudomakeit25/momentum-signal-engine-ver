"""How the Leaderboard's list of signals is stored: one read and one write a
round, packed (src/data/redis_store.py, src/scanner/leaderboard.py).

Every new signal used to read and write the whole list of 2,000 by itself, 0.6 MB
each way: with the outcome checks some 40 MB on an ordinary day of 20 signals, on
a store that allows 10 GB a month, and the more the busier the market. No network.
"""

import json
import random
import threading
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

import src.main as main
from src.data import redis_store as rs
from src.data.models import SetupType, Signal, SignalAction
from src.scanner import leaderboard as lb
from tests.test_daily_alerts import TODAY, World
from tests.test_failed_reads import FlakyRedis
from tests.test_scorecard import upstash

PLAIN, PACKED = "mse:leaderboard", "mse:leaderboard:packed"
DAY = [6, 3, 3, 2, 2, 2, 1, 1, 2]           # new signals, round by round, as on 2026-12-31
HIT = pd.DataFrame({"open": 1.0, "high": 1e6, "low": 0.5, "close": 1.0, "volume": 1}, index=[pd.Timestamp("2099-01-05", tz="UTC")])   # every BUY's target


def sig(symbol, action="BUY", entry=100.0, confidence=0.7):
    return Signal(symbol=symbol, action=SignalAction(action), setup_type=SetupType.EMA_CROSSOVER, entry=entry, rr_ratio=2.0, confidence=confidence,
                  stop_loss=round(entry * 0.96, 2), target=round(entry * 1.08, 2), timestamp=datetime.now(timezone.utc))


def listed(n, pending=135, seed=7):
    """n stored signals, oldest first, the last `pending` without an outcome. Recent enough to be graded, made fresh each time."""
    draw = random.Random(seed)
    names = ["".join(draw.choices("ABCDEFGHIJKLMNOPQRSTUVWXYZ", k=draw.choice((3, 4)))) for _ in range(300)]
    now, out = datetime.now(timezone.utc).replace(microsecond=0), []
    for i in range(n):
        if i % 3 == 0:                      # three a round: one time for all of them
            when = now - timedelta(minutes=40 * (n - i) + 2 * 24 * 60, microseconds=-draw.randrange(10 ** 6))
        entry, buy, done = round(draw.uniform(4, 700), 2), draw.random() < 0.4, i < n - pending
        out.append({"symbol": draw.choice(names), "action": "BUY" if buy else "SELL", "setup_type": draw.choice([s.value for s in SetupType]),
                    "entry": entry, "target": round(entry * 1.08, 2) if buy else 0.0, "stop_loss": round(entry * 0.96, 2) if buy else 0.0,
                    "confidence": draw.choice((0.55, 0.6, 0.7, 0.8)), "recorded_at": when.isoformat(),
                    "outcome": draw.choice(("win", "loss", "loss", "loss")) if done else None,
                    "exit_price": round(entry * draw.uniform(0.9, 1.1), 4) if done else None,
                    "resolved_at": (when + timedelta(days=10, seconds=draw.randrange(20000), microseconds=draw.randrange(10 ** 6))).isoformat() if done else None})
    return out


def symbols(signals):
    return [s["symbol"] for s in signals]


@pytest.fixture
def store(monkeypatch):
    r = FlakyRedis()
    monkeypatch.setattr(rs, "_get_redis", lambda: r)
    monkeypatch.setattr(rs, "_unsaved", [])
    monkeypatch.setattr(lb.alpaca_client, "get_bars", lambda symbol, days=200, **kw: None)
    return r


def stored(r):
    return rs.unpack(r.data[PACKED])


@pytest.fixture
def world(store, monkeypatch):
    """What main._daily_alerts touches, with the Leaderboard's own two steps in it."""
    track, check = lb.track_signals, lb.check_outcomes
    w = World(monkeypatch)
    monkeypatch.setattr(lb, "track_signals", track)
    monkeypatch.setattr(lb, "check_outcomes", check)
    w.stored = ({"OLD:BUY"}, TODAY)
    return w


# ---------------------------------------------------------------- a round

@pytest.mark.parametrize("many", [1, 15, 60])
def test_a_round_is_one_read_and_one_write(store, many):
    """However many signals it brings: the first round of 2026-12-30 had 15, and moved 21 MB."""
    before = listed(500)
    store.data[PACKED] = rs.pack(before)
    assert lb.track_signals([sig(f"N{i}") for i in range(many)]) == many
    assert store.gets == [PACKED] and store.sets == [PACKED]
    got = stored(store)
    assert got[:500] == before and symbols(got[500:]) == [f"N{i}" for i in range(many)]
    assert len({s["recorded_at"] for s in got[500:]}) == 1


def test_what_is_stored_of_a_signal(store):
    lb.track_signals([sig("AMD", entry=50.0)])
    (got,) = stored(store)
    assert datetime.fromisoformat(got.pop("recorded_at")).tzinfo is not None
    assert got == {"symbol": "AMD", "action": "BUY", "setup_type": "ema_crossover", "entry": 50.0, "target": 54.0, "stop_loss": 48.0,
                   "confidence": 0.7, "outcome": None, "exit_price": None, "resolved_at": None}


def test_a_round_without_signals_asks_nothing_unless_some_wait(store):
    assert lb.track_signals([]) == 0 and not store.gets and not store.sets
    store.fail_set = True
    lb.track_signals([sig("A")])
    store.fail_set = False
    assert lb.track_signals([]) == 0 and symbols(stored(store)) == ["A"]


def test_the_oldest_go_when_the_list_is_full(store):
    before = listed(rs.LEADERBOARD_MAX)
    store.data[PACKED] = rs.pack(before)
    lb.track_signals([sig("A"), sig("B"), sig("C")])
    got = stored(store)
    assert len(got) == rs.LEADERBOARD_MAX == 2000 and got[:-3] == before[3:] and symbols(got[-3:]) == ["A", "B", "C"]


def test_the_loop_s_own_step_and_an_ordinary_day_s_traffic(world, monkeypatch):
    """main._daily_alerts, round by round, through the client the server uses. In each round an older signal gets its outcome: the
    list is read for that as well, and saved a second time."""
    kept, seen, back = {PACKED: rs.pack(listed(rs.LEADERBOARD_MAX))}, [], []
    client = rs._limit(upstash(kept, seen))
    client._http._client.event_hooks["response"].append(lambda answer: back.append(len(answer.content)))
    for name, value in (("_get_redis", lambda: client), ("_moved", {})):
        monkeypatch.setattr(rs, name, value)
    record, live = world.record(), [sig("OLD")]
    for n, new in enumerate(DAY):
        due = next(s["symbol"] for s in rs.unpack(kept[PACKED]) if s["outcome"] is None and s["action"] == "BUY")
        monkeypatch.setattr(lb.alpaca_client, "get_bars", lambda symbol, days=200, due=due, **kw: HIT if symbol == due else None)
        live, asked = live + [sig(f"R{n}S{i}") for i in range(new)], len(seen)
        main._daily_alerts(live, record, TODAY)
        assert [(command, key) for command, key, _ in seen[asked:]] == [("GET", PACKED), ("SET", PACKED)] * 2
    signals = rs.unpack(kept[PACKED])
    assert symbols(signals)[-sum(DAY):] == [f"R{n}S{i}" for n, new in enumerate(DAY) for i in range(new)]
    assert rs.traffic()["most"][PLAIN]["requests"] == len(seen) == len(back) == 4 * len(DAY)      # counted under the list's name, packed or not
    # The client asks for its answers in base64: a third more on the way back. And before, the outcomes came on top.
    now, before = sum(size for *_, size in seen) + sum(back), sum(DAY) * len(json.dumps(signals)) * (1 + 4 / 3)
    assert before > 25e6 and now < before / 4, (before, now)


# ---------------------------------------------------------------- the plain list from before

def test_the_plain_list_is_read_once_packed_and_left_as_it_was(store, mse_logs):
    before = listed(500)
    plain = store.data[PLAIN] = json.dumps(before)
    assert lb.track_signals([sig("A")]) == 1
    assert store.gets == [PACKED, PLAIN] and "packed the plain one (500 signals)" in mse_logs.text
    assert lb.track_signals([sig("B")]) == 1
    assert store.gets == [PACKED, PLAIN, PACKED] and stored(store)[:500] == before and symbols(stored(store)[500:]) == ["A", "B"]
    assert store.data[PLAIN] == plain and PLAIN not in store.sets


@pytest.mark.parametrize("signals", [listed(60), listed(60)[::-1], random.Random(3).sample(listed(60), 60), listed(1) * 3, []],
                         ids=["in order", "newest first", "in no order", "three times the same", "none"])
def test_the_page_can_be_the_first_to_read_it(store, signals):
    plain = store.data[PLAIN] = json.dumps(signals)
    assert rs.get_leaderboard_signals() == signals == stored(store) and store.data[PLAIN] == plain
    assert rs.get_leaderboard_signals() == signals and store.gets == [PACKED] + [PLAIN] * (1 if signals else 2) + [PACKED]


def test_a_list_stored_earlier_can_still_be_read(store):
    """The key and the format themselves: changed together in the writer and the reader they would pass the other tests, and the stored
    history would be taken for a broken one."""
    store.data["mse:leaderboard:packed"] = "eJyLrlbKTFGyUqpQ0lEqKMpMTlWyMtQz1VEqLskvULLKK83JqY0FAMPFCzQ="
    assert rs.get_leaderboard_signals() == [{"id": "x", "price": 1.5, "stop": None}]


@pytest.mark.parametrize("old", [listed(500, pending=500), []], ids=["an older list", "no list"])
@pytest.mark.parametrize("times", [1, 99], ids=["once", "all the time"])
def test_a_wrong_nothing_there_costs_no_signal(store, monkeypatch, old, times):
    """The store says once, or for a while, that there is no packed list although there is one. Neither the plain list, as old as this
    change, nor an empty one may then go over it: not from a new signal and not from the outcome check, which would grade the old list."""
    newer = listed(530, pending=530)
    store.data[PACKED] = packed = rs.pack(newer)
    if old:
        store.data[PLAIN] = json.dumps(old)
    get, left = store.get, [times]

    def wrong(key):
        if key == PACKED and left[0] > 0:
            left[0] -= 1
            return None
        return get(key)
    monkeypatch.setattr(store, "get", wrong)
    assert lb.track_signals([sig("A")]) == (1 if times == 1 else 0)
    if times > 1:
        monkeypatch.setattr(lb.alpaca_client, "get_bars", lambda symbol, days=200, **kw: HIT)
        assert lb.check_outcomes() == 0 and rs.get_leaderboard_signals() == [] and store.data[PACKED] == packed and not store.sets
        left[0] = 0
        assert lb.track_signals([sig("B")]) == 1
    assert stored(store)[:530] == newer and symbols(stored(store)[530:]) == ["A"] + ["B"] * (times > 1)


@pytest.mark.parametrize("reader", ["page", "loop"])
@pytest.mark.parametrize("answer", ["fails", "nothing there"])
def test_a_first_read_that_goes_wrong_hides_no_history(store, monkeypatch, reader, answer):
    """The plain list is read once and packed, and then not looked at again: an empty answer, packed, would stand for good."""
    before, get, left = listed(40), store.get, [1]
    plain = store.data[PLAIN] = json.dumps(before)

    def wrong(key):
        if key == PLAIN and left[0] > 0:
            left[0] -= 1
            if answer == "fails":
                raise TimeoutError("read timed out")
            return None
        return get(key)
    monkeypatch.setattr(store, "get", wrong)
    first = rs.get_leaderboard_signals() if reader == "page" else lb.track_signals([sig("A")])
    if answer == "fails":
        assert not first and PACKED not in store.data
    elif reader == "page":
        assert first == before
    assert lb.track_signals([sig("B")]) == 1
    assert stored(store)[:40] == before and symbols(stored(store)[40:]) == (["A", "B"] if reader == "loop" else ["B"])
    assert store.data[PLAIN] == plain


def test_two_first_readers_at_once(store, monkeypatch):
    """The page packs the plain list between the loop's look and its own try: the loop goes on with the one that is there."""
    before, get = listed(40), store.get
    store.data[PLAIN] = json.dumps(before)

    def slow(key):
        got = get(key)
        if key == PLAIN and PACKED not in store.data:
            store.data[PACKED] = rs.pack(before)
        return got
    monkeypatch.setattr(store, "get", slow)
    assert lb.track_signals([sig("A")]) == 1 and stored(store)[:40] == before and symbols(stored(store)[40:]) == ["A"]


# ---------------------------------------------------------------- a store that fails

@pytest.mark.parametrize("what", ["read", "write"])
def test_a_round_that_could_not_be_saved_goes_in_with_the_next(store, mse_logs, what):
    """All of a round go in together now, so one failed request would lose all of them, where it lost one before."""
    before = listed(50)
    store.data[PACKED] = packed = rs.pack(before)
    setattr(store, "fail_get" if what == "read" else "fail_set", True)
    assert lb.track_signals([sig("A"), sig("B")]) == 0 and lb.track_signals([sig("C")]) == 0
    assert store.data[PACKED] == packed and "3 signals not saved, kept for the next round" in mse_logs.text
    store.fail_get = store.fail_set = False
    assert lb.track_signals([sig("D")]) == 1
    assert lb.track_signals([sig("E")]) == 1
    got = stored(store)
    assert got[:50] == before and symbols(got[50:]) == ["A", "B", "C", "D", "E"]
    assert [s["recorded_at"] for s in got[50:]] == sorted(s["recorded_at"] for s in got[50:])        # each with the time of its own round


@pytest.mark.parametrize("what", ["read", "write"])
def test_the_next_round_of_the_loop_saves_them_also_without_new_ones(store, world, monkeypatch, mse_logs, what):
    """They waited for a round with a new signal at first: after the last of a day that is the next morning, and the restart in the night
    forgets them. The outcome check of the failed round, which reads and writes the same list, must not lose them either."""
    before, get, put, left = listed(50, pending=50), store.get, store.set, {what: 1}
    store.data[PACKED] = rs.pack(before)

    def once(kind, call):
        def run(key, *value, **kw):
            if left.pop(kind, 0):
                raise TimeoutError(f"{kind} timed out")
            return call(key, *value, **kw)
        return run
    monkeypatch.setattr(store, "get", once("read", get))
    monkeypatch.setattr(store, "set", once("write", put))
    monkeypatch.setattr(lb.alpaca_client, "get_bars", lambda symbol, days=200, **kw: HIT)
    live, record = [sig("OLD"), sig("A"), sig("B")], world.record()
    main._daily_alerts(live, record, TODAY)
    assert symbols(stored(store)) == symbols(before) and "2 signals not saved, kept for the next round" in mse_logs.text
    assert {s["outcome"] for s in stored(store) if s["action"] == "BUY"} == {"win"}                 # the outcome check did write
    main._daily_alerts(live, record, TODAY)
    assert symbols(stored(store)[50:]) == ["A", "B"] and "kept from earlier rounds are saved" in mse_logs.text
    asked = len(store.gets), len(store.sets)
    main._daily_alerts(live, record, TODAY)                                                         # nothing new, nothing waiting
    assert (len(store.gets), len(store.sets)) == asked and symbols(stored(store)[50:]) == ["A", "B"]


def test_a_write_that_arrived_without_an_answer_is_not_repeated(store, monkeypatch):
    """ECL came twice in one round on 2026-12-31, at two confidences: both stay, once each."""
    put = store.set

    def no_answer(key, value, **kw):
        put(key, value, **kw)
        raise TimeoutError("read timed out")
    store.data[PACKED] = rs.pack(listed(5))
    with monkeypatch.context() as m:
        m.setattr(store, "set", no_answer)
        assert lb.track_signals([sig("ECL", "SELL", confidence=0.55), sig("ECL", "SELL", confidence=0.6), sig("UPS", "SELL")]) == 0
    assert lb.track_signals([sig("ECL", "SELL"), sig("HON", "SELL")]) == 2
    got = stored(store)[5:]
    assert symbols(got) == ["ECL", "ECL", "UPS", "ECL", "HON"] and [s["confidence"] for s in got[:2]] == [0.55, 0.6]


def test_what_waits_is_bounded_like_the_list(store, monkeypatch):
    monkeypatch.setattr(rs, "LEADERBOARD_MAX", 5)
    store.fail_get = True
    lb.track_signals([sig(f"A{i}") for i in range(4)])
    lb.track_signals([sig(f"B{i}") for i in range(4)])
    assert symbols(rs._unsaved) == ["A3", "B0", "B1", "B2", "B3"]
    store.fail_get = False
    lb.track_signals([sig("C")])
    assert symbols(stored(store)) == ["B0", "B1", "B2", "B3", "C"] and rs._unsaved == []


def test_a_signal_that_cannot_be_stored_holds_up_no_other(store, mse_logs):
    """Kept for the next round it would stop that one too, and every one after it."""
    bad = {"symbol": "BAD", "entry": object(), "recorded_at": "2026-12-31T15:00:00+00:00"}
    assert rs.record_signals([{"symbol": "A"}, bad, {"symbol": "B"}]) == 2 and symbols(stored(store)) == ["A", "B"]
    sets = len(store.sets)
    assert rs.record_signals([bad]) == 0 and len(store.sets) == sets and "Signal not recorded" in mse_logs.text
    assert rs.record_signals([{"symbol": "C"}]) == 1 and symbols(stored(store)) == ["A", "B", "C"]


def test_without_a_store_nothing_is_kept(monkeypatch):
    monkeypatch.setattr(rs, "_get_redis", lambda: None)
    monkeypatch.setattr(rs, "_unsaved", [])
    assert lb.track_signals([sig("A")]) == 0 and rs._unsaved == [] and rs.get_leaderboard_signals() == [] and lb.check_outcomes() == 0
    assert rs.update_leaderboard_signals([{"symbol": "A"}]) is False


@pytest.mark.parametrize("damaged", ["%%%", "", rs.pack(listed(40))[:-40], rs.pack({"a": 1}), rs.pack(7), json.dumps(listed(2))],
                         ids=["no base64", "empty", "cut short", "a dict", "a number", "plain"])
def test_a_damaged_list_is_reported_and_started_again(store, mse_logs, damaged):
    """It will not decode next time either: refused, no signal would ever be stored again."""
    store.data[PACKED] = damaged
    assert rs.get_leaderboard_signals() == [] and store.data[PACKED] == damaged                 # a reader leaves it
    assert "Stored mse:leaderboard:packed cannot be decoded" in mse_logs.text
    assert lb.track_signals([sig("A")]) == 1 and symbols(stored(store)) == ["A"]


def test_a_damaged_plain_list_stays_as_it_was(store):
    plain = store.data[PLAIN] = json.dumps(listed(50))[:-20]
    assert lb.track_signals([sig("A")]) == 1 and symbols(stored(store)) == ["A"] and store.data[PLAIN] == plain


# ---------------------------------------------------------------- outcomes and the page

def test_the_outcome_check_writes_the_list_once_and_only_when_something_changed(store, monkeypatch):
    before = listed(200, pending=12)
    store.data[PACKED] = packed = rs.pack(before)
    assert lb.check_outcomes() == 0 and store.data[PACKED] == packed and store.sets == []
    buys = {s["symbol"] for s in before[-12:] if s["action"] == "BUY"}
    monkeypatch.setattr(lb.alpaca_client, "get_bars", lambda symbol, days=200, **kw: HIT if symbol in buys else None)
    graded = lb.check_outcomes()
    got = stored(store)
    assert graded == sum(s["action"] == "BUY" for s in before[-12:]) > 0 and store.sets == [PACKED]
    assert got[:-12] == before[:-12] and [s["outcome"] for s in got[-12:]] == ["win" if s["action"] == "BUY" else None for s in before[-12:]]


@pytest.mark.parametrize("what", ["read", "write"])
def test_an_outcome_check_while_the_store_fails_changes_nothing(store, monkeypatch, what):
    store.data[PACKED] = packed = rs.pack(listed(60, pending=60))
    monkeypatch.setattr(lb.alpaca_client, "get_bars", lambda symbol, days=200, **kw: HIT)
    setattr(store, "fail_get" if what == "read" else "fail_set", True)
    lb.check_outcomes()
    assert store.data == {PACKED: packed}


@pytest.mark.parametrize("what", ["get", "set"])
def test_a_page_does_not_wait_for_the_loop(store, monkeypatch, what):
    """A request to the store can take seconds, and the page is asked for from other threads meanwhile."""
    before, call, busy, go, got = listed(40), getattr(store, what), threading.Event(), threading.Event(), []
    store.data[PACKED] = rs.pack(before)
    loop = threading.Thread(target=lb.track_signals, args=([sig("A")],), daemon=True)
    page = threading.Thread(target=lambda: got.append(rs.get_leaderboard_signals()), daemon=True)

    def slow(*args, **kw):
        if threading.current_thread() is loop:
            busy.set()
            go.wait(20)
        return call(*args, **kw)
    monkeypatch.setattr(store, what, slow)
    try:
        loop.start()
        assert busy.wait(20)
        page.start()
        page.join(5)
        assert got == [before]
    finally:
        go.set()
        loop.join(20)
        page.join(20)
    assert symbols(stored(store)[40:]) == ["A"]


def test_the_page_says_the_same_from_either_list(store, monkeypatch):
    signals = listed(400)
    monkeypatch.setattr(lb.alpaca_client, "get_bars", lambda symbol, days=200, **kw: pd.DataFrame({"close": [123.456]}))
    store.data[PLAIN] = json.dumps(signals)
    from_plain = lb.compute_leaderboard()
    from_packed = lb.compute_leaderboard()
    assert from_plain == from_packed and from_plain["total_tracked"] == 400 and from_plain["pending"] == 135
    assert symbols(from_plain["recent"]) == symbols(signals[:-21:-1]) and from_plain["recent"][0]["current_price"] == 123.46
    assert stored(store) == signals and store.sets == [PACKED]                                 # the page's prices are not stored
