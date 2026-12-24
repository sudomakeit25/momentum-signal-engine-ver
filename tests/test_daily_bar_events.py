"""Daily-bar events (exhaustion top, capitulation low) are timed when they
are seen, not at their daily bar's stamp (src/scanner/spike_reversal.timed,
scorecard.BAR_TIMED_KINDS).

The scorecard took the bar's stamp, midnight, for when the alert went out:
"15 minutes" and "an hour" after were the day's first bars, hours before the
event was detected. An event seen at 13:05 at $12.00 was stored as -8.33% at
both, when the price went up 1.67% and 3.33% in the 15 minutes and the hour
that followed. No network.
"""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from src.scanner import scorecard as sc
from src.scanner import spike_reversal as sr

ET = ZoneInfo("America/New_York")
DAY = date(2026, 11, 10)                                  # a Tuesday
SEEN = datetime(2026, 11, 10, 13, 5, tzinfo=ET)


def daily(closes, volumes=None, highs=None, lows=None, end=DAY):
    n, days, d = len(closes), [], end
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d)
        d -= timedelta(days=1)
    idx = pd.DatetimeIndex([pd.Timestamp(x, tz="UTC") + pd.Timedelta(hours=5) for x in reversed(days)])
    return pd.DataFrame({
        "open": closes, "high": highs or [c * 1.01 for c in closes],
        "low": lows or [c * 0.99 for c in closes], "close": closes,
        "volume": volumes or [1_000_000] * n,
    }, index=idx)


def capitulation(end=DAY):
    """Down 25% in 5 sessions at the low, closing in the upper third on 4x volume."""
    closes = [16.0] * 29 + [16.0, 15.0, 14.0, 13.0, 12.5, 12.0]
    return daily(closes, volumes=[1_000_000] * 34 + [4_000_000],
                 highs=[c * 1.01 for c in closes[:-1]] + [12.1],
                 lows=[c * 0.99 for c in closes[:-1]] + [11.0], end=end)


def test_the_detector_itself_still_stamps_the_daily_bar():
    e = sr.detect_exhaustion("X", capitulation())
    assert e["kind"] == "capitulation_low" and e["price"] == 12.0
    assert e["time"].startswith("2026-11-10T05:00")       # the bar's stamp: midnight in New York


# ------------------------------------------------------------------- timed

class TestTimed:
    EVENT = {"symbol": "X", "kind": "capitulation_low", "direction": "up", "price": 12.0,
             "time": "2026-11-10T05:00:00+00:00", "detail": "d"}

    def test_market_open_it_is_seen_now(self):
        e = sr.timed(self.EVENT, DAY, SEEN, open_now=True)
        assert e["time"] == "2026-11-10T13:05:00-05:00"
        assert {k: v for k, v in e.items() if k != "time"} == {k: v for k, v in self.EVENT.items() if k != "time"}
        assert self.EVENT["time"] == "2026-11-10T05:00:00+00:00"          # the event given is not changed

    def test_market_open_and_the_last_bar_is_an_earlier_sessions(self):
        """9:36, today's daily bar not in yet: yesterday's heavy day is not today's event."""
        assert sr.timed(self.EVENT, date(2026, 11, 9), SEEN, open_now=True) is None
        assert sr.timed(self.EVENT, date(2026, 11, 11), SEEN, open_now=True) is None     # nor a later one

    def test_the_time_is_given_in_new_york_whatever_zone_it_arrives_in(self):
        utc = SEEN.astimezone(ZoneInfo("UTC"))
        assert sr.timed(self.EVENT, DAY, utc, open_now=True)["time"] == "2026-11-10T13:05:00-05:00"
        late = datetime(2026, 11, 11, 1, 0, tzinfo=ZoneInfo("UTC"))      # still the 10th in New York
        assert sr.timed(self.EVENT, DAY, late, open_now=True)["time"] == "2026-11-10T20:00:00-05:00"

    def test_market_closed_it_is_the_last_sessions_at_its_close(self):
        evening = datetime(2026, 11, 10, 19, 0, tzinfo=ET)
        assert sr.timed(self.EVENT, DAY, evening, open_now=False)["time"] == "2026-11-10T16:00:00-05:00"
        weekend = datetime(2026, 11, 14, 12, 0, tzinfo=ET)
        assert sr.timed(self.EVENT, date(2026, 11, 13), weekend, open_now=False)["time"] == "2026-11-13T16:00:00-05:00"

    def test_a_half_day_closes_at_one(self, calendar):
        from datetime import time as dtime
        calendar({date(2026, 11, 27): dtime(13, 0)})
        evening = datetime(2026, 11, 27, 19, 0, tzinfo=ET)
        assert sr.timed(self.EVENT, date(2026, 11, 27), evening, open_now=False)["time"] == "2026-11-27T13:00:00-05:00"


# -------------------------------------------------------------------- scan

@pytest.fixture
def feeds(monkeypatch):
    f = {"daily": {}, "open": True}
    monkeypatch.setattr(sr, "_cache", {})
    monkeypatch.setattr(sr, "_profile", {})
    monkeypatch.setattr(sr, "_profile_date", "")
    import src.scanner.intraday_movers as im
    monkeypatch.setattr(sr.client, "get_multi_bars", lambda symbols, days=200, timeframe=None:
                        {s: f["daily"][s] for s in symbols if s in f["daily"]})
    monkeypatch.setattr(sr.client, "get_intraday_multi_bars", lambda symbols, minutes_back=400, timeframe_minutes=5: {})
    monkeypatch.setattr(im, "is_market_hours", lambda now=None: f["open"])
    monkeypatch.setattr("src.data.news.latest_headlines", lambda symbols, **k: {})
    return f


class TestScan:
    def test_in_session_the_event_carries_the_scan_time(self, feeds):
        feeds["daily"]["X"] = capitulation()
        r = sr.scan_spikes_reversals(["X"], now=SEEN)
        assert [(e["symbol"], e["kind"], e["time"]) for e in r["events"]] == [
            ("X", "capitulation_low", "2026-11-10T13:05:00-05:00")]

    def test_in_session_before_todays_daily_bar_exists_there_is_no_event(self, feeds):
        feeds["daily"]["X"] = capitulation(end=date(2026, 11, 9))         # the last bar is Monday's
        early = datetime(2026, 11, 10, 9, 36, tzinfo=ET)
        assert sr.scan_spikes_reversals(["X"], now=early)["events"] == []

    def test_after_the_close_the_page_still_shows_the_days_event(self, feeds):
        feeds["open"] = False
        feeds["daily"]["X"] = capitulation()
        r = sr.scan_spikes_reversals(["X"], now=datetime(2026, 11, 10, 19, 0, tzinfo=ET))
        assert [(e["kind"], e["time"]) for e in r["events"]] == [("capitulation_low", "2026-11-10T16:00:00-05:00")]

    def test_the_stretched_list_is_not_affected(self, feeds):
        feeds["daily"]["X"] = capitulation(end=date(2026, 11, 9))
        early = datetime(2026, 11, 10, 9, 36, tzinfo=ET)
        assert [s["symbol"] for s in sr.scan_spikes_reversals(["X"], now=early)["stretched"]] == []
        closes = [13.0] * 29 + [11.84, 14.02, 15.37, 14.76, 16.71, 17.66]
        feeds["daily"]["RIOT"] = daily(closes, end=date(2026, 11, 9))
        assert [s["symbol"] for s in sr.scan_spikes_reversals(["RIOT"], now=early)["stretched"]] == ["RIOT"]


# --------------------------------------------------------------- scorecard

def five_min(rows, day="2026-11-10"):
    """5-minute bars: [("HH:MM", open, close)]."""
    idx = pd.DatetimeIndex([pd.Timestamp(f"{day} {t}", tz=ET) for t, *_ in rows])
    return pd.DataFrame([{"open": o, "high": max(o, c), "low": min(o, c), "close": c, "volume": 100}
                         for _, o, c in rows], index=idx)


# The day: opened at 11.00 (down hard), 12.00 by 13:05, 12.20 fifteen minutes later, 12.40 an hour later.
BARS = five_min([("09:30", 11.0, 11.0), ("09:45", 11.0, 11.0), ("10:30", 11.0, 11.2),
                 ("13:00", 11.9, 12.0), ("13:05", 12.0, 12.0), ("13:20", 12.1, 12.2),
                 ("14:05", 12.3, 12.4), ("15:55", 12.5, 12.6)])


@pytest.fixture
def card(monkeypatch):
    monkeypatch.setattr(sc, "_get_redis", lambda: None)
    monkeypatch.setattr(sc, "_mem", None)
    monkeypatch.setattr(sc, "_KEEP_DAYS", 100_000)
    return sc


class TestTheScorecardGradesFromWhenItWasSeen:
    @pytest.mark.parametrize("kind", ["exhaustion_top", "capitulation_low"])
    def test_the_two_kinds_are_graded_from_the_first_trade_after_they_were_logged(self, kind):
        assert kind in sc.BAR_TIMED_KINDS
        record = {"kind": kind, "ts": "2026-11-10T00:00:00-05:00", "logged_at": "2026-11-10T13:05:00-05:00",
                  "date": "2026-11-10", "price": 12.0}
        assert sc.bar_priced(record) is True
        assert sc.alert_time(record) == datetime(2026, 11, 10, 13, 5, tzinfo=ET)

    def test_the_reviewed_case_end_to_end(self, card, feeds):
        """Seen at 13:05 at $12.00: 15 minutes later +1.67%, an hour later
        +3.33%. It used to be stored as -8.33% at both (the 09:45 and 10:30
        bars against the 13:05 price)."""
        feeds["daily"]["X"] = capitulation()
        events = sr.scan_spikes_reversals(["X"], now=SEEN)["events"]
        assert card.log_alerts(events, now=SEEN) == 1
        record = card._load()[0]
        assert record["ts"] == "2026-11-10T13:05:00-05:00" and record["date"] == "2026-11-10"
        out = card.evaluate(record, BARS, None, date(2026, 11, 11))
        assert out["entry"] == {"price": 12.0, "at": "2026-11-10T13:05:00-05:00"}
        assert out["m15"] == pytest.approx(1.67, abs=0.01)
        assert out["h1"] == pytest.approx(3.33, abs=0.01)

    def test_a_record_already_stored_with_the_midnight_stamp_is_graded_from_its_logged_time(self, card):
        """Records made before this change keep ts at midnight; logged_at was kept for them."""
        record = {"id": "2026-11-10:X:capitulation_low:up", "ts": "2026-11-10T00:00:00-05:00",
                  "logged_at": "2026-11-10T13:05:00-05:00", "date": "2026-11-10", "symbol": "X",
                  "kind": "capitulation_low", "direction": "up", "price": 12.0, "stop": None, "target": None,
                  "outcome": {"m15": -8.33, "h1": -8.33}, "final": False}
        out = card.evaluate(record, BARS, None, date(2026, 11, 11))
        assert out["entry"]["at"] == "2026-11-10T13:05:00-05:00"
        assert out["m15"] == pytest.approx(1.67, abs=0.01) and out["h1"] == pytest.approx(3.33, abs=0.01)

    def test_a_down_event_is_signed_the_other_way(self, card):
        record = {"id": "2026-11-10:X:exhaustion_top:down", "ts": "2026-11-10T13:05:00-05:00",
                  "logged_at": "2026-11-10T13:05:00-05:00", "date": "2026-11-10", "symbol": "X",
                  "kind": "exhaustion_top", "direction": "down", "price": 12.0, "stop": None, "target": None,
                  "outcome": {}, "final": False}
        out = card.evaluate(record, BARS, None, date(2026, 11, 11))
        assert out["m15"] == pytest.approx(-1.67, abs=0.01) and out["h1"] == pytest.approx(-3.33, abs=0.01)

    def test_seen_in_the_last_minutes_with_no_bar_after_it_is_not_graded(self, card):
        record = {"id": "2026-11-10:X:capitulation_low:up", "ts": "2026-11-10T15:58:00-05:00",
                  "logged_at": "2026-11-10T15:58:00-05:00", "date": "2026-11-10", "symbol": "X",
                  "kind": "capitulation_low", "direction": "up", "price": 12.0, "stop": None, "target": None,
                  "outcome": {}, "final": False}
        out = card.evaluate(record, BARS, None, date(2026, 11, 11))
        assert out["entry"] == {"price": None, "at": None} and "m15" not in out and "h1" not in out
