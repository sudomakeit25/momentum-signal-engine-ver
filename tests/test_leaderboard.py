"""The signal Leaderboard's grading (src/scanner/leaderboard.py).

Two faults made its win rates wrong:
* every bar fetched was tested, and the fetch reaches back before the
  signal: a BUY at 110 with a stop at 106 that never traded under 109
  afterwards was stored "loss at 106" from an earlier session's low;
* SELL signals carry 0 for stop and target, so "the high reached the stop"
  was true on the first bar: every SELL was a loss at an exit price of 0.
No network.
"""

from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from src.scanner import leaderboard as lb

NOW = datetime(2026, 12, 23, 20, 0, tzinfo=timezone.utc)       # Wednesday 15:00 New York


def bars(rows):
    """Daily bars: [("YYYY-MM-DD", high, low, close)], stamped as Alpaca stamps them."""
    idx = pd.DatetimeIndex([pd.Timestamp(d, tz="UTC") + pd.Timedelta(hours=5) for d, *_ in rows])
    return pd.DataFrame([{"open": c, "high": h, "low": lo, "close": c, "volume": 1000} for _, h, lo, c in rows], index=idx)


def signal(action="BUY", entry=110.0, stop=106.0, target=118.0, day="2026-12-15", hour=15, **kw):
    """Recorded at `hour` UTC on `day` (15:00 UTC is 10:00 in New York)."""
    base = {"symbol": "AMD", "action": action, "setup_type": "breakout", "entry": entry, "target": target,
            "stop_loss": stop, "confidence": 0.7,
            "recorded_at": datetime.fromisoformat(f"{day}T{hour:02d}:00:00+00:00").isoformat(),
            "outcome": None, "exit_price": None, "resolved_at": None}
    base.update(kw)
    return base


class World:
    def __init__(self, monkeypatch):
        self.stored, self.frames, self.saved, self.asked = [], {}, [], []
        monkeypatch.setattr(lb, "get_leaderboard_signals", lambda: self.stored)
        monkeypatch.setattr(lb, "update_leaderboard_signals", lambda signals: self.saved.append(len(signals)) or True)
        monkeypatch.setattr(lb.alpaca_client, "get_bars", self._bars)

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return NOW if tz else NOW.replace(tzinfo=None)

        monkeypatch.setattr(lb, "datetime", Clock)

    def _bars(self, symbol, days=200, **kw):
        self.asked.append(symbol)
        if isinstance(self.frames.get(symbol), Exception):
            raise self.frames[symbol]
        return self.frames.get(symbol)


@pytest.fixture
def world(monkeypatch):
    return World(monkeypatch)


# ------------------------------------------------------------- the helpers

class TestBarsAfter:
    FRAME = bars([("2026-12-14", 1, 1, 1), ("2026-12-15", 2, 2, 2), ("2026-12-16", 3, 3, 3), ("2026-12-17", 4, 4, 4)])

    def test_only_sessions_after_the_signals_own_day(self):
        got = lb.bars_after(self.FRAME, datetime(2026, 12, 15, 15, 0, tzinfo=timezone.utc))
        assert [ts.strftime("%m-%d") for ts in got.index] == ["12-16", "12-17"]

    def test_the_day_is_new_yorks(self):
        """01:30 UTC on the 16th is 20:30 on the 15th in New York: the 16th's bar is after it."""
        got = lb.bars_after(self.FRAME, datetime(2026, 12, 16, 1, 30, tzinfo=timezone.utc))
        assert [ts.strftime("%m-%d") for ts in got.index] == ["12-16", "12-17"]

    def test_a_time_without_a_zone_is_utc(self):
        """02:00 with no zone is 21:00 the evening before in New York (read as New York's own, it would be the 16th)."""
        got = lb.bars_after(self.FRAME, datetime(2026, 12, 16, 2, 0))
        assert [ts.strftime("%m-%d") for ts in got.index] == ["12-16", "12-17"]

    def test_nothing_after_yet(self):
        assert lb.bars_after(self.FRAME, datetime(2026, 12, 17, 15, 0, tzinfo=timezone.utc)).empty

    def test_a_signal_made_before_the_open_has_that_days_session_ahead_of_it(self):
        """The first scans of the day run from 06:00 New York: the whole
        session comes after such a signal. It was skipped, so a target or
        stop reached that day was never seen."""
        early = datetime(2026, 12, 16, 11, 0, tzinfo=timezone.utc)                   # 06:00 in New York
        assert [ts.strftime("%m-%d") for ts in lb.bars_after(self.FRAME, early).index] == ["12-16", "12-17"]

    @pytest.mark.parametrize("hour_utc, minute, own_day_counts", [
        (14, 29, True),      # 09:29 New York: before the bell
        (14, 30, True),      # 09:30: a scan stamped at the bell still works from bars made before it
        (14, 31, False),     # 09:31: the session has begun
        (16, 0, False),      # 11:00
        (21, 30, False),     # 16:30: after the close
    ])
    def test_where_the_line_is(self, hour_utc, minute, own_day_counts):
        when = datetime(2026, 12, 16, hour_utc, minute, tzinfo=timezone.utc)
        got = [ts.strftime("%m-%d") for ts in lb.bars_after(self.FRAME, when).index]
        assert got == (["12-16", "12-17"] if own_day_counts else ["12-17"])


class TestHasLevels:
    @pytest.mark.parametrize("entry, stop, target, is_buy, ok", [
        (110, 106, 118, True, True), (110, 114, 102, False, True),
        (110, 0, 0, False, False),              # a SELL signal as the generator makes it
        (110, 0, 0, True, False),
        (110, 114, 118, True, False),           # a long's stop above its entry
        (110, 106, 108, True, False),           # a long's target under its entry
        (110, 106, 118, False, False),          # a short with a long's levels
        (110, 106, None, True, False), (110, "x", 118, True, False),
        (110, float("nan"), 118, True, False), (0, 0, 0, True, False), (110, 110, 118, True, False),
        (110, 106, float("inf"), True, False), (110, float("inf"), 102, False, False),
    ])
    def test_a_stop_and_a_target_on_the_right_sides(self, entry, stop, target, is_buy, ok):
        assert lb.has_levels(entry, stop, target, is_buy) is ok


# ------------------------------------------------------------- the grading

class TestCheckOutcomes:
    def test_the_reviewed_case_an_earlier_sessions_low_is_not_a_loss(self, world):
        """The price rose into the signal: its stop sits where the stock traded last week."""
        world.stored = [signal()]                                   # BUY 110, stop 106, target 118, on the 15th
        world.frames["AMD"] = bars([("2026-12-11", 105, 103, 104), ("2026-12-14", 109, 105, 108),
                                    ("2026-12-15", 111, 107, 110),
                                    ("2026-12-16", 113, 109.5, 112), ("2026-12-17", 114, 111, 113)])
        assert lb.check_outcomes() == 0
        assert world.stored[0]["outcome"] is None                   # still open: it never traded under 109 afterwards

    def test_the_signals_own_day_is_not_tested(self, world):
        """That bar's low is from the morning, before the signal."""
        world.stored = [signal()]
        world.frames["AMD"] = bars([("2026-12-15", 111, 105, 110), ("2026-12-16", 113, 109.5, 112)])
        lb.check_outcomes()
        assert world.stored[0]["outcome"] is None

    def test_a_target_reached_afterwards_is_a_win(self, world):
        world.stored = [signal()]
        world.frames["AMD"] = bars([("2026-12-14", 109, 105, 108), ("2026-12-16", 113, 109.5, 112),
                                    ("2026-12-17", 119, 112, 118.5)])
        assert lb.check_outcomes() == 1
        s = world.stored[0]
        assert (s["outcome"], s["exit_price"]) == ("win", 118.0) and s["resolved_at"] and world.saved == [1]

    def test_a_stop_reached_afterwards_is_a_loss(self, world):
        world.stored = [signal()]
        world.frames["AMD"] = bars([("2026-12-16", 111, 105.5, 106.5)])
        lb.check_outcomes()
        assert (world.stored[0]["outcome"], world.stored[0]["exit_price"]) == ("loss", 106.0)

    def test_a_sell_signal_is_no_longer_a_loss_at_zero(self, world):
        """SELL signals have no stop and no target (0 and 0)."""
        world.stored = [signal("SELL", entry=110.0, stop=0.0, target=0.0, day="2026-12-21")]
        world.frames["AMD"] = bars([("2026-12-18", 112, 109, 111), ("2026-12-22", 109, 104, 105)])
        assert lb.check_outcomes() == 0
        assert world.stored[0]["outcome"] is None and world.stored[0]["exit_price"] is None

    def test_a_sell_signal_is_judged_by_where_the_price_is_after_ten_days(self, world):
        world.stored = [signal("SELL", stop=0.0, target=0.0, day="2026-12-10"),
                        signal("SELL", stop=0.0, target=0.0, day="2026-12-10", symbol="NVDA")]
        world.frames["AMD"] = bars([("2026-12-11", 109, 104, 105), ("2026-12-22", 104, 99, 100)])      # fell: the exit was right
        world.frames["NVDA"] = bars([("2026-12-11", 112, 110, 111), ("2026-12-22", 121, 118, 120)])    # rose
        assert lb.check_outcomes() == 2
        assert [(s["outcome"], s["exit_price"]) for s in world.stored] == [("win", 100.0), ("loss", 120.0)]

    def test_a_short_with_real_levels_is_touch_graded(self, world):
        world.stored = [signal("SELL", entry=110.0, stop=114.0, target=102.0)]
        world.frames["AMD"] = bars([("2026-12-16", 111, 101, 103)])
        lb.check_outcomes()
        assert (world.stored[0]["outcome"], world.stored[0]["exit_price"]) == ("win", 102.0)

    def test_after_ten_days_an_untouched_buy_is_judged_by_the_last_close(self, world):
        world.stored = [signal(day="2026-12-10")]
        world.frames["AMD"] = bars([("2026-12-09", 130, 100, 101),                 # before: would have touched both
                                    ("2026-12-11", 113, 109, 112), ("2026-12-22", 115, 110, 114)])
        lb.check_outcomes()
        assert (world.stored[0]["outcome"], world.stored[0]["exit_price"]) == ("win", 114.0)

    def test_a_stock_that_stopped_trading_is_closed_after_ten_days_as_expired(self, world):
        """With no session after the signal it stayed pending for good, listed
        and priced on every view. It is neither a win nor a loss."""
        world.stored = [signal(day="2026-12-10")]
        world.frames["AMD"] = bars([("2026-12-09", 130, 100, 101), ("2026-12-10", 111, 109, 108)])
        assert lb.check_outcomes() == 1
        s = world.stored[0]
        assert (s["outcome"], s["exit_price"]) == ("expired", 108.0) and s["resolved_at"]

    def test_its_last_bar_is_not_tested_against_the_stop_and_target(self, world):
        """The reviewed case: bars ending the day before a pre-open BUY (entry
        110, stop 106) with a low of 100 were booked "loss at 106", from a bar
        the signal never saw."""
        world.stored = [signal(day="2026-12-10", hour=11)]                          # 06:00 New York, before the open
        world.frames["AMD"] = bars([("2026-12-08", 112, 108, 110), ("2026-12-09", 130, 100, 109)])
        lb.check_outcomes()
        assert (world.stored[0]["outcome"], world.stored[0]["exit_price"]) == ("expired", 109.0)

    def test_a_price_that_ended_where_it_began_is_expired_not_a_loss(self, world):
        world.stored = [signal(day="2026-12-10")]
        world.frames["AMD"] = bars([("2026-12-11", 113, 109, 112), ("2026-12-22", 112, 108, 110.0)])
        lb.check_outcomes()
        assert (world.stored[0]["outcome"], world.stored[0]["exit_price"]) == ("expired", 110.0)

    def test_before_ten_days_a_signal_with_no_session_after_it_waits(self, world):
        world.stored = [signal(day="2026-12-18")]                                   # five days old
        # its own day's bar dipped under the stop (before the signal): not to be judged, now or as "the last price"
        world.frames["AMD"] = bars([("2026-12-17", 130, 100, 101), ("2026-12-18", 111, 105, 108)])
        assert lb.check_outcomes() == 0 and world.stored[0]["outcome"] is None

    def test_a_signal_made_before_the_open_is_judged_on_that_days_session(self, world):
        world.stored = [signal(day="2026-12-22", hour=11)]                          # 06:00 New York on the 22nd
        world.frames["AMD"] = bars([("2026-12-21", 109, 105, 108), ("2026-12-22", 119, 109, 118)])
        assert lb.check_outcomes() == 1
        assert (world.stored[0]["outcome"], world.stored[0]["exit_price"]) == ("win", 118.0)

    def test_a_signal_from_today_is_left_alone(self, world):
        world.stored = [signal(day="2026-12-23")]
        world.frames["AMD"] = bars([("2026-12-22", 200, 1, 100)])
        assert lb.check_outcomes() == 0 and world.asked == []

    def test_a_resolved_signal_is_not_touched_again(self, world):
        world.stored = [signal(outcome="loss", exit_price=106.0)]
        assert lb.check_outcomes() == 0 and world.asked == [] and world.saved == []

    @pytest.mark.parametrize("frame", [None, pd.DataFrame(), RuntimeError("alpaca down")])
    def test_no_bars_resolves_nothing(self, world, frame):
        world.stored = [signal()]
        world.frames["AMD"] = frame
        assert lb.check_outcomes() == 0 and world.stored[0]["outcome"] is None and world.saved == []

    def test_a_record_without_a_usable_time_is_skipped(self, world):
        world.stored = [signal(recorded_at=""), signal(recorded_at="yesterday")]
        assert lb.check_outcomes() == 0


# -------------------------------------------------------------- the page

class TestWhatThePageLists:
    def test_the_newest_signals_of_either_kind_newest_first(self, world):
        """Once any signal was resolved the list held resolved ones only: the
        page's Current, P&L and PENDING columns never showed anything."""
        world.stored = [signal(symbol=f"S{n}", outcome="win" if n % 2 else None, exit_price=118.0 if n % 2 else None)
                        for n in range(30)]
        world.frames = {f"S{n}": bars([("2026-12-22", 112, 110, 111.1)]) for n in range(30)}
        got = lb.compute_leaderboard()
        assert [s["symbol"] for s in got["recent"]] == [f"S{n}" for n in range(29, 9, -1)]
        pending = [s for s in got["recent"] if s["outcome"] is None]
        assert len(pending) == 10 and all(s["current_price"] == 111.1 and s["unrealized_pnl_pct"] == 1.0 for s in pending)
        assert got["pending"] == 15 and got["resolved"] == 15 and got["total_tracked"] == 30

    def test_only_the_listed_pending_signals_are_priced(self, world):
        """Pricing every pending signal was a bar request per symbol on each view."""
        world.stored = [signal(symbol=f"S{n}") for n in range(100)]
        lb.compute_leaderboard()
        assert sorted(set(world.asked)) == sorted(f"S{n}" for n in range(80, 100))

    def test_a_sell_signals_open_result_is_signed_its_own_way(self, world):
        world.stored = [signal("SELL", entry=110.0, stop=0.0, target=0.0)]
        world.frames["AMD"] = bars([("2026-12-22", 100, 98, 99.0)])
        assert lb.compute_leaderboard()["recent"][0]["unrealized_pnl_pct"] == 10.0

    def test_with_nothing_resolved_the_list_is_the_same_shape(self, world):
        world.stored = [signal(symbol="A"), signal(symbol="B")]
        got = lb.compute_leaderboard()
        assert [s["symbol"] for s in got["recent"]] == ["B", "A"] and got["resolved"] == 0 and got["stats"] == {}

    def test_nothing_tracked(self, world):
        assert lb.compute_leaderboard()["recent"] == []

    def test_the_win_rate_counts_resolved_signals_only(self, world):
        world.stored = [signal(outcome="win"), signal(outcome="loss"), signal(outcome="win"), signal()]
        stats = lb.compute_leaderboard()["stats"]
        assert stats["win_rate"] == 66.7 and stats["total_wins"] == 2 and stats["total_losses"] == 1

    def test_an_expired_signal_is_counted_apart_from_wins_and_losses(self, world):
        world.stored = [signal(outcome="win"), signal(outcome="loss"), signal(outcome="expired", exit_price=110.0),
                        signal(outcome="expired", exit_price=109.0), signal()]
        got = lb.compute_leaderboard()
        assert (got["resolved"], got["expired"], got["pending"], got["total_tracked"]) == (2, 2, 1, 5)
        assert got["stats"]["win_rate"] == 50.0 and got["by_setup"]["breakout"] == {"total": 2, "wins": 1, "win_rate": 50.0}
        assert got["stats"]["periods"]["all"]["total"] == 2
        listed = [s["outcome"] for s in got["recent"]]
        assert listed == [None, "expired", "expired", "loss", "win"]            # still listed on the page
        assert "current_price" not in got["recent"][1]                          # and not priced like a pending one

    def test_only_expired_signals_so_far(self, world):
        world.stored = [signal(outcome="expired", exit_price=110.0)]
        got = lb.compute_leaderboard()
        assert (got["resolved"], got["expired"], got["stats"]) == (0, 1, {})
