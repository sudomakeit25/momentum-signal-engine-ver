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

    def test_each_group_has_its_own_record_and_an_effect_in_one_group_shows_there(self):
        """Over all sessions together an effect in a tenth of the days cannot pass the margin;
        the group's own record is where it shows."""
        closes, coin = planted(1000, seed=7, after_deep_fall=lambda i: 4.0)
        c = wf.check(wf.study_frame(closes, coin))
        by = {g["bucket"]: g for g in c["by_group"]}
        assert list(by) == list(wf.BUCKETS) and sum(g["sessions"] for g in c["by_group"]) == c["sessions"]
        deep = by["deep_fall"]
        assert deep["sessions"] >= wf.MIN_GROUP_CHECK and deep["green_pct"] > 85
        assert deep["green_low"] > deep["usual_pct"] and deep["against_usual"] == "above"
        assert by["middle"]["against_usual"] in ("within", "below")      # the middle has no rule planted

    def test_a_group_is_counted_as_it_was_cut_at_the_time(self):
        f = wf.study_frame(closes_from(noise(900, seed=8)), {})
        c, w = wf.check(f), wf.walk(f)
        last = w["bucket"][-wf.CHECK_SESSIONS:]
        for g in c["by_group"]:
            assert g["sessions"] == last.count(g["bucket"])

    def test_noise_rarely_stands_out_in_a_group(self):
        outside = total = 0
        for seed in range(1, 13):
            for g in wf.check(wf.study_frame(closes_from(noise(1000, seed)), {}))["by_group"]:
                total += 1
                outside += g["against_usual"] in ("above", "below")
        assert total == 60 and outside <= 8                              # about one in twenty by chance

    def test_a_group_with_few_checked_sessions_is_given_its_count_and_no_judgement(self):
        f = wf.study_frame(closes_from(noise(wf.MIN_HISTORY + wf.MIN_CHECK + 20, seed=6)), {})
        c = wf.check(f)
        thin = [g for g in c["by_group"] if g["sessions"] < wf.MIN_GROUP_CHECK]
        assert thin and all(g["against_usual"] is None for g in thin)
        assert all(g["green_pct"] is None for g in c["by_group"] if g["sessions"] == 0)

    def test_the_leans_are_measured_on_the_odds_with_the_coin(self):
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
        f = wf.study_frame(dict(zip(d, prices)), dict(zip(d, coin)))
        c, w = wf.check(f), wf.walk(f)
        usual = np.array(w["usual"][-wf.CHECK_SESSIONS:])
        with_coin = np.array(w["with_coin"][-wf.CHECK_SESSIONS:])
        groups = np.array(w["groups"][-wf.CHECK_SESSIONS:])
        up_with_coin = int(((with_coin - usual) * 100 >= wf.LEAN).sum())
        up_groups = int(((groups - usual) * 100 >= wf.LEAN).sum())
        assert up_with_coin != up_groups                                 # the two differ here, so this tells them apart
        assert c["leaned_up"]["sessions"] == up_with_coin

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


def bar(when, opened, closed):
    """An hourly bar as Alpaca sends it: stamped at the hour's start, in UTC."""
    return {"t": when.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ"), "o": opened, "c": closed, "v": 1.0}


class TestCoinAtTheClose:
    DAY = date(2026, 12, 18)
    FOUR = datetime(2026, 12, 18, 16, 0, tzinfo=ET)

    def at(self, bars, close=None):
        return wf.coin_prices_at(bars, {self.DAY: close or self.FOUR}).get(self.DAY)

    def test_it_is_the_open_of_the_hour_that_starts_at_the_close(self):
        bars = [bar(self.FOUR - timedelta(hours=1), 100.0, 101.0), bar(self.FOUR, 101.5, 110.0)]
        assert self.at(bars) == 101.5

    def test_or_the_close_of_the_hour_that_ends_then(self):
        assert self.at([bar(self.FOUR - timedelta(hours=1), 100.0, 101.0)]) == 101.0

    def test_an_hour_with_no_usable_open_falls_back_to_the_hour_before(self):
        bars = [bar(self.FOUR - timedelta(hours=1), 100.0, 101.0), bar(self.FOUR, float("nan"), 110.0)]
        assert self.at(bars) == 101.0

    def test_a_later_hour_is_never_used_in_its_place(self):
        bars = [bar(self.FOUR + timedelta(hours=1), 120.0, 121.0), bar(self.FOUR - timedelta(hours=2), 90.0, 91.0)]
        assert self.at(bars) is None

    def test_the_hour_is_matched_in_new_york_time_through_a_clock_change(self):
        """16:00 in New York is 21:00 UTC in winter and 20:00 UTC in summer."""
        winter, summer = date(2026, 3, 6), date(2026, 3, 9)
        closes = {winter: datetime(2026, 3, 6, 16, tzinfo=ET), summer: datetime(2026, 3, 9, 16, tzinfo=ET)}
        bars = [{"t": "2026-03-06T21:00:00Z", "o": 1.0, "c": 0.0}, {"t": "2026-03-06T20:00:00Z", "o": 9.0, "c": 9.0},
                {"t": "2026-03-09T20:00:00Z", "o": 2.0, "c": 0.0}, {"t": "2026-03-09T21:00:00Z", "o": 9.0, "c": 9.0}]
        got = wf.coin_prices_at(bars, closes)
        assert got[winter] == 1.0 and got[summer] == 2.0

    def test_an_early_close_is_read_at_one_oclock(self):
        early = datetime(2026, 12, 24, 13, 0, tzinfo=ET)
        bars = [bar(early, 500.0, 0.0), bar(datetime(2026, 12, 24, 16, 0, tzinfo=ET), 900.0, 0.0)]
        assert wf.coin_prices_at(bars, {date(2026, 12, 24): early}) == {date(2026, 12, 24): 500.0}

    @pytest.mark.parametrize("stamp", ["2026-12-18T21:00:00Z", "2026-12-18T21:00:00+00:00", "2026-12-18T16:00:00-05:00"])
    def test_the_bars_stamp_is_read_whatever_way_the_zone_is_written(self, stamp):
        assert self.at([{"t": stamp, "o": 7.0, "c": 0.0}]) == 7.0

    @pytest.mark.parametrize("bars", [None, [], [{"o": 5.0}], [{"t": "not a time", "o": 5.0}], ["text"],
                                      [{"t": "2026-12-18T21:00:00", "o": 5.0}]])
    def test_no_bars_or_bars_that_cannot_be_placed_give_nothing(self, bars):
        assert self.at(bars) is None

    @pytest.mark.parametrize("bad", [None, "n/a", 0, -3.0, float("inf")])
    def test_a_price_that_is_not_a_price_is_not_used(self, bad):
        assert self.at([bar(self.FOUR, bad, 110.0)]) is None

    def test_a_close_with_no_time_zone_is_left_out_not_guessed(self):
        # a bar for every hour of the day: whatever zone were guessed, some bar would match
        every_hour = [bar(datetime(2026, 12, 18, 0, tzinfo=ET) + timedelta(hours=h), 5.0, 5.0) for h in range(30)]
        assert wf.coin_prices_at(every_hour, {self.DAY: datetime(2026, 12, 18, 16, 0)}) == {}

    def test_a_close_that_is_not_on_the_hour_has_no_price(self):
        half_past = datetime(2026, 12, 18, 13, 30, tzinfo=ET)
        bars = [bar(datetime(2026, 12, 18, 13, 0, tzinfo=ET), 5.0, 6.0), bar(datetime(2026, 12, 18, 14, 0, tzinfo=ET), 7.0, 8.0)]
        assert wf.coin_prices_at(bars, {self.DAY: half_past}) == {}


def test_a_request_to_alpaca_is_given_a_time_limit_and_keeps_one_it_was_given():
    sent = []

    class Session:
        def request(self, method, url, **opts):
            sent.append(opts)
            return "answer"

    class Client:
        _session = Session()

    client = wf._limited(Client(), 30)
    assert client._session.request("GET", "http://x") == "answer"
    client._session.request("GET", "http://x", timeout=5, params={"a": 1})
    assert sent == [{"timeout": 30}, {"timeout": 5, "params": {"a": 1}}]
    assert wf._limited(object(), 30) is not None                          # a client with no session is left as it is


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

    def test_while_another_heavy_step_runs_the_answer_is_to_try_again_and_nothing_is_kept(self, served, monkeypatch):
        """The build reads tens of megabytes on a server that has been killed for stacked peaks."""
        import threading
        from src import heavy
        monkeypatch.setattr(wf, "BUILD_WAIT", 0.05)
        held, done = threading.Event(), threading.Event()

        def another_step():                                              # in its own thread: the guard is re-entrant
            with heavy._lock:
                held.set()
                done.wait(5)

        step = threading.Thread(target=another_step)
        step.start()
        assert held.wait(2)
        try:
            out = wf.what_followed("CLSK")
        finally:
            done.set()
            step.join()
        assert out["ok"] is False and out["note"] == wf.BUSY and out["retry"] is True and served["fetches"] == 0
        assert wf.what_followed("CLSK")["ok"] is True and served["fetches"] == 1

    def test_the_build_runs_as_a_heavy_step(self, served, monkeypatch):
        from src import heavy
        ran = []
        real = heavy.try_run
        monkeypatch.setattr(heavy, "try_run", lambda name, wait, fn, *a, **k: ran.append((name, wait)) or real(name, wait, fn, *a, **k))
        assert wf.what_followed("CLSK")["ok"] is True
        assert ran == [("what followed", wf.BUILD_WAIT)]

    def test_a_request_that_waited_for_another_requests_build_uses_it(self, served):
        import threading
        answers = []
        assert wf._build_lock.acquire()
        try:
            waiting = threading.Thread(target=lambda: answers.append(wf.what_followed("CLSK")))
            waiting.start()
            waiting.join(timeout=0.3)                                    # it is waiting for the lock
            assert waiting.is_alive() and answers == []
            built = {"symbol": "CLSK", "covered": True, "ok": True, "made_by": "the other request"}
            wf._cache["CLSK"] = (wf.time.time() + 600, built)
        finally:
            wf._build_lock.release()
        waiting.join(timeout=5)
        assert answers == [built] and served["fetches"] == 0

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
    """The data layer with Alpaca replaced: which sessions are used, where the coin's price is read,
    and how much is downloaded."""

    @pytest.fixture
    def alpaca(self, monkeypatch):
        d = days(8, end=date(2026, 12, 24))                              # ... 12-22, 12-23, 12-24 (an early close)
        frame = pd.DataFrame({"close": [10.0 + i for i in range(8)]},
                             index=pd.DatetimeIndex([datetime(x.year, x.month, x.day, 5) for x in d]).tz_localize("UTC"))
        state = {"days": d, "bars": frame, "in_progress": False, "calendar": [], "coin": [], "fail_coin": False,
                 "no_bar_on": d[2]}

        def closes_for(start, end):
            state["calendar"].append((start, end))
            return {x: datetime(x.year, x.month, x.day, 13 if x == date(2026, 12, 24) else 16, tzinfo=ET)
                    for x in d if start <= x <= end}

        def coin_raw(coin, start, end):
            state["coin"].append((coin, start, end))
            if state["fail_coin"]:
                raise ConnectionError("crypto feed down")
            rows = []
            for x in d:
                if x == state["no_bar_on"]:
                    continue                                             # the coin has no bar at this session's close
                for hour in (13, 16):
                    when = datetime(x.year, x.month, x.day, hour, tzinfo=ET)
                    if start <= when <= end:
                        rows.append(bar(when, 1000.0 * x.day + hour, 0.0))
            return rows

        from src.data import client
        from src.scanner import recent_performance as rp
        monkeypatch.setattr(client, "get_bars", lambda symbol, days=0, **kw: state["bars"])
        monkeypatch.setattr(wf, "_session_closes", closes_for)
        monkeypatch.setattr(wf, "_coin_raw", coin_raw)
        monkeypatch.setattr(wf, "_calendar", {})
        monkeypatch.setattr(wf, "_coin_prices", {})
        monkeypatch.setattr(rp, "_in_progress", lambda last, now=None: state["in_progress"])
        return state

    def test_the_coin_is_read_at_each_sessions_own_close_early_closes_included(self, alpaca):
        d = alpaca["days"]
        closes, coin = wf._fetch("CLSK", "BTC/USD", None)
        assert list(closes.index) == d
        assert coin[date(2026, 12, 23)] == 1000.0 * 23 + 16              # 16:00 on an ordinary day
        assert coin[date(2026, 12, 24)] == 1000.0 * 24 + 13              # 13:00 on the early close, not 16:00
        assert alpaca["no_bar_on"] not in coin and len(coin) == 7        # no bar then: left out, not filled
        assert alpaca["calendar"] == [(d[-1] - timedelta(days=wf.HISTORY_DAYS + 10), d[-1])]
        (asked_coin, start, end), = alpaca["coin"]
        assert asked_coin == "BTC/USD"
        assert start <= datetime(d[0].year, d[0].month, d[0].day, 15, tzinfo=ET)       # the hour before the first close too
        assert end >= datetime(2026, 12, 24, 13, tzinfo=ET)

    def test_a_session_still_under_way_is_left_out(self, alpaca):
        alpaca["in_progress"] = True
        d = alpaca["days"]
        closes, coin = wf._fetch("CLSK", "BTC/USD", None)
        assert list(closes.index) == d[:-1] and date(2026, 12, 24) not in coin
        assert alpaca["calendar"][0][1] == d[-2]                          # the calendar ends at the last completed session

    def test_no_bars_at_all_is_a_failure_not_an_empty_card(self, alpaca):
        alpaca["bars"] = pd.DataFrame()
        with pytest.raises(ValueError):
            wf._fetch("CLSK", "BTC/USD", None)

    def test_every_stock_of_a_coin_shares_one_read_of_it(self, alpaca):
        """Five years of hourly bars were downloaded again for each of the fourteen bitcoin stocks."""
        first = wf._fetch("CLSK", "BTC/USD", None)[1]
        second = wf._fetch("MARA", "BTC/USD", None)[1]
        assert first == second and len(alpaca["coin"]) == 1 and len(alpaca["calendar"]) == 1
        wf._fetch("BMNR", "ETH/USD", None)
        assert [c[0] for c in alpaca["coin"]] == ["BTC/USD", "ETH/USD"] and len(alpaca["calendar"]) == 1

    def test_a_new_completed_session_is_read_for_once(self, alpaca):
        alpaca["in_progress"] = True                                     # 12-24 still under way: read up to 12-23
        wf._fetch("CLSK", "BTC/USD", None)
        alpaca["in_progress"] = False                                    # 12-24 has closed
        coin = wf._fetch("CLSK", "BTC/USD", None)[1]
        assert date(2026, 12, 24) in coin and len(alpaca["coin"]) == 2 and len(alpaca["calendar"]) == 2
        wf._fetch("MARA", "BTC/USD", None)
        assert len(alpaca["coin"]) == 2

    def test_a_failed_read_of_the_coin_is_not_kept(self, alpaca):
        alpaca["fail_coin"] = True
        with pytest.raises(ConnectionError):
            wf._fetch("CLSK", "BTC/USD", None)
        alpaca["fail_coin"] = False
        assert len(wf._fetch("CLSK", "BTC/USD", None)[1]) == 7

    def test_an_empty_calendar_is_a_failure(self, alpaca, monkeypatch):
        monkeypatch.setattr(wf, "_session_closes", lambda start, end: {})
        with pytest.raises(ValueError):
            wf._fetch("CLSK", "BTC/USD", None)


def test_the_coins_bars_are_read_a_year_at_a_time_and_every_session_is_covered(monkeypatch):
    """One request for five years of hourly bars held about 44,000 rows at once."""
    sessions = days(1250, end=date(2026, 12, 18))
    closes_at = {x: datetime(x.year, x.month, x.day, 16, tzinfo=ET) for x in sessions}
    asked = []

    def coin_raw(coin, start, end):
        asked.append((start, end))
        return [bar(c, float(i + 1), 0.0) for i, (x, c) in enumerate(closes_at.items()) if start <= c <= end]

    monkeypatch.setattr(wf, "_coin_raw", coin_raw)
    monkeypatch.setattr(wf, "_coin_prices", {})
    prices = wf._coin_closes("BTC/USD", sessions[-1], closes_at)
    assert set(prices) == set(sessions)                                   # no session falls between two reads
    assert prices[sessions[0]] == 1.0 and prices[sessions[-1]] == 1250.0
    assert 5 <= len(asked) <= 6
    assert all((end - start).days <= wf.COIN_CHUNK_DAYS + 1 for start, end in asked)
    assert all(a[1] < b[0] for a, b in zip(asked, asked[1:]))             # the reads do not overlap
