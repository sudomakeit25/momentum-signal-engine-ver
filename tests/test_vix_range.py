"""How large the next day is likely to be (src/scanner/vix_range.py). No
network: files made here in Cboe's own layout, with round numbers."""

import math
import random
import threading
from datetime import date, datetime, time as dtime, timedelta

import numpy as np
import pandas as pd
import pytest

from src.data import public_feeds
from src.data.public_feeds import FeedError
from src.scanner import vix_range as vr

ET = vr.ET
HOLIDAYS = {date(2026, 12, 25), date(2027, 1, 1)}
SUNDAY = datetime(2026, 12, 27, 6, 0, tzinfo=ET)


def weekdays(first: date, count: int) -> list[date]:
    out, day = [], first
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return out


def ending(last: date, count: int) -> list[date]:
    out, day = [], last
    while len(out) < count:
        if day.weekday() < 5 and day not in HOLIDAYS:
            out.append(day)
        day -= timedelta(days=1)
    return out[::-1]


def walk(days: list[date], moves: list[float], start: float = 100.0) -> dict[date, float]:
    """Closes that change by moves[i] percent into days[i + 1]."""
    out = {days[0]: start}
    for day, before, move in zip(days[1:], days, moves):
        out[day] = out[before] * (1 + move / 100)
    return out


def vix_file(values: dict[date, float]) -> bytes:
    return ("DATE,OPEN,HIGH,LOW,CLOSE\n" + "".join(f"{d:%m/%d/%Y},1.000000,999.000000,0.500000,{v:.6f}\n" for d, v in values.items())).encode()


def spx_file(values: dict[date, float]) -> bytes:
    return ("DATE,SPX\n" + "".join(f"{d:%m/%d/%Y},{v:.6f}\n" for d, v in values.items())).encode()


# ---- the files

def test_the_layout_cboe_sends():
    """The first and last lines of the three files as they were on 2026-12-27."""
    vix = b"DATE,OPEN,HIGH,LOW,CLOSE\n01/02/1990,17.240000,17.240000,17.240000,17.240000\n12/23/2026,17.260000,17.500000,15.680000,15.680000\n12/24/2026,15.680000,15.690000,14.690000,14.820000\n"
    assert vr.closes(vix, "CLOSE") == {date(2026, 12, 23): 15.68, date(2026, 12, 24): 14.82}         # 1990 is before what is kept
    spx = b"DATE,SPX\r\n01/02/1975,70.230000\r\n12/23/2026,7378.440000\r\n12/24/2026,7430.930000\r\n"
    assert vr.closes(spx, "SPX") == {date(2026, 12, 23): 7378.44, date(2026, 12, 24): 7430.93}


def test_the_addresses():
    """Written out: the module's own names would hide a wrong one. The cdn. host redirects, and a redirect is refused."""
    base = "https://cdn-api.cboe.com/api/global/us_indices/daily_prices/"
    assert vr.FILES == {"vix": (base + "VIX_History.csv", "CLOSE", 3000), "vix1d": (base + "VIX1D_History.csv", "CLOSE", 600),
                        "spx": (base + "SPX_History.csv", "SPX", 3000)}


def test_the_column_is_found_by_its_name():
    assert vr.closes(b"DATE,CLOSE,OPEN\n01/05/2024,13.5,99\n", "CLOSE") == {date(2024, 1, 5): 13.5}
    assert vr.closes(b" date , close \n01/05/2024, 13.5 \n", "CLOSE") == {date(2024, 1, 5): 13.5}


def test_lines_that_cannot_be_read_are_left_out():
    bad = ["", "garbage", "13/45/2024,1,1,1,1", "01/08/2024", "01/08/2024,1,1,1,", "01/08/2024,1,1,1,n/a", "01/08/2024,1,1,1,nan",
           "01/08/2024,1,1,1,inf", "01/08/2024,1,1,1,0", "01/08/2024,1,1,1,-3", "2024-01-08,1,1,1,1", "12/30/2011,1,1,1,1"]
    good = "01/05/2024,1,1,1,13.5"
    assert vr.closes("\n".join(["DATE,OPEN,HIGH,LOW,CLOSE", *bad, good]).encode(), "CLOSE") == {date(2024, 1, 5): 13.5}


def test_a_weekend_is_no_session():
    """The rows of the S&P's file around Sunday 2026-12-06, as they were on 2026-12-27."""
    raw = b"DATE,SPX\n12/03/2026,7405.980000\n12/04/2026,7297.070000\n12/06/2026,7297.070000\n12/07/2026,7222.540000\n"
    assert vr.closes(raw.replace(b"12/06", b"12/05"), "SPX") == vr.closes(raw, "SPX")                # a Saturday is none either
    price = vr.closes(raw, "SPX")
    assert list(price) == [date(2026, 12, 3), date(2026, 12, 4), date(2026, 12, 7)]
    after = vr.next_moves(price)[date(2026, 12, 4)]
    assert (after[0], round(after[1], 2)) == (date(2026, 12, 7), -1.02)


def test_the_days_come_out_in_order_whatever_the_file_does():
    days = weekdays(date(2024, 1, 2), 5)
    turned = vr.closes(vix_file({d: 10.0 + i for i, d in reversed(list(enumerate(days)))}), "CLOSE")
    assert list(turned.items()) == [(d, 10.0 + i) for i, d in enumerate(days)]
    twice = b"DATE,OPEN,HIGH,LOW,CLOSE\n01/05/2024,1,1,1,13\n01/05/2024,1,1,1,14\n"
    assert vr.closes(twice, "CLOSE") == {date(2024, 1, 5): 14.0}                                      # the later line is the correction


@pytest.mark.parametrize("raw", [b"", b"\n", b"<html>blocked</html>", b"DATE,OPEN\n01/05/2024,1\n", b"DAY,CLOSE\n01/05/2024,1\n", b"\xff\xfe\x00"])
def test_another_page_is_not_taken_for_the_file(raw):
    with pytest.raises(FeedError):
        vr.closes(raw, "CLOSE")


def test_a_file_cut_short_is_not_used():
    raw = vix_file({d: 15.0 for d in weekdays(date(2024, 1, 2), 9)})
    assert len(vr.closes(raw, "CLOSE", 9)) == 9
    with pytest.raises(FeedError, match="only 9 days"):
        vr.closes(raw, "CLOSE", 10)


# ---- the arithmetic

def test_zones():
    assert [vr.zone_of(v) for v in (0.1, 15.99, 16, 19.99, 20, 24.99, 25, 29.99, 30, 82)] == [0, 0, 1, 1, 2, 2, 3, 3, 4, 4]


def test_the_next_session_and_its_change():
    a, b, c, d = date(2024, 1, 5), date(2024, 1, 8), date(2024, 1, 9), date(2024, 1, 15)      # Friday, Monday, Tuesday, and six days later
    price = {c: 99.0, a: 100.0, d: 200.0, b: 110.0}                                           # out of order
    got = vr.next_moves(price)
    assert {k: (v[0], round(v[1], 6)) for k, v in got.items()} == {a: (b, 10.0), b: (c, -10.0)}      # the hole after c is no session's change
    assert vr.next_moves({}) == {} == vr.next_moves({a: 100.0})
    assert list(vr.next_moves({a: 100.0, a + timedelta(days=5): 101.0})) == [a]


def made(levels: list[float], moves: list[float], last: date = date(2026, 12, 24)):
    """A VIX and an index: after an evening at levels[i] the next session changes by moves[i]."""
    days = ending(last, len(moves) + 1)
    return dict(zip(days, [*levels, levels[-1]])), walk(days, moves)


def test_size_by_the_vix_of_the_evening_before():
    """40 calm evenings, each followed by a 1% day, then 40 wild ones followed by 3% days, up and down in turn."""
    vix, spx = made([12.0] * 40 + [35.0] * 40, [1.0, -1.0] * 20 + [3.0, 3.0, 3.0, -3.0] * 10)
    card = vr.size_card(vix, spx)
    assert [(z["days"], z["typical_pct"], z["up_pct"], z["size_pct"], z["large_pct"]) for z in card["zones"]] == [
        (40, 1.0, 50, 100, 0), (0, None, None, None, None), (0, None, None, None, None), (0, None, None, None, None), (40, 3.0, 75, 33, 100)]
    assert [(z["from"], z["to"]) for z in card["zones"]] == [(0, 16), (16, 20), (20, 25), (25, 30), (30, None)]
    assert (card["vix"], card["day"], card["zone"], card["large_is"], card["up_pct"], card["days"]) == (35.0, "2026-12-24", 4, 2.0, 62, 80)
    assert (card["from"], card["to"]) == (sorted(vix)[1].isoformat(), "2026-12-24")                     # the days described, not the evenings


def test_the_zone_is_the_evening_before_and_not_the_day_itself():
    """The VIX jumps on the wild day itself: a card that read the day's own VIX would call every wild day foretold."""
    moves = ([0.5] * 9 + [6.0]) * 20
    own_day = [12.0] + [35.0 if m == 6.0 else 12.0 for m in moves]                                      # the evening of each day
    days = ending(date(2026, 12, 24), len(moves) + 1)
    zones = vr.size_card(dict(zip(days, own_day)), walk(days, moves))["zones"]
    assert (zones[4]["days"], zones[4]["typical_pct"]) == (19, None)                                    # after them came ordinary days, 19 of them
    assert zones[0]["large_pct"] == round(100 * 20 / 181)


def test_a_large_day_is_over_twice_the_calm_one():
    vix, spx = made([12.0] * 40 + [18.0] * 40, [1.0] * 40 + [2.0 * 0.999, 2.0 * 1.001] * 20)
    assert [z["large_pct"] for z in vr.size_card(vix, spx)["zones"][:2]] == [0, 50]


def test_a_day_without_a_change_did_not_close_higher():
    vix, spx = made([12.0] * 40, [0.0] * 20 + [1.0] * 10 + [-1.0] * 10)
    card = vr.size_card(vix, spx)
    assert (card["zones"][0]["up_pct"], card["up_pct"]) == (25, 25)


def test_too_few_days_in_a_zone_say_nothing():
    for n, said in ((vr.FEW - 1, (None, None, None, None)), (vr.FEW, (3.0, 33, 100, 100))):
        vix, spx = made([12.0] * 40 + [18.0] * n, [1.0] * 40 + [3.0] * n)
        zone = vr.size_card(vix, spx)["zones"][1]
        assert (zone["days"], (zone["typical_pct"], zone["size_pct"], zone["up_pct"], zone["large_pct"])) == (n, said)
    vix, spx = made([12.0] * 5 + [18.0] * 40, [1.0] * 5 + [2.0] * 40)                                     # no calm days to compare with
    card = vr.size_card(vix, spx)
    assert (card["zones"][1]["typical_pct"], card["zones"][1]["size_pct"], card["zones"][1]["large_pct"], card["large_is"]) == (2.0, None, None, None)


def test_no_common_days():
    with pytest.raises(FeedError):
        vr.size_card({date(2024, 1, 5): 15.0}, {date(2025, 1, 6): 100.0, date(2025, 1, 7): 101.0})
    with pytest.raises(FeedError):
        vr.size_card({}, {})


def test_the_expected_move():
    assert vr.expected_move(math.sqrt(252)) == pytest.approx(1.0)
    assert vr.expected_move(11.19) == pytest.approx(0.7049, abs=1e-4)


def test_the_record_starts_with_the_index_itself():
    days = weekdays(date(2023, 4, 19), 6)                 # Wed 19, Thu 20, Fri 21, Mon 24, Tue 25, Wed 26
    vix1d = {d: 15.8745 * (i + 1) for i, d in enumerate(days)}
    rows = vr.range_record(vix1d, walk(days, [1, 2, 3, 4, 5]))
    # the evening's expected move with the next day's change, first for the evening of the 24th
    assert [(r["day"], round(r["expected"], 3), round(r["move"], 6)) for r in rows] == [(days[4], 4.0, 4.0), (days[5], 5.0, 5.0)]
    assert vr.range_record(dict(reversed(vix1d.items())), dict(reversed(walk(days, [1, 2, 3, 4, 5]).items()))) == rows


def test_a_change_over_two_sessions_is_not_set_against_the_range_of_one():
    """The S&P's file lacks a Wednesday: Thursday's change is that of two days. The one-day VIX has a row for every session."""
    days = weekdays(date(2024, 3, 4), 6)
    vix1d, price = {d: 15.8745 for d in days}, walk(days, [1, 2, 3, 4, 5])
    assert [r["day"] for r in vr.range_record(vix1d, price)] == days[1:]
    assert [r["day"] for r in vr.range_record(vix1d, {d: v for d, v in price.items() if d != days[2]})] == [days[1], days[4], days[5]]
    # a row the one-day VIX lacks costs that session and the one after it, and no other
    assert [r["day"] for r in vr.range_record({d: v for d, v in vix1d.items() if d != days[2]}, price)] == [days[1], days[4], days[5]]
    # the evening whose next session its own file does not have yet
    assert [r["day"] for r in vr.range_record({d: v for d, v in vix1d.items() if d != days[5]}, price)] == days[1:]


def test_a_holiday_in_the_sp_s_file_is_no_session_of_0_percent():
    """As its Sunday was, with the close before it: neither it nor the change after it is set against a range."""
    days = weekdays(date(2024, 3, 4), 6)
    price = walk(days, [1, 2, 0, 4, 5])
    vix1d = {d: 15.8745 for d in days if d != days[3]}                                      # Thursday was a holiday
    assert [r["day"] for r in vr.range_record(vix1d, price)] == [days[1], days[2], days[5]]


def to_monday(day):
    return date(2026, 12, 28), datetime(2026, 12, 28, 16, 0, tzinfo=ET)


def ranges(moves, vix1d=15.8745, last=date(2026, 12, 24)):
    days = ending(last, len(moves) + 1)
    return {d: vix1d for d in days}, walk(days, moves, 5000.0)


def test_the_range_for_the_next_session():
    v, s = ranges([0.0] * 30)
    card = vr.range_card(v, s, to_monday, SUNDAY)
    assert (card["vix1d"], card["day"], card["pct"], card["close"], card["points"], card["low"], card["high"]) == (
        15.8745, "2026-12-24", 1.0, 5000.0, 50.0, 4950.0, 5050.0)
    assert (card["for_day"], card["over"]) == ("2026-12-28", False)


def test_the_range_is_over_when_its_session_has_closed():
    v, s = ranges([0.0] * 30)
    at = datetime(2026, 12, 28, 16, 0, tzinfo=ET)
    assert [vr.range_card(v, s, to_monday, at + timedelta(seconds=x))["over"] for x in (-1, 0)] == [False, True]


def test_how_often_it_held():
    """Of 40 days ten end outside, five of them beyond one and a half times, two beyond twice; the rest are half the range."""
    moves = [0.5] * 30 + [1.2] * 5 + [-1.7] * 3 + [2.5, -3.0]
    v, s = ranges(moves)
    card = vr.range_card(v, s, to_monday, SUNDAY)
    r = card["record"]
    assert (r["days"], r["inside"], r["inside_pct"], r["one_and_half_pct"], r["twice_pct"]) == (40, 30, 75, 88, 95)
    assert r["worst"] == {"day": "2026-12-24", "move_pct": -3.0, "times": 3.0}
    days = ending(date(2026, 12, 24), 41)
    assert (r["from"], r["to"]) == (days[1].isoformat(), "2026-12-24")
    assert [(x["day"], x["move_pct"], x["inside"]) for x in card["recent"][:3]] == [
        ("2026-12-24", -3.0, False), ("2026-12-23", 2.5, False), ("2026-12-22", -1.7, False)]          # newest first
    assert len(card["recent"]) == vr.RECENT and {round(x["expected_pct"], 6) for x in card["recent"]} == {1.0}
    v, s = ranges([-0.86477], 13.01)                                    # shown as -0.86%, not as the -0.87% that -0.865 would become
    assert [(x["expected_pct"], x["move_pct"]) for x in vr.range_card(v, s, to_monday, SUNDAY)["recent"]] == [(0.819553, -0.86477)]


def test_exactly_the_range_is_not_inside():
    row = {"expected": 1.0, "move": -1.0}
    assert not vr._inside(row) and vr._inside({"expected": 1.0, "move": 0.999}) and vr._inside(row, 1.5)


def test_the_weekday_of_the_coming_session():
    """150 days of which only the Mondays hold; the coming session is a Monday."""
    days = ending(date(2026, 12, 24), 151)
    moves = [0.1 if d.weekday() == 0 else 1.5 for d in days[1:]]
    v = {d: 15.8745 for d in days}
    r = vr.range_card(v, walk(days, moves), to_monday, SUNDAY)["record"]
    mondays = sum(d.weekday() == 0 for d in days[1:])
    assert mondays >= vr.FEW and (r["weekday_days"], r["weekday_pct"]) == (mondays, 100) and r["inside_pct"] < 25
    few = ending(date(2026, 12, 24), 41)
    r = vr.range_card({d: 15.8745 for d in few}, walk(few, [0.1] * 40), to_monday, SUNDAY)["record"]
    assert r["weekday_days"] < vr.FEW and r["weekday_pct"] is None
    r = vr.range_card(v, walk(days, moves), lambda day: (None, None), SUNDAY)
    assert (r["for_day"], r["over"], r["record"]["weekday_days"], r["record"]["weekday_pct"]) == (None, False, 0, None)


def test_the_one_day_vix_comes_before_the_index_itself():
    """At 17:31 the evening's one-day VIX is out, the S&P's close is not: the range in percent, no points."""
    v, s = ranges([0.5] * 30)
    s.pop(date(2026, 12, 24))
    card = vr.range_card(v, s, to_monday, SUNDAY)
    assert (card["pct"], card["close"], card["points"], card["low"], card["high"]) == (1.0, None, None, None, None)
    assert card["record"]["to"] == "2026-12-23"


def test_a_range_without_a_record():
    day = date(2026, 12, 24)
    card = vr.range_card({day: 11.19}, {day: 7430.93}, to_monday, SUNDAY)
    assert (card["low"], card["high"], card["recent"]) == (7378.55, 7483.31, [])
    assert card["record"] == {"days": 0, "from": None, "to": None, "inside": 0, "inside_pct": None, "one_and_half_pct": None, "twice_pct": None,
                              "weekday_days": 0, "weekday_pct": None, "worst": None}


# ---- one stock

def follows(n=600):
    """A VIX that wanders between 12 and 40, and a stock whose next day is a tenth of it."""
    draw, level, levels = random.Random(4).random, 20.0, []
    for _ in range(n):
        level = min(40.0, max(12.0, level + 0.03 * (22 - level) + 5 * (draw() - 0.5)))
        levels.append(round(level, 2))
    return levels, [(v / 10) * (1 if i % 2 else -1) for i, v in enumerate(levels)]


def test_a_stock_that_follows_the_vix_and_one_that_does_not():
    levels, moves = follows()
    vix, price = made(levels, moves)
    card = vr.stock_card(price, vix)
    assert (card["vix_word"], card["vix_says"]) == ("a lot", 1.0)
    typical = [z["typical_pct"] for z in card["by_vix"]]
    assert typical == sorted(typical) and typical[0] < 1.6 and typical[4] > 3.0
    assert card["by_vix"][4]["size_pct"] < 50
    # the same VIX, days that take no notice of it
    vix, price = made(levels, [2.0 + (i * 7919 % 13) / 10 for i in range(600)])
    card = vr.stock_card(price, vix)
    assert card["vix_word"] == "nothing" and abs(card["vix_says"]) < 0.08


def test_a_vix_that_jumps_on_the_wild_day_itself_foretells_nothing():
    """The evening before knew nothing. A card that read the day's own VIX would call every such day foretold."""
    draw = random.Random(8).random
    moves = [8 * (draw() - 0.5) for _ in range(600)]
    price = walk(ending(date(2026, 12, 24), 601), moves)
    card = vr.stock_card(price, dict(zip(price, [15.0] + [10 + 4 * abs(m) for m in moves])))
    assert card["vix_word"] == "nothing" and abs(card["vix_says"]) < 0.1


def test_each_word_goes_by_its_own_floor(monkeypatch):
    levels, moves = follows(400)
    vix, price = made(levels, moves)
    own = lambda a: a[0] != levels[vr.OWN_DAYS]                     # which of the two is asked about
    for floors, words in (((0.1, 0.2), ("a little", "nothing")), ((0.2, 0.1), ("nothing", "a little"))):
        monkeypatch.setattr(vr, "_relation", lambda a, b: (0.15, floors[own(a)]))
        card = vr.stock_card(price, vix)
        assert (card["vix_word"], card["own_word"]) == words


def test_what_a_day_was_typically_is_of_all_its_days():
    vix, price = made([15.0] * 600, [1.0, -1.0] * 100 + [3.0, -3.0] * 200)
    assert vr.stock_card(price, vix)["typical_pct"] == 3.0


def test_the_stocks_own_last_days():
    """Long quiet and wild stretches: the last 20 days tell the size of the next one, whatever the VIX does."""
    moves = [size * (1 if i % 2 else -1) for size, days in ((1, 150), (4, 30), (1, 130), (4, 40), (1, 360), (4, 45)) for i in range(days)]
    vix, price = made([15.0] * len(moves), moves)
    card = vr.stock_card(price, vix)
    assert (card["own_word"], card["vix_word"], card["vix_says"]) == ("a lot", "nothing", 0.0)      # a constant VIX ranks nothing
    assert (card["own_now_pct"], card["own_now"]) == (4.0, 4)
    assert (card["by_own"][0]["typical_pct"], card["by_own"][4]["typical_pct"], card["by_own"][4]["size_pct"]) == (1.0, 4.0, 25)
    assert card["by_own"][0]["from"] == 0 and card["by_own"][4]["to"] is None
    assert [a["to"] for a in card["by_own"][:4]] == [b["from"] for b in card["by_own"][1:]]


def test_the_days_themselves_are_not_in_what_foretells_them():
    """Changing the last session changes what the last evening is measured by, not one group before it."""
    levels, moves = follows(400)
    vix, price = made(levels, moves)
    before = vr.stock_card(price, vix)
    last = max(price)
    after = vr.stock_card({**price, last: price[last] * 1.5}, vix)
    assert after["own_now_pct"] > before["own_now_pct"] + 2                          # 20 days with the new one in them
    assert [r["days"] for r in after["by_own"]] == [r["days"] for r in before["by_own"]]
    assert [r["from"] for r in after["by_own"]] == [r["from"] for r in before["by_own"]]


def test_the_last_day_counts_for_now():
    """Weeks of calm, and one wild day at the end: the last 20 days are among the wildest from that evening on."""
    levels, moves = follows(400)
    vix, price = made(levels, moves[:-30] + [0.1] * 29 + [90.1])
    card = vr.stock_card(price, vix)
    assert (card["own_now"], card["own_now_pct"]) == (4, 4.6)                         # 19 of 0.1 and one of 90.1


def test_a_stock_in_any_order():
    levels, moves = follows(400)
    vix, price = made(levels, moves)
    assert vr.stock_card(dict(reversed(price.items())), dict(reversed(vix.items()))) == vr.stock_card(price, vix)


def test_a_young_stock():
    levels, moves = follows(400)
    for n, enough in ((vr.STOCK_LEAST + vr.OWN_DAYS, True), (vr.STOCK_LEAST + vr.OWN_DAYS - 1, False)):
        vix, price = made(levels[:n], moves[:n])
        if enough:
            assert vr.stock_card(price, vix)["days"] == vr.STOCK_LEAST
        else:
            with pytest.raises(FeedError, match="249 sessions"):
                vr.stock_card(price, vix)
    with pytest.raises(FeedError):
        vr.stock_card({}, {})


def test_words():
    says = lambda floor, *values: [vr.word(x, floor) for x in values]
    assert says(0.1, -0.5, 0.0, 0.099, 0.1, 0.199, 0.2, 1.0) == ["nothing", "nothing", "nothing", "a little", "a little", "a lot", "a lot"]
    assert says(0.22, 0.21, 0.22, 0.32, 0.34) == ["nothing", "a little", "a little", "a lot"]                  # a year of days: more is asked


def spells(n, seed):
    """Days with quiet and wild spells that last weeks, and the average size of the 20 before each."""
    draw, level, out = random.Random(seed).gauss, 0.0, []
    for _ in range(n + 20):
        level = 0.97 * level + 0.15 * draw(0, 1)
        out.append(math.exp(level) * abs(draw(0, 1)))
    return [sum(out[i:i + 20]) / 20 for i in range(n)], out[20:]


def test_how_far_two_series_go_together():
    (own, days), (other, _) = spells(700, 1), spells(700, 2)
    says, floor = vr._relation(own, days)
    assert says == pytest.approx(pd.Series(own).rank().corr(pd.Series(days).rank())) and says > 0.2
    # the floor written out: each against the other at every wrong offset of 60 sessions or more, the end joined to the start
    ranks = [pd.Series(x).rank().to_numpy() for x in (other, own)]
    wrong = [np.corrcoef(ranks[0], np.roll(ranks[1], -k))[0, 1] for k in range(60, 640)]
    assert vr._relation(other, own)[1] == pytest.approx(np.quantile(wrong, 0.95)) and np.quantile(wrong, 0.95) > 3.5 / math.sqrt(700)
    draw = random.Random(3).random
    alone = [[draw() for _ in range(700)] for _ in range(2)]
    assert vr._relation(*alone)[1] == pytest.approx(3.5 / math.sqrt(700))                                   # no spells: the plain rule
    assert vr._relation(own[::-1], days[::-1])[0] == pytest.approx(says)
    assert vr._relation([5.0] * 700, days) == vr._relation(days, [5.0] * 700) == (0.0, 1.0)


def test_spells_that_have_nothing_to_do_with_the_vix_are_rarely_called_a_guide():
    """A stock with quiet and wild spells of its own beside a measure with others: few may reach the floor. (A fixed bar of 0.08
    was reached by nearly one in three.)"""
    told = [vr._relation(spells(400, 1000 + i)[0], spells(400, 5000 + i)[1]) for i in range(300)]
    share = lambda reached: sum(reached) / len(told)
    assert share(says >= 0.08 for says, _ in told) > 0.2 and share(says >= floor for says, floor in told) < 0.13


# ---- the exchange's calendar

@pytest.fixture
def calendar(monkeypatch):
    from src.data import sessions
    st = {"known": True}
    monkeypatch.setattr(sessions, "close_of", lambda d: None if d.weekday() > 4 or (st["known"] and d in HOLIDAYS)
                        else dtime(13) if d == date(2026, 12, 24) else dtime(16))
    monkeypatch.setattr(sessions, "known", lambda d: st["known"])
    return st


def test_the_session_after(calendar):
    assert vr.next_session(date(2026, 12, 24)) == (date(2026, 12, 28), datetime(2026, 12, 28, 16, 0, tzinfo=ET))       # Christmas and a weekend
    assert vr.next_session(date(2026, 12, 23)) == (date(2026, 12, 24), datetime(2026, 12, 24, 13, 0, tzinfo=ET))       # an early close
    assert vr.next_session(date(2026, 12, 31))[0] == date(2027, 1, 4)
    calendar["known"] = False
    assert vr.next_session(date(2026, 12, 24)) == (None, None)                                                          # it would say the 25th


def test_the_last_session_that_is_over(calendar):
    at = lambda d, h, m: datetime(2026, 12, d, h, m, tzinfo=ET)
    assert [vr.last_closed(at(*x)).day for x in ((27, 6, 0), (28, 15, 59), (28, 16, 0), (24, 12, 59), (24, 13, 0), (25, 12, 0))] == [24, 24, 28, 23, 24, 24]


# ---- reading

@pytest.fixture
def env(monkeypatch, calendar):
    levels, moves = follows(3200)
    vix, spx = made(levels, [m / 3 for m in moves])
    st = {"files": {"VIX": vix_file(vix), "VIX1D": vix_file({d: v for d, v in vix.items() if d.year >= 2022}), "SPX": spx_file(spx)},
          "asked": [], "clock": 1000.0, "while_reading": None, "spy": walk(ending(date(2026, 12, 24), 60), [0.1] * 59, 700.0), "bars": {}}

    def give(url, most, seconds):
        assert seconds <= 10                                # three files, and one caller waits for all of them
        name = url.rsplit("/", 1)[1].split("_")[0]
        st["asked"].append(name)
        if st["while_reading"]:
            st["while_reading"]()
        got = st["files"][name]
        if isinstance(got, Exception):
            raise got
        assert len(got) < most
        return got

    def bars(symbol, days=0):
        st["bars"][symbol] = days
        got = st["spy"]
        if isinstance(got, Exception):
            raise got
        return pd.DataFrame({"close": list(got.values())}, index=pd.to_datetime([f"{d}T05:00:00Z" for d in got])) if got else pd.DataFrame()

    from src.data import client
    monkeypatch.setattr(vr, "get_bytes", give)
    monkeypatch.setattr(vr, "_lock", threading.Lock())
    monkeypatch.setattr(vr, "_mem", {})
    monkeypatch.setattr(vr.time, "monotonic", lambda: st["clock"])
    monkeypatch.setattr(client, "get_bars", bars)
    st.update(vix=vix, spx=spx)
    return st


def test_both_cards(env):
    got = vr.view(SUNDAY)
    assert got["ok"] is True and got["note"] is None and env["asked"] == ["VIX", "VIX1D", "SPX"]
    assert got["size"]["day"] == got["range"]["day"] == "2026-12-24" and got["size"]["behind"] is False
    pct = env["vix"][date(2026, 12, 24)] / math.sqrt(252) / 100
    close = env["spy"][date(2026, 12, 24)]
    assert got["range"]["spy"] == {"close": round(close, 2), "low": round(close * (1 - pct), 2), "high": round(close * (1 + pct), 2)}
    assert env["bars"] == {"SPY": 700}                               # the bars the page's index cards read: no second fetch


def test_nothing_is_read_again_until_a_session_has_finished(env):
    vr.view(SUNDAY)
    env["asked"].clear()
    env["clock"] += 40 * 3600
    vr.view(datetime(2026, 12, 28, 15, 59, tzinfo=ET))
    assert env["asked"] == []
    vr.view(datetime(2026, 12, 28, 16, 0, tzinfo=ET))
    assert env["asked"] == ["VIX", "VIX1D", "SPX"]                   # Monday is over and the files lack it
    env["clock"] += 30 * 60 - 1
    vr.view(datetime(2026, 12, 28, 16, 29, tzinfo=ET))
    assert len(env["asked"]) == 3
    env["clock"] += 1
    monday = {**{d: v for d, v in env["vix"].items() if d.year >= 2022}, date(2026, 12, 28): 20.0}
    env["files"]["VIX1D"] = vix_file(monday)
    got = vr.view(datetime(2026, 12, 28, 17, 31, tzinfo=ET))
    assert len(env["asked"]) == 6
    # the one-day VIX of Monday is there, the S&P's Monday is not: the range for Tuesday, in percent
    assert (got["range"]["day"], got["range"]["for_day"], got["range"]["close"], got["range"]["pct"]) == ("2026-12-28", "2026-12-29", None, 1.26)
    assert got["size"]["behind"] is True and got["range"]["spy"] is None                                    # no bar of SPY for Monday here
    env["clock"] += 30 * 60
    vr.view(datetime(2026, 12, 28, 18, 1, tzinfo=ET))
    assert env["asked"][6:] == ["VIX", "SPX"]                        # the one that has Monday is left alone


def test_a_failed_reading_keeps_the_last_figures(env):
    first = vr.view(SUNDAY)
    env["asked"].clear()
    env["files"] = {n: FeedError("HTTP 503") for n in env["files"]}
    env["clock"] += 99 * 3600
    evening = datetime(2026, 12, 28, 21, 0, tzinfo=ET)
    got = vr.view(evening)
    assert got["ok"] and got["range"]["pct"] == first["range"]["pct"] and got["range"]["over"] is True and got["size"]["behind"] is True
    env["clock"] += 10 * 60 - 1
    vr.view(evening)
    assert len(env["asked"]) == 3
    env["clock"] += 1
    vr.view(evening)
    assert len(env["asked"]) == 6


@pytest.mark.parametrize("error", [FeedError("HTTP 503"), ValueError("anything")])
def test_with_nothing_there_a_failure_is_made_good_soon(env, error):
    """The first call after a start fails for a moment: the cards are back after a minute, not after ten."""
    files, env["files"] = env["files"], {n: error for n in env["files"]}
    assert vr.view(SUNDAY)["ok"] is False and env["asked"] == ["VIX", "VIX1D", "SPX"]
    env["files"] = files
    env["clock"] += 59
    assert vr.view(SUNDAY)["ok"] is False and len(env["asked"]) == 3
    env["clock"] += 1
    assert vr.view(SUNDAY)["ok"] is True and len(env["asked"]) == 6


@pytest.mark.parametrize("name,least,part", [("VIX", 3000, "size"), ("VIX1D", 600, "range"), ("SPX", 3000, "size")])
def test_a_file_cut_short_is_not_shown(env, name, least, part):
    """Half a file ends at the right day all the same, and would change every figure without a word."""
    made_of = spx_file if name == "SPX" else vix_file
    whole = env["spx"] if name == "SPX" else env["vix"]
    for days, there in ((least - 1, False), (least, True)):
        env["files"][name] = made_of(dict(list(whole.items())[-days:]))
        vr._mem.clear()
        assert (vr.view(SUNDAY)[part] is not None) is there


def test_an_older_copy_of_a_file_is_not_taken(env):
    vr.view(SUNDAY)
    older = {d: 11.0 for d in list(env["vix"])[:-1]}
    env["files"]["VIX"] = vix_file(older)
    env["clock"] += 99 * 3600
    got = vr.view(datetime(2026, 12, 28, 21, 0, tzinfo=ET))
    assert got["size"]["day"] == "2026-12-24" and got["size"]["vix"] == round(env["vix"][date(2026, 12, 24)], 6)
    # the same last day with one bad day taken out is a correction, and is taken
    fixed = {d: v for d, v in env["vix"].items() if d != date(2020, 3, 16)}
    env["files"]["VIX"] = vix_file(fixed)
    env["clock"] += 99 * 3600
    vr.view(datetime(2026, 12, 28, 21, 0, tzinfo=ET))
    assert date(2020, 3, 16) not in vr._mem["vix"]["closes"]


def test_a_day_that_has_not_come_is_left_out(env):
    """Nor may a wrong date ahead pass for the newest day: the file would not be asked for again until then."""
    whole = {d: v for d, v in env["vix"].items() if d.year >= 2022}
    env["files"]["VIX1D"] = vix_file({**whole, date(2027, 6, 1): 99.0})
    assert vr.view(SUNDAY)["range"]["day"] == "2026-12-24"
    env["files"]["VIX1D"] = vix_file({**whole, date(2026, 12, 28): 20.0})
    env["clock"] += 40 * 3600
    assert vr.view(datetime(2026, 12, 28, 17, 31, tzinfo=ET))["range"]["day"] == "2026-12-28"


def test_a_holiday_on_which_only_options_trade(env):
    """Cboe has the VIX of such a day (never yet the one-day VIX), and there is no S&P close to wait for."""
    holiday = date(2026, 12, 25)
    for name in ("VIX", "VIX1D"):
        env["files"][name] = vix_file({**{d: v for d, v in env["vix"].items() if name == "VIX" or d.year >= 2022}, holiday: 12.0})
    before = env["vix"][date(2026, 12, 24)]
    got = vr.view(datetime(2026, 12, 25, 18, 0, tzinfo=ET))
    assert (got["range"]["day"], got["range"]["for_day"], got["range"]["vix1d"], got["size"]["day"], got["size"]["vix"]) == (
        "2026-12-24", "2026-12-28", round(before, 6), "2026-12-24", round(before, 6))
    assert got["range"]["close"] is not None and got["size"]["behind"] is False
    stock_env(env)
    assert vr.stock_view("CLSK", SUNDAY)["zone"] == vr.zone_of(before) != vr.zone_of(12.0)
    assert vr._to_a_session({}, SUNDAY) == {} == vr._to_a_session({holiday: 40.0, date(2026, 12, 26): 41.0}, SUNDAY)


def test_a_figure_of_noon_is_not_taken_for_the_close(env):
    monday = date(2026, 12, 28)
    env["files"]["VIX"] = vix_file({**env["vix"], monday: 39.0})
    noon = vr.view(datetime(2026, 12, 28, 12, 0, tzinfo=ET))["size"]
    assert (noon["day"], noon["behind"]) == ("2026-12-24", False)
    env["files"]["VIX"] = vix_file({**env["vix"], monday: 20.0})
    env["clock"] += 4 * 3600
    evening = vr.view(datetime(2026, 12, 28, 16, 0, tzinfo=ET))["size"]                     # asked for again, though it had a Monday
    assert (evening["day"], evening["vix"], evening["behind"]) == ("2026-12-28", 20.0, False)


def test_after_the_close_the_figures_are_said_to_be_the_day_befores(env, calendar):
    """From the close until Cboe's evening files the VIX shown is the evening before's."""
    stock_env(env)
    for minute, behind in ((datetime(2026, 12, 28, 15, 59, tzinfo=ET), False), (datetime(2026, 12, 28, 16, 0, tzinfo=ET), True)):
        got = vr.view(minute)
        assert (got["size"]["behind"], got["range"]["over"], vr.stock_view("CLSK", minute)["vix_day"]) == (behind, behind, "2026-12-24")
    calendar["known"] = False                               # whether the 28th was a session is a guess then
    assert vr.view(datetime(2026, 12, 28, 16, 0, tzinfo=ET))["size"]["behind"] is False


@pytest.mark.parametrize("missing,size,rng", [("VIX", False, True), ("VIX1D", True, False), ("SPX", False, False)])
def test_one_file_missing(env, missing, size, rng):
    env["files"][missing] = FeedError("HTTP 404")
    got = vr.view(SUNDAY)
    assert (got["ok"], got["size"] is not None, got["range"] is not None) == (False, size, rng)
    assert got["note"] == "Cboe's figures could not be read just now."


def test_nothing_raises(env):
    env["spy"] = RuntimeError("no broker")
    got = vr.view(SUNDAY)
    assert got["ok"] and got["range"]["spy"] is None
    env["files"] = {n: ValueError("anything") for n in env["files"]}
    vr._mem.clear()
    assert vr.view(SUNDAY) == {"ok": False, "size": None, "range": None, "note": "Cboe's figures could not be read just now."}


@pytest.mark.parametrize("broken,left", [("size_card", "range"), ("range_card", "size")])
def test_a_card_that_cannot_be_built_does_not_take_the_other(env, monkeypatch, broken, left):
    def fail(*a):
        raise ValueError("anything")
    monkeypatch.setattr(vr, broken, fail)
    got = vr.view(SUNDAY)
    assert (got["ok"], got["note"]) == (False, "Cboe's figures could not be read just now.")
    assert [part for part in ("size", "range") if got[part]] == [left]


def test_a_slow_source_does_not_hold_the_others(env):
    vr.view(SUNDAY)
    began, go = threading.Event(), threading.Event()

    def slow():
        began.set()
        go.wait(5)
    env["while_reading"] = slow
    env["clock"] += 99 * 3600
    evening = datetime(2026, 12, 28, 21, 0, tzinfo=ET)
    worker = threading.Thread(target=vr.view, args=(evening,))
    worker.start()
    try:
        assert began.wait(5)
        env["while_reading"] = None
        asked = len(env["asked"])
        assert vr.view(evening)["ok"] is True and len(env["asked"]) == asked
    finally:
        go.set()
        worker.join(5)
    assert not worker.is_alive()


def test_the_first_two_callers_read_once(env):
    """Nothing is there yet: the second waits for the first one's reading and reads nothing itself."""
    began, go, got = threading.Event(), threading.Event(), {}

    def slow():
        began.set()
        go.wait(5)
    env["while_reading"] = slow
    first = threading.Thread(target=lambda: got.update(first=vr.view(SUNDAY)))
    second = threading.Thread(target=lambda: got.update(second=vr.view(SUNDAY)))
    first.start()
    try:
        assert began.wait(5)
        second.start()
        second.join(0.2)
        assert second.is_alive()                                    # not answered with nothing
    finally:
        go.set()
        first.join(5), second.join(5)
    assert got["first"] == got["second"] and got["first"]["ok"] is True
    assert env["asked"] == ["VIX", "VIX1D", "SPX"]


def test_while_one_file_is_missing_the_second_caller_waits_for_it(env):
    env["files"]["SPX"], whole = FeedError("HTTP 503"), env["files"]["SPX"]
    assert vr.view(SUNDAY)["ok"] is False                           # the other two are there
    env["files"]["SPX"] = whole
    env["clock"] += 60
    began, go, got = threading.Event(), threading.Event(), {}

    def slow():
        began.set()
        go.wait(5)
    env["while_reading"] = slow
    first = threading.Thread(target=lambda: got.update(first=vr.view(SUNDAY)))
    second = threading.Thread(target=lambda: got.update(second=vr.view(SUNDAY)))
    first.start()
    try:
        assert began.wait(5)
        second.start()
        second.join(0.2)
        assert second.is_alive()
    finally:
        go.set()
        first.join(5), second.join(5)
    assert got["first"]["ok"] is got["second"]["ok"] is True


def test_while_the_calendar_hangs_the_others_have_the_cards(env, monkeypatch):
    """The first caller after a start waits for the exchange's calendar, and must not hold the files meanwhile."""
    from src.data import sessions
    monkeypatch.setattr(public_feeds, "WAIT_SECONDS", 0.05)
    known, began, go, got = sessions.close_of, threading.Event(), threading.Event(), []

    def close_of(day):
        if threading.current_thread() is first:
            began.set()
            go.wait(20)
        return known(day)
    monkeypatch.setattr(sessions, "close_of", close_of)
    first = threading.Thread(target=lambda: got.append(vr.view(SUNDAY)))
    second = threading.Thread(target=lambda: got.append(vr.view(SUNDAY)))
    first.start()
    try:
        assert began.wait(5)
        second.start()
        second.join(10)
        assert len(got) == 1 and got[0]["ok"] is True
    finally:
        go.set()
        first.join(5)
    assert got[1] == got[0] and env["asked"] == ["VIX", "VIX1D", "SPX"]


def test_a_reading_that_dies_does_not_keep_the_lock(env, monkeypatch):
    monkeypatch.setattr(vr, "_read", lambda name, now: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        vr._files(("vix",), SUNDAY)
    assert not vr._lock.locked()


def test_with_nothing_there_the_others_do_not_wait_for_long(env, monkeypatch):
    """Cboe hangs at the first call after a start: whoever else asks is told so soon, or their requests hold every thread."""
    monkeypatch.setattr(public_feeds, "WAIT_SECONDS", 0.05)
    began, go = threading.Event(), threading.Event()

    def hang():
        began.set()
        go.wait(20)
    env["while_reading"] = hang
    reader = threading.Thread(target=vr.view, args=(SUNDAY,))
    reader.start()
    try:
        assert began.wait(5)
        got = []
        other = threading.Thread(target=lambda: got.extend([vr.view(SUNDAY), vr.stock_view("CLSK", SUNDAY)]))
        other.start()
        other.join(10)
        assert not other.is_alive() and [x["note"] for x in got] == ["Cboe's figures could not be read just now."] * 2 and env["asked"] == ["VIX"]
    finally:
        go.set()
        reader.join(5)


# ---- the stock's own card, and the addresses

def stock_env(env, n=700):
    levels, moves = follows(3200)
    days = ending(date(2026, 12, 24), n + 1)
    env["spy"] = walk(days, moves[-n:])
    return env


def test_a_stocks_card(env):
    stock_env(env)
    got = vr.stock_view(" clsk ", SUNDAY)
    assert (got["symbol"], got["ok"], got["note"], got["vix_word"], got["day"]) == ("CLSK", True, None, "a lot", "2026-12-24")
    assert env["bars"] == {"CLSK": 1830} and env["asked"] == ["VIX"]                      # five years: with one there are too few days to say anything
    last = date(2026, 12, 24)
    for level, zone in ((35.0, 4), (12.0, 0)):                                            # the last evening's zone, and no other one's
        env["files"]["VIX"] = vix_file({**env["vix"], date(2026, 12, 23): 22.0, last: level})
        vr._mem.clear()
        got = vr.stock_view("CLSK", SUNDAY)
        assert (got["zone"], got["vix_day"]) == (zone, "2026-12-24")


def test_a_session_under_way_is_not_a_day(env):
    stock_env(env)
    env["spy"][date(2026, 12, 28)] = env["spy"][date(2026, 12, 24)] * 2
    noon = vr.stock_view("CLSK", datetime(2026, 12, 28, 12, 0, tzinfo=ET))
    done = vr.stock_view("CLSK", datetime(2026, 12, 28, 16, 31, tzinfo=ET))
    assert (noon["day"], done["day"]) == ("2026-12-24", "2026-12-28")
    assert done["vix_day"] == "2026-12-24"                                                # the evening's file is not out yet


@pytest.mark.parametrize("symbol", ["", "  ", "CLSK;", "TOOLONG", "BTC/USD", "^VIX", "1234", "A.BC", "../x", None,
                                    "SHEL.L", "SONY.T", "GCUSD"])                          # London, Tokyo, gold: read elsewhere, on other calendars
def test_not_a_ticker(env, symbol):
    got = vr.stock_view(symbol, SUNDAY)
    assert got["ok"] is False and got["note"] == "That does not look like a US ticker." and env["bars"] == {} and env["asked"] == []


def test_a_stock_that_cannot_be_read(env):
    env["spy"] = {}
    assert vr.stock_view("BRK.B", SUNDAY) == {"symbol": "BRK.B", "ok": False, "note": "No daily prices for BRK.B."}
    for last, ended in ((date(2025, 1, 17), True), (date(2026, 12, 18), True), (date(2026, 12, 21), False)):         # it was renamed, or trades no more
        env["spy"] = walk(ending(last, 700), [1.0, -2.0, 3.0] * 233)
        got = vr.stock_view("OLD", SUNDAY)
        assert got["ok"] is not ended and (got["note"] == f"The prices of OLD end on {last:%b} {last.day}, {last.year}.") is ended
    env["spy"] = walk(ending(date(2026, 12, 24), 60), [1.0] * 59)
    assert vr.stock_view("NEWCO", SUNDAY)["note"] == "Too little history for NEWCO: only 39 sessions to go by, 250 are needed."
    env["spy"] = RuntimeError("timeout")
    assert vr.stock_view("CLSK", SUNDAY)["note"] == "The prices of CLSK could not be read just now."
    env["files"]["VIX"] = FeedError("HTTP 503")
    vr._mem.clear()
    assert vr.stock_view("CLSK", SUNDAY)["note"] == "Cboe's figures could not be read just now."


@pytest.fixture
def web(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from src.api import routes
    monkeypatch.setattr(routes, "_scan_cache", {})
    st = {"asked": [], "ok": True, "clock": 5000.0}
    monkeypatch.setattr(routes.time, "time", lambda: st["clock"])
    monkeypatch.setattr(vr, "view", lambda: st["asked"].append("view") or {"ok": st["ok"], "n": len(st["asked"])})
    monkeypatch.setattr(vr, "stock_view", lambda s: st["asked"].append(s) or {"ok": st["ok"], "symbol": s, "n": len(st["asked"])})
    app = FastAPI()
    app.include_router(routes.router)
    st["get"] = lambda path: TestClient(app).get(path)
    return st


@pytest.mark.parametrize("path,name,keep", [("/market/vix", "view", 300), ("/market/vix/clsk", "CLSK", 1800)])
def test_an_answer_is_kept(web, path, name, keep):
    first = web["get"](path).json()
    web["clock"] += keep - 1
    assert web["get"](path).json() == first and web["asked"] == [name]
    web["clock"] += 1
    assert web["get"](path).json()["n"] == 2
    web["ok"] = False                                   # one that failed is asked for again after a minute and a half
    web["clock"] += keep
    assert web["get"](path).json()["ok"] is False
    web["clock"] += 89
    web["get"](path)
    assert len(web["asked"]) == 3
    web["clock"] += 2
    web["get"](path)
    assert len(web["asked"]) == 4


def test_what_is_no_ticker_is_not_kept(web):
    from src.api import routes
    for path in ("/market/vix/CLSK;", "/market/vix/ABCDEFGH", "/market/vix/SHEL.L", "/market/vix/gcusd"):
        assert web["get"](path).status_code == 200
    assert routes._scan_cache == {}
    web["get"]("/market/vix/CLSK"), web["get"]("/market/vix/%20clsk%20")
    assert list(routes._scan_cache) == ["market_vix_CLSK"]


def test_the_real_app_has_both(env):
    from fastapi.testclient import TestClient

    from src.api import routes
    from src.main import app
    routes._scan_cache.pop("market_vix", None)
    client = TestClient(app)
    got = client.get("/market/vix").json()
    assert set(got) == {"ok", "size", "range", "note"} and got["ok"] is True
    assert client.get("/market/vix/x-1").json()["note"] == "That does not look like a US ticker."
    routes._scan_cache.pop("market_vix", None)
