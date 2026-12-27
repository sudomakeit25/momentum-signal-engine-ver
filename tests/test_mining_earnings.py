"""What mining earns (src/scanner/mining_earnings.py). No network: stand-ins
of mempool.space's four answers, with round numbers."""

import copy
import json
import threading
from datetime import datetime, timedelta, timezone

import pytest

from src.data.public_feeds import FeedError
from src.scanner import mining_earnings as me

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
T = int(NOW.timestamp())
DAY = 86_400
H = 979_776                     # a real retarget height: 486 x 2016


def answers():
    """Each address is written out here: the module's own names would hide a wrong one."""
    base = "https://mempool.space/api/v1/"
    assert (me.NOW_URL, me.PRICE_URL, me.CHANGES_URL, me.FEES_URL) == (
        base + "difficulty-adjustment", base + "prices", base + "mining/difficulty-adjustments/1y", base + "mining/blocks/fees/1y")
    return {
        me.CHANGES_URL: [[T - 14 * DAY, H, 135e12, 0.9], [T - 28 * DAY, H - 2016, 150e12, 1.2]],              # newest first, as sent
        me.FEES_URL: [{"avgHeight": H - 144 * k, "timestamp": T - k * DAY, "avgFees": 2_500_000, "USD": 50_000 + 1000 * k} for k in range(40)],
        me.NOW_URL: {"difficultyChange": -6.5601, "remainingBlocks": 127, "estimatedRetargetDate": (T + DAY) * 1000, "nextRetargetHeight": H + 2016},
        me.PRICE_URL: {"time": T, "USD": 50_000, "EUR": 46_000}}


@pytest.fixture
def env(monkeypatch):
    st = {"answers": answers(), "asked": [], "clock": 1000.0, "while_reading": None}

    def give(url):
        st["asked"].append(url)
        if st["while_reading"]:
            st["while_reading"]()
        got = st["answers"][url]
        if isinstance(got, Exception):
            raise got
        return copy.deepcopy(got)
    monkeypatch.setattr(me, "_json", give)
    monkeypatch.setattr(me, "_lock", threading.Lock())
    monkeypatch.setattr(me, "_mem", {"now": None, "now_at": None, "history": None, "history_at": None, "failed_at": None})
    monkeypatch.setattr(me.time, "monotonic", lambda: st["clock"])
    return st


# ---- the arithmetic

def test_subsidy_halves():
    assert [me.subsidy(h) for h in (0, 209_999, 210_000, 839_999, 840_000, 981_665, 1_049_999, 1_050_000)] == [50, 50, 25, 6.25, 3.125, 3.125, 3.125, 1.5625]


@pytest.mark.parametrize("difficulty,eh,coins", [(126.68e12, 38.3, 19.12), (129.25e12, 36.0, 17.64)])
def test_it_agrees_with_what_cleanspark_mined(difficulty, eh, coins):
    """August and September 2026: its average fleet and coins a day by its own reports, and the months' average difficulty."""
    assert me.coins_a_day(difficulty, 3.125 + 0.02) * eh * 1000 == pytest.approx(coins, rel=0.005)


def test_the_coins_of_a_day_exactly():
    """At a difficulty whose block takes a day of one PH/s, a day earns one block; twice as hard, half."""
    one = 86_400 * 1e15 / 2 ** 32
    assert me.coins_a_day(one, 3.125) == pytest.approx(3.125, rel=1e-12)
    assert me.coins_a_day(2 * one, 3.125) == pytest.approx(1.5625, rel=1e-12)


def test_difficulty_at_each_time_and_before_the_first_change():
    steps = me.changes(answers()[me.CHANGES_URL])
    assert [c["height"] for c in steps] == [H - 2016, H]
    at = [me.difficulty_at(T - d * DAY, steps) for d in (40, 28, 20, 14, 0)]
    assert at == pytest.approx([125e12, 150e12, 150e12, 135e12, 135e12])
    assert me.changes(answers()[me.CHANGES_URL][::-1]) == steps


def test_a_day_is_worked_out_with_its_own_difficulty_price_and_fees():
    days = me.daily(answers()[me.FEES_URL], me.changes(answers()[me.CHANGES_URL]))
    assert len(days) == 40 and days[-1]["day"] == "2026-12-26" and days == sorted(days, key=lambda d: d["day"])
    old = next(d for d in days if d["day"] == "2026-12-06")                     # 20 days back
    assert old["usd"] == pytest.approx(me.coins_a_day(150e12, 3.15) * 70_000, abs=0.01)
    assert old["fee_share"] == pytest.approx(0.79, abs=0.01)


def test_days_are_utc_days():
    row, steps = {"avgHeight": H, "avgFees": 0, "USD": 100}, me.changes(answers()[me.CHANGES_URL])
    midnight = int(datetime(2026, 12, 20, tzinfo=timezone.utc).timestamp())
    assert [d["day"] for d in me.daily([{**row, "timestamp": midnight - 1}, {**row, "timestamp": midnight}], steps)] == ["2026-12-19", "2026-12-20"]


def test_the_last_reading_of_a_day_counts_whatever_the_order():
    row = {"avgHeight": H, "avgFees": 0}
    fees = [{**row, "timestamp": T, "USD": 100}, {**row, "timestamp": T - 3600, "USD": 900}]
    steps = me.changes(answers()[me.CHANGES_URL])
    assert me.daily(fees, steps) == me.daily(fees[::-1], steps) and len(me.daily(fees, steps)) == 1
    assert me.daily(fees, steps)[0]["usd"] == round(me.coins_a_day(135e12, 3.125) * 100, 2)


def test_spoiled_days_are_left_out():
    good = {"avgHeight": H, "timestamp": T, "avgFees": 1e6, "USD": 50_000}
    bad = [{**good, "timestamp": T - DAY, **x} for x in ({"USD": 0}, {"USD": None}, {"USD": float("nan")}, {"avgFees": None}, {"avgFees": -5}, {"avgHeight": "x"})]
    steps = me.changes(answers()[me.CHANGES_URL])
    assert [d["day"] for d in me.daily([*bad, None, "x", {}, good], steps)] == ["2026-12-26"]
    earlier = {**good, "timestamp": T - DAY}
    for when in (float("nan"), float("inf"), 1e18, 10 ** 400, T * 1000, -1, 0, True, "x", None):            # no time: it costs only its own row
        assert [d["day"] for d in me.daily([good, {**good, "timestamp": when, "USD": 1}, earlier], steps)] == ["2026-12-25", "2026-12-26"]
    with pytest.raises(FeedError):
        me.daily({"error": "busy"}, steps)


# ---- the page's figures

def test_the_figures(env):
    v = me.view(NOW)
    coins = me.coins_a_day(135e12, 3.15)
    hp = v["hash_price"]
    assert v["ok"] and not v["stale"] and v["read_at"] == "2026-12-26T12:00:00+00:00"
    assert hp["usd"] == round(coins * 50_000, 2) and hp["coins"] == round(coins, 8)
    assert hp["month_on"] == "2026-11-26" and hp["month_ago"] == dict(map(tuple, v["series"]))["2026-11-26"]
    assert hp["month_pct"] == pytest.approx((hp["usd"] / hp["month_ago"] - 1) * 100, abs=0.06)
    values = [x for _, x in v["series"]]
    assert (hp["low"], hp["high"]) == (min(values), max(values)) and dict(map(tuple, v["series"]))[hp["low_on"]] == hp["low"]
    assert v["series"][-1] == ["2026-12-26", hp["usd"]] and len(v["series"]) == 40         # today's own row, once
    assert (v["price"], v["subsidy"], v["fee_share_pct"]) == (50_000, 3.125, 0.8)
    d = v["difficulty"]
    assert (d["last_pct"], d["next_pct"], d["blocks_left"], d["next_at"]) == (-10.0, -6.56, 127, T + DAY)
    assert d["earnings_pct"] == 7.0 and d["early"] is False                                # 1 / 0.9344
    assert d["changes"] == [{"at": T - 14 * DAY, "pct": -10.0}, {"at": T - 28 * DAY, "pct": 20.0}]


def test_the_share_of_days_lower(env):
    env["answers"][me.PRICE_URL]["USD"] = 1
    assert me.view(NOW)["hash_price"]["days_lower_pct"] == 0
    env["clock"] += me.READ_EVERY
    env["answers"][me.PRICE_URL]["USD"] = 1e6
    assert me.view(NOW)["hash_price"]["days_lower_pct"] == 100


def test_a_short_history_has_no_month_ago(env):
    env["answers"][me.FEES_URL] = env["answers"][me.FEES_URL][:10]
    hp = me.view(NOW)["hash_price"]
    assert hp["month_ago"] is None and hp["month_pct"] is None and hp["month_on"] is None


@pytest.mark.parametrize("gone,on", [(range(29, 31), "2026-11-25"), (range(29, 33), "2026-11-23"), (range(29, 34), None), (range(20, 38), None)])
def test_a_much_older_day_is_not_called_a_month_ago(env, gone, on):
    env["answers"][me.FEES_URL] = [row for k, row in enumerate(env["answers"][me.FEES_URL]) if k not in gone]
    hp = me.view(NOW)["hash_price"]
    assert hp["month_on"] == on and (hp["month_pct"] is None) is (on is None)


def test_the_fees_are_a_week_s_average(env):
    """One block's fees jump about: the last day's alone would move the figure by itself."""
    for k, row in enumerate(env["answers"][me.FEES_URL]):
        row["avgFees"] = {0: 9_500_000}.get(k, 2_500_000 if k < 7 else 90_000_000)
    v = me.view(NOW)
    assert v["hash_price"]["usd"] == round(me.coins_a_day(135e12, 3.125 + 0.035) * 50_000, 2) and v["fee_share_pct"] == 1.1


def test_today_is_the_utc_day_whatever_zone_the_time_is_given_in(env):
    evening = datetime(2026, 12, 26, 20, 30, tzinfo=timezone(timedelta(hours=-5)))          # 01:30 UTC on the 27th
    env["answers"][me.PRICE_URL]["time"] = int(evening.timestamp())
    v = me.view(evening)
    assert [day for day, _ in v["series"][-2:]] == ["2026-12-26", "2026-12-27"] and v["hash_price"]["month_on"] == "2026-11-27"


@pytest.mark.parametrize("left,early", [(2016, True), (1517, True), (1516, False), (127, False)])
def test_an_estimate_early_in_the_period_says_so(env, left, early):
    env["answers"][me.NOW_URL]["remainingBlocks"] = left
    assert me.view(NOW)["difficulty"]["early"] is early


def test_the_new_coins_are_those_of_the_block_being_mined_now(env):
    """The halving falls inside a period: the last change's height is still before it."""
    change = 1_048_320                                      # 520 x 2016; the next halving is at 1,050,000
    env["answers"][me.CHANGES_URL] = [[T - 12 * DAY, change, 135e12, 0.9], [T - 26 * DAY, change - 2016, 150e12, 1.2]]
    env["answers"][me.NOW_URL].update(nextRetargetHeight=change + 2016, remainingBlocks=336)
    assert me.view(NOW)["subsidy"] == 1.5625
    env["clock"] += me.READ_EVERY
    env["answers"][me.NOW_URL].update(remainingBlocks=337)
    assert me.view(NOW)["subsidy"] == 3.125


@pytest.mark.parametrize("age,ok", [(0, True), (2 * 3600, True), (2 * 3600 + 1, False), (3 * DAY, False)])
def test_an_old_bitcoin_price_is_not_the_price_now(env, age, ok):
    env["answers"][me.PRICE_URL]["time"] = T - age
    assert me.view(NOW)["ok"] is ok


# ---- how often, and when it cannot be read

def test_it_is_read_every_ten_minutes_and_the_year_every_six_hours(env):
    me.view(NOW)
    assert sorted(env["asked"]) == sorted([me.NOW_URL, me.PRICE_URL, me.CHANGES_URL, me.FEES_URL])
    env["asked"].clear()
    env["clock"] += me.READ_EVERY - 1
    me.view(NOW)
    assert env["asked"] == []
    env["clock"] += 1
    me.view(NOW)
    assert env["asked"] == [me.NOW_URL, me.PRICE_URL]
    env["clock"] += 6 * 3600 - 2 * 600
    me.view(NOW)
    assert me.FEES_URL not in env["asked"]                                      # 5 hours 50 minutes after it was read
    env["clock"] += 600
    me.view(NOW)
    assert me.FEES_URL in env["asked"] and me.READ_EVERY == 600


def test_a_new_difficulty_change_is_read_at_once_and_waited_for(env):
    me.view(NOW)
    env["asked"].clear()
    env["clock"] += me.READ_EVERY
    env["answers"][me.NOW_URL].update(nextRetargetHeight=H + 4032, remainingBlocks=2010, difficultyChange=1.0)
    v = me.view(NOW)
    assert me.CHANGES_URL in env["asked"] and v["stale"] and v["difficulty"]["next_pct"] == -6.56         # not listed yet: the last good figures
    env["clock"] += me.FAILED_AGAIN
    env["answers"][me.CHANGES_URL].insert(0, [T, H + 2016, 126e12, 0.9333])
    v = me.view(NOW)
    assert not v["stale"] and v["difficulty"]["last_pct"] == -6.67 and v["hash_price"]["usd"] == round(me.coins_a_day(126e12, 3.15) * 50_000, 2)


@pytest.mark.parametrize("url,error", [(me.FEES_URL, FeedError("HTTP 503")), (me.CHANGES_URL, FeedError("HTTP 503")), (me.FEES_URL, RuntimeError("HTTP 503"))])
def test_when_only_the_year_cannot_be_read_again_the_price_still_moves(env, mse_logs, url, error):
    me.view(NOW)
    env["answers"][url] = error
    env["answers"][me.PRICE_URL]["USD"] = 60_000
    env["clock"] += 47 * 3600
    v = me.view(NOW)
    assert v["ok"] and not v["stale"] and v["price"] == 60_000
    assert mse_logs.messages == ["The last year of mining earnings was not read again: HTTP 503"]
    env["clock"] += 3600                                                        # two days old by now
    v = me.view(NOW)
    assert v["stale"] and v["price"] == 60_000


def test_a_year_that_comes_back_short_does_not_take_the_place_of_a_whole_one(env, mse_logs):
    """Six rows once made it "100% of days were lower", over three days."""
    whole = me.view(NOW)["series"]
    short = env["answers"][me.FEES_URL][:19]
    env["answers"][me.FEES_URL] = short
    env["clock"] += me.HISTORY_EVERY
    v = me.view(NOW)
    assert v["series"] == whole and not v["stale"] and mse_logs.messages == ["The last year of mining earnings was not read again: only 19 days of the last year came"]
    env["clock"] += 42 * 3600                                                   # two days on it is what the source has
    assert len(me.view(NOW)["series"]) == 19
    env["answers"] = answers()
    env["clock"] += me.HISTORY_EVERY
    assert me.view(NOW)["series"] == whole
    env["answers"][me.FEES_URL] = env["answers"][me.FEES_URL][:20]              # half of them will do: days are missing at times
    env["clock"] += me.HISTORY_EVERY
    assert len(me.view(NOW)["series"]) == 20


def test_a_short_year_is_taken_when_the_difficulty_has_changed(env):
    """The one before was worked out with a difficulty that is no longer in force."""
    me.view(NOW)
    env["answers"][me.NOW_URL].update(nextRetargetHeight=H + 4032, remainingBlocks=2010)
    env["answers"][me.CHANGES_URL].insert(0, [T, H + 2016, 126e12, 0.9333])
    env["answers"][me.FEES_URL] = env["answers"][me.FEES_URL][:6]
    env["clock"] += me.READ_EVERY
    v = me.view(NOW)
    assert not v["stale"] and len(v["series"]) == 6 and v["difficulty"]["last_pct"] == -6.67


def test_a_list_of_changes_ahead_of_the_estimate_is_not_used(env):
    """The change came between the two readings: the estimate still speaks of the one before."""
    me.view(NOW)
    env["answers"][me.CHANGES_URL].insert(0, [T, H + 2016, 126e12, 0.9333])
    env["clock"] += me.HISTORY_EVERY
    v = me.view(NOW)
    assert v["difficulty"]["last_pct"] == -10.0 and v["hash_price"]["usd"] == round(me.coins_a_day(135e12, 3.15) * 50_000, 2)


def test_the_year_as_last_read_does_not_do_once_the_difficulty_has_changed(env):
    me.view(NOW)
    env["answers"][me.NOW_URL].update(nextRetargetHeight=H + 4032, remainingBlocks=2010)
    env["answers"][me.CHANGES_URL].insert(0, [T, H + 2016, 126e12, 0.9333])
    env["answers"][me.FEES_URL] = FeedError("HTTP 503")
    env["answers"][me.PRICE_URL]["USD"] = 60_000
    env["clock"] += me.READ_EVERY
    v = me.view(NOW)
    assert v["stale"] and v["price"] == 50_000 and v["difficulty"]["last_pct"] == -10.0


def test_nobody_waits_while_another_caller_reads(env):
    first, seen = me.view(NOW), []
    env["clock"] += me.READ_EVERY
    env["answers"][me.PRICE_URL]["USD"] = 60_000

    def ask():
        t = threading.Thread(target=lambda: seen.append(me.view(NOW)["price"]))
        t.start()
        t.join(5)
        assert not t.is_alive()
    env["while_reading"] = ask
    assert me.view(NOW)["price"] == 60_000 and seen == [first["price"]] * 2 and env["asked"][4:] == [me.NOW_URL, me.PRICE_URL]
    assert not me._lock.locked()


def test_with_nothing_there_the_others_do_not_wait_for_long(env, monkeypatch):
    """The source hangs at the first call after a start: the others are told so soon, or their requests hold every thread."""
    from src.data import public_feeds
    monkeypatch.setattr(public_feeds, "WAIT_SECONDS", 0.05)
    seen = []

    def ask():
        t = threading.Thread(target=lambda: seen.append(me.view(NOW)["ok"]))
        t.start()
        t.join(10)
        assert not t.is_alive()
    env["while_reading"] = ask
    assert me.view(NOW)["ok"] is True and set(seen) == {False} and not me._lock.locked()


@pytest.mark.parametrize("age,stale", [(600, False), (1200, False), (1201, True), (11 * 3600, True)])
def test_figures_shown_while_another_caller_reads_say_so_when_they_are_old(env, age, stale):
    """Nobody opened the page for hours: the second one there gets the old figures, and must be told."""
    first, seen = me.view(NOW), []
    env["clock"] += age

    def ask():
        t = threading.Thread(target=lambda: seen.append(me.view(NOW)))
        t.start()
        t.join(5)
    env["while_reading"] = ask
    assert me.view(NOW)["stale"] is False
    assert {(v["stale"], v["read_at"]) for v in seen} == {(stale, first["read_at"])}


def test_figures_too_old_to_show_are_waited_for(env):
    me.view(NOW)
    env["clock"] += 13 * 3600
    env["answers"][me.PRICE_URL]["USD"] = 60_000
    seen, others = [], []

    def ask():
        if not others:
            others.append(threading.Thread(target=lambda: seen.append(me.view(NOW).get("price"))))
            others[0].start()
            others[0].join(0.2)
            assert others[0].is_alive() and seen == []
    env["while_reading"] = ask
    assert me.view(NOW)["price"] == 60_000
    others[0].join(5)
    assert seen == [60_000]


def test_the_first_callers_wait_for_the_one_that_reads(env):
    seen, others = [], []

    def ask():
        if not others:
            others.append(threading.Thread(target=lambda: seen.append(me.view(NOW)["ok"])))
            others[0].start()
            others[0].join(0.2)
            assert others[0].is_alive() and seen == []
    env["while_reading"] = ask
    assert me.view(NOW)["ok"]
    others[0].join(5)
    assert seen == [True] and len(env["asked"]) == 4                            # and does not read it again


def test_a_failed_reading_keeps_the_last_figures_for_a_while(env, mse_logs):
    first = me.view(NOW)
    env["answers"][me.PRICE_URL] = FeedError("HTTP 503")
    env["clock"] += me.READ_EVERY
    v = me.view(NOW + timedelta(minutes=10))
    assert v["ok"] and v["stale"] and v["read_at"] == first["read_at"] and v["hash_price"] == first["hash_price"]
    assert mse_logs.messages == ["Mining earnings not read: FeedError: HTTP 503"]
    env["asked"].clear()
    env["clock"] += me.FAILED_AGAIN - 1
    me.view(NOW)
    assert env["asked"] == []                                                   # not hammered
    env["clock"] += me.KEEP_FAILING
    assert me.view(NOW) == {"ok": False, "note": "The mining figures could not be read just now."}
    env["answers"] = answers()
    env["clock"] += me.FAILED_AGAIN
    assert me.view(NOW)["ok"] and not me.view(NOW)["stale"]


@pytest.mark.parametrize("url,answer", [
    (me.NOW_URL, []), (me.NOW_URL, {}), (me.NOW_URL, {"difficultyChange": None}), (me.PRICE_URL, {"EUR": 5}), (me.PRICE_URL, []), (me.PRICE_URL, {"USD": -1}), (me.PRICE_URL, {"USD": 50_000}),
    (me.PRICE_URL, {"USD": 10 ** 400, "time": T}), (me.NOW_URL, {**answers()[me.NOW_URL], "difficultyChange": 10 ** 400}),       # too large for a fraction
    (me.CHANGES_URL, []), (me.CHANGES_URL, {"error": 1}), (me.CHANGES_URL, [[1, 2]]), (me.CHANGES_URL, [[T, H, 0, 1.0]]), (me.FEES_URL, []), (me.FEES_URL, None)])
def test_an_answer_that_is_not_usable_is_no_answer(env, url, answer):
    env["answers"][url] = answer
    assert me.view(NOW)["ok"] is False


def test_an_empty_year_is_read_again_soon(env):
    env["answers"][me.FEES_URL] = []
    assert me.view(NOW)["ok"] is False
    env["answers"] = answers()
    env["clock"] += me.FAILED_AGAIN
    assert me.view(NOW)["ok"]
    env["answers"][me.FEES_URL] = []                                            # and never takes the place of a good one
    env["clock"] += me.HISTORY_EVERY
    assert me.view(NOW)["ok"] and not me.view(NOW)["stale"]


@pytest.mark.parametrize("change", [{"difficultyChange": -100}, {"difficultyChange": float("nan")}, {"difficultyChange": True}, {"remainingBlocks": 2017},
                                    {"remainingBlocks": -1}, {"remainingBlocks": 1.5}, {"estimatedRetargetDate": 0}])
def test_an_impossible_estimate_is_refused(change):
    with pytest.raises(FeedError):
        me.next_change({**answers()[me.NOW_URL], **change})


def test_the_reader_and_the_route(monkeypatch, env):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.api import routes
    app = FastAPI()
    app.include_router(routes.router)
    env["answers"][me.PRICE_URL]["time"] = datetime.now(tz=timezone.utc).timestamp()            # the route's now is the real one
    got = TestClient(app).get("/mining-earnings").json()
    assert got["ok"] and got["fleet"] == me.FLEET


def test_the_fleet_the_page_starts_from():
    """CleanSpark's last monthly report: it stopped them after September 2026."""
    assert (me.FLEET["symbol"], me.FLEET["hashrate_eh"], me.FLEET["joules_per_th"], me.FLEET["as_of"]) == ("CLSK", 36.0, 16.07, "September 2026")
    assert me.FLEET["source"] == ("https://investors.cleanspark.com/news/news-details/2026/"
                                  "CleanSpark-Releases-September-2026-Operational-Update")


def test_the_real_answers_fit_the_size_limit(monkeypatch):
    """The year of fees was 81 KB in December 2026."""
    def give(url, most):
        body = json.dumps([{"avgFees": 1}] * 40_000).encode()
        assert len(body) > 500_000
        if len(body) > most:
            raise FeedError("too large")
        return body
    monkeypatch.setattr(me, "get_bytes", give)
    assert len(me._json(me.FEES_URL)) == 40_000


def test_an_answer_that_is_not_json(monkeypatch):
    monkeypatch.setattr(me, "get_bytes", lambda url, most: b"<html>")
    with pytest.raises(FeedError, match="not JSON"):
        me._json(me.NOW_URL)
    monkeypatch.setattr(me, "get_bytes", lambda url, most: b'{"a": 1}')
    assert me._json(me.NOW_URL) == {"a": 1}


def test_an_odd_answer_for_the_year_keeps_the_known_one(env):
    whole = me.view(NOW)["series"]
    env["answers"][me.CHANGES_URL][0][2] = 10 ** 400                            # not a FeedError: too large for a fraction
    env["answers"][me.PRICE_URL]["USD"] = 60_000
    env["clock"] += me.HISTORY_EVERY
    v = me.view(NOW)
    assert v["series"][:-1] == whole[:-1] and v["price"] == 60_000 and not v["stale"]


def test_a_year_with_more_than_half_its_days_is_taken(env):
    me.view(NOW)
    env["answers"][me.FEES_URL] = env["answers"][me.FEES_URL][:25]
    env["clock"] += me.HISTORY_EVERY
    assert len(me.view(NOW)["series"]) == 25


def test_a_short_year_does_when_the_difficulty_has_changed(env):
    me.view(NOW)
    env["answers"][me.NOW_URL].update(nextRetargetHeight=H + 4032, remainingBlocks=2010)
    env["answers"][me.CHANGES_URL].insert(0, [T, H + 2016, 126e12, 0.9333])
    env["answers"][me.FEES_URL] = env["answers"][me.FEES_URL][:19]
    env["clock"] += me.READ_EVERY
    v = me.view(NOW)
    assert v["ok"] and not v["stale"] and len(v["series"]) == 19 and v["difficulty"]["last_pct"] == -6.67


@pytest.mark.parametrize("height", [65 * me.HALVING_BLOCKS, 3e11, 10 ** 400])
def test_an_absurd_block_height_costs_its_own_row_only(env, height):
    """A larger one, as 2 to its power, would take the server's memory (not tried here: a test that fails must not do that)."""
    whole = me.view(NOW)["series"]
    env["answers"][me.FEES_URL][5]["avgHeight"] = height
    env["clock"] += me.HISTORY_EVERY
    v = me.view(NOW)
    assert v["ok"] and not v["stale"] and len(v["series"]) == len(whole) - 1 and set(map(tuple, v["series"])) < set(map(tuple, whole))
    assert me.subsidy(10 ** 11) < 1e-17
