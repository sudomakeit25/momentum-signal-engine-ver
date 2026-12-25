"""Recent performance: the day-by-day table, peer comparison over the same
window, and big-day headlines. No network."""

from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest

from src.scanner import recent_performance as rp


def _days(n, end=date(2026, 11, 10)):
    """The last n weekdays ending at `end`, oldest first."""
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return out[::-1]


def bars(closes, volumes=None, end=date(2026, 11, 10), tz=True):
    days = _days(len(closes), end)
    idx = pd.DatetimeIndex([datetime(d.year, d.month, d.day, 5, tzinfo=timezone.utc) for d in days])
    if not tz:
        idx = pd.DatetimeIndex([datetime(d.year, d.month, d.day) for d in days])
    vols = volumes or [1_000_000] * len(closes)
    return pd.DataFrame({
        "open": closes, "high": [c * 1.01 for c in closes], "low": [c * 0.99 for c in closes],
        "close": closes, "volume": vols,
    }, index=idx)


def flat_then(moves, base=100.0, lead=70, wiggle=0.5):
    """`lead` quiet sessions (alternating +/- wiggle %), then the given daily % moves."""
    closes = [base]
    for i in range(lead - 1):
        closes.append(closes[-1] * (1 + (wiggle if i % 2 else -wiggle) / 100))
    for m in moves:
        closes.append(closes[-1] * (1 + m / 100))
    return closes


class TestSummarize:
    def test_totals_match_the_closes(self):
        closes = flat_then([+5, -4, -6, -7, +14, -16, -16, +8, +12, -5])
        s = rp.summarize(bars(closes), 10)
        assert s["sessions"] == 10 and len(s["rows"]) == 10
        assert s["base_close"] == round(closes[-11], 2)
        assert s["last_close"] == round(closes[-1], 2)
        assert s["change_pct"] == pytest.approx((closes[-1] / closes[-11] - 1) * 100, abs=0.01)
        assert s["rows"][-1]["cum_pct"] == s["change_pct"]
        assert [r["change_pct"] for r in s["rows"]] == pytest.approx(
            [5, -4, -6, -7, 14, -16, -16, 8, 12, -5], abs=0.01)
        assert s["up_days"] == 4 and s["down_days"] == 6
        assert s["best_day"]["change_pct"] == pytest.approx(14, abs=0.01)
        assert s["worst_day"]["change_pct"] == pytest.approx(-16, abs=0.01)
        assert s["avg_abs_move"] == pytest.approx(9.3, abs=0.01)

    def test_dates_are_the_last_sessions_in_order(self):
        s = rp.summarize(bars(flat_then([1] * 10)), 10)
        dates = [r["date"] for r in s["rows"]]
        assert dates == sorted(dates) and dates[-1] == "2026-11-10" == s["last_date"]
        assert s["base_date"] < dates[0]
        assert all(date.fromisoformat(d).weekday() < 5 for d in dates)

    def test_reversed_and_shuffled_input_give_the_same_answer(self):
        df = bars(flat_then([+5, -4, -6, -7, +14, -16, -16, +8, +12, -5]))
        expected = rp.summarize(df, 10)
        assert rp.summarize(df.iloc[::-1], 10) == expected
        assert rp.summarize(df.sample(frac=1, random_state=7), 10) == expected

    def test_duplicate_dates_are_collapsed(self):
        df = bars(flat_then([1, 2, 3]))
        doubled = pd.concat([df, df.iloc[-2:]])
        assert rp.summarize(doubled, 3) == rp.summarize(df, 3)

    def test_timezone_naive_index_gives_the_same_dates(self):
        closes = flat_then([1, 2, 3])
        a, b = rp.summarize(bars(closes), 3), rp.summarize(bars(closes, tz=False), 3)
        assert [r["date"] for r in a["rows"]] == [r["date"] for r in b["rows"]]

    @pytest.mark.parametrize("df", [None, pd.DataFrame(), pd.DataFrame({"volume": [1, 2]})])
    def test_no_usable_bars_gives_none(self, df):
        assert rp.summarize(df, 10) is None

    def test_too_few_bars_gives_none(self):
        assert rp.summarize(bars([10.0, 11.0]), 10) is None

    def test_short_history_uses_what_exists_and_says_so(self):
        s = rp.summarize(bars([10.0, 11.0, 12.1, 12.1]), 10)
        assert s["sessions"] == 3 and s["sessions_requested"] == 10
        assert s["base_close"] == 10.0 and s["change_pct"] == pytest.approx(21.0, abs=0.01)
        assert s["typical_move"] is None and not any(r["big"] for r in s["rows"])

    @pytest.mark.parametrize("asked,used", [(0, 2), (-5, 2), (1, 2), (10, 10), (30, 30), (40, 40), (41, 40), (500, 40)])
    def test_session_count_is_clamped(self, asked, used):
        assert rp.summarize(bars(flat_then([1] * 45)), asked)["sessions"] == used

    @pytest.mark.parametrize("sessions", [10, 20, 30, 40])
    def test_each_size_the_page_offers_gives_that_many_rows_newest_last(self, sessions):
        moves = [1, -1] * 20                                          # 40 sessions after 70 quiet ones
        df = bars(flat_then(moves))
        s = rp.summarize(df, sessions)
        assert len(s["rows"]) == s["sessions"] == s["sessions_requested"] == sessions
        dates = [r["date"] for r in s["rows"]]
        assert dates == sorted(dates) and dates[-1] == "2026-11-10"
        # the window's change is measured from the close of the session before its first row
        assert s["base_close"] == pytest.approx(float(df["close"].iloc[-sessions - 1]), abs=0.01)
        assert s["rows"][-1]["cum_pct"] == s["change_pct"]

    def test_the_longest_table_still_has_a_normal_day_to_compare_with(self):
        """40 rows leave 60 earlier sessions for "a normal day" and 20 for the usual volume."""
        s = rp.summarize(bars(flat_then([1, -1] * 20, lead=62)), 40)   # 102 bars: 40 rows, 1 before, 61 earlier
        assert s["sessions"] == 40 and s["typical_move"] == pytest.approx(0.5, abs=0.01)
        assert all(r["rvol"] is not None for r in s["rows"])

    def test_a_stock_with_less_history_than_asked_for_says_so(self):
        s = rp.summarize(bars(flat_then([1] * 5, lead=20)), 40)       # 25 bars
        assert s["sessions"] == 24 and s["sessions_requested"] == 40 and len(s["rows"]) == 24

    def test_the_bars_asked_for_always_cover_the_longest_table(self):
        """The fetch is in calendar days; the fewest sessions it can hold (asked
        before the open, over a stretch with holidays) must cover 40 rows, the
        session before them and the 60 before that."""
        holidays = pd.to_datetime([
            "2026-07-03", "2026-09-07", "2026-11-26", "2026-12-25", "2027-01-01", "2027-01-18", "2027-02-15",
            "2027-03-26", "2027-05-31", "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24",
        ])
        fewest = min(
            len(pd.bdate_range(end - pd.Timedelta(days=rp._HISTORY_DAYS - 1), end - pd.Timedelta(days=1)).difference(holidays))
            for end in pd.date_range("2026-07-01", "2027-12-31") if end.dayofweek < 5 and end not in holidays
        )
        assert fewest >= rp.MAX_SESSIONS + 1 + rp._TYPICAL_LOOKBACK

    def test_bad_rows_are_dropped_not_fatal(self):
        df = bars(flat_then([1, 2, 3]))
        df.iloc[-2, df.columns.get_loc("close")] = float("nan")
        df.iloc[-5, df.columns.get_loc("close")] = 0.0
        s = rp.summarize(df, 3)
        assert s is not None and all(r["close"] > 0 for r in s["rows"])

    def test_volume_is_compared_with_the_prior_twenty_sessions(self):
        closes = flat_then([1, 1])
        vols = [1_000_000] * (len(closes) - 1) + [3_000_000]
        s = rp.summarize(bars(closes, vols), 2)
        assert s["rows"][-1]["rvol"] == 3.0 and s["rows"][-2]["rvol"] == 1.0

    def test_missing_or_zero_volume_gives_no_ratio(self):
        closes = flat_then([1, 1])
        s = rp.summarize(bars(closes, [0] * len(closes)), 2)
        assert all(r["rvol"] is None for r in s["rows"])
        df = bars(closes).drop(columns=["volume"])
        s = rp.summarize(df, 2)
        assert all(r["rvol"] is None and r["volume"] is None for r in s["rows"])

    def test_range_position(self):
        s = rp.summarize(bars(flat_then([-10, -10, +5])), 3)
        assert 0 < s["range_pos"] < 50
        assert s["low_date"] <= s["last_date"] and s["high"] > s["low"]

    def test_flat_prices_do_not_divide_by_zero(self):
        df = bars([50.0] * 30)
        df["high"] = df["low"] = df["close"]
        s = rp.summarize(df, 5)
        assert s["change_pct"] == 0 and s["range_pos"] is None
        assert s["up_days"] == 0 and s["down_days"] == 0 and not any(r["big"] for r in s["rows"])


class TestBigDays:
    def test_flags_moves_of_twice_a_normal_day(self):
        # A normal day is 0.5%; 3% and -4% are big, 0.6% is not.
        s = rp.summarize(bars(flat_then([0.6, 3, -4, 0.4])), 4)
        assert [r["big"] for r in s["rows"]] == [False, True, True, False]
        assert s["typical_move"] == pytest.approx(0.5, abs=0.01)

    def test_the_line_is_twice_a_normal_day_not_more(self):
        # A normal day is 0.5%, so the line is 1%: 0.9% is under it; 1.1%, 1.5% and -1.2% are over.
        s = rp.summarize(bars(flat_then([0.9, 1.1, 1.5, -1.2])), 4)
        assert [r["big"] for r in s["rows"]] == [False, True, True, True]

    def test_every_day_that_meets_the_rule_is_marked_however_many(self):
        """Only the five largest were marked, so a longer table had days that
        met the rule the page prints and carried no mark."""
        s = rp.summarize(bars(flat_then([5, -9, 6, -7, 8, -3, 4, 0.6])), 8)
        flagged = [r["change_pct"] for r in s["rows"] if r["big"]]
        assert sorted(abs(x) for x in flagged) == pytest.approx([3, 4, 5, 6, 7, 8, 9], abs=0.01)

    def test_forty_rows_mark_every_big_day_among_them(self):
        moves = [3, -3] * 6 + [0.4, -0.4] * 14                       # 12 big days, then 28 ordinary ones
        s = rp.summarize(bars(flat_then(moves)), 40)
        assert s["sessions"] == 40 and sum(r["big"] for r in s["rows"]) == 12

    def test_a_normal_day_is_taken_from_the_sixty_sessions_before_the_window(self):
        """Sixty sessions, no more and no fewer."""
        window = [1, -1] * 5
        # 40 wild sessions (5%), then 60 quiet ones (0.5%), then the window: the wild ones are
        # outside the sixty and do not count
        outside = rp.summarize(bars(flat_then([5, -5] * 20 + [0.5, -0.5] * 30 + window, lead=5)), 10)
        assert outside["typical_move"] == pytest.approx(0.5, abs=0.01)
        # 40 wild sessions, then 20 quiet ones, then the window: the sixty are 40 wild and 20
        # quiet, so the middle one is wild (the last forty alone would say 2.75)
        inside = rp.summarize(bars(flat_then([5, -5] * 20 + [0.5, -0.5] * 10 + window, lead=30)), 10)
        assert inside["typical_move"] == pytest.approx(5.0, abs=0.01)

    def test_a_volatile_stock_needs_a_bigger_move(self):
        # A normal day is 5%, so a 6% day is ordinary for this stock.
        s = rp.summarize(bars(flat_then([6, -6], wiggle=5)), 2)
        assert not any(r["big"] for r in s["rows"])

    def test_normal_day_is_measured_before_the_window_only(self):
        # Ten wild days inside the window must not raise their own bar.
        s = rp.summarize(bars(flat_then([10, -10] * 5)), 10)
        assert s["typical_move"] == pytest.approx(0.5, abs=0.01)
        assert sum(r["big"] for r in s["rows"]) == 10                 # every one of them, not the largest five


class TestChangeBetween:
    def test_same_window_as_the_main_symbol(self):
        closes = flat_then([1] * 10)
        df = bars(closes)
        days = _days(len(closes))
        assert rp.change_between(df, days[-11], days[-1]) == pytest.approx(
            (closes[-1] / closes[-11] - 1) * 100, abs=0.01)

    def test_a_missing_session_uses_the_close_before_it(self):
        closes = flat_then([1] * 10)
        df = bars(closes)
        days = _days(len(closes))
        gap = df.drop(df.index[-11])               # peer did not trade on the base date
        assert rp.change_between(gap, days[-11], days[-1]) == pytest.approx(
            (closes[-1] / closes[-12] - 1) * 100, abs=0.01)

    def test_stale_peer_is_left_out(self):
        df = bars(flat_then([1] * 10), end=date(2026, 9, 30))
        assert rp.change_between(df, date(2026, 10, 27), date(2026, 11, 10)) is None

    def test_reversed_dates_and_empty_input(self):
        df = bars(flat_then([1] * 10))
        assert rp.change_between(df, date(2026, 11, 10), date(2026, 10, 27)) is None
        assert rp.change_between(None, date(2026, 10, 27), date(2026, 11, 10)) is None
        assert rp.change_between(pd.DataFrame(), date(2026, 10, 27), date(2026, 11, 10)) is None

    def test_window_before_the_data_starts(self):
        df = bars([10.0, 11.0, 12.0])
        assert rp.change_between(df, date(2020, 1, 2), date(2020, 1, 10)) is None


class TestPeers:
    def test_narrow_group_wins(self):
        group, peers = rp.peers_for("CLSK")
        assert group == "crypto_miners" and "CLSK" not in peers
        assert peers[:2] == ["RIOT", "MARA"] and len(peers) == 4

    def test_unknown_symbol_has_no_peers(self):
        assert rp.peers_for("ZZZZZ") == (None, [])

    def test_survives_the_sector_list_failing(self, monkeypatch):
        from src.scanner import spike_reversal as sr

        def boom():
            raise RuntimeError("no sectors")

        monkeypatch.setattr(sr, "peer_groups", boom)
        assert rp.peers_for("CLSK")[0] == "crypto_miners"

    @pytest.mark.parametrize("raw,expected", [
        ("riot, mara", ["RIOT", "MARA"]),
        ("RIOT;MARA RIOT", ["RIOT", "MARA"]),
        ("CLSK,RIOT", ["RIOT"]),                       # never itself
        ("BRK-B, ../etc, DROP TABLE, A1, TOOLONG", ["DROP", "TABLE"]),
        ("", []), (None, []), (",,,", []),
    ])
    def test_caller_peers_are_cleaned(self, raw, expected):
        assert rp.parse_peers(raw, "CLSK") == expected

    def test_caller_peers_are_capped(self):
        assert len(rp.parse_peers("A,B,C,D,E,F,G,H,I,J", "CLSK")) == rp.MAX_PEERS


class TestInProgress:
    ET = rp.ET

    def test_today_before_the_close_is_in_progress(self):
        now = datetime(2026, 11, 11, 11, 0, tzinfo=self.ET)
        assert rp._in_progress(date(2026, 11, 11), now) is True

    @pytest.mark.parametrize("hh, mm, live", [(15, 59, True), (16, 15, True), (16, 30, True), (16, 31, False), (20, 0, False)])
    def test_today_is_final_once_a_cached_frame_must_hold_the_close(self, hh, mm, live):
        """Close 16:00, the feed 15 minutes late, a frame kept 15 minutes: 16:31.
        It used to be 16:15, when a frame fetched at 16:05 (the 15:50 price) was still in use."""
        now = datetime(2026, 11, 11, hh, mm, tzinfo=self.ET)
        assert rp._in_progress(date(2026, 11, 11), now) is live

    @pytest.mark.parametrize("hh, mm, live", [(12, 59, True), (13, 30, True), (13, 31, False), (15, 0, False)])
    def test_a_half_day_is_final_half_an_hour_after_its_own_close(self, calendar, hh, mm, live):
        """It used to count as under way until 16:15."""
        from datetime import time as t
        calendar({date(2026, 12, 24): t(13, 0)})
        now = datetime(2026, 12, 24, hh, mm, tzinfo=self.ET)
        assert rp._in_progress(date(2026, 12, 24), now) is live

    def test_the_wait_follows_the_cache_keep_time(self, monkeypatch):
        from config.settings import settings
        monkeypatch.setattr(settings, "cache_ttl_minutes", 5)
        assert rp.close_is_final_at(date(2026, 11, 11)) == datetime(2026, 11, 11, 16, 21, tzinfo=self.ET)

    def test_an_unreadable_calendar_means_a_regular_close(self, monkeypatch):
        from src.data import sessions

        def broken(day):
            raise ConnectionError("calendar down")

        monkeypatch.setattr(sessions, "close_of", broken)
        assert rp.close_is_final_at(date(2026, 11, 11)) == datetime(2026, 11, 11, 16, 31, tzinfo=self.ET)

    def test_an_earlier_bar_is_final(self):
        now = datetime(2026, 11, 11, 11, 0, tzinfo=self.ET)
        assert rp._in_progress(date(2026, 11, 10), now) is False

    def test_only_todays_bar_can_be_in_progress(self):
        """A bar dated after today (odd data) is not "today's, still changing"."""
        now = datetime(2026, 11, 11, 11, 0, tzinfo=self.ET)
        assert rp._in_progress(date(2026, 11, 12), now) is False

    def test_now_in_another_zone_is_converted(self):
        now = datetime(2026, 11, 11, 16, 0, tzinfo=timezone.utc)   # 11:00 New York
        assert rp._in_progress(date(2026, 11, 11), now) is True


class TestFullAnswer:
    @pytest.fixture(autouse=True)
    def wire(self, monkeypatch):
        rp._cache.clear()
        self.sym = flat_then([+5, -4, -6, -7, +14, -16, -16, +8, +12, -5])
        self.data = {
            "CLSK": bars(self.sym),
            "RIOT": bars(flat_then([3] * 10)),
            "MARA": bars(flat_then([0.3] * 10)),
            "SPY": bars(flat_then([-0.2] * 10)),
        }
        self.asked = []
        from src.data import client, news

        def fake_bars(symbols, days=200, **kw):
            self.asked.append(list(symbols))
            return {s: self.data[s] for s in symbols if s in self.data}

        self.news_calls = []

        def fake_news(symbol, start, end, limit=3):
            self.news_calls.append((symbol, start, end))
            return [{"headline": f"{symbol} news", "source": "x", "time": end.isoformat(),
                     "url": "https://x/y", "specific": True}]

        monkeypatch.setattr(client, "get_multi_bars", fake_bars)
        monkeypatch.setattr(news, "headlines_between", fake_news)

    def test_table_peers_and_market(self):
        r = rp.recent_performance("clsk", 10)
        assert r["data_ok"] is True and r["symbol"] == "CLSK" and len(r["rows"]) == 10
        assert r["peer_group"] == "crypto_miners"
        got = {c["symbol"]: c for c in r["compared"]}
        assert set(got) == {"RIOT", "MARA", "SPY"}       # peers with no data are left out
        assert got["SPY"]["is_market"] is True and got["RIOT"]["is_market"] is False
        assert got["RIOT"]["change_pct"] == pytest.approx((1.03 ** 10 - 1) * 100, abs=0.01)
        assert got["SPY"]["change_pct"] < 0

    def test_the_page_offers_no_size_the_server_refuses(self):
        """The buttons live in the web component; one above the server's limit would read 'Could not load'."""
        import pathlib
        import re
        panel = pathlib.Path(__file__).resolve().parents[1] / "frontend/src/components/chart/recent-performance-panel.tsx"
        sizes = [int(n) for n in re.search(r"const WINDOWS = \[([0-9, ]+)\];", panel.read_text()).group(1).split(",")]
        assert sizes == [10, 20, 30, 40]
        assert rp.MIN_SESSIONS <= min(sizes) and max(sizes) == rp.MAX_SESSIONS

    def test_headlines_cover_previous_close_to_that_days_close(self):
        r = rp.recent_performance("CLSK", 10)
        assert len(r["big_days"]) == 5
        assert sorted(abs(round(e["change_pct"])) for e in r["big_days"]) == [8, 12, 14, 16, 16]
        rows = r["rows"]
        for symbol, start, end in self.news_calls:
            assert symbol == "CLSK" and start < end
            day = end.date().isoformat()
            i = next(k for k, row in enumerate(rows) if row["date"] == day)
            assert start.date().isoformat() == rows[i - 1]["date"]
            assert (start.hour, end.hour) == (16, 16) and start.tzinfo is not None
        assert all(e["headlines"][0]["headline"] == "CLSK news" for e in r["big_days"])

    def test_big_day_on_the_first_row_starts_from_the_base_date(self, monkeypatch):
        self.data["CLSK"] = bars(flat_then([+15, 0.1, 0.1]))
        r = rp.recent_performance("CLSK", 3)
        assert r["big_days"][0]["date"] == r["rows"][0]["date"]
        assert self.news_calls[0][1].date().isoformat() == r["base_date"]

    def test_news_failure_keeps_the_table(self, monkeypatch):
        from src.data import news

        def boom(*a, **k):
            raise RuntimeError("feed down")

        monkeypatch.setattr(news, "headlines_between", boom)
        r = rp.recent_performance("CLSK", 10)
        assert r["data_ok"] is True and len(r["rows"]) == 10
        assert all(e["headlines"] is None for e in r["big_days"])

    def test_custom_peers_replace_the_group(self):
        r = rp.recent_performance("CLSK", 10, ["MARA"])
        assert r["peer_group"] == "custom"
        assert [c["symbol"] for c in r["compared"]] == ["MARA", "SPY"]

    def test_market_is_not_compared_with_itself(self):
        r = rp.recent_performance("SPY", 5)
        assert all(c["symbol"] != "SPY" for c in r["compared"])

    def test_symbol_without_bars(self):
        r = rp.recent_performance("ZZZZ", 10)
        assert r["data_ok"] is False and "ZZZZ" in r["note"]

    @pytest.mark.parametrize("bad", ["", "BRK-B", "BTC/USD", "toolongsym", "A1", "../x"])
    def test_malformed_symbol_is_refused_without_a_request(self, bad):
        r = rp.recent_performance(bad, 10)
        assert r["data_ok"] is False and self.asked == []

    def test_bar_failure_is_reported_not_raised(self, monkeypatch):
        from src.data import client

        def boom(*a, **k):
            raise RuntimeError("alpaca down")

        monkeypatch.setattr(client, "get_multi_bars", boom)
        r = rp.recent_performance("CLSK", 10)
        assert r["data_ok"] is False and "alpaca" not in r["note"].lower()

    def test_failed_answer_is_not_cached(self, monkeypatch):
        from src.data import client
        good = client.get_multi_bars

        def boom(*a, **k):
            raise RuntimeError("down")

        monkeypatch.setattr(client, "get_multi_bars", boom)
        assert rp.recent_performance("CLSK", 10)["data_ok"] is False
        monkeypatch.setattr(client, "get_multi_bars", good)
        assert rp.recent_performance("CLSK", 10)["data_ok"] is True

    def test_good_answer_is_cached(self):
        rp.recent_performance("CLSK", 10)
        rp.recent_performance("CLSK", 10)
        assert len(self.asked) == 1
        rp.recent_performance("CLSK", 5)             # another window is another request
        assert len(self.asked) == 2

    def test_cache_is_bounded(self, monkeypatch):
        # Found in review: the route is public and every new symbol, window
        # or peer list added an entry that was never evicted.
        monkeypatch.setattr(rp, "_CACHE_MAX", 3)
        for n in range(2, 9):
            rp.recent_performance("CLSK", n)
        assert len(rp._cache) == 3
        assert {k[1] for k in rp._cache} == {6, 7, 8}  # the newest survive

    def test_route(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from src.api.routes import router
        app = FastAPI()
        app.include_router(router)
        c = TestClient(app)
        r = c.get("/recent-performance/clsk?sessions=5&peers=mara,brk-b")
        assert r.status_code == 200
        body = r.json()
        assert body["symbol"] == "CLSK" and body["sessions"] == 5
        assert [x["symbol"] for x in body["compared"]] == ["MARA", "SPY"]
        assert c.get("/recent-performance/CLSK?sessions=0").status_code == 422
        # the route's limit is the module's: the largest size is taken, one more is refused
        assert rp.MAX_SESSIONS == 40
        assert c.get(f"/recent-performance/CLSK?sessions={rp.MAX_SESSIONS}").status_code == 200
        assert c.get(f"/recent-performance/CLSK?sessions={rp.MAX_SESSIONS + 1}").status_code == 422


class TestHeadlinesBetween:
    @pytest.fixture(autouse=True)
    def clean(self):
        from src.data import news
        news._range_cache.clear()

    def _item(self, headline, symbols, hour=10):
        from types import SimpleNamespace as NS
        return NS(headline=headline, symbols=symbols, source="benzinga", url="https://x/y",
                  created_at=datetime(2026, 11, 4, hour, tzinfo=timezone.utc))

    def _window(self):
        return (datetime(2026, 11, 3, 21, tzinfo=timezone.utc), datetime(2026, 11, 4, 21, tzinfo=timezone.utc))

    def test_specific_first_then_newest_and_only_this_symbol(self, monkeypatch):
        from src.data import news
        monkeypatch.setattr(news, "_fetch_range", lambda s, a, b: [
            self._item("Market wrap", ["CLSK", "A", "B", "C", "D"], hour=15),
            self._item("CleanSpark reports results", ["CLSK"], hour=9),
            self._item("CleanSpark prices offering", ["CLSK"], hour=12),
            self._item("Someone else", ["RIOT"], hour=13),
            self._item("", ["CLSK"], hour=14),
        ])
        out = news.headlines_between("clsk", *self._window())
        assert [h["headline"] for h in out] == [
            "CleanSpark prices offering", "CleanSpark reports results", "Market wrap"]

    def test_failure_is_none_and_not_cached(self, monkeypatch):
        from src.data import news

        def boom(*a):
            raise RuntimeError("down")

        monkeypatch.setattr(news, "_fetch_range", boom)
        assert news.headlines_between("CLSK", *self._window()) is None
        monkeypatch.setattr(news, "_fetch_range", lambda s, a, b: [self._item("Back", ["CLSK"])])
        assert news.headlines_between("CLSK", *self._window())[0]["headline"] == "Back"

    def test_no_news_is_an_empty_list_and_cached(self, monkeypatch):
        from src.data import news
        calls = []
        monkeypatch.setattr(news, "_fetch_range", lambda s, a, b: calls.append(s) or [])
        assert news.headlines_between("CLSK", *self._window()) == []
        assert news.headlines_between("CLSK", *self._window()) == []
        assert len(calls) == 1

    def test_reversed_window_and_crypto_pair_ask_nothing(self, monkeypatch):
        from src.data import news
        calls = []
        monkeypatch.setattr(news, "_fetch_range", lambda s, a, b: calls.append(s) or [])
        start, end = self._window()
        assert news.headlines_between("CLSK", end, start) == []
        assert news.headlines_between("BTC/USD", start, end) == []
        assert calls == []

    def test_limit(self, monkeypatch):
        from src.data import news
        monkeypatch.setattr(news, "_fetch_range", lambda s, a, b: [
            self._item(f"h{i}", ["CLSK"], hour=i) for i in range(1, 9)])
        assert len(news.headlines_between("CLSK", *self._window(), limit=2)) == 2

    def test_cache_is_bounded(self, monkeypatch):
        from src.data import news
        monkeypatch.setattr(news, "_RANGE_CACHE_MAX", 4)
        monkeypatch.setattr(news, "_fetch_range", lambda s, a, b: [])
        start, end = self._window()
        for sym in ("AAA", "BBB", "CCC", "DDD", "EEE", "FFF"):
            news.headlines_between(sym, start, end)
        assert len(news._range_cache) == 4
        assert {k[0] for k in news._range_cache} == {"CCC", "DDD", "EEE", "FFF"}

    def test_a_window_still_open_is_refreshed_sooner(self, monkeypatch):
        # Today's big day keeps gaining headlines until the close.
        from src.data import news
        calls = []
        monkeypatch.setattr(news, "_fetch_range", lambda s, a, b: calls.append(s) or [])
        clock = [1_000_000.0]
        monkeypatch.setattr(news.time, "time", lambda: clock[0])
        now = datetime.now(timezone.utc)
        open_window = (now - timedelta(hours=20), now + timedelta(hours=4))
        closed_window = self._window()
        news.headlines_between("CLSK", *open_window)
        news.headlines_between("CLSK", *closed_window)
        clock[0] += 10 * 60                          # ten minutes later
        news.headlines_between("CLSK", *open_window)
        news.headlines_between("CLSK", *closed_window)
        assert len(calls) == 3                       # open refetched, closed still cached


# The ten sessions to Dec 24, 2026 that the owner's screenshot of the table shows.
SHOWN = [-10.62, -7.31, +2.35, +2.53, +13.79, +8.37, -7.09, -6.46, +3.97, +6.44]


# Moves the table prints with a sign (+0.03%) but that one decimal would show as 0.0%.
TINY = [0.03, -0.03, 0.01, -0.01, 0.04, 0.04, -0.02]


def _turns(moves, sessions=None, base=100.0):
    s = rp.summarize(bars(flat_then(moves, base=base)), sessions or len(moves))
    return s, s["turns"]


def _shape(t):
    return [(b["colour"], b["days"]) for b in t["blocks"]]


class TestTurns:
    """How green and red days took turns: the graph above the table."""

    def test_the_runs_of_the_table_in_the_screenshot(self):
        s, t = _turns(SHOWN)
        assert _shape(t) == [("red", 2), ("green", 4), ("red", 2), ("green", 2)]
        assert t["switches"] == 3
        dates = [r["date"] for r in s["rows"]]
        assert (t["longest_green"]["days"], t["longest_green"]["start"], t["longest_green"]["end"]) == \
            (4, dates[2], dates[5])
        assert (t["current"]["colour"], t["current"]["days"], t["current"]["start"], t["current"]["end"]) == \
            ("green", 2, dates[8], dates[9])

    def test_of_two_longest_runs_the_newer_is_given(self):
        s, t = _turns(SHOWN)
        dates = [r["date"] for r in s["rows"]]
        assert (t["longest_red"]["days"], t["longest_red"]["start"], t["longest_red"]["end"]) == \
            (2, dates[6], dates[7])

    @pytest.mark.parametrize("moves", [
        SHOWN, [1] * 10, [-1] * 10, [1, -1] * 5, [0] * 6, [3, 0, 0, -2, 0, 4, 4, -1], [0.004, -0.004, 2, -2],
        TINY,
    ])
    def test_every_row_is_in_exactly_one_block_in_order(self, moves):
        s, t = _turns(moves)
        dates = [r["date"] for r in s["rows"]]
        assert sum(b["days"] for b in t["blocks"]) == len(dates)
        covered = []
        for b in t["blocks"]:
            assert b["days"] >= 1 and b["start"] <= b["end"]
            covered += [d for d in dates if b["start"] <= d <= b["end"]]
            assert len([d for d in dates if b["start"] <= d <= b["end"]]) == b["days"]
        assert covered == dates                       # no day twice, none left out, oldest first
        # neighbours never share a colour, or they would be one block
        assert all(a["colour"] != b["colour"] for a, b in zip(t["blocks"], t["blocks"][1:]))

    @pytest.mark.parametrize("moves", [
        SHOWN, [1] * 10, [-1] * 10, [1, -1] * 5, [0] * 6, [3, 0, 0, -2, 0, 4, 4, -1], [0.004, -0.004, 2, -2],
        TINY,
    ])
    def test_the_graph_the_table_and_the_count_of_days_agree(self, moves):
        """The colour comes from the rounded figure the table prints, the
        same one 'N up, M down' is counted from."""
        s, t = _turns(moves)
        assert sum(b["days"] for b in t["blocks"] if b["colour"] == "green") == s["up_days"]
        assert sum(b["days"] for b in t["blocks"] if b["colour"] == "red") == s["down_days"]
        for b in t["blocks"]:
            inside = [r for r in s["rows"] if b["start"] <= r["date"] <= b["end"]]
            assert {rp.colour_of(r["change_pct"]) for r in inside} == {b["colour"]}

    def test_a_move_too_small_to_print_is_level_not_green(self):
        s, t = _turns([2, 0.004, 2])
        assert s["rows"][1]["change_pct"] == 0.0
        assert _shape(t) == [("green", 1), ("level", 1), ("green", 1)]
        assert s["up_days"] == 2

    def test_a_day_printed_with_a_sign_has_that_colour_however_small(self):
        """+0.03% is printed green and counted as an up day, so it is a green bar."""
        s, t = _turns(TINY)
        assert [r["change_pct"] for r in s["rows"]] == TINY
        assert _shape(t) == [("green", 1), ("red", 1), ("green", 1), ("red", 1), ("green", 2), ("red", 1)]
        assert (s["up_days"], s["down_days"]) == (4, 3) and t["switches"] == 5

    def test_a_level_day_ends_a_run_but_is_not_a_switch(self):
        _, t = _turns([1, 1, 0, 1])
        assert _shape(t) == [("green", 2), ("level", 1), ("green", 1)]
        assert t["switches"] == 0
        assert t["longest_green"]["days"] == 2 and t["current"]["days"] == 1

    def test_green_to_red_across_a_level_day_is_one_switch(self):
        _, t = _turns([1, 0, -1])
        assert _shape(t) == [("green", 1), ("level", 1), ("red", 1)]
        assert t["switches"] == 1

    def test_every_turn_is_counted(self):
        assert _turns([1, -1] * 5)[1]["switches"] == 9
        assert _turns([1, 1, -1, -1, 1, 1, -1, -1])[1]["switches"] == 3
        assert _turns([-3, 2, 2, 2])[1]["switches"] == 1

    def test_one_colour_throughout(self):
        s, t = _turns([1] * 10)
        assert _shape(t) == [("green", 10)] and t["switches"] == 0
        assert t["longest_red"] is None and t["longest_green"]["days"] == 10
        assert t["current"]["days"] == 10 and t["current"]["start"] == s["rows"][0]["date"]
        _, t = _turns([-1] * 10)
        assert _shape(t) == [("red", 10)] and t["longest_green"] is None and t["current"]["colour"] == "red"

    def test_nothing_moved(self):
        _, t = _turns([0] * 6)
        assert _shape(t) == [("level", 6)]
        assert t["switches"] == 0 and t["longest_green"] is None and t["longest_red"] is None
        assert t["current"] is None

    def test_a_level_newest_day_is_in_no_run(self):
        _, t = _turns([1, 1, 0])
        assert t["current"] is None and t["longest_green"]["days"] == 2

    def test_a_run_s_move_is_from_the_close_before_it_to_its_last_close(self):
        s, t = _turns(SHOWN)
        green = t["blocks"][1]
        assert green["change_pct"] == pytest.approx((1.0235 * 1.0253 * 1.1379 * 1.0837 - 1) * 100, abs=0.02)
        first_red = t["blocks"][0]
        assert first_red["change_pct"] == pytest.approx(((1 - 0.1062) * (1 - 0.0731) - 1) * 100, abs=0.02)
        # the runs follow one another, so compounding them gives the window's change
        total = 1.0
        for b in t["blocks"]:
            total *= 1 + b["change_pct"] / 100
        assert (total - 1) * 100 == pytest.approx(s["change_pct"], abs=0.05)

    def test_a_one_day_run_moved_what_its_day_moved(self):
        s, t = _turns([1, -1] * 5)
        assert [b["change_pct"] for b in t["blocks"]] == [r["change_pct"] for r in s["rows"]]

    def test_a_run_s_move_is_not_read_from_rounded_closes(self):
        """A stock under a dollar: closes rounded to cents would turn two
        days of +3% into +8.33% (0.12 to 0.13) or into nothing."""
        s, t = _turns([3, 3], base=0.1234)
        assert _shape(t) == [("green", 2)]
        assert t["blocks"][0]["change_pct"] == pytest.approx(6.09, abs=0.01)

    def test_the_longest_table(self):
        moves = [(1 if i % 3 else -1) * (1 + i / 10) for i in range(40)]
        s, t = _turns(moves, 40)
        assert len(s["rows"]) == 40 and sum(b["days"] for b in t["blocks"]) == 40
        assert _shape(t)[:3] == [("red", 1), ("green", 2), ("red", 1)]
        assert t["switches"] == len(t["blocks"]) - 1 == 26

    def test_bars_in_any_order_give_the_same_runs(self):
        df = bars(flat_then(SHOWN))
        expected = rp.summarize(df, 10)["turns"]
        assert rp.summarize(df.iloc[::-1], 10)["turns"] == expected
        assert rp.summarize(df.sample(frac=1, random_state=3), 10)["turns"] == expected

    def test_rows_handed_over_newest_first_give_the_mirror_image(self):
        """turns() reads the rows in the order given: it is summarize() that
        puts them oldest first. Reversed rows are a different history."""
        s, t = _turns(SHOWN)
        rows = s["rows"][::-1]
        mirrored = rp.turns(rows, [r["close"] for r in rows], s["base_close"])
        assert _shape(mirrored) == _shape(t)[::-1]
        assert mirrored["switches"] == t["switches"]
        assert mirrored["current"]["colour"] == "red" and mirrored["current"]["days"] == 2

    def test_no_rows(self):
        assert rp.turns([], [], 10.0) == {
            "blocks": [], "switches": 0, "longest_green": None, "longest_red": None, "current": None}

    def test_one_row(self):
        t = rp.turns([{"date": "2026-12-24", "change_pct": -1.5}], [9.85], 10.0)
        assert _shape(t) == [("red", 1)] and t["switches"] == 0
        assert t["current"]["days"] == 1 and t["blocks"][0]["change_pct"] == -1.5

    def test_a_day_with_no_known_change_is_in_no_run(self):
        rows = [{"date": f"2026-12-{d}", "change_pct": c} for d, c in
                [(14, 1.0), (15, None), (16, 2.0), (17, float("nan")), (18, "x"), (21, -1.0)]]
        t = rp.turns(rows, [10, 10, 10.2, 10.2, 10.2, 10.1], 9.9)
        assert _shape(t) == [("green", 1), ("unknown", 1), ("green", 1), ("unknown", 2), ("red", 1)]
        assert t["switches"] == 1 and t["longest_green"]["start"] == "2026-12-16"

    def test_a_row_without_the_change_field_is_unknown_not_an_error(self):
        t = rp.turns([{"date": "2026-12-24"}], [5.0], 5.0)
        assert _shape(t) == [("unknown", 1)] and t["current"] is None

    def test_a_missing_close_leaves_the_run_s_move_blank(self):
        rows = [{"date": "2026-12-23", "change_pct": 1.0}, {"date": "2026-12-24", "change_pct": 1.0}]
        assert rp.turns(rows, [10.1, float("nan")], 10.0)["blocks"][0]["change_pct"] is None
        assert rp.turns(rows, [10.1, 10.2], 0)["blocks"][0]["change_pct"] is None
        assert rp.turns(rows, [10.1, 10.2], None)["blocks"][0]["change_pct"] is None

    def test_closes_that_do_not_match_the_rows_are_refused(self):
        with pytest.raises(ValueError):
            rp.turns([{"date": "2026-12-24", "change_pct": 1.0}], [], 10.0)
        with pytest.raises(ValueError):
            rp.turns([], [1.0], 10.0)

    @pytest.mark.parametrize("value, colour", [
        (0.01, "green"), (-0.01, "red"), (0, "level"), (0.0, "level"), (-0.0, "level"),
        (None, "unknown"), (float("nan"), "unknown"), (float("inf"), "unknown"), ("", "unknown"),
    ])
    def test_colour_of(self, value, colour):
        assert rp.colour_of(value) == colour

    def test_the_answer_can_be_sent(self):
        import json
        _, t = _turns(SHOWN)
        again = json.loads(json.dumps(t, allow_nan=False))
        assert again == t

    def test_a_level_or_unknown_block_has_a_move_too(self):
        _, t = _turns([2, 0.004, 2])
        assert t["blocks"][1]["colour"] == "level" and t["blocks"][1]["change_pct"] == 0.0
        rows = [{"date": "2026-12-22", "change_pct": 1.0}, {"date": "2026-12-23", "change_pct": None},
                {"date": "2026-12-24", "change_pct": None}]
        t = rp.turns(rows, [10.1, 10.3, 10.504], 10.0)
        assert _shape(t) == [("green", 1), ("unknown", 2)]
        assert t["blocks"][1]["change_pct"] == pytest.approx((10.504 / 10.1 - 1) * 100, abs=0.01)

    def test_an_unknown_newest_day_is_in_no_run(self):
        rows = [{"date": "2026-12-23", "change_pct": 1.0}, {"date": "2026-12-24", "change_pct": None}]
        t = rp.turns(rows, [10.1, 10.2], 10.0)
        assert t["current"] is None and t["longest_green"]["days"] == 1


class TestARunThatBeganBeforeTheTable:
    """A run that reaches the table's first day in the colour of the day
    before it is longer than the table shows, and says so."""

    def test_the_first_run_continues_the_day_before(self):
        # six sessions; the table holds the last four, so the day before it is red
        s, t = _turns([-1, -1, -1, -1, 1, 1], sessions=4)
        assert _shape(t) == [("red", 2), ("green", 2)]
        assert [b["began_earlier"] for b in t["blocks"]] == [True, False]
        assert t["longest_red"]["began_earlier"] is True and t["current"]["began_earlier"] is False
        assert t["blocks"][0]["days"] == 2            # only the days in the table are counted

    def test_the_day_before_was_the_other_colour(self):
        _, t = _turns([1, -1, -1, 1], sessions=3)
        assert _shape(t) == [("red", 2), ("green", 1)]
        assert [b["began_earlier"] for b in t["blocks"]] == [False, False]

    def test_the_day_before_was_level(self):
        _, t = _turns([0, -1, -1], sessions=2)
        assert _shape(t) == [("red", 2)] and t["blocks"][0]["began_earlier"] is False

    def test_one_colour_through_the_table_and_before_it(self):
        _, t = _turns([1] * 12, sessions=10)
        assert _shape(t) == [("green", 10)]
        assert t["current"]["began_earlier"] is True and t["longest_green"]["began_earlier"] is True

    def test_only_the_first_block_can_have_begun_earlier(self):
        _, t = _turns([-1, -1, 1, -1, -1, -1, 1], sessions=6)      # the day before is red; a later red run is longer
        assert _shape(t) == [("red", 1), ("green", 1), ("red", 3), ("green", 1)]
        assert [b["began_earlier"] for b in t["blocks"]] == [True, False, False, False]
        assert t["longest_red"]["days"] == 3 and t["longest_red"]["began_earlier"] is False

    @pytest.mark.parametrize("before, move", [(+0.004, 1.0), (-0.004, -1.0)])
    def test_a_day_before_printed_as_level_is_level(self, before, move):
        """The day before the table moved too little to print (+0.00%), so the
        table would show it level: the run did not begin there. Found in
        review: read before rounding, it counted as the run's own colour."""
        s = rp.summarize(bars(flat_then([before] + [move] * 4)), 4)
        t = s["turns"]
        assert _shape(t) == [("green" if move > 0 else "red", 4)]
        assert t["blocks"][0]["began_earlier"] is False
        # and one that does print (0.01%) is the run's colour
        s = rp.summarize(bars(flat_then([before * 3] + [move] * 4)), 4)
        assert s["turns"]["blocks"][0]["began_earlier"] is True

    def test_a_level_first_day_is_no_run_whatever_came_before(self):
        _, t = _turns([0, 0, 1], sessions=2)
        assert _shape(t) == [("level", 1), ("green", 1)]
        assert [b["began_earlier"] for b in t["blocks"]] == [False, False]

    @pytest.mark.parametrize("before, expected", [
        ("green", True), ("red", False), ("level", False), ("unknown", False), ("", False), (None, False)])
    def test_the_colour_handed_in(self, before, expected):
        rows = [{"date": "2026-12-23", "change_pct": 1.0}, {"date": "2026-12-24", "change_pct": -1.0}]
        t = rp.turns(rows, [10.1, 10.0], 10.0, before)
        assert [b["began_earlier"] for b in t["blocks"]] == [expected, False]

    def test_left_out_it_is_not_claimed(self):
        rows = [{"date": "2026-12-24", "change_pct": 1.0}]
        assert rp.turns(rows, [10.1], 10.0)["blocks"][0]["began_earlier"] is False

    def test_no_history_before_the_table_s_base_day(self):
        """Three bars, a two-row table: the base day is the first bar and has no change of its own."""
        s = rp.summarize(bars([10.0, 10.1, 10.2]), 2)
        assert _shape(s["turns"]) == [("green", 2)] and s["turns"]["blocks"][0]["began_earlier"] is False


class TestTheTableSurvives:
    def test_the_table_is_answered_when_the_runs_cannot_be_worked_out(self, monkeypatch, mse_logs):
        def boom(*a, **kw):
            raise RuntimeError("no runs today")
        monkeypatch.setattr(rp, "turns", boom)
        s = rp.summarize(bars(flat_then(SHOWN)), 10)
        assert s["turns"] is None
        assert len(s["rows"]) == 10 and s["up_days"] == 6 and s["down_days"] == 4
        # and it is not silent: the log says what went wrong
        # (one record can be seen twice: by the app's logger and again by the root logger)
        said = list({id(r): r for r in mse_logs.records if "could not be worked out" in r.getMessage()}.values())
        assert len(said) == 1 and said[0].levelname == "WARNING" and "no runs today" in said[0].getMessage()

    def test_nothing_is_logged_when_the_runs_work(self, mse_logs):
        s = rp.summarize(bars(flat_then(SHOWN)), 10)
        assert s["turns"] is not None
        assert not [r for r in mse_logs.records if "could not be worked out" in r.getMessage()]

    @pytest.mark.parametrize("at", [-1, -4, -11, 20])
    def test_an_infinite_close_is_not_a_price(self, at):
        """It passed the "above zero" test and the table raised, or gave an
        answer that could not be sent."""
        import json
        closes = flat_then(SHOWN)
        clean = rp.summarize(bars([c for i, c in enumerate(closes) if i != at % len(closes)],
                                  end=date(2026, 11, 9)), 10)
        closes[at] = float("inf")
        s = rp.summarize(bars(closes), 10)
        assert s is not None and len(s["rows"]) == 10
        json.dumps(s, allow_nan=False)                          # nothing infinite anywhere in the answer
        assert all(r["close"] < 1e6 for r in s["rows"])
        # the same table as if that bar had never been delivered
        assert [r["change_pct"] for r in s["rows"]] == [r["change_pct"] for r in clean["rows"]]

    def test_minus_infinity_and_nan_closes_are_dropped_too(self):
        closes = flat_then(SHOWN)
        closes[-3], closes[-6] = float("-inf"), float("nan")
        s = rp.summarize(bars(closes), 10)
        assert len(s["rows"]) == 10 and all(0 < r["close"] < 1e6 for r in s["rows"])


class TestTurnsInTheFullAnswer:
    @pytest.fixture(autouse=True)
    def wire(self, monkeypatch):
        rp._cache.clear()
        data = {"CLSK": bars(flat_then([+5, -4, -6, -7, +14, -16, -16, +8, +12, -5])),
                "SPY": bars(flat_then([-0.2] * 10))}
        from src.data import client, news
        monkeypatch.setattr(client, "get_multi_bars",
                            lambda symbols, days=200, **kw: {s: data[s] for s in symbols if s in data})
        monkeypatch.setattr(news, "headlines_between", lambda *a, **kw: [])

    def test_the_route_s_answer_carries_the_runs(self):
        r = rp.recent_performance("CLSK", 10)
        t = r["turns"]
        assert _shape(t) == [("green", 1), ("red", 3), ("green", 1), ("red", 2), ("green", 2), ("red", 1)]
        assert t["switches"] == 5
        assert t["longest_red"]["days"] == 3 and t["longest_green"]["days"] == 2
        assert t["current"]["colour"] == "red" and t["current"]["end"] == r["last_date"]

    def test_a_shorter_table_has_its_own_runs(self):
        t = rp.recent_performance("CLSK", 4)["turns"]
        assert _shape(t) == [("red", 1), ("green", 2), ("red", 1)] and t["switches"] == 2

    @pytest.mark.parametrize("sessions", [2, 10, 20, 30, 40])
    def test_over_the_route(self, sessions):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from src.api import routes
        app = FastAPI()
        app.include_router(routes.router)
        res = TestClient(app).get("/recent-performance/clsk", params={"sessions": sessions})
        assert res.status_code == 200
        d = res.json()
        t = d["turns"]
        assert len(d["rows"]) == sessions == sum(b["days"] for b in t["blocks"])
        assert set(t) == {"blocks", "switches", "longest_green", "longest_red", "current"}
        assert set(t["blocks"][0]) == {"colour", "days", "start", "end", "change_pct", "began_earlier"}
        assert t["blocks"][0]["start"] == d["rows"][0]["date"] and t["blocks"][-1]["end"] == d["rows"][-1]["date"]

    def test_the_route_answers_the_table_when_the_runs_fail(self, monkeypatch):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from src.api import routes

        def boom(*a, **kw):
            raise ValueError("no runs")
        monkeypatch.setattr(rp, "turns", boom)
        app = FastAPI()
        app.include_router(routes.router)
        res = TestClient(app).get("/recent-performance/CLSK", params={"sessions": 10})
        assert res.status_code == 200
        d = res.json()
        assert d["data_ok"] is True and d["turns"] is None and len(d["rows"]) == 10

    def test_the_web_names_the_same_four_colours(self):
        """The web reads the colour names; a name it does not know is drawn grey."""
        import pathlib
        import re
        src = (pathlib.Path(__file__).resolve().parents[1] / "frontend" / "src" / "hooks"
               / "use-recent-performance.ts").read_text()
        m = re.search(r"export type DayColour = ([^;]+);", src)
        assert m, "DayColour not found in the web hook"
        assert sorted(re.findall(r'"([a-z]+)"', m.group(1))) == sorted([rp.GREEN, rp.RED, rp.LEVEL, rp.UNKNOWN])
