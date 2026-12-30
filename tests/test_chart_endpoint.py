"""GET /chart/{symbol}: indicators with enough history behind them
(src/api/routes.chart_data).

The indicators were worked out on the bars shown alone. 200 calendar days
are about 140 bars, so the EMA200 never had a value at the default view; at
30 and 60 days the EMA50, the BUY/SELL signals and the analysis panel were
gone too. No network.
"""

import numpy as np
import pandas as pd
import pytest

from src.api import routes
from src.signals.generator import generate_signals
from src.signals.indicators import ema


def history(n=900, seed=7, end=None):
    """`n` daily bars ending on the last weekday, or on `end`: a slow climb with noise.
    (Ending "today" gave n - 1 bars on a Saturday or Sunday, and the file
    could not even be collected at a weekend.)"""
    rng = np.random.default_rng(seed)
    end = end or pd.offsets.BDay().rollback(pd.Timestamp.now(tz="UTC").normalize())
    idx = pd.bdate_range(end=end, periods=n) + pd.Timedelta(hours=5)
    assert len(idx) == n
    close = 50 + np.linspace(0, 40, n) + rng.normal(0, 1.0, n).cumsum() * 0.3
    close = np.maximum(close, 5.0)
    return pd.DataFrame({"open": close * 0.995, "high": close * 1.01, "low": close * 0.99, "close": close,
                         "volume": rng.integers(800_000, 1_500_000, n)}, index=idx)


@pytest.fixture
def api(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    world = {"stock": history(), "spy": history(seed=11), "asked": []}

    def get_bars(symbol, days=200, **kw):
        world["asked"].append((symbol, days))
        frame = world["spy"] if symbol == "SPY" else world["stock"]
        if frame is None:
            return None
        return routes._since(frame, days)

    monkeypatch.setattr(routes.client, "get_bars", get_bars)
    app = FastAPI()
    app.include_router(routes.router)
    return TestClient(app), world


def window(world, days):
    return routes._since(world["stock"], days)


class TestTheDefaultView:
    def test_the_ema200_has_values(self, api):
        """About 140 bars are shown; with only those behind it the EMA200 was empty on every one."""
        client, world = api
        bars = client.get("/chart/AMD").json()["bars"]
        assert len(bars) == len(window(world, 200)) and 130 <= len(bars) <= 145
        assert all(b["ema200"] is not None for b in bars)

    def test_the_bars_shown_are_those_of_the_days_asked_for(self, api):
        client, world = api
        bars = client.get("/chart/AMD", params={"days": 200}).json()["bars"]
        shown = window(world, 200)
        assert len(bars) == len(shown)
        assert bars[0]["close"] == round(float(shown["close"].iloc[0]), 2)
        assert bars[-1]["close"] == round(float(shown["close"].iloc[-1]), 2)

    def test_more_history_is_fetched_than_shown(self, api):
        client, world = api
        client.get("/chart/AMD")
        assert ("AMD", 500) in world["asked"] and ("SPY", 500) in world["asked"]
        world["asked"].clear()
        client.get("/chart/AMD", params={"days": 365})
        assert ("AMD", 665) in world["asked"]

    def test_each_value_is_the_one_worked_out_on_all_the_history(self, api):
        client, world = api
        bars = client.get("/chart/AMD").json()["bars"]
        fetched = window(world, 500)
        for name, period in (("ema50", 50), ("ema200", 200)):
            expected = ema(fetched["close"], period)
            assert bars[-1][name] == round(float(expected.iloc[-1]), 2)
            assert bars[0][name] == round(float(expected.loc[window(world, 200).index[0]]), 2)

    def test_strength_against_spy_is_there(self, api):
        client, _ = api
        bars = client.get("/chart/AMD").json()["bars"]
        assert all(b["rs_vs_spy"] is not None for b in bars)

    def test_vwap_is_still_anchored_at_the_first_bar_shown(self, api):
        client, world = api
        first = client.get("/chart/AMD").json()["bars"][0]
        row = window(world, 200).iloc[0]
        assert first["vwap"] == round(float((row["high"] + row["low"] + row["close"]) / 3), 2)


class TestAShortView:
    @pytest.mark.parametrize("days", [30, 60])
    def test_the_averages_do_not_vanish(self, api, days):
        client, world = api
        bars = client.get("/chart/AMD", params={"days": days}).json()["bars"]
        assert len(bars) == len(window(world, days)) < 50
        assert all(b["ema50"] is not None and b["ema200"] is not None and b["rsi"] is not None for b in bars)

    @pytest.mark.parametrize("days", [30, 60, 90, 200, 365])
    def test_the_signals_are_the_scans_whatever_window_is_shown(self, api, days):
        """Worked out on the daily scan's own 200 days: what an alert would say."""
        client, world = api
        expected = [(s.action.value, s.setup_type.value, round(s.entry, 2), round(s.confidence, 2))
                    for s in generate_signals(window(world, 200), "AMD")]
        got = [(s["action"], s["setup_type"], round(s["entry"], 2), round(s["confidence"], 2))
               for s in client.get("/chart/AMD", params={"days": days}).json()["signals"]]
        assert got == expected

    @pytest.mark.parametrize("days", [30, 200, 365])
    def test_the_signal_generator_is_given_the_scans_plain_bars(self, api, monkeypatch, days):
        """Not the bars shown, and not bars that already carry indicators from
        a longer history: the generator then works out its own on exactly
        what the daily scan gives it."""
        client, world = api
        given = []
        monkeypatch.setattr(routes, "generate_signals", lambda df, symbol: given.append(df) or [])
        client.get("/chart/AMD", params={"days": days})
        (frame,) = given
        scan = window(world, 200)
        assert len(frame) == len(scan) and frame.index.equals(scan.index)
        assert "ema9" not in frame.columns and list(frame.columns) == list(scan.columns)

    def test_the_analysis_panel_is_there_with_only_what_can_be_drawn(self, api):
        client, world = api
        body = client.get("/chart/AMD", params={"days": 30}).json()
        ta = body["technical_analysis"]
        assert ta is not None and ta["trend_summary"]
        first = pd.Timestamp(body["bars"][0]["timestamp"])
        first = first.tz_localize("UTC") if first.tzinfo is None else first
        for line in ta["trendlines"]:
            start = pd.Timestamp(line["start_time"])
            start = start.tz_localize("UTC") if start.tzinfo is None else start
            assert start >= first
        for p in ta["patterns"]:
            for pt in p["boundary_points"]:
                when = pd.Timestamp(pt["time"])
                when = when.tz_localize("UTC") if when.tzinfo is None else when
                assert when >= first

    def test_a_long_view_is_analysed_on_its_own_bars_as_before(self, api, monkeypatch):
        client, world = api
        seen = []
        real = routes._compute_technical_analysis
        monkeypatch.setattr(routes, "_compute_technical_analysis",
                            lambda df, visible_from=None: seen.append((len(df), visible_from)) or real(df, visible_from))
        client.get("/chart/AMD", params={"days": 365})
        client.get("/chart/AMD", params={"days": 30})
        assert seen[0] == (len(window(world, 365)), None)
        assert seen[1][0] == len(window(world, 200)) and seen[1][1] is not None


def ending(*closes):
    """A stock flat at 100, then these closes, the last of them on a Tuesday. The signals
    look at whole weeks too, so on another weekday the same closes can give other signals."""
    today = pd.Timestamp.now(tz="UTC").normalize()
    df = history(end=today - pd.Timedelta(days=(today.dayofweek - 1) % 7))
    df["close"] = [100.0] * (len(df) - len(closes)) + list(closes)
    df["open"], df["high"], df["low"] = df["close"], df["close"] * 1.01, df["close"] * 0.99
    return df


def signal(symbol, side, confidence, df):
    from src.data.models import Signal
    return Signal(symbol=symbol, action=side, setup_type="breakout", entry=90, stop_loss=85, target=100, rr_ratio=2,
                  confidence=confidence, timestamp=df.index[-1])


class TestASellOnTheDayItStarts:
    """A stock under its trailing stop gave a SELL every day: on half of all
    days over 34 stocks and funds, for up to 62 in a row."""

    def shown(self, api, *closes):
        client, world = api
        world["stock"] = ending(*closes)
        scan = [s.action.value for s in generate_signals(window(world, 200), "AMD")]
        return [s["action"] for s in client.get("/chart/AMD").json()["signals"]], scan

    @pytest.mark.parametrize("closes, starts", [
        ((90.0,), True),                              # the first close under the stop
        ((90.0, 90.0), False), ((90.0, 89.0, 88.0), False), ((90.0,) * 12, False),
        ((90.0, 99.0, 90.0), True),                   # over it for a day: it starts again
        ((90.0, 90.0, 99.0, 90.0), True),
        ((90.0, 100.0, 90.0), False),                 # a SELL that day too, by another rule (RSI divergence)
    ])
    def test_the_chart_has_it_on_that_day_and_the_scan_on_every_day(self, api, closes, starts):
        chart, scan = self.shown(api, *closes)
        assert "SELL" in scan
        assert ("SELL" in chart) is starts
        assert chart == (scan if starts else [])

    def test_no_sell_over_the_stop(self, api):
        assert self.shown(api) == ([], [])
        chart, scan = self.shown(api, 90.0, 100.0)
        assert chart == scan and "SELL" not in scan

    @pytest.mark.parametrize("before, now, chart", [
        ([], ["SELL"], ["SELL"]),
        (["BUY"], ["SELL"], ["SELL"]),            # a stronger BUY held it back the day before: it starts today
        (["SELL"], ["SELL"], []),
        (["SELL"], ["SELL", "SELL"], []),         # a second rule joins in: no second alert goes out either
        (["SELL"], ["BUY"], ["BUY"]), (["SELL"], [], []),
        (["BUY"], ["BUY"], ["BUY"]), ([], ["BUY", "BUY"], ["BUY", "BUY"]), ([], [], []),
    ])
    def test_it_goes_by_what_the_scan_gave_the_day_before(self, api, monkeypatch, before, now, chart):
        client, world = api
        days = window(world, 200).index
        asked = []

        def scan(df, symbol):
            asked.append((df.index[0], df.index[-1]))
            return [signal(symbol, side, 0.7, df) for side in (now if df.index[-1] == days[-1] else before)]
        monkeypatch.setattr(routes, "generate_signals", scan)
        assert [s["action"] for s in client.get("/chart/AMD").json()["signals"]] == chart
        assert asked == [(days[0], days[-1]), (days[0], days[-2])][:2 if "SELL" in now else 1]

    def test_a_sell_after_a_day_a_stronger_buy_won(self, api, monkeypatch):
        """Under the stop on both days, but the scan said BUY on the first:
        the SELL and its alert come on the second (NVDA, 2026-10-27)."""
        from src.signals import generator
        monkeypatch.setattr(generator, "_buy_signals", lambda df, symbol: (
            [signal(symbol, "BUY", 0.95, df)] if len(df) == len(window(api[1], 200)) - 1 else []))
        assert self.shown(api, 90.0, 90.0) == (["SELL"], ["SELL"])

    @pytest.mark.parametrize("confidence, chart", [(0.6, []), (0.95, ["BUY"])])
    def test_a_sell_that_is_not_shown_still_holds_back_a_weaker_buy(self, api, monkeypatch, confidence, chart):
        """As in the daily scan: no BUY on the page that no alert would give."""
        from src.signals import generator
        monkeypatch.setattr(generator, "_buy_signals", lambda df, symbol: (
            [signal(symbol, "BUY", confidence, df)] if len(df) == len(window(api[1], 200)) else []))
        got, scan = self.shown(api, 90.0, 90.0)
        assert got == chart and scan == (chart or ["SELL"])

    def test_the_page_has_a_sell_on_the_days_its_alert_goes_out(self):
        """The rule the alerts go by, on real prices (with no minimum
        confidence): a key is sent when the day before did not leave it on
        the record."""
        from src.main import _daily_keys, _new_daily_signals
        from tests.test_index_outlook import real
        from tests.test_price_levels import sndk_ten_days_on
        started = standing = after_a_buy = 0
        for symbol, df in (("SNDK", sndk_ten_days_on()), ("SPY", real("SPY")), ("QQQ", real("QQQ"))):
            before = None
            for left in range(45, -1, -1):
                days = df.iloc[:len(df) - left].iloc[-137:]
                scan = generate_signals(days, symbol)
                if before is not None:
                    record = _daily_keys(before) | {"OTHER:BUY"}
                    sent = [s for s in _new_daily_signals(scan, record) if s.action.value == "SELL"]
                    shown = [s for s in routes._signals_to_show(days, symbol) if s.action.value == "SELL"]
                    assert bool(shown) is bool(sent), (symbol, days.index[-1])
                    started += bool(sent)
                    standing += not sent and any(s.action.value == "SELL" for s in scan)
                    after_a_buy += bool(sent) and any(s.action.value == "BUY" for s in before)
                before = scan
        assert started >= 5 and standing >= 20 and after_a_buy >= 1          # it had something to look at

    def test_sndk_in_december(self):
        """Under its stop from December 22 on: one SELL, not four."""
        from tests.test_price_levels import sndk_ten_days_on
        df = sndk_ten_days_on()
        scan, page = [], []
        for left in range(7, -1, -1):
            days = df.iloc[:len(df) - left]
            for got, found in ((scan, generate_signals(days, "SNDK")), (page, routes._signals_to_show(days, "SNDK"))):
                got += [str(days.index[-1])[:10]] * any(s.action.value == "SELL" for s in found)
        assert scan == ["2026-12-22", "2026-12-23", "2026-12-24", "2026-12-28"] and page == ["2026-12-22"]


class TestInView:
    def test_times_with_and_without_a_zone(self):
        first = pd.Timestamp("2026-12-01T05:00:00Z")
        assert routes._in_view("2026-12-01T05:00:00+00:00", first) is True
        assert routes._in_view("2026-11-30T05:00:00", first) is False
        assert routes._in_view(pd.Timestamp("2026-12-02"), first) is True
        assert routes._in_view("anything", None) is True
        assert routes._in_view("not a time", first) is False and routes._in_view(None, first) is False


class TestLittleHistory:
    def test_a_new_listing_shows_what_there_is(self, api):
        client, world = api
        world["stock"] = history(n=40)
        body = client.get("/chart/NEW").json()
        assert len(body["bars"]) == 40 and all(b["ema200"] is None for b in body["bars"])
        assert body["signals"] == [] and body["technical_analysis"] is None

    @pytest.mark.parametrize("frame", [None, history(n=5)])
    def test_too_little_to_draw(self, api, frame):
        client, world = api
        world["stock"] = frame
        assert client.get("/chart/X").json() == {"symbol": "X", "bars": [], "signals": [], "technical_analysis": None}

    def test_bars_that_all_lie_before_the_window_give_an_empty_chart(self, api):
        """Delisted months ago: nothing in the days asked for."""
        client, world = api
        old = history(n=300)
        old.index = old.index - pd.Timedelta(days=700)
        world["stock"] = old
        assert len(routes._since(old, 530)) == 0
        assert client.get("/chart/OLD", params={"days": 30}).json()["bars"] == []

    def test_a_handful_of_bars_in_the_window_is_too_little_to_draw(self, api):
        """Its bars stopped three weeks ago: a 30-day view holds about seven of them."""
        client, world = api
        stopped = history(n=400)
        stopped.index = stopped.index - pd.Timedelta(days=21)
        world["stock"] = stopped
        assert 0 < len(routes._since(stopped, 30)) < 10
        assert client.get("/chart/GONE", params={"days": 30}).json() == {
            "symbol": "GONE", "bars": [], "signals": [], "technical_analysis": None}

    def test_spy_missing_leaves_the_rest(self, api, monkeypatch):
        client, world = api
        real = routes.client.get_bars

        def get_bars(symbol, days=200, **kw):
            if symbol == "SPY":
                raise RuntimeError("alpaca down")
            return real(symbol, days=days)

        monkeypatch.setattr(routes.client, "get_bars", get_bars)
        bars = client.get("/chart/AMD").json()["bars"]
        assert bars and all(b["rs_vs_spy"] is None for b in bars) and bars[-1]["ema200"] is not None
