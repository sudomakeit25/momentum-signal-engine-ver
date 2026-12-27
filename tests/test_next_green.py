"""The chances behind the Next Green Day page (src/scanner/next_green.py).
Made-up prices only, no network."""

import math
import random

import numpy as np
import pandas as pd
import pytest

from src.scanner import next_green as ng

UNIT = math.sqrt(math.pi / 2)           # an average move of 1 is a standard deviation of this


def days(moves, start=100.0, gap=0.0, spread=0.0):
    """Daily bars whose closes change by moves[i] % (the first bar is before them all). `gap`: the share of each move
    that comes at the open; `spread`: how far, in %, the high and the low lie outside the open and the close."""
    rows, before = [(start, start, start, start)], start
    for m in moves:
        close = before * (1 + m / 100)
        o = before * (1 + gap * m / 100)
        rows.append((o, max(o, close) * (1 + spread / 100), min(o, close) * (1 - spread / 100), close))
        before = close
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"])


def bell(n, sd, seed=1):
    draw = random.Random(seed)
    return [draw.gauss(0, sd) for _ in range(n)]


def average(x, half):
    """The average of x whose weights halve every `half` days back, written out."""
    w = 0.5 ** (np.arange(len(x))[::-1] / half)
    return (w * x).sum() / w.sum()


NORMAL = ng.pool([np.array(bell(ng.WINDOW, 1.0, s)) for s in range(20)])


# ---- what counts

@pytest.mark.parametrize("move,what", [
    (0.0, set()), (0.01, {"green"}), (-0.01, set()), (4.99, {"green"}), (5.0, {"green", "up5"}), (9.99, {"green", "up5"}),
    (10.0, {"green", "up5", "up10"}), (-4.99, set()), (-5.0, {"down5"}), (-10.0, {"down5", "down10"}), (1e-12, set()),
])
def test_which_days_a_change_makes(move, what):
    assert {e for e in ng.EVENTS if ng.happened(e, move)} == what


def test_a_5_percent_day_worked_out_from_prices_counts():
    """1.05 is no exact number for a computer: 2.10 after 2.00 comes out a hair under 5%."""
    assert ng.happened("up5", (2.10 / 2.00 - 1) * 100) and ng.happened("up10", (1.1 * 3 / 3 - 1) * 100)
    assert ng.happened("down5", (0.95 * 7 / 7 - 1) * 100) and ng.happened("down10", (0.9 * 3 / 3 - 1) * 100)


def test_many_days_at_once():
    assert ng.happened("up5", np.array([5.0, 4.0, -5.0, np.nan])).tolist() == [True, False, False, False]


# ---- the size of the days

def test_steady_days_have_their_own_size():
    """Up 2% and down 2% by turns, all of it between the open and the close."""
    size = ng.day_size(days([2, -2] * 300))
    assert size[-1] == pytest.approx(UNIT * 0.02, rel=0.02)
    assert np.isnan(size[:20]).all() and np.isfinite(size[20:]).all()                       # too few days to tell


def test_the_order_of_the_days_counts():
    calm, wild = [1, -1] * 200, [6, -6] * 40
    rising, falling = ng.day_size(days(calm + wild))[-1], ng.day_size(days(wild + calm))[-1]
    assert rising > 3 * falling
    assert ng.day_size(days((calm + wild)[::-1]))[-1] == pytest.approx(falling, rel=0.05)


def test_a_day_is_known_at_its_own_close_and_not_before():
    moves = [2, -2] * 200
    a, b = ng.day_size(days(moves)), ng.day_size(days(moves[:-1] + [30]))
    assert a[:-1].tolist()[20:] == b[:-1].tolist()[20:] and b[-1] > 1.3 * a[-1]


def test_the_price_level_does_not_count():
    moves = bell(400, 3)
    assert ng.day_size(days(moves, start=2.5))[-1] == pytest.approx(ng.day_size(days(moves, start=950.0))[-1])


def test_wide_ranges_make_the_days_larger_though_the_closes_do_not_move_more():
    moves = [1, -1] * 200
    narrow = days(moves)
    wide = narrow.copy()
    wide.loc[wide.index[-5:], "high"] *= 1.06
    wide.loc[wide.index[-5:], "low"] *= 0.94
    assert ng.day_size(wide)[-1] > 1.5 * ng.day_size(narrow)[-1]


def test_a_missing_open_and_a_range_that_leaves_out_the_close():
    good = days(bell(300, 3), gap=0.0)
    bad = good.copy()
    bad.loc[bad.index[-3:], "open"] = np.nan
    assert ng.day_size(bad).tolist()[-1] == pytest.approx(ng.day_size(good)[-1])             # it opened where it had closed
    bad = good.copy()
    bad["high"], bad["low"] = bad["close"] * 0.5, bad["close"] * 2.0
    assert ng.day_size(bad)[-1] == pytest.approx(ng.day_size(good)[-1])


def test_a_stock_that_does_not_move_has_the_smallest_size_and_not_none():
    assert ng.day_size(days([0.0] * 300))[-1] == pytest.approx(UNIT * ng.SMALLEST)


def test_the_parts_the_size_is_made_of():
    """Written out by hand for days without ranges or gaps: half the long average, a quarter the short one and a quarter
    the short average of the days' own sizes, put to the scale of the moves."""
    moves = bell(400, 3)
    d = days(moves, gap=1.0)                                    # all of the day's move at the open: its size is the move
    a = np.abs(np.log(1 + np.array(moves) / 100))
    want = 0.25 * average(a, 10) + 0.25 * average(a, 3) + 0.5 * average(a, 160)
    assert ng.day_size(d)[-1] == pytest.approx(UNIT * want, rel=1e-9)


def test_a_days_own_size_from_its_gap_its_range_and_its_way():
    """Ranges that differ from day to day, one day at a time: the gap and half the range, squared, less what the way from the
    open to the close explains of it."""
    moves, draw = bell(400, 3), random.Random(4).random
    d = days(moves, gap=0.3)
    d["high"] *= [1 + 0.05 * draw() for _ in d.index]
    d["low"] *= [1 - 0.05 * draw() for _ in d.index]
    rows, own = d.to_numpy().tolist(), []
    for (_, _, _, before), (o, h, l, c) in zip(rows, rows[1:]):
        gap, wide, way = math.log(o / before), math.log(h / l), math.log(c / o)
        own.append(math.sqrt(max(gap ** 2 + wide ** 2 / 2 - (2 * math.log(2) - 1) * way ** 2, 0)))
    a = np.abs(np.log(1 + np.array(moves) / 100))
    want = 0.25 * average(a, 10) + 0.25 * average(np.array(own), 3) * average(a, 160) / average(np.array(own), 160) + 0.5 * average(a, 160)
    assert ng.day_size(d)[-1] == pytest.approx(UNIT * want, rel=1e-9)


# ---- the sessions in units of their size

def test_a_day_is_measured_by_the_size_known_the_evening_before():
    d = days(bell(300, 3), gap=0.4, spread=0.5)
    p, size = ng.past(d), ng.day_size(d)
    c, o = d["close"].to_numpy(), d["open"].to_numpy()
    assert p["move"][-1] == pytest.approx((c[-1] / c[-2] - 1) * 100)
    assert p["day"][-1] == pytest.approx(math.log(c[-1] / c[-2]) / size[-2])
    gap = math.log(o[-1] / c[-2])
    assert p["rest"][-1] == pytest.approx(math.log(c[-1] / o[-1]) / (size[-2] * math.sqrt(1 + 0.5 * min(abs(gap) / size[-2], 4) ** 2)))
    assert np.isnan(p["day"][:21]).all()


def test_a_day_without_an_open_has_no_part_after_it():
    d = days(bell(300, 3))
    d.loc[d.index[-1], "open"] = np.nan
    p = ng.past(d)
    assert np.isnan(p["rest"][-1]) and np.isfinite(p["day"][-1])


def test_the_pool_takes_each_stocks_last_sessions_and_keeps_them_in_order():
    a = np.r_[np.full(50, 99.0), np.linspace(-1, 1, ng.WINDOW)]
    got = ng.pool([a, np.array([np.nan, 0.5, np.nan])])
    assert len(got) == ng.POINTS and got == sorted(got) and [got[0], got[-1]] == pytest.approx([-1, 1], abs=1e-3)       # no 99
    assert ng.pool([a[::-1][:ng.WINDOW], np.array([0.5])]) == pytest.approx(ng.pool([a, np.array([0.5])]), abs=1e-3)


# ---- the chances

def test_the_chance_is_the_share_of_the_pool_that_went_that_far():
    x = np.array(bell(ng.WINDOW, 1.0, 7))
    quantiles, own = ng.pool([x]), dict.fromkeys(ng.EVENTS, 0.4)
    got = ng.next_session(0.04, own, quantiles)
    assert got["green"] == 0.4                                  # its own share: nothing tells the evening before
    for e, line in (("up5", math.log(1.05)), ("up10", math.log(1.10))):
        assert got[e] == pytest.approx((x >= line / 0.04).mean(), abs=0.004)
    for e, line in (("down5", math.log(0.95)), ("down10", math.log(0.90))):
        assert got[e] == pytest.approx((x <= line / 0.04).mean(), abs=0.004)


def test_rare_days_are_as_rare_as_in_the_pool():
    """A pool with a few enormous days: what a calm stock is told of +10% is the share that went that far, and no line drawn to the largest."""
    draw = random.Random(5).gauss
    x = np.array([draw(0, 1) / math.sqrt(sum(draw(0, 1) ** 2 for _ in range(4)) / 4) for _ in range(33000)])
    quantiles, own = ng.pool([x[i::22] for i in range(22)]), dict.fromkeys(ng.EVENTS, 0.4)
    assert x.max() > 15 and x.min() < -15
    for share in (0.02, 0.003, 0.001, 0.0003):
        for e, line in (("up10", np.quantile(x, 1 - share)), ("down10", np.quantile(x, share))):
            assert ng.next_session(math.log(1 + ng.EVENTS[e] / 100) / line, own, quantiles)[e] == pytest.approx(share, rel=0.1), (e, share)


def test_a_wilder_stock_has_more_large_days_both_ways():
    calm, wild = (ng.next_session(s, dict.fromkeys(ng.EVENTS, 0.5), NORMAL) for s in (0.02, 0.06))
    for e in ("up5", "up10", "down5", "down10"):
        assert wild[e] > 3 * calm[e]
    assert calm["up5"] > calm["up10"] and wild["down5"] > wild["down10"]


def test_the_session_after_the_results_has_a_jump_of_its_own():
    own = dict.fromkeys(ng.EVENTS, 0.5)
    for size in (0.02, 0.06):
        with_, plain = (ng.next_session(size, own, NORMAL, r) for r in (True, False))
        assert with_ == ng.next_session(math.sqrt(size ** 2 + 0.07 ** 2), own, NORMAL)
        assert with_["up5"] > plain["up5"] and with_["down10"] > plain["down10"] and with_["green"] == 0.5


def test_no_chance_is_none_or_certain():
    tiny = ng.next_session(0.002, dict.fromkeys(ng.EVENTS, 0.5), NORMAL)
    assert tiny["up10"] == tiny["down10"] == ng.LEAST
    assert ng.this_morning(0.02, math.log(1.35), NORMAL)["up5"] == 1 - ng.LEAST


def test_before_the_open_the_price_counts():
    flat, up, down = (ng.this_morning(0.05, g, NORMAL) for g in (0.0, 0.03, -0.03))
    assert flat["green"] == pytest.approx(0.5, abs=0.02)
    assert up["green"] > 0.7 > 0.3 > down["green"]
    assert up["up5"] > flat["up5"] > down["up5"] and up["down5"] < flat["down5"] < down["down5"]
    assert ng.this_morning(0.05, math.log(1.05), NORMAL)["up5"] == pytest.approx(0.5, abs=0.02)       # it is there already


def test_the_price_before_the_open_by_hand():
    size, gap = 0.04, 0.02
    wide = size * math.sqrt(1 + 0.5 * (gap / size) ** 2)
    x = np.array(bell(ng.WINDOW, 1.0, 9))
    got = ng.this_morning(size, gap, ng.pool([x]))
    assert got["green"] == pytest.approx((x >= (0 - gap) / wide).mean(), abs=0.004)
    assert got["up10"] == pytest.approx((x >= (math.log(1.10) - gap) / wide).mean(), abs=0.004)


def test_after_a_large_gap_the_day_is_wider_up_to_a_point():
    assert ng.rest_size(0.04, 0.0) == 0.04 and ng.rest_size(0.04, 0.08) == ng.rest_size(0.04, -0.08) == pytest.approx(0.04 * math.sqrt(3))
    assert ng.rest_size(0.04, 0.16) == ng.rest_size(0.04, 0.9) == pytest.approx(0.04 * 3)


def test_the_usual_share_is_of_the_last_sessions():
    moves = np.array([20.0] * 100 + [1.0, -1.0, 6.0, -11.0] * 400)[-ng.WINDOW - 50:]
    got, n = ng.usual(moves), ng.WINDOW
    last = moves[-n:]
    assert got == {"green": ((last > 0).sum() + 0.5) / (n + 1), "up5": ((last >= 5).sum() + 0.5) / (n + 1), "up10": 0.5 / (n + 1),
                   "down5": ((last <= -5).sum() + 0.5) / (n + 1), "down10": ((last <= -10).sum() + 0.5) / (n + 1)}
    assert ng.usual(np.array([])) == dict.fromkeys(ng.EVENTS, 0.5)
    assert ng.usual(np.array([np.nan, 1.0]))["green"] == 0.75


# ---- by when

def test_the_chance_that_it_has_come_by_a_session():
    assert ng.come_by([0.5, 0.5, 0.5]) == [0.5, 0.75, 0.875]
    assert ng.come_by([0.1, 0.9]) == pytest.approx([0.1, 0.91]) and ng.come_by([0.9, 0.1]) == pytest.approx([0.9, 0.91])
    assert ng.come_by([]) == []


def test_the_first_session_by_which_it_is_likely():
    assert ng.first_by([0.2, 0.36, 0.49, 0.59]) == 4 and ng.first_by([0.5]) == 1
    assert ng.first_by([0.2, 0.3]) is None and ng.first_by([]) is None
    assert ng.first_by([0.2, 0.36, 0.79, 0.81], 0.8) == 4


# ---- whom it is kept for

def test_the_stocks():
    assert ng.TRACKED[0] == "CLSK" and len(ng.TRACKED) == len(set(ng.TRACKED)) == 22
    # listed (BTDR, GLXY in New York), merged into a listed company of another business (CIFR, WULF), back from bankruptcy (CORZ),
    # turned into another business (SBET, BMNR)
    assert ng.FIRST_DAY == {"BTDR": "2023-04-17", "CIFR": "2021-08-30", "WULF": "2021-12-14", "CORZ": "2024-01-24", "GLXY": "2025-05-16",
                            "SBET": "2025-05-28", "BMNR": "2025-06-05"}
    assert set(ng.EARLY) == {"HUT", "CIFR", "WULF", "CORZ", "BTDR", "BTBT", "GLXY", "SBET"}
    assert set(ng.FIRST_DAY) | set(ng.EARLY) <= set(ng.TRACKED)
