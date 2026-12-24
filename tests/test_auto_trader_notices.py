"""What the paper auto-trader tells the owner, and three of its edges.

A close that failed, a close that was missed and a bot that could not read the
broker all left nothing the owner could see: one log line, and a status page
that said "running". The notices on that page are the only place such things
appear.
"""

import math

import pytest

from src.data.models import SignalAction
from src.trading import auto_trader as at
from src.trading import trade_history as th
from tests.test_auto_trader import (FakeBroker, MON_11, MON_1546, Q, QUOTE, TUE_10, _cfg, _due, _row, _run, _sig)


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    monkeypatch.setattr(at, "_get_redis", lambda: None)
    monkeypatch.setattr(at.time, "sleep", lambda s: None)
    monkeypatch.setattr(at, "_data_delay", lambda: {"session_active": False, "delay_minutes": None,
                                                   "delayed": False, "note": ""})
    monkeypatch.setattr(at, "_pending_notices", [])
    at._MEM.clear()
    at._UNSYNCED.clear()
    at._last_stale_check = float("-inf")
    monkeypatch.setattr(at, "_unreadable_since", None)
    yield
    at._MEM.clear()
    at._UNSYNCED.clear()


def notices(day="2026-11-09"):
    return [(n["symbol"], n["text"]) for n in at.load_notices(day)]


# ------------------------------------------------------------------ the close

class TestAFailedClose:
    def test_the_owner_is_told_and_the_position_is_still_open(self):
        """The stop and target are cancelled to free the shares before the
        close is sent; when it does not go through nothing protects them."""
        b = FakeBroker(quotes=Q)
        _run(b)
        b.fail.add("submit_market")
        assert _due(b) == []
        assert b.positions() == {"NVDA": 49.0} and len(b.cancelled) == 2
        (symbol, text), = notices()
        assert symbol == "NVDA" and "closing order could not be sent" in text and "no stop from the bot" in text

    def test_one_notice_however_many_ticks_fail(self):
        b = FakeBroker(quotes=Q)
        _run(b)
        b.fail.add("submit_market")
        for _ in range(6):
            _due(b)
        assert len(notices()) == 1

    def test_a_close_that_works_raises_none(self):
        b = FakeBroker(quotes=Q)
        _run(b)
        assert _due(b) == ["NVDA"] and notices() == []

    def test_it_is_retried_and_the_notice_stays(self):
        b = FakeBroker(quotes=Q)
        _run(b)
        b.fail.add("submit_market")
        _due(b)
        b.fail.clear()
        assert _due(b) == ["NVDA"] and b.positions() == {}
        assert len(notices()) == 1                                          # what happened is still on the page


class TestBrokerUnreadableNearTheClose:
    """The owner is told once the broker has been unreadable for a minute
    without a good read in between, in the minutes before the close."""

    def _ticks(self, b, n, start=MON_1546, step=30):
        """n ticks `step` seconds apart from `start`; returns the time of the next one."""
        from datetime import timedelta
        for i in range(n):
            assert at.maybe_flatten(broker=b, cfg=_cfg(), now=start + timedelta(seconds=step * i)) == []
        return start + timedelta(seconds=step * n)

    @pytest.mark.parametrize("method", ["clock", "positions", "account_orders"])
    def test_the_owner_is_told_after_a_minute_of_it(self, method):
        b = FakeBroker(quotes=Q)
        _run(b)
        b.fail.add(method)
        b.minutes_to_close = 14.0
        nxt = self._ticks(b, 2)                                             # 15:46:00 and 15:46:30
        assert notices() == []
        self._ticks(b, 1, start=nxt)                                        # 15:47:00: a minute since the first
        (symbol, text), = notices()
        assert symbol == "" and "could not be read" in text and "Check the account yourself" in text
        assert at._UNREADABLE_SECONDS_FOR_NOTICE == 60

    def test_a_broker_that_does_not_answer_at_all_takes_two_ticks_not_three(self):
        """Each tick then lasts minutes. Counted in ticks, the notice came six minutes into the fifteen."""
        b = FakeBroker(quotes=Q)
        b.fail.add("clock")
        self._ticks(b, 1)
        assert notices() == []
        self._ticks(b, 1, start=MON_1546.replace(minute=48))                # the next tick, two minutes later
        assert len(notices()) == 1

    def test_one_failed_read_followed_by_a_good_one_says_nothing(self):
        """It raised "check the account yourself" for a week, even with nothing held."""
        b = FakeBroker(quotes=Q)
        b.minutes_to_close = 14.0
        nxt = MON_1546
        for _ in range(4):                                                  # fail, fail, work, and again
            b.fail.add("positions")
            nxt = self._ticks(b, 2, start=nxt)
            b.fail.clear()
            nxt = self._ticks(b, 1, start=nxt)
        assert notices() == []

    def test_a_good_read_starts_the_minute_again(self):
        b = FakeBroker(quotes=Q)
        b.minutes_to_close = 14.0
        b.fail.add("clock")
        nxt = self._ticks(b, 2)
        b.fail.clear()
        nxt = self._ticks(b, 1, start=nxt)
        b.fail.add("clock")
        nxt = self._ticks(b, 2, start=nxt)
        assert notices() == []
        self._ticks(b, 1, start=nxt)
        assert len(notices()) == 1

    def test_a_closed_market_starts_it_again_too(self):
        b = FakeBroker(quotes=Q)
        b.fail.add("clock")
        nxt = self._ticks(b, 2)
        b.fail.clear()
        b.is_open = False                                                   # the clock answers: closed
        nxt = self._ticks(b, 1, start=nxt)
        assert at._unreadable_since is None
        b.fail.add("clock")
        self._ticks(b, 2, start=nxt)
        assert notices() == []

    def test_once_however_many_ticks(self):
        b = FakeBroker(quotes=Q)
        b.fail.add("clock")
        self._ticks(b, 8)
        assert len(notices()) == 1

    def test_a_run_left_over_from_another_day_does_not_count(self):
        """After the bell the function returns before it can clear the run.
        Left set, the first failed read of the next day's window raised the
        notice at once."""
        from datetime import datetime
        at._unreadable_since = datetime(2026, 11, 6, 15, 58, tzinfo=MON_11.tzinfo)      # Friday
        b = FakeBroker(quotes=Q)
        b.fail.add("clock")
        nxt = self._ticks(b, 2)                                             # Monday 15:46:00 and 15:46:30
        assert notices() == []
        self._ticks(b, 1, start=nxt)
        assert len(notices()) == 1

    def test_not_in_the_middle_of_the_day(self):
        """Then the only job is the leftover check, and a failed read is retried quietly."""
        b = FakeBroker(quotes=Q)
        b.fail.add("clock")
        self._ticks(b, 5, start=MON_11)
        assert notices() == []

    def test_failures_before_the_last_fifteen_minutes_do_not_count(self):
        """Unreadable from 15:43: the minute is counted from 15:45, so the notice comes at 15:46."""
        from datetime import datetime
        b = FakeBroker(quotes=Q)
        b.fail.add("clock")
        nxt = self._ticks(b, 5, start=datetime(2026, 11, 9, 15, 43, tzinfo=MON_11.tzinfo))     # 15:43:00 to 15:45:00
        assert notices() == []
        nxt = self._ticks(b, 1, start=nxt)                                                    # 15:45:30
        assert notices() == []
        self._ticks(b, 1, start=nxt)                                                          # 15:46:00
        assert len(notices()) == 1

    def test_the_lead_follows_the_half_day_close(self, calendar):
        from datetime import date, datetime, time as dtime
        calendar({date(2026, 12, 24): dtime(13, 0)})
        b = FakeBroker(quotes=Q, today="2026-12-24")
        b.fail.add("clock")
        self._ticks(b, 5, start=datetime(2026, 12, 24, 11, 0, tzinfo=MON_11.tzinfo))
        assert notices("2026-12-24") == []                                  # two hours before a 13:00 close
        self._ticks(b, 3, start=datetime(2026, 12, 24, 12, 50, tzinfo=MON_11.tzinfo))
        assert len(notices("2026-12-24")) == 1                              # ten minutes before it

    @pytest.mark.parametrize("hour, minute, told", [(15, 43, False), (15, 45, True), (15, 58, True)])
    def test_only_inside_the_last_fifteen_minutes(self, hour, minute, told):
        """Three ticks from the given minute: 15:43 never reaches the window
        with a minute to spare, 15:45 and 15:58 do."""
        from datetime import datetime
        b = FakeBroker(quotes=Q)
        b.fail.add("clock")
        self._ticks(b, 3, start=datetime(2026, 11, 9, hour, minute, tzinfo=MON_11.tzinfo))
        assert (len(notices()) == 1) is told

    def test_after_a_half_days_close_nothing_is_said(self, calendar):
        """13:30 on a day that closed at 13:00: the close is behind, not ahead."""
        from datetime import date, datetime, time as dtime
        calendar({date(2026, 12, 24): dtime(13, 0)})
        b = FakeBroker(quotes=Q, today="2026-12-24")
        b.fail.add("clock")
        self._ticks(b, 3, start=datetime(2026, 12, 24, 13, 30, tzinfo=MON_11.tzinfo))
        assert notices("2026-12-24") == []

    def test_on_a_day_with_no_session_nothing_is_said(self, calendar):
        from datetime import date, datetime
        calendar({date(2026, 11, 9): None})                                 # a weekday holiday
        b = FakeBroker(quotes=Q)
        b.fail.add("clock")
        self._ticks(b, 3, start=datetime(2026, 11, 9, 15, 50, tzinfo=MON_11.tzinfo))
        assert notices() == []

    def test_minutes_to_session_close(self, calendar):
        from datetime import date, datetime, time as dtime
        calendar({date(2026, 12, 24): dtime(13, 0), date(2026, 12, 25): None})
        tz = MON_11.tzinfo
        assert at._minutes_to_session_close(datetime(2026, 12, 24, 12, 45, tzinfo=tz)) == 15
        assert at._minutes_to_session_close(datetime(2026, 12, 23, 15, 45, 30, tzinfo=tz)) == 14.5
        assert at._minutes_to_session_close(datetime(2026, 12, 24, 13, 30, tzinfo=tz)) == -30
        assert at._minutes_to_session_close(datetime(2026, 12, 25, 12, 0, tzinfo=tz)) is None


class TestALeftoverFromAnEarlierDay:
    def test_the_owner_is_told_when_it_is_sold_the_next_day(self):
        b = FakeBroker(quotes=Q)
        _run(b)
        b.expire_legs()                                # Monday's close did not happen
        b.today = "2026-11-10"
        assert at.maybe_flatten(broker=b, cfg=_cfg(), now=TUE_10) == ["NVDA"]
        (symbol, text), = notices("2026-11-10")
        assert symbol == "NVDA" and "49 shares from 2026-11-09" in text and "closing order has been sent" in text

    def test_an_ordinary_same_day_close_says_nothing(self):
        b = FakeBroker(quotes=Q)
        _run(b)
        _due(b)
        assert notices() == []

    def _leftover(self):
        b = FakeBroker(quotes=Q)
        _run(b)
        b.expire_legs()                                # Monday's close did not happen
        b.today = "2026-11-10"
        return b

    def test_a_refused_closing_order_is_tried_again_on_the_next_tick(self):
        """A leftover has no stop. Its notice says "every 30 seconds", but away
        from the close the check that sends it ran every five minutes: the
        good read had already used up that wait."""
        b = self._leftover()
        b.fail.add("submit_market")
        assert at.maybe_flatten(broker=b, cfg=_cfg(), now=TUE_10) == []
        assert at._last_stale_check == float("-inf")
        b.fail.clear()
        assert at.maybe_flatten(broker=b, cfg=_cfg(), now=TUE_10) == ["NVDA"]      # the very next tick
        assert b.positions() == {}

    def test_a_leftover_whose_legs_are_still_open_is_tried_again_on_the_next_tick(self):
        b = FakeBroker(quotes=Q)
        _run(b)
        b.today = "2026-11-10"                         # Monday's stop and target are still working
        b.cancel_lag = True                            # and their cancels have not taken effect yet
        assert at.maybe_flatten(broker=b, cfg=_cfg(), now=TUE_10) == []
        assert at._last_stale_check == float("-inf")
        b.cancel_lag = False
        assert at.maybe_flatten(broker=b, cfg=_cfg(), now=TUE_10) == ["NVDA"]

    def test_a_holding_that_is_gone_at_the_recount_does_not_ask_for_another_try(self, monkeypatch):
        """The recount answers None when its target filled during the cancel:
        nothing is left to close, so the usual wait stands."""
        b = self._leftover()
        monkeypatch.setattr(at, "_recount", lambda broker, coid, since, tries=3: None)
        assert at.maybe_flatten(broker=b, cfg=_cfg(), now=TUE_10) == []
        assert at._last_stale_check != float("-inf") and b.market_orders == []

    def test_a_recount_that_cannot_be_read_asks_for_another_try(self, monkeypatch):
        b = self._leftover()

        def unreadable(broker, coid, since, tries=3):
            raise RuntimeError("broker down")

        monkeypatch.setattr(at, "_recount", unreadable)
        assert at.maybe_flatten(broker=b, cfg=_cfg(), now=TUE_10) == []
        assert at._last_stale_check == float("-inf")

    def test_a_leftover_that_was_closed_waits_the_usual_five_minutes(self):
        b = self._leftover()
        assert at.maybe_flatten(broker=b, cfg=_cfg(), now=TUE_10) == ["NVDA"]
        assert at._last_stale_check != float("-inf")
        calls = b.calls
        at.maybe_flatten(broker=b, cfg=_cfg(), now=TUE_10)
        assert b.calls == calls + 1                    # throttled: only the clock

    def test_notices_are_written_after_the_closing_orders_have_gone(self, monkeypatch):
        """Writing a notice reads and saves the store, which can take half a
        minute when it hangs; the close has a short window."""
        b = FakeBroker(quotes={"NVDA": QUOTE, "AMD": QUOTE})
        _run(b, [_sig(), _sig(symbol="AMD")])
        b.expire_legs()
        b.today = "2026-11-10"
        order = []
        real_notice, real_submit = at.add_notice, b.submit_market
        monkeypatch.setattr(at, "add_notice", lambda *a, **k: order.append("notice") or real_notice(*a, **k))
        b.submit_market = lambda *a, **k: order.append("close") or real_submit(*a, **k)
        assert sorted(at.maybe_flatten(broker=b, cfg=_cfg(), now=TUE_10)) == ["AMD", "NVDA"]
        assert order == ["close", "close", "notice", "notice"]


# ------------------------------------------------------- traded by hand as well

class TestPartOfTheClaimGivenUp:
    def test_a_round_trip_by_hand_leaves_shares_the_bot_will_not_close(self):
        """Buy 10 and sell 10 by hand: the position is 49 again, the bot now
        claims 39, and it used to say nothing (only a claim of zero did)."""
        b = FakeBroker(quotes=Q)
        _run(b)
        b.user_trade("NVDA", "buy", 10)
        b.user_trade("NVDA", "sell", 10)
        at.maybe_flatten(broker=b, cfg=_cfg(), now=MON_11)
        (symbol, text), = notices()
        assert symbol == "NVDA" and "manages 39 of the 49 shares" in text and "The other 10" in text

    def test_and_at_the_close_it_sells_its_own_39(self):
        b = FakeBroker(quotes=Q)
        _run(b)
        b.user_trade("NVDA", "buy", 10)
        b.user_trade("NVDA", "sell", 10)
        b.cancel_all_legs("NVDA")
        assert _due(b) == ["NVDA"]
        assert b.market_orders[0]["qty"] == 39.0 and b.positions() == {"NVDA": 10.0}

    def test_its_notice_is_written_after_the_closing_order_has_gone(self, monkeypatch):
        """The notice is worked out before the close; written then, a store
        that hangs held the closing order back by half a minute."""
        b = FakeBroker(quotes=Q)
        _run(b)
        b.user_trade("NVDA", "buy", 10)
        b.user_trade("NVDA", "sell", 10)
        b.cancel_all_legs("NVDA")
        order = []
        real_notice, real_submit = at.add_notice, b.submit_market
        monkeypatch.setattr(at, "add_notice", lambda *a, **k: order.append("notice") or real_notice(*a, **k))
        b.submit_market = lambda *a, **k: order.append("close") or real_submit(*a, **k)
        assert _due(b) == ["NVDA"]
        assert order == ["close", "notice"]
        assert "manages 39 of the 49 shares" in notices()[0][1]

    def test_the_stopped_managing_notice_is_written_after_the_closes_too(self, monkeypatch):
        b = FakeBroker(quotes={"NVDA": QUOTE, "AMD": QUOTE})
        _run(b, [_sig(), _sig(symbol="AMD")])
        b.user_trade("NVDA", "sell", 49)                # the bot's claim on NVDA is gone
        b.user_trade("NVDA", "buy", 5)                  # and the owner holds a few of their own
        order = []
        real_notice, real_submit = at.add_notice, b.submit_market
        monkeypatch.setattr(at, "add_notice", lambda *a, **k: order.append("notice") or real_notice(*a, **k))
        b.submit_market = lambda *a, **k: order.append("close") or real_submit(*a, **k)
        assert _due(b) == ["AMD"]
        assert order == ["close", "notice"] and "stopped managing" in notices()[0][1]

    def test_a_plain_sale_by_hand_leaves_nothing_unclaimed(self):
        b = FakeBroker(quotes=Q)
        _run(b)
        b.user_trade("NVDA", "sell", 10)               # 39 left, all the bot's
        at.maybe_flatten(broker=b, cfg=_cfg(), now=MON_11)
        assert notices() == []

    def test_shares_the_owner_added_are_theirs_and_no_notice(self):
        b = FakeBroker(quotes=Q)
        _run(b)
        b.user_trade("NVDA", "buy", 100)
        at.maybe_flatten(broker=b, cfg=_cfg(), now=MON_11)
        assert notices() == []

    def test_the_whole_claim_gone_keeps_its_own_notice(self):
        b = FakeBroker(quotes=Q)
        _run(b)
        b.user_trade("NVDA", "buy", 49)
        b.user_trade("NVDA", "sell", 49)
        at.maybe_flatten(broker=b, cfg=_cfg(), now=MON_11)
        texts = [t for _, t in notices()]
        assert len(texts) == 1 and "stopped managing it" in texts[0]

    def test_outside_is_what_fills_that_were_not_the_bots_took(self):
        b = FakeBroker(quotes=Q)
        _run(b)
        orders, positions = b.account_orders(MON_11), b.positions()
        (h,) = at.owned_holdings(orders, positions)
        assert (h.qty, h.outside) == (49.0, 0.0)
        b.user_trade("NVDA", "sell", 10)
        (h,) = at.owned_holdings(b.account_orders(MON_11), b.positions())
        assert (h.qty, h.outside, h.position) == (39.0, 10.0, 39.0)

    def test_the_bots_own_exits_are_not_outside(self):
        """Its target sells 20 of the 49: the 29 left are all its own."""
        b = FakeBroker(quotes=Q)
        _run(b)
        target = next(leg for leg in b.orders[0]["legs"] if "-tp-" in leg["order_id"])
        target.update(status="partially_filled", filled_qty=20.0, ts=b._tick())
        b._move("NVDA", "sell", 20)
        (h,) = at.owned_holdings(b.account_orders(MON_11), b.positions())
        assert (h.qty, h.outside, h.position) == (29.0, 0.0, 29.0)
        at.maybe_flatten(broker=b, cfg=_cfg(), now=MON_11)
        assert notices() == []


# ---------------------------------------------------- a cycle that judges nothing

class TestSkipAll:
    def test_every_setup_gets_a_record_and_the_state_is_saved(self):
        state = at.DayState(date="2026-11-09")
        records = at._skip_all(state, [_sig(), _sig(symbol="AMD")], "the broker could not be read", MON_11)
        assert [(r["type"], r["symbol"], r["reason"]) for r in records] == [
            ("skip", "NVDA", "the broker could not be read"), ("skip", "AMD", "the broker could not be read")]
        assert [s["symbol"] for s in at.load_state().skips] == ["NVDA", "AMD"]

    def test_the_status_page_shows_why_nothing_was_traded(self, monkeypatch):
        from config.settings import settings
        monkeypatch.setattr(settings, "auto_trade_enabled", True)
        monkeypatch.setattr(settings, "alpaca_base_url", "https://paper-api.alpaca.markets")
        monkeypatch.setattr(at, "_now_et", lambda now=None: now or MON_11)
        b = FakeBroker(quotes=Q)
        b.fail.add("positions")
        _run(b)
        assert at.status()["skips"][-1]["reason"] == "the broker could not be read"


# ----------------------------------------------------------------- three edges

class TestARefusedResubmit:
    def _dead(self, b, coid, filled=0.0, status="canceled"):
        b.orders.append({"order_id": "old-1", "client_order_id": coid, "symbol": "NVDA", "side": "buy",
                         "status": status, "qty": 49.0, "filled_qty": filled, "ts": 500.0, "date": b.today,
                         "order_type": "limit", "legs": []})

    def test_an_earlier_attempt_cancelled_unfilled_is_not_this_order(self):
        """It was found by its id, and the day log gained "submitted
        (confirmed after error)" for a trade that does not exist."""
        b = FakeBroker(quotes=Q)
        coid = f"{at.BOT_PREFIX}2026-11-09-NVDA-higher_low"
        self._dead(b, coid)
        assert at._order_exists(b, coid, MON_11) is False
        records = _run(b)                              # the broker refuses the duplicate id
        assert [r["type"] for r in records] == ["skip"] and "order rejected" in records[0]["reason"]
        assert at.load_state().trades == []

    @pytest.mark.parametrize("status, filled, exists", [
        ("canceled", 0.0, False), ("cancelled", 0.0, False), ("expired", 0.0, False), ("rejected", 0.0, False),
        ("canceled", 5.0, True),                       # cancelled after a partial fill: shares exist
        ("new", 0.0, True), ("accepted", 0.0, True), ("partially_filled", 3.0, True), ("filled", 49.0, True),
    ])
    def test_which_orders_count_as_there(self, status, filled, exists):
        b = FakeBroker(quotes=Q)
        coid = f"{at.BOT_PREFIX}2026-11-09-NVDA-higher_low"
        self._dead(b, coid, filled=filled, status=status)
        assert at._order_exists(b, coid, MON_11) is exists

    def test_an_order_accepted_during_a_timeout_is_still_found(self):
        b = FakeBroker(quotes=Q)
        b.timeout_after_accept.add("NVDA")
        records = _run(b)
        assert records[0]["type"] != "skip" and "confirmed after error" in records[0]["status"]

    def test_no_such_order_and_a_broker_error(self):
        b = FakeBroker(quotes=Q)
        assert at._order_exists(b, "mse-auto-nothing", MON_11) is False
        b.fail.add("account_orders")
        assert at._order_exists(b, "mse-auto-nothing", MON_11) is False


class TestTheSweepLetsTheLeftoverCheckRunNext:
    def test_after_a_cancel_the_next_tick_reads_the_broker(self, monkeypatch):
        """Shares can fill while the cancel is on its way; with the bracket
        gone they have no stop. The leftover check used to wait up to five
        minutes for its turn."""
        from src.notifications import alert_rules
        monkeypatch.setattr(alert_rules, "market_open", lambda now=None: True)

        class Sweep(FakeBroker):
            def open_orders(self):
                return [{"order_id": "e1", "client_order_id": f"{at.BOT_PREFIX}2026-11-09-NVDA-higher_low",
                         "symbol": "NVDA", "order_type": "limit", "status": "new", "qty": 49.0, "filled_qty": 0.0,
                         "limit_price": 100.0, "ts": MON_11.timestamp() - 10_000}]

        b = Sweep(quotes=Q)
        at._last_stale_check = at.time.monotonic()      # the leftover check has just run
        assert at.maybe_flatten(broker=b, cfg=_cfg(), now=MON_11) == [] and b.calls == 1     # throttled: only the clock
        done = at.cancel_stale_entries(broker=b, cfg=_cfg(), now=MON_11)
        assert len(done) == 1 and b.cancelled == ["e1"]
        assert at._last_stale_check == float("-inf")
        before = b.calls
        at.maybe_flatten(broker=b, cfg=_cfg(), now=MON_11)
        assert b.calls - before == 3                    # clock, positions and the order history: the check ran

    def test_a_sweep_with_nothing_to_cancel_leaves_the_throttle(self, monkeypatch):
        from src.notifications import alert_rules
        monkeypatch.setattr(alert_rules, "market_open", lambda now=None: True)

        class Quiet(FakeBroker):
            def open_orders(self):
                return []

        mark = at.time.monotonic()
        at._last_stale_check = mark
        at.cancel_stale_entries(broker=Quiet(quotes=Q), cfg=_cfg(), now=MON_11)
        assert at._last_stale_check == mark


class TestConfidenceThatIsNotANumber:
    def test_nan_does_not_pass_the_minimum(self):
        b = FakeBroker(quotes=Q)
        records = _run(b, [_sig(confidence=math.nan)])
        assert b.submitted == [] and records[0]["type"] == "skip" and "below minimum" in records[0]["reason"]

    @pytest.mark.parametrize("confidence, traded", [(0.6, True), (0.5999, False), (0.95, True), (0.0, False)])
    def test_the_boundary_is_unchanged(self, confidence, traded):
        b = FakeBroker(quotes=Q)
        _run(b, [_sig(confidence=confidence)])
        assert (len(b.submitted) == 1) is traded


# ------------------------------------------------------------------ trade history

class TestOpenMeansTheBotStillOwnsIt:
    def test_an_old_trade_sold_by_hand_is_not_open_because_the_stock_is_held_again(self):
        b = FakeBroker(quotes={"NVDA": QUOTE})
        _run(b)                                         # Monday: the bot buys 49 NVDA
        b.cancel_all_legs("NVDA")
        b.user_trade("NVDA", "sell", 49)                # sold by hand that day
        b.today = "2026-11-10"
        _run(b, now=TUE_10)                             # Tuesday: the bot buys NVDA again
        trades, _ = th.build_trades(b.account_orders(MON_11), b.positions())
        by_day = {t["date"]: t["outcome"] for t in trades}
        assert by_day == {"2026-11-09": "closed outside the bot", "2026-11-10": "open"}

    def test_sold_by_hand_with_the_bots_stop_and_target_still_working(self):
        """Nothing is left of the entry, though its legs are still open orders:
        that is not an open trade."""
        b = FakeBroker(quotes={"NVDA": QUOTE})
        _run(b)
        b.user_trade("NVDA", "sell", 49)                # the legs are not cancelled
        (h,) = at.owned_holdings(b.account_orders(MON_11), b.positions())
        assert h.qty == 0 and h.cancel_ids
        b._positions["NVDA"] = 5.0                      # and the owner holds a few shares of their own
        trades, _ = th.build_trades(b.account_orders(MON_11), b.positions())
        assert [t["outcome"] for t in trades] == ["closed outside the bot"]

    def test_when_the_orders_cannot_tell_it_goes_by_the_position(self, monkeypatch):
        """The fallback (and the old rule): held now, so Monday's trade reads "open" too."""
        b = FakeBroker(quotes={"NVDA": QUOTE})
        _run(b)
        b.cancel_all_legs("NVDA")
        b.user_trade("NVDA", "sell", 49)
        b.today = "2026-11-10"
        _run(b, now=TUE_10)
        assert b.positions() == {"NVDA": 49.0}
        orders, positions = b.account_orders(MON_11), b.positions()
        monkeypatch.setattr(at, "owned_holdings", lambda *a, **k: (_ for _ in ()).throw(KeyError("thin order")))
        trades, _ = th.build_trades(orders, positions)
        assert {t["date"]: t["outcome"] for t in trades} == {"2026-11-09": "open", "2026-11-10": "open"}
        trades, _ = th.build_trades(orders, {})                 # and with nothing held, neither is open
        assert {t["date"]: t["outcome"] for t in trades} == {"2026-11-09": "closed outside the bot",
                                                             "2026-11-10": "closed outside the bot"}

    def test_a_trade_whose_closing_order_is_still_working_is_open(self):
        """The bot counts those shares as sold so that it does not send the
        close twice; the history then read "closed outside the bot" until
        the order filled."""
        b = FakeBroker(quotes={"NVDA": QUOTE})
        _run(b)
        b.cancel_all_legs("NVDA")
        coid = b.orders[0]["client_order_id"]
        b.orders.append({"order_id": "flat-1", "client_order_id": f"{at.FLAT_PREFIX}{coid[len(at.BOT_PREFIX):]}-1",
                         "symbol": "NVDA", "side": "sell", "status": "new", "qty": 49.0, "filled_qty": 0.0,
                         "ts": 2000.0, "date": "2026-11-09", "order_type": "market", "legs": []})
        orders, positions = b.account_orders(MON_11), b.positions()
        assert positions == {"NVDA": 49.0}
        assert [h.qty for h in at.owned_holdings(orders, positions)] in ([], [0.0])     # counted as sold
        trades, _ = th.build_trades(orders, positions)
        assert [t["outcome"] for t in trades] == ["open"]
        b.orders[-1].update(status="filled", filled_qty=49.0, filled_avg_price=101.0, fill_ts=2001.0)
        b._positions.pop("NVDA")
        trades, _ = th.build_trades(b.account_orders(MON_11), b.positions())
        assert [t["outcome"] for t in trades] == ["closed"]

    def test_a_closing_order_that_was_cancelled_does_not_make_it_open(self):
        b = FakeBroker(quotes={"NVDA": QUOTE})
        _run(b)
        b.cancel_all_legs("NVDA")
        b.user_trade("NVDA", "sell", 49)                # sold by hand
        coid = b.orders[0]["client_order_id"]
        b.orders.append({"order_id": "flat-1", "client_order_id": f"{at.FLAT_PREFIX}{coid[len(at.BOT_PREFIX):]}-1",
                         "symbol": "NVDA", "side": "sell", "status": "canceled", "qty": 49.0, "filled_qty": 0.0,
                         "ts": 2000.0, "date": "2026-11-09", "order_type": "market", "legs": []})
        trades, _ = th.build_trades(b.account_orders(MON_11), b.positions())
        assert [t["outcome"] for t in trades] == ["closed outside the bot"]

    def test_a_trade_the_bot_still_holds_is_open_and_a_closed_one_closed(self):
        b = FakeBroker(quotes={"NVDA": QUOTE, "AMD": QUOTE})
        _run(b, [_sig(), _sig(symbol="AMD")])
        b.bracket_exit("AMD", "tp")
        trades, _ = th.build_trades(b.account_orders(MON_11), b.positions())
        assert {t["symbol"]: t["outcome"] for t in trades} == {"NVDA": "open", "AMD": "closed"}


# ------------------------------------------------------------------ position sizer

class TestPositionSizerDirection:
    def test_a_short_gets_its_target_below_the_entry(self):
        """Entry 50, stop 51: the default target was 52, on the wrong side."""
        from src.risk.position_sizer import calculate_position_size
        p = calculate_position_size(10_000, 2.0, 50.0, 51.0)
        assert p.target == 48.0 and p.rr_ratio == 2.0 and p.shares == 200

    def test_a_short_with_its_own_target_has_a_positive_reward(self):
        from src.risk.position_sizer import calculate_position_size
        p = calculate_position_size(10_000, 2.0, 50.0, 51.0, target=47.0)
        assert p.rr_ratio == 3.0                        # it read -3.0, "poor"

    def test_a_long_is_unchanged(self):
        from src.risk.position_sizer import calculate_position_size
        p = calculate_position_size(10_000, 2.0, 50.0, 49.0)
        assert p.target == 52.0 and p.rr_ratio == 2.0 and p.shares == 200
        assert calculate_position_size(10_000, 2.0, 50.0, 49.0, target=53.0).rr_ratio == 3.0

    def test_a_target_on_the_wrong_side_is_a_negative_reward(self):
        from src.risk.position_sizer import calculate_position_size
        assert calculate_position_size(10_000, 2.0, 50.0, 49.0, target=48.0).rr_ratio == -2.0
        assert calculate_position_size(10_000, 2.0, 50.0, 51.0, target=52.0).rr_ratio == -2.0

    def test_no_risk_is_no_position(self):
        from src.risk.position_sizer import calculate_position_size
        p = calculate_position_size(10_000, 2.0, 50.0, 50.0)
        assert p.shares == 0 and p.rr_ratio == 0

    def test_find_target_for_rr(self):
        from src.risk.rr_calculator import find_target_for_rr
        assert find_target_for_rr(50.0, 49.0, 2.0) == 52.0
        assert find_target_for_rr(50.0, 51.0, 2.0) == 48.0
        assert find_target_for_rr(50.0, 51.0, 3.0) == 47.0
