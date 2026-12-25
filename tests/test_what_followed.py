"""What followed days like the last one (src/scanner/what_followed.py).

The groups, what followed each, the split by the coin's move, and the
walk-forward check that says whether any of it told more than the stock's
plain share of green days. No network.
"""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from src.scanner import what_followed as wf

ET = ZoneInfo("America/New_York")


def days(n, end=date(2026, 12, 18)):
    """The last n weekdays ending at `end`, oldest first."""
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return out[::-1]


def closes_from(moves, start=100.0):
    """Closing prices by date from daily % moves (the first close is `start`)."""
    prices = [start]
    for m in moves:
        prices.append(prices[-1] * (1 + m / 100))
    return dict(zip(days(len(prices)), prices))


def noise(n, seed, size=3.0):
    rng = np.random.default_rng(seed)
    return list(rng.normal(0, size, n))


PLANTED_FALL = -4.0      # % over three sessions. The deepest tenth of these series starts lower than
                         # this (the tests check it), so every session in that group has the planted
                         # rule behind its next day.


def planted(n, seed, after_deep_fall):
    """Daily moves with a rule planted: the day after a three-session fall of
    PLANTED_FALL or more goes `after_deep_fall(i)` percent (i is the
    session's number); every other day is noise. A planted day is never
    followed by another (a planted down day would deepen the fall and plant
    the next one too, and the price would only ever fall). Returns (closes,
    coin prices by date)."""
    rng = np.random.default_rng(seed)
    prices, coin = [100.0, 100.0, 100.0, 100.0], [50000.0] * 4
    was_planted = False
    for i in range(n):
        fell = (prices[-1] / prices[-4] - 1) * 100 <= PLANTED_FALL
        if fell and not was_planted:
            move, was_planted = after_deep_fall(i), True
        else:
            move, was_planted = float(rng.normal(0, 3.5)), False
        prices.append(prices[-1] * (1 + move / 100))
        coin.append(coin[-1] * (1 + float(rng.normal(0, 0.3)) / 100))
    d = days(len(prices))
    return dict(zip(d, prices)), dict(zip(d, coin))


class TestStudyFrame:
    def test_the_change_is_over_three_sessions_and_what_follows_starts_the_next_day(self):
        c = closes_from([10, 10, 10, -50, 100, 0, 0, 0, 0])            # 100 110 121 133.1 66.55 133.1 ...
        f = wf.study_frame(c, {})
        assert list(f.index) == days(10)
        assert np.isnan(f["chg"].iloc[:3]).all()
        assert f["chg"].iloc[3] == pytest.approx(33.1)                   # 133.1 against 100
        assert f["chg"].iloc[4] == pytest.approx((66.55 / 110 - 1) * 100)
        assert f["next1"].iloc[3] == pytest.approx(-50.0) and f["next1"].iloc[4] == pytest.approx(100.0)
        assert np.isnan(f["next1"].iloc[-1])                             # the last session's next day has not happened
        assert f["next5"].iloc[0] == pytest.approx((133.1 / 100 - 1) * 100)
        assert np.isnan(f["next5"].iloc[-5:]).all()

    def test_prices_in_any_order_with_a_repeat_and_bad_rows_give_the_same_frame(self):
        c = closes_from(noise(40, 1))
        clean = wf.study_frame(c, {})
        d = days(41)
        messy = pd.concat([
            pd.Series(c)[::-1],
            pd.Series({d[5]: c[d[5]]}),                                  # the same date twice
        ])
        extra = {date(2020, 1, 1): float("nan"), date(2020, 1, 2): 0.0, date(2020, 1, 3): -4.0}
        got = wf.study_frame(pd.concat([messy, pd.Series(extra)]), {})
        pd.testing.assert_frame_equal(got, clean)

    def test_the_coins_change_is_over_the_same_sessions_and_a_missing_price_is_not_filled(self):
        c = closes_from([1] * 9)
        d = days(10)
        coin = {day: 50000.0 * (1.02 ** i) for i, day in enumerate(d)}
        del coin[d[4]]
        f = wf.study_frame(c, coin)
        assert f["coin"].iloc[3] == pytest.approx((1.02 ** 3 - 1) * 100)
        assert np.isnan(f["coin"].iloc[4])                               # its own price is missing
        assert np.isnan(f["coin"].iloc[7])                               # the price three sessions before it is
        assert f["coin"].iloc[8] == pytest.approx((1.02 ** 3 - 1) * 100)

    @pytest.mark.parametrize("bad", [None, "n/a", 0, -5, float("nan"), float("inf")])
    def test_a_coin_price_that_is_not_a_price_is_unknown(self, bad):
        c = closes_from([1] * 5)
        coin = {day: 50000.0 for day in days(6)}
        coin[days(6)[5]] = bad
        assert np.isnan(wf.study_frame(c, coin)["coin"].iloc[5])

    def test_nothing_in_is_nothing_out(self):
        assert wf.study_frame({}, {}).empty
        assert wf.build({}, {}) == {"ok": False, "retry": False,
                                    "note": f"Not enough history: 0 sessions, and the groups need {wf.MIN_HISTORY}."}


class TestGroups:
    def test_no_cuts_from_too_little_history(self):
        assert wf.cut_points(np.arange(wf.MIN_HISTORY - 1, dtype=float)) is None
        cuts = wf.cut_points(np.arange(wf.MIN_HISTORY, dtype=float))
        assert cuts is not None and list(cuts) == sorted(cuts)

    def test_unknown_changes_are_not_counted_as_history(self):
        values = np.concatenate([np.arange(wf.MIN_HISTORY - 1, dtype=float), [np.nan] * 50])
        assert wf.cut_points(values) is None

    def test_a_change_on_a_cut_belongs_to_the_outer_group(self):
        cuts = (-15.0, -5.0, 5.0, 15.0)
        got = [wf.bucket_of(v, cuts) for v in (-20, -15, -14.99, -5, -4.99, 0, 4.99, 5, 14.99, 15, 30)]
        assert got == ["deep_fall", "deep_fall", "fall", "fall", "middle", "middle", "middle",
                       "rise", "rise", "sharp_rise", "sharp_rise"]
        assert wf.bucket_of(float("nan"), cuts) is None

    def test_the_fast_grouping_agrees_with_the_one_at_a_time(self):
        cuts = (-15.0, -5.0, 5.0, 15.0)
        values = np.array([-20, -15, -7, -5, 0, 5, 9, 15, 40, np.nan])
        codes = wf.bucket_codes(values, cuts)
        assert [wf.BUCKETS[c] if c >= 0 else None for c in codes] == [wf.bucket_of(v, cuts) for v in values]

    @pytest.mark.parametrize("move, label", [(-10, "down"), (-3.0, "down"), (-2.99, "flat"), (0, "flat"),
                                             (2.99, "flat"), (3.0, "up"), (12, "up")])
    def test_the_coin_fell_rose_or_did_neither(self, move, label):
        assert wf.coin_label(move) == label

    @pytest.mark.parametrize("unknown", [None, float("nan"), "x"])
    def test_an_unknown_coin_move_has_no_label(self, unknown):
        assert wf.coin_label(unknown) is None


class TestOutcome:
    def test_too_few_cases_give_a_count_and_no_odds(self):
        out = wf.outcome([1.0] * (wf.MIN_CASES - 1), [1.0] * (wf.MIN_CASES - 1))
        assert out == {"cases": wf.MIN_CASES - 1, "enough": False}

    def test_the_share_the_average_and_the_range(self):
        nxt = [2.0] * 9 + [-1.0] * 6                                     # 15 cases, 9 up
        out = wf.outcome(nxt, [1.0] * 5)
        assert out["cases"] == 15 and out["enough"] is True and out["green_pct"] == 60.0
        assert out["avg_next"] == pytest.approx((18 - 6) / 15, abs=0.01) and out["median_next"] == 2.0
        assert out["green_low"] < 60.0 < out["green_high"] and 30 < out["green_low"] < 40 and 78 < out["green_high"] < 85
        assert out["cases_5"] == 5 and out["avg_5"] is None and out["green_5_pct"] is None    # five is not enough

    def test_a_flat_next_day_is_not_green_and_unknown_ones_are_left_out(self):
        out = wf.outcome([0.0] * 10 + [1.0] * 10 + [float("nan")] * 30, [float("nan")] * 50)
        assert out["cases"] == 20 and out["green_pct"] == 50.0 and out["cases_5"] == 0

    def test_the_longer_result_when_there_are_enough(self):
        out = wf.outcome([1.0] * 20, [4.0] * 12 + [-2.0] * 8)
        assert out["avg_5"] == pytest.approx(1.6) and out["green_5_pct"] == 60.0

    @pytest.mark.parametrize("k, n", [(0, 10), (10, 10), (5, 10), (0, 0), (1, 1)])
    def test_the_range_stays_between_nought_and_a_hundred_and_holds_the_share(self, k, n):
        low, high = wf.wilson(k, n)
        assert 0 <= low <= high <= 100
        if n:
            assert low <= k / n * 100 <= high


class TestTable:
    def test_a_planted_rule_shows_in_its_group_and_nowhere_else(self):
        closes, coin = planted(900, seed=3, after_deep_fall=lambda k: 4.0)
        t = wf.table(wf.study_frame(closes, coin))
        rows = {r["bucket"]: r for r in t["rows"]}
        assert rows["deep_fall"]["enough"] and rows["deep_fall"]["green_pct"] > 85      # nearly all had the rule behind them
        assert t["cuts"]["deep_fall"] < PLANTED_FALL
        assert 35 < rows["middle"]["green_pct"] < 65
        assert t["cuts"]["deep_fall"] < t["cuts"]["fall"] < t["cuts"]["rise"] < t["cuts"]["sharp_rise"]

    def test_every_session_is_in_one_group(self):
        closes, coin = planted(600, seed=5, after_deep_fall=lambda k: 4.0)
        f = wf.study_frame(closes, coin)
        t = wf.table(f)
        assert sum(r["sessions"] for r in t["rows"]) == int(np.isfinite(f["chg"]).sum())
        for r in t["rows"]:
            assert sum(c["sessions"] for c in r["by_coin"]) == r["sessions"]        # the coin is known on every session here
            assert [c["coin"] for c in r["by_coin"]] == ["down", "flat", "up"]

    def test_sessions_with_no_coin_price_are_in_their_group_but_in_no_coin_row(self):
        closes, coin = planted(600, seed=5, after_deep_fall=lambda k: 4.0)
        some = {d: p for i, (d, p) in enumerate(coin.items()) if i >= 300}
        f = wf.study_frame(closes, some)
        t = wf.table(f)
        assert sum(r["sessions"] for r in t["rows"]) == int(np.isfinite(f["chg"]).sum())
        assert sum(c["sessions"] for r in t["rows"] for c in r["by_coin"]) == int(np.isfinite(f["coin"]).sum())

    def test_the_coin_split_separates_two_kinds_of_fall(self):
        """Falls with the coin down are followed by an up day, falls with the coin flat by a down day."""
        rng = np.random.default_rng(11)
        prices, coin, kinds = [100.0] * 4, [50000.0] * 4, 0
        for _ in range(1200):
            fell = (prices[-1] / prices[-4] - 1) * 100 <= PLANTED_FALL
            if fell:
                coin_fell = (coin[-1] / coin[-4] - 1) * 100 <= -wf.COIN_MOVE
                prices.append(prices[-1] * (1.04 if coin_fell else 0.97))
            else:
                prices.append(prices[-1] * (1 + float(rng.normal(0, 3.5)) / 100))
            kinds += 1
            # the coin drops 2% a day for three days in every twelve, and is flat otherwise
            coin.append(coin[-1] * (0.98 if kinds % 12 < 3 else 1.0))
        d = days(len(prices))
        t = wf.table(wf.study_frame(dict(zip(d, prices)), dict(zip(d, coin))))
        deep = next(r for r in t["rows"] if r["bucket"] == "deep_fall")
        by = {c["coin"]: c for c in deep["by_coin"]}
        assert by["down"]["enough"] and by["flat"]["enough"]
        assert by["down"]["green_pct"] > by["flat"]["green_pct"] + 20

    def test_too_little_history_gives_no_table(self):
        assert wf.table(wf.study_frame(closes_from(noise(wf.MIN_HISTORY - 10, 2)), {})) is None


class TestWalkForward:
    def test_the_odds_for_a_session_never_use_what_came_after_it(self):
        """Two histories identical up to a day and different after it give the same odds up to that day."""
        moves = noise(700, seed=21)
        other = moves[:500] + [m * -3 for m in moves[500:]]             # a different future
        a = wf.walk(wf.study_frame(closes_from(moves), {}))
        b = wf.walk(wf.study_frame(closes_from(other), {}))
        upto = days(701)[499]                                            # the last day whose next day is the same in both
        keep_a = [i for i, d in enumerate(a["dates"]) if d <= upto]
        keep_b = [i for i, d in enumerate(b["dates"]) if d <= upto]
        assert len(keep_a) == len(keep_b) > 100
        for key in ("usual", "groups", "with_coin", "green"):
            assert [a[key][i] for i in keep_a] == [b[key][i] for i in keep_b]
        assert a["groups"][keep_a[-1] + 5] != b["groups"][keep_b[-1] + 5]   # and they do differ afterwards

    def test_a_sessions_own_next_day_is_not_in_its_odds(self):
        """Two histories that differ only in what happened the day after a session give that session the same odds."""
        moves = noise(700, seed=22)
        target = 600                                                     # moves[target] is the change on the day after closes[target]
        other = list(moves)
        other[target] = -moves[target] if abs(moves[target]) > 0.5 else 5.0
        a = wf.walk(wf.study_frame(closes_from(moves), {}))
        b = wf.walk(wf.study_frame(closes_from(other), {}))
        day = days(701)[target]
        ia, ib = a["dates"].index(day), b["dates"].index(day)
        assert a["green"][ia] != b["green"][ib]                           # what happened differs
        for key in ("usual", "groups", "with_coin"):
            assert a[key][ia] == b[key][ib]                               # the odds given beforehand do not

    @pytest.mark.parametrize("skill, said", [(0.05, "better"), (0.0201, "better"), (0.02, "no better"), (0.0, "no better"),
                                             (-0.02, "no better"), (-0.0201, "worse"), (None, None)])
    def test_better_or_worse_needs_a_margin(self, skill, said):
        assert wf._verdict(skill) == said

    def test_a_coin_group_with_too_few_cases_is_not_used(self):
        """Three past falls with the coin down, all followed by an up day, are not odds of 100%:
        the session gets its group's odds until the coin group has enough cases."""
        closes = closes_from(noise(500, seed=31))
        d = days(len(closes))
        flat = {day: 100.0 for day in d}
        f = wf.study_frame(closes, flat)
        known = f[np.isfinite(f["chg"])]
        target = len(known) - 2                                           # the last session that can be scored
        chg, nxt = known["chg"].to_numpy(), known["next1"].to_numpy()
        cuts = tuple(float(x) for x in np.quantile(chg[:target], wf.QUANTILES))
        codes = wf.bucket_codes(chg[:target], cuts)
        mine = int(wf.bucket_codes(chg[target:target + 1], cuts)[0])
        # three earlier sessions of the same group that went up the next day, far enough apart not to share a window
        picked = []
        for i in np.flatnonzero((codes == mine) & (nxt[:target] > 0)):
            if not picked or i - picked[-1] > 2 * wf.WINDOW:
                picked.append(int(i))
            if len(picked) == 3:
                break
        assert len(picked) == 3 and 3 < wf.MIN_CASES
        coin = dict(flat)
        for i in picked + [target]:
            coin[known.index[i]] = 96.0                                   # the coin is down 4% over the window on these days only
        w = wf.walk(wf.study_frame(closes, coin))
        assert w["dates"][-1] == known.index[target]
        assert w["with_coin"][-1] == w["groups"][-1] != 1.0               # not the three cases' 100%

    def test_the_first_session_scored_has_the_history_it_needs_and_the_last_has_a_next_day(self):
        f = wf.study_frame(closes_from(noise(400, seed=4)), {})
        w = wf.walk(f)
        known = f[np.isfinite(f["chg"])]
        assert w["dates"][0] == known.index[wf.MIN_HISTORY]
        assert w["dates"][-1] == known.index[-2]                          # the latest session cannot be scored yet
        assert all(0.0 <= p <= 1.0 for p in w["groups"])

    def test_a_rule_that_holds_is_found_and_said_to_be_better(self):
        closes, coin = planted(1000, seed=7, after_deep_fall=lambda k: 4.0)
        c = wf.check(wf.study_frame(closes, coin))
        assert c["sessions"] == wf.CHECK_SESSIONS and c["verdict_groups"] == "better"
        assert c["brier_groups"] < c["brier_usual"]
        # the days the odds leaned up went up far more often than days in general
        assert c["leaned_up"]["sessions"] > 20 and c["leaned_up"]["green_pct"] > c["green_pct"] + 10

    def test_noise_is_not_said_to_be_better(self):
        for seed in (1, 2, 3, 4, 5):
            c = wf.check(wf.study_frame(closes_from(noise(1000, seed)), {}))
            assert c["verdict_groups"] != "better" and c["verdict_with_coin"] != "better"
            assert abs(c["skill_groups"]) < 0.05

    def test_a_rule_that_stopped_working_is_said_to_be_worse(self):
        """Up after a deep fall for the first 1,100 sessions, down after it from then on: over the
        last 300 sessions the odds learned from the past are wrong."""
        closes, coin = planted(1400, seed=9, after_deep_fall=lambda i: 4.0 if i < 1100 else -4.0)
        c = wf.check(wf.study_frame(closes, coin), sessions=300)
        assert c["verdict_groups"] == "worse" and c["brier_groups"] > c["brier_usual"]
        assert c["leaned_up"]["green_pct"] < 40                           # the days it leaned up mostly went down

    def test_too_few_sessions_to_score_give_no_verdict(self):
        f = wf.study_frame(closes_from(noise(wf.MIN_HISTORY + wf.MIN_CHECK - 5, seed=6)), {})
        assert wf.check(f) is None
        assert wf.check(wf.study_frame(closes_from(noise(wf.MIN_HISTORY + wf.MIN_CHECK + 10, seed=6)), {})) is not None

    def test_only_the_last_sessions_asked_for_are_scored(self):
        f = wf.study_frame(closes_from(noise(900, seed=8)), {})
        c = wf.check(f, sessions=150)
        assert c["sessions"] == 150 and c["to"] == f.index[-2].isoformat()
        assert c["leaned_up"]["sessions"] + c["leaned_down"]["sessions"] + c["no_lean"]["sessions"] == 150

    def test_the_coins_move_is_used_when_it_tells_the_two_kinds_of_fall_apart(self):
        rng = np.random.default_rng(13)
        prices, coin, k = [100.0] * 4, [50000.0] * 4, 0
        for _ in range(1400):
            fell = (prices[-1] / prices[-4] - 1) * 100 <= PLANTED_FALL
            if fell:
                coin_fell = (coin[-1] / coin[-4] - 1) * 100 <= -wf.COIN_MOVE
                prices.append(prices[-1] * (1.04 if coin_fell else 0.97))
            else:
                prices.append(prices[-1] * (1 + float(rng.normal(0, 3.5)) / 100))
            k += 1
            coin.append(coin[-1] * (0.98 if k % 12 < 3 else 1.0))
        d = days(len(prices))
        c = wf.check(wf.study_frame(dict(zip(d, prices)), dict(zip(d, coin))))
        assert c["brier_with_coin"] < c["brier_groups"]                   # the split adds to the groups
        assert c["verdict_with_coin"] == "better"


class TestBuild:
    def test_the_latest_session_is_read_into_its_group_with_the_coins_move(self):
        moves = noise(600, seed=12) + [-6, -6, -6]                        # ends on a three-session fall of about 17%
        closes = closes_from(moves)
        d = days(len(closes))
        coin = {day: 50000.0 for day in d}
        for i, day in enumerate(d[-3:]):
            coin[day] = 50000.0 * (0.97 ** (i + 1))                       # the coin fell about 8.7% over the same sessions
        out = wf.build(closes, coin)
        assert out["ok"] is True and out["latest"]["date"] == d[-1].isoformat()
        assert out["latest"]["bucket"] == "deep_fall" and out["latest"]["coin"] == "down"
        assert out["latest"]["change_pct"] == pytest.approx((0.94 ** 3 - 1) * 100, abs=0.01)
        assert out["latest"]["coin_change_pct"] == pytest.approx((0.97 ** 3 - 1) * 100, abs=0.01)
        assert out["window"] == 3 and out["sessions"] == len(closes) - 3
        assert [r["bucket"] for r in out["rows"]] == list(wf.BUCKETS)
        assert out["check"] is not None and out["usual"]["enough"] is True

    def test_with_no_coin_prices_the_groups_stand_and_the_coin_is_unknown(self):
        out = wf.build(closes_from(noise(600, seed=12)), {})
        assert out["ok"] is True and out["coin_sessions"] == 0
        assert out["latest"]["coin"] is None and out["latest"]["coin_change_pct"] is None
        assert all(c["cases"] == 0 for r in out["rows"] for c in r["by_coin"])

    def test_a_short_history_says_how_short(self):
        out = wf.build(closes_from(noise(100, seed=12)), {})
        # asking again cannot help, and the answer says so (the page offers no Try again for it)
        assert out == {"ok": False, "retry": False,
                       "note": f"Not enough history: 98 sessions, and the groups need {wf.MIN_HISTORY}."}


def hourly(prices_by_time):
    idx = pd.DatetimeIndex([pd.Timestamp(t) for t in prices_by_time])
    return pd.DataFrame({"open": [p[0] for p in prices_by_time.values()],
                         "close": [p[1] for p in prices_by_time.values()]}, index=idx)


class TestCoinAtTheClose:
    FOUR = datetime(2026, 12, 18, 16, 0, tzinfo=ET)

    def test_it_is_the_open_of_the_hour_that_starts_then(self):
        bars = hourly({self.FOUR - timedelta(hours=1): (100.0, 101.0), self.FOUR: (101.5, 110.0)})
        assert wf.coin_at(bars, self.FOUR) == 101.5

    def test_or_the_close_of_the_hour_that_ends_then(self):
        bars = hourly({self.FOUR - timedelta(hours=1): (100.0, 101.0)})
        assert wf.coin_at(bars, self.FOUR) == 101.0

    def test_a_later_hour_is_never_used_in_its_place(self):
        bars = hourly({self.FOUR + timedelta(hours=1): (120.0, 121.0), self.FOUR - timedelta(hours=2): (90.0, 91.0)})
        assert wf.coin_at(bars, self.FOUR) is None

    def test_no_bars_or_a_bad_price_is_unknown(self):
        assert wf.coin_at(None, self.FOUR) is None
        assert wf.coin_at(pd.DataFrame(columns=["open", "close"], dtype=float), self.FOUR) is None
        assert wf.coin_at(hourly({self.FOUR: (float("nan"), 5.0)}), self.FOUR) is None


class TestWhichStocks:
    @pytest.mark.parametrize("symbol, coin", [("CLSK", "BTC/USD"), ("MARA", "BTC/USD"), ("BMNR", "ETH/USD")])
    def test_a_stock_that_follows_a_coin_is_covered(self, symbol, coin):
        assert wf.driver_of(symbol) == coin

    @pytest.mark.parametrize("symbol", ["AAPL", "RKLB", "SPY", "", "BTC/USD"])
    def test_any_other_is_not(self, symbol):
        assert wf.driver_of(symbol) is None


def test_the_page_draws_the_card_for_exactly_the_stocks_the_server_covers():
    """The chart page decides from its own list whether to draw the card (and whether to ask at all)."""
    import pathlib
    import re
    from src.scanner import btc_open
    source = (pathlib.Path(__file__).resolve().parents[1] / "frontend/src/lib/what-followed-format.ts").read_text()
    listed = re.findall(r'"([A-Z]+)"', re.search(r"export const COIN_STOCKS = \[(.*?)\];", source, re.S).group(1))
    served_by_the_server = [s for s in btc_open.SYMBOLS if wf.driver_of(s) is not None]
    assert listed == served_by_the_server and len(listed) == len(set(listed)) > 10
    assert "CLSK" in listed and "RKLB" not in listed                      # a stock that follows the market is not covered


@pytest.fixture
def served(monkeypatch):
    """what_followed with the data layer replaced: counts fetches, answers what the test set."""
    monkeypatch.setattr(wf, "_cache", {})
    closes, coin = planted(700, seed=7, after_deep_fall=lambda k: 4.0)
    state = {"fetches": 0, "fail": False, "closes": closes, "coin": coin}

    def fetch(symbol, coin_name, now):
        state["fetches"] += 1
        if state["fail"]:
            raise ConnectionError("alpaca down")
        return pd.Series(state["closes"]), state["coin"]

    monkeypatch.setattr(wf, "_fetch", fetch)
    return state


class TestTheAnswer:
    def test_a_symbol_the_card_does_not_cover_answers_at_once_and_asks_nobody(self, served):
        assert wf.what_followed("aapl") == {"symbol": "AAPL", "covered": False}
        assert wf.what_followed("") == {"symbol": "", "covered": False}
        assert served["fetches"] == 0

    def test_a_covered_stock_gets_its_card_and_it_is_kept(self, served):
        out = wf.what_followed(" clsk ")
        assert out["symbol"] == "CLSK" and out["covered"] is True and out["ok"] is True
        assert out["coin"] == "BTC/USD" and out["coin_name"] == "bitcoin"
        assert wf.what_followed("CLSK") is out and served["fetches"] == 1

    def test_a_failed_load_says_so_and_is_tried_again_soon(self, served, monkeypatch):
        served["fail"] = True
        out = wf.what_followed("CLSK")
        assert out["covered"] is True and out["ok"] is False and "could not be loaded" in out["note"]
        assert out["retry"] is True                                       # asking again can help
        assert "alpaca" not in out["note"].lower()
        served["fail"] = False
        assert wf.what_followed("CLSK")["ok"] is False and served["fetches"] == 1      # held for a moment
        real = time_now = wf.time.time
        monkeypatch.setattr(wf.time, "time", lambda: real() + wf._FAILED_TTL + 5)
        assert wf.what_followed("CLSK")["ok"] is True and served["fetches"] == 2
        assert time_now is real

    def test_a_good_answer_is_worked_out_again_after_its_keep_time(self, served, monkeypatch):
        wf.what_followed("CLSK")
        real = wf.time.time
        monkeypatch.setattr(wf.time, "time", lambda: real() + wf._TTL - 60)
        wf.what_followed("CLSK")
        assert served["fetches"] == 1
        monkeypatch.setattr(wf.time, "time", lambda: real() + wf._TTL + 60)
        wf.what_followed("CLSK")
        assert served["fetches"] == 2

    def test_a_request_that_cannot_get_the_build_slot_says_to_try_again_and_keeps_nothing(self, served, monkeypatch):
        monkeypatch.setattr(wf, "BUILD_WAIT", 0.05)
        assert wf._build_lock.acquire()
        try:
            out = wf.what_followed("CLSK")
        finally:
            wf._build_lock.release()
        assert out["ok"] is False and out["note"] == wf.BUSY and out["retry"] is True and served["fetches"] == 0
        assert wf.what_followed("CLSK")["ok"] is True                    # nothing was kept from the busy answer

    def test_the_route(self, served):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from src.api.routes import router
        app = FastAPI()
        app.include_router(router)
        c = TestClient(app)
        assert c.get("/what-followed/aapl").json() == {"symbol": "AAPL", "covered": False}
        body = c.get("/what-followed/clsk").json()
        assert body["ok"] is True and body["latest"]["bucket"] in wf.BUCKETS
        assert body["check"]["verdict_groups"] == "better"


class TestFetch:
    """The data layer with Alpaca replaced: which sessions are used and where the coin's price is read."""

    def setup(self, monkeypatch, last_in_progress=False):
        d = days(8, end=date(2026, 12, 24))                              # ... 12-22, 12-23, 12-24 (an early close)
        bars = pd.DataFrame({"close": [10.0 + i for i in range(8)]},
                            index=pd.DatetimeIndex([datetime(x.year, x.month, x.day, 5) for x in d]).tz_localize("UTC"))
        closes_at = {x: datetime(x.year, x.month, x.day, 13 if x == date(2026, 12, 24) else 16, tzinfo=ET) for x in d}
        asked = {}

        def get_bars(symbol, days=0, **kw):
            asked["bars"] = (symbol, days)
            return bars

        def session_closes(start, end):
            asked["calendar"] = (start, end)
            return {k: v for k, v in closes_at.items() if start <= k <= end}

        def coin_hourly(coin, start, end):
            asked["coin"] = (coin, start, end)
            rows = {}
            for x in d:
                if x == d[2]:
                    continue                                             # the coin has no bar at this session's close
                for hour in (13, 16):
                    rows[datetime(x.year, x.month, x.day, hour, tzinfo=ET)] = (1000.0 * x.day + hour, 0.0)
            return hourly(rows)

        from src.data import client
        from src.scanner import recent_performance as rp
        monkeypatch.setattr(client, "get_bars", get_bars)
        monkeypatch.setattr(wf, "_session_closes", session_closes)
        monkeypatch.setattr(wf, "_coin_hourly", coin_hourly)
        monkeypatch.setattr(rp, "_in_progress", lambda last, now=None: last_in_progress)
        return d, asked

    def test_the_coin_is_read_at_each_sessions_own_close_early_closes_included(self, monkeypatch):
        d, asked = self.setup(monkeypatch)
        closes, coin = wf._fetch("CLSK", "BTC/USD", None)
        assert list(closes.index) == d and asked["bars"] == ("CLSK", wf.HISTORY_DAYS)
        assert coin[date(2026, 12, 23)] == 1000.0 * 23 + 16              # 16:00 on an ordinary day
        assert coin[date(2026, 12, 24)] == 1000.0 * 24 + 13              # 13:00 on the early close, not 16:00
        assert d[2] not in coin and len(coin) == 7                       # no bar then: left out, not filled
        assert asked["coin"][0] == "BTC/USD"
        assert asked["coin"][1] <= datetime(d[0].year, d[0].month, d[0].day, 16, tzinfo=ET)
        assert asked["coin"][2] >= datetime(2026, 12, 24, 13, tzinfo=ET)

    def test_a_session_still_under_way_is_left_out(self, monkeypatch):
        d, asked = self.setup(monkeypatch, last_in_progress=True)
        closes, coin = wf._fetch("CLSK", "BTC/USD", None)
        assert list(closes.index) == d[:-1] and date(2026, 12, 24) not in coin
        assert asked["calendar"] == (d[0], d[-2])

    def test_no_bars_at_all_is_a_failure_not_an_empty_card(self, monkeypatch):
        self.setup(monkeypatch)
        from src.data import client
        monkeypatch.setattr(client, "get_bars", lambda symbol, days=0, **kw: pd.DataFrame())
        with pytest.raises(ValueError):
            wf._fetch("CLSK", "BTC/USD", None)
