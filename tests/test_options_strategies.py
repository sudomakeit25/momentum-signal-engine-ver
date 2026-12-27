"""The Options Builder's arithmetic: the strikes, the estimated premiums, the
most a strategy can make and lose, and where it breaks even."""

import math

import pytest

from src.trading.options_strategies import STRATEGIES, OptionLeg, _limits, _pnl, _premium, build_strategy

PRICES = [0.01, 0.37, 1, 2, 5.26, 12, 24.99, 25, 99.99, 100, 680.84, 5000, 1e7]


def built(key, price, days=45, volatility=40):
    r = build_strategy(key, price, days, volatility)
    return r, [(leg["side"], leg["type"], leg["strike"], leg["premium"]) for leg in r["legs"]]


# ------------------------------------------------------------------- strikes

def test_an_iron_condor_on_qqq():
    """It said 675.25 and 686.41 where its own premiums gave 674.12 and 687.56."""
    r, legs = built("iron_condor", 680.84, volatility=24)
    assert [leg[:3] for leg in legs] == [("buy", "put", 580), ("sell", "put", 645), ("sell", "call", 715), ("buy", "call", 785)]
    credit = round((legs[1][3] + legs[2][3] - legs[0][3] - legs[3][3]) * 100, 2)
    assert (r["net_premium"], r["max_profit"], r["max_loss"]) == (credit, credit, round(credit - 7000, 2)) == (1727, 1727, -5273)
    assert r["breakevens"] == [627.73, 732.27] == [round(645 - credit / 100, 2), round(715 + credit / 100, 2)]


def test_an_iron_condor_on_a_cheap_stock_has_no_strike_below_zero():
    assert [leg[2] for leg in built("iron_condor", 5.26)[1]] == [4.5, 5, 5.5, 6]


@pytest.mark.parametrize("price", PRICES)
@pytest.mark.parametrize("key", STRATEGIES)
def test_strikes_lie_near_their_distance_from_the_price_and_never_meet(key, price):
    legs = built(key, price)[1]
    at = {leg["strike_offset"]: strike for leg, (_, _, strike, _) in zip(STRATEGIES[key]["legs"], legs)}
    strikes = [at[offset] for offset in sorted(at)]
    assert strikes[0] > 0 and strikes == sorted(set(strikes))
    assert all(abs(strike - price * (1 + offset / 100)) <= price * 0.025 * (1 + 1e-6) for offset, strike in at.items())


def test_the_legs_of_every_strategy():
    c, p = "call", "put"
    assert {key: ([leg[:3] for leg in built(key, 100)[1]], built(key, 100)[0]["shares"]) for key in STRATEGIES} == {
        "long_call": ([("buy", c, 100)], 0),
        "long_put": ([("buy", p, 100)], 0),
        "covered_call": ([("sell", c, 105)], 100),
        "protective_put": ([("buy", p, 95)], 100),
        "bull_call_spread": ([("buy", c, 100), ("sell", c, 110)], 0),
        "bear_put_spread": ([("buy", p, 100), ("sell", p, 90)], 0),
        "straddle": ([("buy", c, 100), ("buy", p, 100)], 0),
        "strangle": ([("buy", c, 105), ("buy", p, 95)], 0),
        "iron_condor": ([("buy", p, 85), ("sell", p, 95), ("sell", c, 105), ("buy", c, 115)], 0),
    }


def test_strikes_stand_on_round_steps():
    assert [built("long_call", p)[1][0][2] for p in (5.13, 5.12, 43.2, 51.2, 51.3, 683, 12_346)] == [5.25, 5, 43, 50, 52.5, 685, 12_345]


# ------------------------------------------------------------------ premiums

def by_sum(price, strike, days, volatility):
    """What a call is worth: the average of what it pays, over the moves of a stock that drifts nowhere."""
    move = volatility / 100 * math.sqrt(days / 365)
    steps = [(-10 + i / 500, 1 / 500) for i in range(10_000)]
    return sum(max(price * math.exp(move * z - move**2 / 2) - strike, 0) * math.exp(-z * z / 2) / math.sqrt(2 * math.pi) * dz for z, dz in steps)


@pytest.mark.parametrize("price,strike,days,volatility", [(100, 100, 365, 20), (100, 110, 182, 30), (680.84, 645, 45, 24), (5.26, 6, 45, 100), (50, 20, 700, 60)])
def test_a_premium_is_what_the_option_pays_on_average(price, strike, days, volatility):
    call, put = [_premium(price, strike, kind, days, volatility) for kind in ("call", "put")]
    assert call == pytest.approx(by_sum(price, strike, days, volatility), abs=0.006)
    assert call - put == pytest.approx(price - strike, abs=0.011)


def test_a_year_at_the_money():
    assert _premium(100, 100, "call", 365, 20) == 7.97      # the textbook's 0.4 x price x move, nearly


def test_more_time_more_movement_and_a_nearer_strike_cost_more():
    def call(strike=105, days=45, volatility=40):
        return _premium(100, strike, "call", days, volatility)
    assert call(days=20) < call() < call(days=90) and call(volatility=20) < call() < call(volatility=80)
    assert call(120) < call(110) < call() < call(100) < call(90)
    assert _premium(100, 90, "put", 45, 40) < _premium(100, 95, "put", 45, 40)


def test_a_premium_is_at_least_a_cent_and_at_least_what_it_would_pay_now():
    assert _premium(100, 200, "call", 1, 1) == _premium(100, 50, "put", 1, 1) == 0.01
    assert _premium(100, 50, "call", 1, 1) == 50 and _premium(100, 200, "put", 1, 1) == 100


# ------------------------------------------------- the most, the least, break-even

def test_each_strategy_by_hand():
    def one(key):
        r, legs = built(key, 100)
        return (r["max_profit"], r["max_loss"], r["breakevens"]), [leg[2:] for leg in legs]
    r, [(k, p)] = one("long_call")
    assert r == (None, round(-p * 100, 2), [round(k + p, 2)])
    r, [(k, p)] = one("long_put")
    assert r == (round((k - p) * 100, 2), round(-p * 100, 2), [round(k - p, 2)])
    r, [(k, p)] = one("covered_call")
    assert r == (round((k - 100 + p) * 100, 2), round((p - 100) * 100, 2), [round(100 - p, 2)])
    r, [(k, p)] = one("protective_put")
    assert r == (None, round((k - 100 - p) * 100, 2), [round(100 + p, 2)])
    r, [(k1, p1), (k2, p2)] = one("bull_call_spread")
    assert r == (round((k2 - k1 - p1 + p2) * 100, 2), round((p2 - p1) * 100, 2), [round(k1 + p1 - p2, 2)])
    r, [(k1, p1), (k2, p2)] = one("bear_put_spread")
    assert r == (round((k1 - k2 - p1 + p2) * 100, 2), round((p2 - p1) * 100, 2), [round(k1 - p1 + p2, 2)])
    r, [(k, p1), (_, p2)] = one("straddle")
    assert r == (None, round(-(p1 + p2) * 100, 2), [round(k - p1 - p2, 2), round(k + p1 + p2, 2)])
    r, [(k1, p1), (k2, p2)] = one("strangle")
    assert r == (None, round(-(p1 + p2) * 100, 2), [round(k2 - p1 - p2, 2), round(k1 + p1 + p2, 2)])


@pytest.mark.parametrize("price,days,volatility", [(680.84, 45, 24), (5.26, 45, 100), (2.17, 45, 96), (100, 1, 500), (31.7, 700, 1), (12, 1100, 500)])
@pytest.mark.parametrize("key", STRATEGIES)
def test_no_price_of_the_stock_gives_more_or_less(key, price, days, volatility):
    r, legs = built(key, price, days, volatility)
    legs, shares = [OptionLeg(kind, strike, premium, side) for side, kind, strike, premium in legs], r["shares"]
    step = price / 200
    results = [round(_pnl(i * step, legs, shares, price), 6) for i in range(4_001)]
    most, least = r["max_profit"], r["max_loss"]
    dollar = step * 100                                      # what lies between two prices looked at
    if most is None:
        assert results[-1] > results[-2] > 5 * price
    else:
        assert most + 0.01 >= max(results) >= most - dollar
    assert least is not None and least - 0.01 <= min(results) <= least + dollar
    turns = [i * step for i in range(1, 4_000) if (results[i] < 0) != (results[i + 1] < 0)]
    assert all(any(x - 0.01 <= even <= x + step + 0.01 for even in r["breakevens"]) for x in turns)
    assert all(abs(_pnl(x, legs, shares, price)) <= 0.51 and x > 0 for x in r["breakevens"])     # to the cent, a hundred shares
    assert r["breakevens"] == sorted(r["breakevens"]) and len(r["breakevens"]) <= 2


def test_a_strike_at_which_nothing_is_made_is_a_break_even():
    """In floating point the result there is 0.00000000000003, not nothing."""
    r, legs = built("iron_condor", 14.44, 30, 150)
    assert [leg[2] for leg in legs][:2] == [12.5, 13.5] and r["breakevens"] == [12.5, 16]


def test_a_loss_without_a_limit_and_a_result_of_nothing():
    assert _limits([OptionLeg("call", 10, 1, "sell")], 0, 10) == (100, None, [11])
    even = [OptionLeg("put", 8, 0.01, "buy"), OptionLeg("put", 9, 0.01, "sell"), OptionLeg("call", 11, 0.01, "sell"), OptionLeg("call", 12, 0.01, "buy")]
    assert _limits(even, 0, 10) == (0, -100, [9, 11])        # nothing made between the two, whichever way they are listed
    assert _limits(even[::-1], 0, 10) == (0, -100, [9, 11])


def test_what_is_drawn_is_what_it_makes():
    r, [(_, _, strike, premium)] = built("long_call", 100)
    prices = [d["price"] for d in r["pnl_data"]]
    assert prices == sorted(prices) and (prices[0], prices[-1]) == (80, round((strike + premium) * 1.2, 4)) and len(prices) >= 51
    assert all(d["pnl"] == pytest.approx((max(d["price"] - strike, 0) - premium) * 100, abs=0.01) for d in r["pnl_data"])


@pytest.mark.parametrize("price,days,volatility", [(680.84, 45, 24), (5.26, 45, 100), (0.37, 365, 90), (12, 1100, 500), (123.4567, 45, 40)])
@pytest.mark.parametrize("key", STRATEGIES)
def test_the_drawing_has_every_corner_and_every_zero(key, price, days, volatility):
    r, legs = built(key, price, days, volatility)
    at = {d["price"]: d["pnl"] for d in r["pnl_data"]}
    assert len(at) == len(r["pnl_data"]) and {round(leg[2], 4) for leg in legs} <= set(at) and min(at) < price < max(at)
    assert at[round(price, 4)] == round(_pnl(price, [OptionLeg(kind, strike, premium, side) for side, kind, strike, premium in legs], r["shares"], price), 2)
    zeros = [x for x, pnl in at.items() if pnl == 0]
    assert r["breakevens"] == [round(even, 2) for even in r["breakevens"]]
    assert all(any(abs(x - even) <= 0.0051 for x in zeros) for even in r["breakevens"]) and max(at) > max(r["breakevens"], default=0)
    signs = [(pnl > 0) - (pnl < 0) for pnl in at.values()]
    assert all(a * b >= 0 for a, b in zip(signs, signs[1:]))      # never from loss to profit without a zero between


def test_an_unknown_strategy():
    assert build_strategy("nonsense", 100) == {"error": "Unknown strategy: nonsense"}
