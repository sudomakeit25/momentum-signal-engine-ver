"""Trading safety: the chop score, skipping Choppy setups, limit entries
with slippage tracking, and stop/size rules for low-priced, jumpy stocks.
Synthetic data and fake brokers only."""

import inspect
import math
from datetime import datetime, time as dtime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from src.data.models import IntradayResult, SetupType, Signal, SignalAction
from src.scanner import chop
from src.trading import auto_trader as at
from src.trading import trade_history as th

ET = ZoneInfo("America/New_York")
DAY = datetime(2026, 11, 30, tzinfo=ET).date()
NOW = datetime(2026, 11, 30, 11, 30, tzinfo=ET)


def bars(closes, start=dtime(10, 0), day=DAY, ranges=None, volume=1000.0):
    """5-minute bars with the given closes; each opens at the previous close."""
    closes = list(map(float, closes))
    opens = [closes[0]] + closes[:-1]
    ranges = ranges or [0.0] * len(closes)
    idx = [datetime.combine(day, start, tzinfo=ET) + timedelta(minutes=5 * i) for i in range(len(closes))]
    hi = [max(o, c) + r / 2 for o, c, r in zip(opens, closes, ranges)]
    lo = [min(o, c) - r / 2 for o, c, r in zip(opens, closes, ranges)]
    return pd.DataFrame({"open": opens, "high": hi, "low": lo, "close": closes, "volume": volume}, index=idx)


# ---------------------------------------------------------------- the chop score

class TestChop:
    def test_empty_none_and_missing_columns(self):
        assert chop.chop_now(None, NOW) is None
        assert chop.chop_now(pd.DataFrame(), NOW) is None
        assert chop.chop_now(pd.DataFrame({"close": [1, 2, 3]}), NOW) is None

    def test_a_single_bar_and_too_few_bars(self):
        assert chop.chop_now(bars([10.0]), NOW) is None
        assert chop.chop_now(bars([10, 10.1, 10.2, 10.3, 10.4]), NOW) is None      # 25 minutes
        assert chop.chop_now(bars([10, 10.1, 10.2, 10.3, 10.4, 10.5]), NOW) is not None

    def test_all_flat_bars_are_not_choppy(self):
        r = chop.chop_now(bars([10.0] * 12), NOW)
        assert r["score"] == 0 and r["choppy"] is False and r["efficiency"] is None

    def test_a_straight_trend_is_orderly(self):
        r = chop.chop_now(bars([10 + 0.1 * i for i in range(12)], ranges=[0.05] * 12), NOW)
        assert r["efficiency"] == pytest.approx(1.0) and r["score"] == 0 and r["choppy"] is False

    def test_back_and_forth_is_choppy(self):
        zigzag = [10.0, 10.3, 10.0, 10.3, 10.0, 10.3, 10.0, 10.3, 10.0, 10.3, 10.0, 10.05]
        r = chop.chop_now(bars(zigzag, ranges=[0.05] * 12), NOW)
        assert r["efficiency"] <= chop.CHOPPY_MAX_EFFICIENCY and r["choppy"] is True and r["score"] >= 85
        assert r["vwap_crosses"] >= 5

    def test_one_huge_spike_is_reported_but_not_called_choppy(self):
        trend = [10 + 0.1 * i for i in range(12)]
        ranges = [0.05] * 12
        ranges[6] = 2.0                                                      # a vertical one-bar spike
        r = chop.chop_now(bars(trend, ranges=ranges), NOW)
        assert r["spike"] >= 10 and r["choppy"] is False                    # the replay: spikes did not predict failures

    def test_efficiency_matches_a_recount(self):
        closes = [10, 10.4, 10.1, 10.6, 10.2, 10.9, 10.5, 11.0, 10.7, 11.3, 11.0, 11.4]
        df = bars(closes)
        r = chop.chop_now(df, NOW)
        o, c = df["open"].to_numpy(), df["close"].to_numpy()
        path = abs(c[0] - o[0]) + np.abs(np.diff(c)).sum()
        assert r["efficiency"] == pytest.approx(round(abs(c[-1] - o[0]) / path, 3))
        assert r["score"] == round(100 * (1 - abs(c[-1] - o[0]) / path))

    def test_gaps_between_bars_never_push_efficiency_past_1(self):
        df = bars([10 + 0.1 * i for i in range(14)])
        df["open"] = df["open"] - 0.05                                       # every bar opens below the last close
        df["low"] = df[["low", "open"]].min(axis=1)
        f = chop.chop_frame(chop.session_frame(df))
        assert (f["efficiency"].dropna() <= 1.0 + 1e-12).all()
        assert chop.chop_now(df, NOW)["efficiency"] <= 1.0

    def test_only_the_last_hour_counts(self):
        early_chop = [10.0, 10.5] * 6
        late_trend = [10.5 + 0.1 * i for i in range(1, 13)]                  # carries on from the last early close
        r = chop.chop_now(bars(early_chop + late_trend), NOW)
        assert r["bars"] == chop.WINDOW and r["efficiency"] == pytest.approx(1.0) and not r["choppy"]
        assert chop.chop_now(bars(early_chop), NOW)["choppy"] is True

    def test_out_of_order_and_duplicate_timestamps(self):
        df = bars([10.0, 10.3, 10.0, 10.3, 10.0, 10.3, 10.0, 10.3, 10.1, 10.2])
        shuffled = pd.concat([df.iloc[::-1], df.iloc[2:4]])
        assert chop.chop_now(shuffled, NOW) == chop.chop_now(df, NOW)

    def test_outside_the_session_and_other_days_are_ignored(self):
        df = bars([10 + 0.1 * i for i in range(12)])
        pre = bars([50.0, 10.0, 50.0, 10.0], start=dtime(8, 0))                 # pre-market junk
        yesterday = bars([50.0, 10.0] * 6, day=DAY - timedelta(days=1))
        assert chop.chop_now(pd.concat([yesterday, pre, df]), NOW) == chop.chop_now(df, NOW)

    def test_bad_rows_are_dropped(self):
        df = bars([10 + 0.1 * i for i in range(12)])
        bad = df.iloc[:2].copy()
        bad.index = bad.index + timedelta(seconds=30)
        bad["close"] = [np.nan, -5.0]
        assert chop.chop_now(pd.concat([df, bad]), NOW) == chop.chop_now(df, NOW)

    def test_no_hindsight(self):
        df = bars([10.0, 10.3, 10.0, 10.4, 10.1, 10.6, 10.2, 10.8, 10.4, 11.0, 10.6, 11.2, 10.9, 11.5])
        f = chop.chop_frame(chop.session_frame(df))
        changed = df.copy()
        changed.iloc[10:, :4] *= 2
        g = chop.chop_frame(chop.session_frame(changed))
        assert f.iloc[:10].equals(g.iloc[:10])

    def test_for_symbols_never_raises(self, monkeypatch):
        from src.data import client
        good = bars([10 + 0.1 * i for i in range(12)])
        monkeypatch.setattr(client, "get_intraday_multi_bars",
                            lambda syms, minutes_back=400, timeframe_minutes=5: {"AAA": good, "BBB": good.iloc[:2]})
        out = chop.for_symbols(["AAA", "BBB", "CCC"], NOW)
        assert set(out) == {"AAA"}
        monkeypatch.setattr(client, "get_intraday_multi_bars", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
        assert chop.for_symbols(["AAA"], NOW) == {}

    def test_skip_log(self, monkeypatch):
        monkeypatch.setattr(chop, "_skips_mem", [])
        chop.log_skips([{"symbol": "CLSK", "setup": "range_breakout", "where": "alert", "score": 91}],
                       now=NOW - timedelta(days=10))
        chop.log_skips([{"symbol": "RIOT", "setup": "vwap_reclaim", "where": "auto-trader", "score": 88}], now=NOW)
        rows = chop.recent_skips(7, now=NOW)
        assert [(r["symbol"], r["where"], r["score"]) for r in rows] == [("RIOT", "auto-trader", 88)]
        monkeypatch.setattr(chop, "SKIPS_MAX", 3)
        chop.log_skips([{"symbol": f"S{i}", "setup": "x", "where": "alert", "score": 90} for i in range(5)], now=NOW)
        assert len(chop._skips_mem) == 3


# ---------------------------------------------------------------- alerts and the scorecard

class TestAlertsAndScorecard:
    def test_choppy_alerts_are_dropped_and_logged(self, monkeypatch):
        from src import main
        logged = []
        monkeypatch.setattr(chop, "log_skips", lambda rows, now=None: logged.extend(rows))
        readings = {"AAA": {"score": 90, "choppy": True, "efficiency": 0.1}, "BBB": {"score": 40, "choppy": False}}
        keep, skipped = main._drop_choppy(["AAA", "BBB", "CCC"], readings.get,
                                          lambda s: {"symbol": s, "setup": "range_breakout", "direction": "up"})
        assert keep == ["BBB", "CCC"] and skipped == ["AAA"]
        assert logged == [{"symbol": "AAA", "setup": "range_breakout", "direction": "up", "where": "alert",
                           "score": 90, "efficiency": 0.1}]

    def test_switch_off_keeps_everything(self, monkeypatch):
        from config.settings import settings
        from src import main
        monkeypatch.setattr(settings, "alerts_skip_choppy", False)
        keep, skipped = main._drop_choppy(["AAA"], lambda s: {"choppy": True, "score": 99}, lambda s: {})
        assert keep == ["AAA"] and skipped == []

    def test_chop_fields(self):
        from src import main
        assert main._chop_fields(None) == {} and main._chop_fields({"score": None}) == {}
        assert main._chop_fields({"score": 90, "choppy": True}) == {"chop": 90, "choppy": True}

    def test_scorecard_keeps_chop_and_splits_by_it(self, monkeypatch):
        from src.scanner import scorecard as sc
        monkeypatch.setattr(sc, "_mem", None)
        monkeypatch.setattr(sc, "_KEEP_DAYS", 100_000)     # kept by the real date; NOW is fixed
        sc.log_alerts([{"symbol": "AAA", "kind": "range_breakout", "direction": "up", "price": 10.0, "chop": 90, "choppy": True},
                       {"symbol": "BBB", "kind": "range_breakout", "direction": "up", "price": 10.0, "chop": 30, "choppy": False},
                       {"symbol": "CCC", "kind": "range_breakout", "direction": "up", "price": 10.0}], now=NOW)
        recs = {r["symbol"]: r for r in sc._load()}
        assert (recs["AAA"]["chop"], recs["AAA"]["choppy"]) == (90, True)
        assert recs["CCC"]["chop"] is None and recs["CCC"]["choppy"] is None
        for r in sc._load():
            r["outcome"] = {"h1": 1.0 if r["symbol"] == "BBB" else -1.0}
        rows = {r["choppy"]: r for r in sc.summarize_by_chop(sc._load())}
        assert rows[True]["alerts"] == 1 and rows[True]["h1"]["win_pct"] == 0
        assert rows[False]["alerts"] == 1 and rows[False]["h1"]["win_pct"] == 100   # CCC (unknown) is in neither

    def test_wiring(self):
        from src import main
        loop = inspect.getsource(main._intraday_scan_loop)
        # the pattern scan's own fetch (same symbols, 120 minutes), so its cached bars are reused
        assert loop.index("chop.for_symbols(pattern_symbols, minutes_back=DEFAULT_WINDOW_MINUTES + 30)") < loop.index(
            "_drop_choppy(\n                new_patterns")
        assert "**_chop_fields(chop_map.get(p.symbol))" in loop
        assert "**_chop_fields(row_chop.get(s.symbol))" in loop
        guard = inspect.getsource(main._auto_trade_guard_loop)
        assert "auto_trader.cancel_stale_entries()" in guard


# ---------------------------------------------------------------- the auto-trader

ACCT = {"equity": 100_000.0, "last_equity": 100_000.0, "buying_power": 200_000.0}
MON_11 = datetime(2026, 11, 30, 11, 0, tzinfo=ET)


def sig(entry=100.0, stop=99.0, target=102.0, action=SignalAction.BUY, symbol="NVDA"):
    return Signal(symbol=symbol, action=action, setup_type=SetupType.HIGHER_LOW, reason="test",
                  entry=entry, stop_loss=stop, target=target, rr_ratio=2.0, confidence=0.8,
                  timestamp=MON_11)


def row(price=100.0, atr_pct=4.0, choppy=False, chop_score=None, symbol="NVDA"):
    return IntradayResult(symbol=symbol, price=price, change_pct=3.0, atr_pct=atr_pct, rvol=2.0,
                          volume=1_000_000, avg_volume=5_000_000, day_high=price * 1.02, day_low=price * 0.98,
                          vwap_dist_pct=0.5, score=1.0, earnings_known=True,
                          choppy=choppy, chop_score=chop_score)


def cfg(**kw):
    base = dict(enabled=True, require_persistent_store=False, require_earnings_check=True)
    base.update(kw)
    return at.AutoTradeConfig(**base)


def evaluate(signal=None, r=None, c=None, quote=(99.98, 100.02)):
    return at.evaluate(signal or sig(), r if r is not None else row(), c or cfg(), "", at.DayCounts(), ACCT,
                       {}, quote, now=MON_11, minutes_to_close=300.0)


class TestAutoTraderRules:
    def test_choppy_tape_is_skipped(self):
        d = evaluate(r=row(choppy=True, chop_score=91))
        assert not d.trade and d.reason == "choppy tape (chop score 91)"
        assert evaluate(r=row(choppy=True, chop_score=91), c=cfg(skip_choppy=False)).trade

    def test_a_tight_stop_is_widened_and_the_size_shrinks(self):
        # 4% daily ATR on $100: the stop must be at least 0.25 x $4 = $1.00 away
        d = evaluate(sig(stop=99.7, target=103.0))
        # 100.02 - 0.25 x 4% x 100.02 = 99.0198, rounded down so the stop is at least that far away
        assert d.trade and d.stop == pytest.approx(99.01) and "stop widened from 99.70 to 99.01" in d.note
        assert d.limit_price - d.stop >= 0.25 * 0.04 * d.ref_price
        assert d.qty == math.floor(50 / (d.limit_price - d.stop))              # still about $50 at risk
        loose = evaluate(sig(stop=98.0, target=104.0))
        assert loose.stop == pytest.approx(98.0) and loose.note == ""

    def test_widening_never_revives_a_broken_setup(self):
        d = evaluate(quote=(98.97, 98.99))                                     # the ask is already below the stop
        assert not d.trade and d.reason == "quote is at or beyond stop/target" and not d.note
        d = evaluate(quote=(98.98, 99.0))                                       # the ask is at the stop
        assert not d.trade and d.reason == "quote is at or beyond stop/target"

    def test_widening_can_leave_too_little_reward(self):
        d = evaluate(sig(stop=99.8, target=100.8))
        assert not d.trade and "reward:risk" in d.reason and "stop widened" in d.reason

    def test_no_atr_no_widening(self):
        d = evaluate(sig(stop=99.7, target=103.0), r=row(atr_pct=0.0))
        assert d.trade and d.stop == pytest.approx(99.7) and d.note == ""

    def test_low_priced_stock_gets_the_lower_cap(self):
        c = cfg(risk_per_trade_usd=50.0, max_position_usd=5000.0, low_price_usd=10.0,
                low_price_max_position_usd=1500.0, min_stop_atr_frac=0.0)
        d = evaluate(sig(entry=6.0, stop=5.97, target=6.10), r=row(price=6.0), c=c, quote=(5.99, 6.0))
        assert d.trade and d.qty * d.limit_price <= 1500.0 and d.qty == math.floor(1500.0 / d.limit_price)
        hi = evaluate(sig(entry=50.0, stop=49.90, target=50.3), r=row(price=50.0), c=c, quote=(49.99, 50.0))
        assert hi.qty * hi.limit_price <= 5000.0 and hi.qty * hi.limit_price > 1500.0

    def test_the_dollar_risk_rule_holds(self):
        d = evaluate()
        assert d.qty * (d.limit_price - d.stop) <= 50.0 + 1e-9

    def test_a_short(self):
        c = cfg(allow_shorts=True, min_stop_atr_frac=0.0)
        d = evaluate(sig(entry=100.0, stop=101.0, target=98.0, action=SignalAction.SELL), c=c)
        assert d.trade and d.limit_price <= 99.98 and d.stop == 101.0
        assert d.qty * (d.stop - d.limit_price) <= 50.0 + 1e-9

    def test_a_short_never_exceeds_the_value_cap_at_the_bid(self):
        # the limit sits below the bid: capped at the limit alone it would be 51 shares, $5,003 at the bid
        c = cfg(allow_shorts=True, min_stop_atr_frac=0.0, risk_per_trade_usd=1000.0, max_position_usd=5000.0)
        d = evaluate(sig(entry=98.10, stop=99.10, target=95.0, action=SignalAction.SELL),
                     r=row(price=98.1), c=c, quote=(98.10, 98.14))
        assert d.trade and math.floor(5000.0 / d.limit_price) == 51
        assert d.qty == 50 and d.qty * 98.10 <= 5000.0

    @pytest.mark.parametrize("action,stop,target", [(SignalAction.BUY, 99.0, 100.10), (SignalAction.SELL, 101.0, 99.90)])
    def test_the_limit_stays_short_of_the_target(self, action, stop, target):
        # a large buffer and a low minimum reward:risk would put the limit past the target
        c = cfg(allow_shorts=True, min_stop_atr_frac=0.0, limit_buffer_risk_frac=0.5,
                limit_buffer_max_pct=5.0, min_rr_at_quote=0.01)
        d = evaluate(sig(entry=100.0, stop=stop, target=target, action=action), c=c)
        assert d.trade
        if action == SignalAction.BUY:
            assert 100.02 <= d.limit_price <= round(target - 0.01, 2)
        else:
            assert round(target + 0.01, 2) <= d.limit_price <= 99.98

    def test_a_sub_dollar_stop_keeps_its_ticks_and_the_risk_holds(self, monkeypatch):
        c = cfg(low_price_max_position_usd=50_000.0)
        d = evaluate(sig(entry=0.85, stop=0.83, target=0.9537), r=row(price=0.85, atr_pct=12.0), c=c,
                     quote=(0.8499, 0.85))
        assert d.trade and d.stop == pytest.approx(0.8245)          # 0.85 - 0.25 x 12% x 0.85, on the 0.0001 tick
        assert d.qty * (d.limit_price - d.stop) <= 50.0 + 1e-9
        b, client = at.AlpacaPaperBroker(), FakeClient()
        monkeypatch.setattr(b, "_client", lambda: client)
        b.submit_bracket("X", "buy", d.qty, d.stop, 0.9537, "mse-auto-x", limit_price=d.limit_price)
        assert float(client.requests[0].stop_loss.stop_price) == pytest.approx(0.8245)   # not rounded to 0.82
        assert float(client.requests[0].take_profit.limit_price) == pytest.approx(0.9537)

    def test_an_off_tick_stop_is_put_on_the_tick_before_sizing(self):
        d = evaluate(sig(entry=100.0, stop=98.995, target=103.0), c=cfg(min_stop_atr_frac=0.0))
        assert d.trade and d.stop == 98.99 and d.qty * (d.limit_price - d.stop) <= 50.0 + 1e-9

    @pytest.mark.parametrize("bad", [float("nan"), float("inf"), -1.0, "x"])
    def test_bad_settings_fall_back(self, bad):
        c = at.AutoTradeConfig(limit_buffer_risk_frac=bad, min_stop_atr_frac=bad, low_price_usd=bad)
        assert 0 <= c.limit_buffer_risk_frac <= 0.5 and 0 <= c.min_stop_atr_frac <= 1 and c.low_price_usd >= 0


class TestEntryLimit:
    def test_buy_buffer(self):
        c = cfg()
        assert at.entry_limit(100.02, 1.02, 100.0, 1.0, True, c) == pytest.approx(100.13)

    def test_capped_by_price_and_chase(self):
        c = cfg(limit_buffer_risk_frac=0.5, limit_buffer_max_pct=0.1)
        assert at.entry_limit(100.0, 10.0, 100.0, 10.0, True, c) == pytest.approx(100.1)     # 0.1% of price
        c2 = cfg(limit_buffer_risk_frac=0.5, max_chase_frac=0.05)
        assert at.entry_limit(100.0, 1.0, 100.0, 1.0, True, c2) == pytest.approx(100.05)     # chase allowance

    def test_never_below_the_quote(self):
        c = cfg(max_chase_frac=0.0)
        assert at.entry_limit(100.2, 1.2, 100.0, 1.0, True, c) == pytest.approx(100.2)

    def test_sell_side(self):
        assert at.entry_limit(99.98, 1.02, 100.0, 1.0, False, cfg()) == pytest.approx(99.87)

    def test_zero_buffer_is_the_quote(self):
        assert at.entry_limit(100.02, 1.02, 100.0, 1.0, True, cfg(limit_buffer_risk_frac=0.0)) == pytest.approx(100.02)

    def test_sub_dollar_ticks(self):
        # buffer: the smaller of 10% of the 0.02 stop distance and 0.3% of the price (0.00154)
        assert at.entry_limit(0.5123, 0.02, 0.51, 0.02, True, cfg()) == pytest.approx(0.5139)
        assert at._tick_round(0.51234, up=True) == pytest.approx(0.5124)
        assert at._tick_round(6.123, up=False) == pytest.approx(6.12)


class FakeClient:
    def __init__(self):
        self.requests = []

    def submit_order(self, req):
        self.requests.append(req)
        return type("O", (), {"id": "o1", "status": type("S", (), {"value": "accepted"})()})()


class TestAlpacaBracket:
    def test_limit_request(self, monkeypatch):
        b, client = at.AlpacaPaperBroker(), FakeClient()
        monkeypatch.setattr(b, "_client", lambda: client)
        b.submit_bracket("NVDA", "buy", 10, 99.0, 102.0, "mse-auto-x", limit_price=100.123)
        req = client.requests[0]
        assert type(req).__name__ == "LimitOrderRequest" and float(req.limit_price) == pytest.approx(100.13)
        assert float(req.stop_loss.stop_price) == 99.0 and float(req.take_profit.limit_price) == 102.0

    def test_market_without_a_limit(self, monkeypatch):
        b, client = at.AlpacaPaperBroker(), FakeClient()
        monkeypatch.setattr(b, "_client", lambda: client)
        b.submit_bracket("NVDA", "sell", 10, 101.0, 98.0, "mse-auto-y")
        assert type(client.requests[0]).__name__ == "MarketOrderRequest"


class SweepBroker:
    def __init__(self, orders, fail=False):
        self.orders, self.fail, self.cancelled = orders, fail, []

    def is_paper(self):
        return True

    def open_orders(self):
        if self.fail:
            raise RuntimeError("alpaca down")
        return self.orders

    def cancel_order(self, order_id):
        self.cancelled.append(order_id)


def order(coid, age_s, status="new", kind="limit", filled=0.0, qty=10.0, symbol="NVDA"):
    return {"order_id": coid + "-id", "client_order_id": coid, "symbol": symbol, "status": status,
            "order_type": kind, "limit_price": 100.13, "qty": qty, "filled_qty": filled,
            "ts": MON_11.timestamp() - age_s}


COID = "mse-auto-2026-11-30-NVDA-higher_low"


class GroupBroker:
    """One entry limit with its bracket legs, following Alpaca's rules: the
    legs are held (inactive) until the entry fills completely, and cancelling
    one order of the bracket cancels the rest of the group."""

    def __init__(self, filled=4.0, qty=10.0, age_s=90, side="buy", status=None, fail_close=0,
                 on_cancel=None, lag=0, lag_then=None, leg_lag=0):
        exit_side = "sell" if side == "buy" else "buy"
        full = filled >= qty
        leg = lambda tag: {"order_id": f"{tag}-id", "client_order_id": "", "symbol": "NVDA", "side": exit_side,
                           "status": "new" if full else "held", "order_type": "limit" if tag == "tp" else "stop",
                           "qty": qty, "filled_qty": 0.0, "ts": MON_11.timestamp() - age_s, "fill_ts": 0.0,
                           "date": "2026-11-30", "legs": []}
        self.entry = {"order_id": COID + "-id", "client_order_id": COID, "symbol": "NVDA", "side": side,
                      "status": status or ("filled" if full else "partially_filled" if filled else "new"),
                      "order_type": "limit", "limit_price": 100.13, "qty": qty, "filled_qty": filled,
                      "ts": MON_11.timestamp() - age_s, "fill_ts": MON_11.timestamp() - 30, "date": "2026-11-30",
                      "legs": [leg("tp"), leg("sl")]}
        self.position = filled if side == "buy" else -filled
        self.flats, self.cancelled, self.fail_close = [], [], fail_close
        self.on_cancel = on_cancel      # what happens at the broker while a cancel is in flight
        self.lag = lag                  # reads before a cancel takes effect
        self.lag_then = lag_then        # what happens instead when the lag ends (a fill, say)
        self.leg_lag = leg_lag          # reads the legs stay open after the entry is cancelled
        self.closed_while = []          # the entry's and legs' statuses whenever a close was sent

    def is_paper(self):
        return True

    def clock(self):
        return {"is_open": True, "minutes_to_close": 300.0}

    def _all(self):
        return [self.entry, *self.entry["legs"], *self.flats]

    def open_orders(self):                                   # a snapshot, like the real API
        e = self.entry
        return [dict(e, legs=[dict(x) for x in e["legs"]])] if e["status"] not in at._TERMINAL else []

    def open_order_ids(self, symbol):
        if self.lag:
            self.lag -= 1
            if not self.lag:
                (self.lag_then or GroupBroker._cancel_group)(self)
        elif self.leg_lag and self.entry["status"] in at._TERMINAL:
            self.leg_lag -= 1
            if not self.leg_lag:
                self._cancel_group()
        return [o["order_id"] for o in self._all() if o["status"] not in at._TERMINAL]

    def _cancel_group(self):
        if self.entry["status"] not in at._TERMINAL:
            self.entry["status"] = "canceled"
        for o in self.entry["legs"]:
            if o["status"] not in at._TERMINAL:
                o["status"] = "pending_cancel" if self.leg_lag else "canceled"

    def cancel_order(self, order_id):
        self.cancelled.append(order_id)
        if self.on_cancel:
            hook, self.on_cancel = self.on_cancel, None
            hook(self)
        elif self.lag:
            self.entry["status"] = "pending_cancel"
        elif order_id in {o["order_id"] for o in [self.entry, *self.entry["legs"]]}:
            self._cancel_group()

    def account_orders(self, since):
        return [dict(self.entry, legs=[dict(x) for x in self.entry["legs"]]), *map(dict, self.flats)]

    def positions(self):
        return {"NVDA": self.position} if self.position else {}

    def submit_market(self, symbol, side, qty, client_order_id):
        legs_open = any(x["status"] not in at._TERMINAL for x in self.entry["legs"])
        self.closed_while.append(self.entry["status"] + ("+legs open" if legs_open else ""))
        if legs_open:
            raise RuntimeError("insufficient qty available for order")          # the legs still reserve the shares
        if self.fail_close:
            self.fail_close -= 1
            raise RuntimeError("alpaca down")
        self.flats.append({"order_id": f"flat-{len(self.flats)}", "client_order_id": client_order_id,
                           "symbol": symbol, "side": side, "status": "filled", "order_type": "market",
                           "qty": float(qty), "filled_qty": float(qty), "ts": MON_11.timestamp(),
                           "fill_ts": MON_11.timestamp(), "date": "2026-11-30", "legs": []})
        self.position += -qty if side == "sell" else qty
        return {"order_id": self.flats[-1]["order_id"], "status": "accepted"}


def _fill_rest(b):
    """The rest of the entry fills: the bracket is whole and its legs go live."""
    b.entry.update(status="filled", filled_qty=b.entry["qty"])
    for leg in b.entry["legs"]:
        leg["status"] = "new"
    b.position = b.entry["qty"] if b.entry["side"] == "buy" else -b.entry["qty"]


class TestStaleEntries:
    @pytest.fixture(autouse=True)
    def market(self, monkeypatch):
        from src.notifications import alert_rules
        monkeypatch.setattr(alert_rules, "market_open", lambda now=None: True)
        monkeypatch.setattr(at, "_partials_to_close", {})
        monkeypatch.setattr(at.time, "sleep", lambda s: None)
        self.notices = []
        monkeypatch.setattr(at, "add_notice", lambda sym, text, date: self.notices.append((sym, text)))

    def test_a_limit_that_never_fills_is_cancelled(self):
        b = SweepBroker([order("mse-auto-2026-11-30-NVDA-higher_low", 200)])
        out = at.cancel_stale_entries(b, cfg(), now=MON_11)
        assert b.cancelled == ["mse-auto-2026-11-30-NVDA-higher_low-id"]
        assert "not filled within 180s; cancelled" in out[0] and self.notices[0][0] == "NVDA"

    def test_a_young_limit_waits(self):
        b = SweepBroker([order("mse-auto-2026-11-30-NVDA-higher_low", 60)])
        assert at.cancel_stale_entries(b, cfg(), now=MON_11) == [] and b.cancelled == []

    def test_a_partial_fill_is_cancelled_and_its_shares_closed(self):
        # its stop and target never became active and are cancelled with it,
        # so the 4 shares bought would have no stop: they are closed
        b = GroupBroker(filled=4.0, age_s=90)
        out = at.cancel_stale_entries(b, cfg(), now=MON_11)
        assert b.cancelled == [COID + "-id"] and b.entry["status"] == "canceled"
        assert [(f["side"], f["qty"], f["client_order_id"]) for f in b.flats] == [
            ("sell", 4.0, "mse-auto-flat-2026-11-30-NVDA-higher_low-1")]
        assert b.position == 0 and "partly filled (4 of 10 shares): rest cancelled and the filled shares closed" in out[0]
        assert at.cancel_stale_entries(b, cfg(), now=MON_11) == [] and len(b.flats) == 1    # never twice

    def test_switching_the_bot_off_does_not_strand_its_orders(self):
        b = GroupBroker(filled=4.0, age_s=90)
        assert at.cancel_stale_entries(b, cfg(enabled=False), now=MON_11)
        assert [f["qty"] for f in b.flats] == [4.0]
        s = SweepBroker([order("mse-auto-2026-11-30-NVDA-x", 999)])
        assert at.cancel_stale_entries(s, cfg(enabled=False), now=MON_11) and s.cancelled

    def test_the_rest_filling_before_the_cancel_lands_keeps_the_bracket(self):
        b = GroupBroker(filled=4.0, age_s=90, on_cancel=_fill_rest)
        out = at.cancel_stale_entries(b, cfg(), now=MON_11)
        assert b.flats == [] and at._partials_to_close == {} and "stop and target are active" in out[0]
        assert at.cancel_stale_entries(b, cfg(), now=MON_11) == [] and b.flats == []

    def test_shares_filled_during_the_cancel_are_closed_too(self):
        def more_fill(b):
            b.entry.update(filled_qty=7.0)
            b._cancel_group()
            b.position = 7.0
        b = GroupBroker(filled=4.0, age_s=90, on_cancel=more_fill)
        at.cancel_stale_entries(b, cfg(), now=MON_11)
        assert [f["qty"] for f in b.flats] == [7.0] and b.position == 0      # the recount, not the 4 first seen

    def test_a_fill_during_a_slow_cancel_keeps_the_bracket(self):
        b = GroupBroker(filled=4.0, age_s=90, lag=2, lag_then=_fill_rest)
        out = at.cancel_stale_entries(b, cfg(), now=MON_11)
        assert b.flats == [] and at._partials_to_close == {} and "stop and target are active" in out[0]

    def test_legs_that_go_after_the_entry_are_waited_for(self):
        b = GroupBroker(filled=4.0, age_s=90, leg_lag=3)
        at.cancel_stale_entries(b, cfg(), now=MON_11)
        assert b.closed_while == ["canceled"] and [f["qty"] for f in b.flats] == [4.0]

    def test_a_slow_cancel_is_waited_for_before_closing(self):
        b = GroupBroker(filled=4.0, age_s=90, lag=3)
        at.cancel_stale_entries(b, cfg(), now=MON_11)
        assert b.closed_while == ["canceled"] and [f["qty"] for f in b.flats] == [4.0]

    def test_a_partial_fill_waits_a_minute_not_the_full_ttl(self):
        assert at.cancel_stale_entries(GroupBroker(filled=4.0, age_s=45), cfg(), now=MON_11) == []
        assert at.cancel_stale_entries(GroupBroker(filled=4.0, age_s=60), cfg(), now=MON_11)
        assert at.cancel_stale_entries(GroupBroker(filled=0.0, age_s=90), cfg(), now=MON_11) == []

    def test_a_short_partial_fill_is_bought_back(self):
        b = GroupBroker(filled=3.0, age_s=90, side="sell")
        at.cancel_stale_entries(b, cfg(), now=MON_11)
        assert [(f["side"], f["qty"]) for f in b.flats] == [("buy", 3.0)] and b.position == 0

    def test_a_failed_close_is_retried_on_the_next_tick(self):
        b = GroupBroker(filled=4.0, age_s=90, fail_close=1)
        out = at.cancel_stale_entries(b, cfg(), now=MON_11)
        assert "closing the filled shares is being retried" in out[0] and b.flats == []
        out = at.cancel_stale_entries(b, cfg(), now=MON_11)
        assert [f["qty"] for f in b.flats] == [4.0] and at._partials_to_close == {} and "closed" in out[0]

    def test_after_a_restart_the_leftover_check_closes_the_shares(self, monkeypatch):
        # the entry was cancelled but the server restarted before the close
        b = GroupBroker(filled=4.0, age_s=90)
        b.cancel_order(COID + "-id")
        monkeypatch.setattr(at, "_last_stale_check", -1e18)
        assert at.maybe_flatten(b, cfg(), now=MON_11) == ["NVDA"]
        assert [(f["side"], f["qty"]) for f in b.flats] == [("sell", 4.0)] and b.position == 0

    def test_the_leftover_check_waits_while_the_legs_are_still_open(self, monkeypatch):
        b = GroupBroker(filled=4.0, age_s=90)
        b.entry["status"] = "canceled"                              # its legs not cancelled yet
        monkeypatch.setattr(at, "_last_stale_check", -1e18)
        assert at.maybe_flatten(b, cfg(), now=MON_11) == [] and b.flats == [] and b.cancelled == []

    def test_the_leftover_check_leaves_a_protected_position_alone(self, monkeypatch):
        b = GroupBroker(filled=10.0, age_s=90)                     # filled in full: legs live
        monkeypatch.setattr(at, "_last_stale_check", -1e18)
        assert at.maybe_flatten(b, cfg(), now=MON_11) == [] and b.flats == []
        assert at.cancel_stale_entries(b, cfg(), now=MON_11) == [] and b.cancelled == []

    def test_other_orders_are_left_alone(self):
        b = SweepBroker([order("user-order", 999), order("mse-auto-flat-2026-11-30-NVDA-x-1", 999),
                         order("mse-auto-2026-11-30-AMD-x", 999, kind="market"),
                         order("mse-auto-2026-11-30-TSLA-x", 999, status="filled")])
        assert at.cancel_stale_entries(b, cfg(), now=MON_11) == [] and b.cancelled == []

    def test_off_hours_or_broken(self, monkeypatch):
        from src.notifications import alert_rules
        b = SweepBroker([order("mse-auto-2026-11-30-NVDA-x", 999)])
        assert at.cancel_stale_entries(SweepBroker([], fail=True), cfg(), now=MON_11) == []
        monkeypatch.setattr(alert_rules, "market_open", lambda now=None: False)
        assert at.cancel_stale_entries(b, cfg(), now=MON_11) == [] and b.cancelled == []


class TestSlippage:
    def trade(self, coid="c1", side="buy", fill=100.10, qty=10.0):
        return {"client_order_id": coid, "side": side, "entry_price": fill, "qty": qty}

    def test_buy_and_sell(self):
        trades = [self.trade("b", "buy", 100.10), self.trade("s", "sell", 99.95)]
        th.add_slippage(trades, {"b": {"quote": 100.02, "limit": 100.13}, "s": {"quote": 99.98, "limit": 99.87}})
        b, s = trades
        assert b["slippage"] == pytest.approx(0.08) and b["slippage_usd"] == pytest.approx(0.8)
        assert b["slippage_pct"] == pytest.approx(0.08 / 100.02 * 100, abs=1e-3) and b["limit_price"] == 100.13
        assert s["slippage"] == pytest.approx(0.03)                              # sold 3 cents below the quote: worse
        assert b["intended_price"] == 100.02

    def test_better_fills_are_negative(self):
        t = [self.trade(fill=99.99)]
        th.add_slippage(t, {"c1": {"quote": 100.02}})
        assert t[0]["slippage"] == pytest.approx(-0.03)

    def test_partial_fill_counts_only_the_filled_shares(self):
        t = [self.trade(qty=4.0)]
        th.add_slippage(t, {"c1": {"quote": 100.0}})
        assert t[0]["slippage_usd"] == pytest.approx(0.4)

    def test_no_intent_or_no_fill(self):
        t = [self.trade("old"), {"client_order_id": "c1", "side": "buy", "entry_price": None, "qty": 0.0}]
        th.add_slippage(t, {"c1": {"quote": 100.0, "limit": 100.1}})
        assert t[0]["slippage"] is None and t[0]["intended_price"] is None
        assert t[1]["slippage"] is None and t[1]["limit_price"] == 100.1

    def test_summary_totals(self):
        trades = [dict(self.trade("a", fill=100.1), outcome="open", pnl=None, r_multiple=None, date="2026-11-30",
                       setup="higher_low"),
                  dict(self.trade("b", fill=99.9), outcome="open", pnl=None, r_multiple=None, date="2026-11-30",
                       setup="higher_low")]
        th.add_slippage(trades, {"a": {"quote": 100.0}, "b": {"quote": 100.0}})
        tot = th.summarize(trades)["totals"]
        assert tot["slipped_trades"] == 2 and tot["avg_slippage_pct"] == pytest.approx(0.0)
        assert tot["slippage_usd"] == pytest.approx(0.0)

    def test_intents_when_redis_fails(self, monkeypatch):
        class Down:
            def get(self, k):
                raise RuntimeError("redis down")

            def set(self, k, v):
                raise RuntimeError("redis down")

        class WriteFails(dict):
            def get(self, k):
                return dict.get(self, k)

            def set(self, k, v):
                raise RuntimeError("redis read-only")

        monkeypatch.setattr(at, "_MEM", {})
        monkeypatch.setattr(at, "_UNSYNCED", set())
        monkeypatch.setattr(at, "_get_redis", lambda: Down())
        at.save_intent("c1", {"quote": 100.0, "time": "2026-11-30T10:00:00"})    # never raises
        assert at.load_intents() == {}
        monkeypatch.setattr(at, "_get_redis", lambda: WriteFails())
        at.save_intent("c2", {"quote": 101.0, "time": "2026-11-30T10:01:00"})
        assert set(at.load_intents()) == {"c2"}                                   # held in memory until Redis is back

    def test_intents_round_trip_and_stay_bounded(self, monkeypatch):
        monkeypatch.setattr(at, "_MEM", {})
        monkeypatch.setattr(at, "INTENTS_MAX", 2)
        for i in range(3):
            at.save_intent(f"c{i}", {"quote": 100 + i, "time": f"2026-11-30T10:0{i}:00"})
        assert set(at.load_intents()) == {"c1", "c2"}
