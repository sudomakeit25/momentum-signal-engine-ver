"""The exchange calendar: half-days close at 13:00 and holidays are closed.

Every gate and bar window that assumed "weekdays, 16:00" is checked here on
2026-12-24 (a 13:00 close) and 2026-12-25 (a Friday holiday).
"""

from datetime import date, datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from src.data import sessions

ET = ZoneInfo("America/New_York")
HALF, HOLIDAY, FULL = date(2026, 12, 24), date(2026, 12, 25), date(2026, 12, 23)
SPECIAL = {HALF: dtime(13, 0), HOLIDAY: None}


def at(day, h, m):
    return datetime(day.year, day.month, day.day, h, m, tzinfo=ET)


def bars(day, start=(4, 0), end=(20, 0), price=100.0):
    """Five-minute bars for one day, pre-market to after-hours, UTC index."""
    first = datetime(day.year, day.month, day.day, *start, tzinfo=ET)
    last = datetime(day.year, day.month, day.day, *end, tzinfo=ET)
    idx = pd.date_range(first, last, freq="5min", inclusive="left").tz_convert("UTC")
    return pd.DataFrame({"open": price, "high": price + 0.2, "low": price - 0.2, "close": price,
                         "volume": 1000.0}, index=idx)


class TestCloseOf:
    def test_a_normal_day_a_half_day_a_holiday_and_a_weekend(self, calendar):
        calendar(SPECIAL)
        assert sessions.close_of(FULL) == dtime(16, 0)
        assert sessions.close_of(HALF) == dtime(13, 0)
        assert sessions.close_of(HOLIDAY) is None
        assert sessions.close_of(date(2026, 12, 26)) is None            # Saturday
        assert sessions.is_session(HALF) and not sessions.is_session(HOLIDAY)

    def test_a_datetime_is_accepted(self, calendar):
        calendar(SPECIAL)
        assert sessions.close_of(datetime(2026, 12, 24, 11, 0)) == dtime(13, 0)

    def test_one_read_covers_the_days_around(self, calendar):
        asked = calendar(SPECIAL)
        for d in (HALF, FULL, HOLIDAY, HALF - timedelta(days=40), HALF + timedelta(days=10)):
            sessions.close_of(d)
        assert len(asked) == 1
        start, end = asked[0]
        assert start == HALF - timedelta(days=sessions.BACK_DAYS) and end == HALF + timedelta(days=sessions.AHEAD_DAYS)

    def test_a_day_outside_what_was_read_widens_the_range_once(self, calendar):
        asked = calendar(SPECIAL)
        old = HALF - timedelta(days=200)
        sessions.close_of(HALF)
        sessions.close_of(old)
        sessions.close_of(HALF)                      # still known: no third read
        sessions.close_of(old)
        assert len(asked) == 2
        assert asked[1] == (old - timedelta(days=sessions.BACK_DAYS), HALF + timedelta(days=sessions.AHEAD_DAYS))

    def test_unreadable_falls_back_to_weekdays_and_is_asked_again_later(self, monkeypatch):
        calls = []

        def down(start, end):
            calls.append(start)
            raise RuntimeError("calendar down")

        monkeypatch.setattr(sessions, "_read", down)
        assert sessions.close_of(HALF) == dtime(16, 0)                  # the old assumption
        assert sessions.close_of(HOLIDAY) == dtime(16, 0)
        assert sessions.close_of(date(2026, 12, 26)) is None
        assert len(calls) == 1                                          # not asked on every call
        monkeypatch.setattr(sessions, "_retry_at", 0.0)                 # RETRY_SECONDS later
        assert sessions.close_of(HALF) == dtime(16, 0)
        assert len(calls) == 2

    def test_a_calendar_that_comes_back_is_used(self, monkeypatch, calendar):
        monkeypatch.setattr(sessions, "_read", lambda s, e: (_ for _ in ()).throw(RuntimeError("down")))
        assert sessions.close_of(HALF) == dtime(16, 0)
        calendar(SPECIAL)
        assert sessions.close_of(HALF) == dtime(13, 0)

    def test_an_empty_answer_counts_as_unreadable(self, monkeypatch):
        """The real reader raises on an empty calendar, so "no sessions at
        all" is never taken for a run of holidays."""
        class Client:
            def get_calendar(self, req):
                return []

        from src.data import client
        monkeypatch.undo()                                              # the real sessions._read
        monkeypatch.setattr(sessions, "_closes", {})
        monkeypatch.setattr(sessions, "_known", None)
        monkeypatch.setattr(sessions, "_retry_at", 0.0)
        monkeypatch.setattr(client, "_get_trading_client", lambda: Client())
        assert sessions.close_of(HALF) == dtime(16, 0) and sessions._known is None

    def test_the_real_reader_takes_each_days_close(self, monkeypatch):
        class Day:
            def __init__(self, d, close):
                self.date, self.close = d, datetime.combine(d, close)

        class Client:
            def get_calendar(self, req):
                self.asked = (req.start, req.end)
                return [Day(FULL, dtime(16, 0)), Day(HALF, dtime(13, 0))]

        from src.data import client
        fake = Client()
        monkeypatch.undo()
        monkeypatch.setattr(sessions, "_closes", {})
        monkeypatch.setattr(sessions, "_known", None)
        monkeypatch.setattr(sessions, "_retry_at", 0.0)
        monkeypatch.setattr(client, "_get_trading_client", lambda: fake)
        assert sessions.close_of(HALF) == dtime(13, 0)
        assert sessions.close_of(FULL) == dtime(16, 0)
        assert sessions.close_of(HOLIDAY) is None                       # in range, not listed
        assert fake.asked == (HALF - timedelta(days=sessions.BACK_DAYS), HALF + timedelta(days=sessions.AHEAD_DAYS))

    @pytest.mark.parametrize("h,m,expected", [(9, 29, False), (9, 30, True), (12, 59, True), (13, 0, False), (15, 0, False)])
    def test_is_open_on_a_half_day(self, calendar, h, m, expected):
        calendar(SPECIAL)
        assert sessions.is_open(at(HALF, h, m)) is expected

    def test_is_open_reads_a_naive_time_as_utc(self, calendar):
        calendar(SPECIAL)
        assert sessions.is_open(datetime(2026, 12, 24, 17, 30)) is True     # 12:30 New York
        assert sessions.is_open(datetime(2026, 12, 24, 18, 30)) is False    # 13:30 New York


class TestConcurrentReads:
    """The calendar request can take a minute when Alpaca does not answer;
    the lock must not be held across it."""

    def _slow(self, monkeypatch, seconds, answer=None, fail=False):
        import threading
        import time
        started, release, calls = threading.Event(), threading.Event(), []

        def read(start, end):
            calls.append((start, end))
            started.set()
            release.wait(seconds)
            if fail:
                raise RuntimeError("calendar down")
            return answer if answer is not None else {HALF: dtime(13, 0), FULL: dtime(16, 0)}

        monkeypatch.setattr(sessions, "_read", read)
        return started, release, calls

    def test_a_second_caller_does_not_wait_for_a_slow_read(self, monkeypatch):
        import threading
        import time
        monkeypatch.setattr(sessions, "WAIT_SECONDS", 0.2)
        started, release, calls = self._slow(monkeypatch, 10)
        first = {}
        t = threading.Thread(target=lambda: first.setdefault("close", sessions.close_of(HALF)), daemon=True)
        t.start()
        assert started.wait(2)
        began = time.monotonic()
        assert sessions.close_of(HALF) == dtime(16, 0)                   # the fallback, after WAIT_SECONDS
        assert 0.15 < time.monotonic() - began < 2.0
        assert len(calls) == 1                                           # and it did not start a second request
        release.set()
        t.join(2)
        assert first["close"] == dtime(13, 0)
        assert sessions.close_of(HALF) == dtime(13, 0)                   # the answer is there for everyone now

    def test_one_who_asks_about_many_days_waits_once(self, monkeypatch):
        """The VIX cards ask about twenty days for one answer: with five seconds for each, a calendar that hung for forty
        held every thread of the server that long."""
        import threading
        import time
        monkeypatch.setattr(sessions, "WAIT_SECONDS", 0.2)
        started, release, calls = self._slow(monkeypatch, 10)
        t = threading.Thread(target=lambda: sessions.close_of(HALF), daemon=True)
        t.start()
        assert started.wait(2)
        began = time.monotonic()
        assert [sessions.close_of(FULL) for _ in range(20)] == [dtime(16, 0)] * 20
        assert time.monotonic() - began < 1.0 and len(calls) == 1        # not twenty times 0.2
        release.set()
        t.join(2)

    def test_a_second_caller_gets_the_answer_of_a_quick_read(self, monkeypatch):
        import threading
        started, release, calls = self._slow(monkeypatch, 10)
        got = {}
        t1 = threading.Thread(target=lambda: got.setdefault("a", sessions.close_of(HALF)), daemon=True)
        t1.start()
        assert started.wait(2)
        t2 = threading.Thread(target=lambda: got.setdefault("b", sessions.close_of(HALF)), daemon=True)
        t2.start()
        release.set()                                                    # the read finishes while the second waits
        t1.join(2)
        t2.join(2)
        assert got == {"a": dtime(13, 0), "b": dtime(13, 0)} and len(calls) == 1

    def test_the_lock_is_free_while_alpaca_is_asked(self, monkeypatch):
        import threading
        started, release, _ = self._slow(monkeypatch, 10)
        t = threading.Thread(target=lambda: sessions.close_of(HALF), daemon=True)
        t.start()
        assert started.wait(2)
        assert sessions._lock.acquire(timeout=0.5)
        sessions._lock.release()
        assert sessions._reading is True
        release.set()
        t.join(2)
        assert sessions._reading is False

    def test_a_failed_read_frees_the_next_one(self, monkeypatch, calendar):
        started, release, calls = self._slow(monkeypatch, 0, fail=True)
        assert sessions.close_of(HALF) == dtime(16, 0)
        assert sessions._reading is False and len(calls) == 1
        assert sessions.close_of(HALF) == dtime(16, 0) and len(calls) == 1    # inside the retry pause
        calendar(SPECIAL)                                                      # the pause over, the calendar back
        assert sessions.close_of(HALF) == dtime(13, 0)

    def test_a_read_that_dies_does_not_leave_everyone_waiting(self, monkeypatch):
        class Stop(BaseException):
            pass

        def read(start, end):
            raise Stop()

        monkeypatch.setattr(sessions, "_read", read)
        with pytest.raises(Stop):
            sessions.close_of(HALF)
        assert sessions._reading is False


class TestPreMarketHours:
    @pytest.mark.parametrize("h,m,expected", [(3, 59, False), (4, 0, True), (9, 0, True), (12, 59, True), (13, 0, False),
                                              (14, 30, False), (15, 59, False)])
    def test_half_day(self, calendar, h, m, expected):
        from src.scanner import premarket
        calendar(SPECIAL)
        assert premarket.in_scan_hours(at(HALF, h, m)) is expected

    @pytest.mark.parametrize("h,m,expected", [(4, 0, True), (13, 0, True), (15, 59, True), (16, 0, False)])
    def test_full_day_is_unchanged(self, calendar, h, m, expected):
        from src.scanner import premarket
        calendar(SPECIAL)
        assert premarket.in_scan_hours(at(FULL, h, m)) is expected

    def test_not_on_a_holiday_or_a_weekend(self, calendar):
        from src.scanner import premarket
        calendar(SPECIAL)
        assert not premarket.in_scan_hours(at(HOLIDAY, 9, 0))
        assert not premarket.in_scan_hours(at(date(2026, 12, 26), 9, 0))

    def test_the_background_loop_uses_it(self):
        import inspect
        import src.main as main
        src = inspect.getsource(main._refresh_loop)
        assert "if premarket.in_scan_hours(et_now):" in src and "premarket.CLOSE" not in src

    def test_the_page_says_holiday_and_after_the_half_day_close(self, calendar, monkeypatch):
        from src.scanner import premarket
        calendar(SPECIAL)
        monkeypatch.setattr(premarket, "_cache", {})
        got = premarket.scan_premarket_gaps(now=at(HOLIDAY, 9, 0))
        assert got["phase"] == "closed" and got["gaps"] == [] and "holiday" in got["notes"][0].lower()
        # after 13:00 on the half-day the session is over
        monkeypatch.setattr(premarket, "_reporters", lambda today: {})
        monkeypatch.setattr(premarket.client, "get_intraday_multi_bars", lambda *a, **k: {})
        monkeypatch.setattr(premarket.client, "get_multi_bars", lambda *a, **k: {})
        assert premarket.scan_premarket_gaps(symbols=["AAA"], now=at(HALF, 13, 30))["phase"] == "after"
        assert premarket.scan_premarket_gaps(symbols=["AAA"], now=at(HALF, 12, 30))["phase"] == "open"
        assert premarket.scan_premarket_gaps(symbols=["AAA"], now=at(FULL, 13, 30))["phase"] == "open"


class TestIntradayLoopGate:
    """src.main._is_market_hours_et: 9:35 to 15 minutes before the close."""

    @pytest.mark.parametrize("h,m,expected", [
        (9, 34, False), (9, 35, True), (12, 0, True), (12, 45, True), (12, 46, False), (13, 0, False),
        (14, 0, False), (15, 45, False)])
    def test_half_day(self, calendar, h, m, expected):
        from src.main import _is_market_hours_et
        calendar(SPECIAL)
        assert _is_market_hours_et(at(HALF, h, m).astimezone(timezone.utc)) is expected

    @pytest.mark.parametrize("h,m,expected", [(9, 35, True), (12, 46, True), (15, 45, True), (15, 46, False)])
    def test_full_day_is_unchanged(self, calendar, h, m, expected):
        from src.main import _is_market_hours_et
        calendar(SPECIAL)
        assert _is_market_hours_et(at(FULL, h, m).astimezone(timezone.utc)) is expected

    def test_a_weekday_holiday_is_closed_all_day(self, calendar):
        from src.main import _is_market_hours_et
        calendar(SPECIAL)
        assert not any(_is_market_hours_et(at(HOLIDAY, h, 0).astimezone(timezone.utc)) for h in range(9, 16))


class TestBarWindows:
    def test_session_bars_stop_at_1_pm_on_a_half_day(self, calendar):
        from src.scanner.intraday_movers import session_bars
        calendar(SPECIAL)
        got = session_bars(bars(HALF), now=at(HALF, 14, 0))
        assert got.index[0].time() == dtime(9, 30) and got.index[-1].time() == dtime(12, 55)
        assert len(got) == 42                                           # 3.5 hours of 5-minute bars

    def test_session_bars_on_a_full_day_are_unchanged(self, calendar):
        from src.scanner.intraday_movers import session_bars
        calendar(SPECIAL)
        got = session_bars(bars(FULL), now=at(FULL, 16, 30))
        assert got.index[0].time() == dtime(9, 30) and got.index[-1].time() == dtime(15, 55) and len(got) == 78

    def test_the_pattern_window_has_no_after_hours_bars_on_a_half_day(self, calendar):
        from src.scanner.intraday_patterns import session_window
        calendar(SPECIAL)
        got = session_window(bars(HALF), 90, 5, now=at(HALF, 14, 10))
        assert got.index[-1].time() == dtime(12, 55)
        assert all(t < dtime(13, 0) for t in got.index.time)

    def test_no_pattern_is_found_in_the_trades_after_a_half_day_close(self, calendar):
        """The reported case: a V in the after-hours bars from 13:00 to 14:10."""
        from src.scanner import intraday_patterns as ip
        calendar(SPECIAL)
        df = bars(HALF, end=(14, 10))                 # what the loop has at about 14:25
        local = df.index.tz_convert(ET)
        # flat until 13:00, then 6% down by 13:35 and all the way back by 14:05
        after = [(t.hour * 60 + t.minute) - 13 * 60 for t in local]
        price = [100.0 if a <= 0 else (100.0 - 6.0 * a / 35 if a <= 35 else min(94.0 + 6.0 * (a - 35) / 30, 100.0))
                 for a in after]
        df["close"] = price
        df["open"] = [price[0]] + price[:-1]
        df["high"] = [max(o, c) + 0.05 for o, c in zip(df["open"], df["close"])]
        df["low"] = [min(o, c) - 0.05 for o, c in zip(df["open"], df["close"])]
        df["volume"] = 500_000.0
        now = at(HALF, 14, 25)
        window = ip.session_window(df, ip.DEFAULT_WINDOW_MINUTES, ip.DEFAULT_TIMEFRAME_MINUTES, now=now)
        assert window.index[-1].time() == dtime(12, 55)
        assert ip.detect_v_reversal(window, "AAA") is None
        # the control: the same bars read as a full day do hold a V
        calendar({})
        full = ip.session_window(df, ip.DEFAULT_WINDOW_MINUTES, ip.DEFAULT_TIMEFRAME_MINUTES, now=now)
        assert full.index[-1].time() == dtime(14, 5)
        assert ip.detect_v_reversal(full, "AAA") is not None

    def test_chop_frame_stops_at_1_pm_on_a_half_day(self, calendar):
        from src.scanner import chop
        calendar(SPECIAL)
        half, full = chop.session_frame(bars(HALF)), chop.session_frame(bars(FULL))
        assert half.index[-1].time() == dtime(12, 55) and len(half) == 42
        assert full.index[-1].time() == dtime(15, 55) and len(full) == 78

    def test_is_market_hours(self, calendar):
        from src.scanner.intraday_movers import is_market_hours
        calendar(SPECIAL)
        assert is_market_hours(at(HALF, 12, 0)) and is_market_hours(at(HALF, 13, 0))
        assert not is_market_hours(at(HALF, 13, 1)) and not is_market_hours(at(HALF, 15, 0))
        assert is_market_hours(at(FULL, 15, 0)) and not is_market_hours(at(HOLIDAY, 11, 0))

    def test_buy_check_hours(self, calendar):
        from src.scanner import buy_check
        calendar(SPECIAL)
        assert buy_check._session_open(at(HALF, 9, 35)) and buy_check._session_open(at(HALF, 12, 44))
        assert not buy_check._session_open(at(HALF, 12, 45)) and not buy_check._session_open(at(HALF, 14, 0))
        assert not buy_check._session_open(at(HALF, 9, 34))
        assert buy_check._session_open(at(FULL, 15, 44)) and not buy_check._session_open(at(FULL, 15, 45))
        assert not buy_check._session_open(at(HOLIDAY, 11, 0))


class TestScorecardOnAHalfDay:
    def _record(self, when, **over):
        r = {"id": "x", "date": when.date().isoformat(), "ts": when.isoformat(), "symbol": "AAA", "kind": "v_reversal",
             "direction": "up", "price": 100.0, "stop": 99.0, "target": None, "priced": "live", "outcome": {}}
        r.update(over)
        return r

    def _day(self, moves):
        """Five-minute bars for the half-day; `moves` maps HH:MM to (low, close)."""
        df = bars(HALF)
        local = df.index.tz_convert(ET)
        for i, t in enumerate(local):
            key = t.strftime("%H:%M")
            if key in moves:
                low, close = moves[key]
                df.iloc[i, df.columns.get_loc("low")] = low
                df.iloc[i, df.columns.get_loc("close")] = close
        return df

    def _daily(self, close):
        idx = pd.DatetimeIndex([pd.Timestamp("2026-12-23 05:00", tz="UTC"), pd.Timestamp("2026-12-24 05:00", tz="UTC"),
                                pd.Timestamp("2026-12-28 05:00", tz="UTC")])
        return pd.DataFrame({"open": [100.0, 100.0, 101.0], "close": [100.0, close, 102.0]}, index=idx)

    def test_an_after_hours_print_does_not_touch_the_stop(self, calendar):
        from src.scanner import scorecard as sc
        calendar(SPECIAL)
        rec = self._record(at(HALF, 11, 0))
        # 14:00, an hour after the close: one thin print under the stop
        out = sc.evaluate(rec, self._day({"14:00": (98.0, 100.0)}), self._daily(100.5), today=date(2026, 12, 28))
        assert out["first_touch"] != "stop"
        assert out["eod"] == pytest.approx(0.5)                          # the 13:00 close, not an after-hours bar

    def test_the_same_print_before_the_close_does(self, calendar):
        from src.scanner import scorecard as sc
        calendar(SPECIAL)
        rec = self._record(at(HALF, 11, 0))
        out = sc.evaluate(rec, self._day({"12:30": (98.0, 100.0)}), self._daily(100.5), today=date(2026, 12, 28))
        assert out["first_touch"] == "stop"

    def test_one_hour_later_is_not_measured_past_the_close(self, calendar):
        from src.scanner import scorecard as sc
        calendar(SPECIAL)
        rec = self._record(at(HALF, 12, 20))
        out = sc.evaluate(rec, self._day({"13:20": (99.5, 104.0)}), self._daily(100.5), today=date(2026, 12, 28))
        assert "m15" in out and "h1" not in out                          # 13:20 is after the close

    def test_no_real_entry_after_the_close(self, calendar):
        from src.scanner import scorecard as sc
        calendar(SPECIAL)
        rec = self._record(at(HALF, 13, 30), priced="bar", kind="breakout")
        assert sc.real_entry(rec, bars(HALF), today=date(2026, 12, 28)) == {"price": None, "at": None}
        before = self._record(at(HALF, 12, 0), priced="bar", kind="breakout")
        got = sc.real_entry(before, bars(HALF), today=date(2026, 12, 28))
        assert got["price"] == 100.0 and "T12:" in got["at"]

    def test_last_bar_and_close_helpers(self, calendar):
        from src.scanner import scorecard as sc
        calendar(SPECIAL)
        assert sc._close_of(HALF) == dtime(13, 0) and sc._last_bar(HALF) == dtime(12, 55)
        assert sc._close_of(FULL) == dtime(16, 0) and sc._last_bar(FULL) == dtime(15, 55)
        assert sc._close_of(HOLIDAY) == dtime(16, 0)                     # not a session: the regular close

    def test_spy_bars_stop_at_the_half_day_close(self, calendar):
        from src.scanner import scorecard as sc
        calendar(SPECIAL)
        five = pd.concat([bars(FULL), bars(HALF)])
        spy = sc.prepare_spy(five, self._daily(100.0))
        assert spy["bars"][HALF].index[-1].time() == dtime(12, 55)
        assert spy["bars"][FULL].index[-1].time() == dtime(15, 55)

    def test_an_alert_after_the_half_day_close_has_no_move_to_the_close(self, calendar):
        """At 13:30 the session is over: the day's close is behind the alert."""
        from src.scanner import scorecard as sc
        calendar(SPECIAL)
        late = self._record(at(HALF, 13, 30))
        out = sc.evaluate(late, bars(HALF), self._daily(100.5), today=date(2026, 12, 29))
        assert "eod" not in out and "m15" not in out and "first_touch" not in out
        assert out["d1"] == pytest.approx(2.0)                            # the next session's close still counts
        # the control: half an hour before the close it does have one
        early = self._record(at(HALF, 12, 30))
        assert sc.evaluate(early, bars(HALF), self._daily(100.5), today=date(2026, 12, 28))["eod"] == pytest.approx(0.5)

    def test_spy_windows_end_with_the_half_day(self, calendar):
        from src.scanner import scorecard as sc
        calendar(SPECIAL)
        assert sc._spy_can("m15", at(HALF, 12, 40)) is True               # 12:55, the last bar
        assert sc._spy_can("m15", at(HALF, 12, 41)) is False
        assert sc._spy_can("h1", at(HALF, 11, 55)) is True
        assert sc._spy_can("h1", at(HALF, 12, 20)) is False               # 13:20 is after the close
        assert sc._spy_can("h1", at(FULL, 12, 20)) is True                # a full day: unchanged
        assert sc._spy_can("eod", at(HALF, 12, 59)) is True

    def test_a_half_day_record_stops_asking_for_bars_it_can_never_get(self, calendar, monkeypatch):
        """Alerted at 12:20 on a half-day: no 1-hour result can come (13:20 is
        after the close), so once the rest is in no 5-minute bars are fetched."""
        from src.scanner import scorecard as sc
        calendar(SPECIAL)
        monkeypatch.setattr(sc, "_regrade_retry_at", {})
        r = self._record(at(HALF, 12, 20), id="2026-12-24:AAA:v_reversal:up", final=False,
                         outcome={"m15": 0.4, "first_touch": "neither"})
        store = [r]
        monkeypatch.setattr(sc, "_load", lambda: [dict(x, outcome=dict(x.get("outcome") or {})) for x in store])
        monkeypatch.setattr(sc, "_save", lambda recs: store.__setitem__(slice(None), recs))
        monkeypatch.setattr(sc, "_spy_data", lambda: None)
        asked = []
        monkeypatch.setattr(sc.client, "get_multi_bars",
                            lambda symbols, timeframe=None, days=None, **kw: asked.append(str(timeframe)) or {})
        monkeypatch.setattr(sc, "_last_refresh", 0.0)
        sc.refresh_outcomes(now=at(date(2026, 12, 28), 10, 0))
        assert asked and not any("Min" in tf for tf in asked)
        # the control: the same alert on a full day still waits for its 1-hour result
        full = self._record(at(FULL, 12, 20), id="2026-12-23:AAA:v_reversal:up", final=False,
                            outcome={"m15": 0.4, "first_touch": "neither"})
        store[:] = [full]
        asked.clear()
        monkeypatch.setattr(sc, "_last_refresh", 0.0)
        sc.refresh_outcomes(now=at(date(2026, 12, 28), 10, 0))
        assert any("Min" in tf for tf in asked)

    def test_a_half_day_record_late_in_the_session_needs_no_first_touch_bars(self, calendar, monkeypatch):
        """At 12:55 or later nothing of the session is left to walk."""
        from src.scanner import scorecard as sc
        calendar(SPECIAL)
        monkeypatch.setattr(sc, "_regrade_retry_at", {})
        r = self._record(at(HALF, 12, 56), id="2026-12-24:AAA:v_reversal:up", final=False, outcome={})
        store = [r]
        monkeypatch.setattr(sc, "_load", lambda: [dict(x, outcome=dict(x.get("outcome") or {})) for x in store])
        monkeypatch.setattr(sc, "_save", lambda recs: store.__setitem__(slice(None), recs))
        monkeypatch.setattr(sc, "_spy_data", lambda: None)
        asked = []
        monkeypatch.setattr(sc.client, "get_multi_bars",
                            lambda symbols, timeframe=None, days=None, **kw: asked.append(str(timeframe)) or {})
        monkeypatch.setattr(sc, "_last_refresh", 0.0)
        sc.refresh_outcomes(now=at(date(2026, 12, 28), 10, 0))
        assert asked and not any("Min" in tf for tf in asked)


def test_display_numbers_never_carry_nan():
    from src.trading import paper
    assert paper._num("nan") == 0.0 and paper._num("inf") == 0.0 and paper._num(None) == 0.0
    assert paper._num("abc") == 0.0 and paper._num("12.5") == 12.5 and paper._num(-3) == -3.0


class TestKnown:
    def test_known_only_once_the_calendar_was_read(self, calendar, monkeypatch):
        assert sessions.known(HALF) is False                             # nothing asked yet
        monkeypatch.setattr(sessions, "_read", lambda s, e: (_ for _ in ()).throw(RuntimeError("down")))
        assert sessions.close_of(HALF) == dtime(16, 0) and sessions.known(HALF) is False      # a fallback
        calendar(SPECIAL)
        assert sessions.close_of(HALF) == dtime(13, 0) and sessions.known(HALF) is True
        assert sessions.known(datetime(2026, 12, 24, 9, 0)) is True
        assert sessions.known(HALF - timedelta(days=400)) is False       # outside what was read

    def test_the_scorecard_does_not_grade_with_the_fallback_close(self, monkeypatch):
        """A grade is kept for good: with the calendar unreadable a half-day
        would be graded to 16:00, after-hours bars included."""
        from src.scanner import scorecard as sc
        monkeypatch.setattr(sessions, "_read", lambda s, e: (_ for _ in ()).throw(RuntimeError("down")))
        store = [{"id": "2026-12-24:AAA:v_reversal:up", "date": "2026-12-24", "ts": at(HALF, 12, 30).isoformat(),
                  "symbol": "AAA", "kind": "v_reversal", "direction": "up", "price": 100.0, "stop": 99.0,
                  "target": None, "priced": "live", "outcome": {}, "final": False}]
        asked, saved = [], []
        monkeypatch.setattr(sc, "_load", lambda: [dict(x, outcome=dict(x["outcome"])) for x in store])
        monkeypatch.setattr(sc, "_save", lambda recs: saved.append(recs))
        monkeypatch.setattr(sc, "_spy_data", lambda: None)
        monkeypatch.setattr(sc, "_regrade_retry_at", {})
        monkeypatch.setattr(sc.client, "get_multi_bars",
                            lambda symbols, timeframe=None, days=None, **kw: asked.append(str(timeframe)) or {})
        monkeypatch.setattr(sc, "_last_refresh", 0.0)
        assert sc.refresh_outcomes(now=at(date(2026, 12, 28), 10, 0)) == 0
        assert asked == [] and saved == []                               # nothing fetched, nothing written

    def test_the_scorecard_grades_once_the_calendar_is_read(self, calendar, monkeypatch):
        from src.scanner import scorecard as sc
        calendar(SPECIAL)
        store = [{"id": "2026-12-24:AAA:v_reversal:up", "date": "2026-12-24", "ts": at(HALF, 12, 30).isoformat(),
                  "symbol": "AAA", "kind": "v_reversal", "direction": "up", "price": 100.0, "stop": 99.0,
                  "target": None, "priced": "live", "outcome": {}, "final": False}]
        asked = []
        monkeypatch.setattr(sc, "_load", lambda: [dict(x, outcome=dict(x["outcome"])) for x in store])
        monkeypatch.setattr(sc, "_save", lambda recs: store.__setitem__(slice(None), recs))
        monkeypatch.setattr(sc, "_spy_data", lambda: None)
        monkeypatch.setattr(sc, "_regrade_retry_at", {})
        monkeypatch.setattr(sc.client, "get_multi_bars",
                            lambda symbols, timeframe=None, days=None, **kw: asked.append(str(timeframe)) or {})
        monkeypatch.setattr(sc, "_last_refresh", 0.0)
        sc.refresh_outcomes(now=at(date(2026, 12, 28), 10, 0))
        assert asked                                                     # it went on to fetch prices
