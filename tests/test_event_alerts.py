"""Alerts on company filings and trading halts (src/notifications/event_alerts.py).
No network, no Telegram, no real Redis."""

import json
import random
import threading
from datetime import date, datetime, timedelta

import pytest

from config.settings import settings
from src.data import sec_filings, trade_halts
from src.data.public_feeds import FeedError
from src.notifications import event_alerts as ev

ET = ev.ET
MONDAY = datetime(2026, 12, 28, 10, 0, tzinfo=ET)
CAN_SEND, TRADING_DAY = ev.can_send, ev._trading_day                      # the real ones: every test gets a stand-in


class FakeRedis:
    def __init__(self):
        self.data, self.ex, self.down, self.writes = {}, {}, False, 0

    def get(self, key):
        if self.down:
            raise ConnectionError("upstash unreachable")
        return self.data.get(key)

    def set(self, key, value, ex=None):
        if self.down:
            raise ConnectionError("upstash unreachable")
        self.writes += 1
        self.data[key], self.ex[key] = value, ex


@pytest.fixture(autouse=True)
def env(monkeypatch):
    """What is sent goes through the real sender, whose guard holds back a text it sent within 30 minutes. "sent"
    is what Telegram was handed. Every test is over in a second, so to the guard all of it is one half hour."""
    from src.data import redis_store
    from src.notifications import dispatcher, telegram
    fake, clock = FakeRedis(), {"t": 10_000.0}
    monkeypatch.setattr(ev, "_mem", ev._start())
    monkeypatch.setattr(ev, "_lock", threading.Lock())
    monkeypatch.setattr(redis_store, "_get_redis", lambda: fake)
    monkeypatch.setattr(redis_store, "watchlist_for_update", lambda: st["watchlist"])
    monkeypatch.setattr(ev.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(ev, "_trading_day", lambda d: d.weekday() < 5 and d != date(2026, 12, 25))
    st = {"redis": fake, "clock": clock, "sent": [], "filings": {}, "reads": [], "feed": {"ok": True, "rows": [], "unread": [], "whole": True, "read_at": "x", "error": None},
          "watchlist": [], "feed_reads": 0, "switch_known": True}
    monkeypatch.setattr(telegram, "configured", lambda: True)
    monkeypatch.setattr(telegram, "send_text", lambda body: st["sent"].append(body) or True)
    monkeypatch.setattr(dispatcher, "load_config", lambda strict=False: dispatcher.NotificationConfig(auto_alerts_enabled=True))
    monkeypatch.setattr(ev, "can_send", lambda: st["switch_known"])

    def read(sym, now=None):
        st["reads"].append(sym)
        got = st["filings"].get(sym, [])
        if isinstance(got, Exception):
            raise got
        return {"symbol": sym, "name": f"{sym} Inc.", "filings": list(got)}
    monkeypatch.setattr(sec_filings, "read", read)

    def current():
        st["feed_reads"] += 1
        return st["feed"]
    monkeypatch.setattr(trade_halts, "current", current)
    return st


def restart(monkeypatch):
    """The server starts again: memory is empty, Redis keeps what it has."""
    monkeypatch.setattr(ev, "_mem", ev._start())


def filing(n, at, form="8-K", items="2.02,9.01", sym="CLSK", number="001-39187"):
    return {"id": f"0000000001-26-{n:06d}", "symbol": sym, "form": form, "at": at.isoformat(timespec="minutes"),
            "url": f"https://www.sec.gov/{n}", **sec_filings.describe(form, items, number)}


CLSK = "827876"                         # what was seen is kept by the company's number


def only(monkeypatch, *stocks, others=()):
    monkeypatch.setattr(ev, "followed", lambda: {"stocks": list(stocks), "others": list(others)})


def pass_time(st, seconds=3600):
    st["clock"]["t"] += seconds


# ---- who is followed

def test_followed_has_the_coin_stocks_the_map_s_six_and_the_watchlist(env):
    env["watchlist"] = ["PLTR", "SPY", "BTC/USD", "CLSK"]
    who = ev.followed()
    assert who["stocks"][0] == "CLSK" and who["stocks"].count("CLSK") == 1
    assert {"MSTR", "MARA", "RIOT", "BMNR", "SBET", "NVDA", "AVGO", "TSLA", "PLTR"} <= set(who["stocks"])
    assert who["others"] == ["SPY", "BTC/USD"] and who["known"] is True


def test_a_watchlist_never_read_is_asked_for_again_soon_and_is_not_called_empty(env, monkeypatch):
    from src.data import redis_store
    answers = [ConnectionError("down"), ["PLTR"]]

    def read():
        got = answers.pop(0)
        if isinstance(got, Exception):
            raise got
        return got
    monkeypatch.setattr(redis_store, "watchlist_for_update", read)
    assert ev.followed()["known"] is False and "CLSK" in ev.followed()["stocks"] and len(answers) == 1      # not asked twice at once
    pass_time(env, 30)
    who = ev.followed()
    assert who["known"] is True and "PLTR" in who["stocks"]


def test_a_long_watchlist_is_followed_to_its_last_stock(env):
    """The watchlist takes 200 names. Only the ones in the table are read at the SEC: a halt costs no reading of its own."""
    env["watchlist"] = [f"Z{chr(65 + n // 26)}{chr(65 + n % 26)}" for n in range(200)]
    who = ev.followed()
    assert who["others"] == env["watchlist"] and set(who["stocks"]) <= set(sec_filings.CIKS)
    env["feed"]["rows"] = [halt("ZHR")]
    assert ev.halts_turn(at(10, 33)) and env["watchlist"][-1] == "ZHR"


def test_every_coin_stock_and_map_stock_has_a_company_number():
    from src.scanner.btc_open import BTC, DRIVERS, ETH
    from src.scanner.map_record import FOCUS
    assert not [s for s in (*DRIVERS[BTC], *DRIVERS[ETH], *FOCUS) if s not in sec_filings.CIKS]


def test_the_watchlist_is_read_once_in_ten_minutes_and_may_fail(env, monkeypatch):
    from src.data import redis_store
    env["watchlist"] = ["PLTR"]
    assert "PLTR" in ev.followed()["stocks"]
    env["watchlist"] = ["AAPL"]
    pass_time(env, 9 * 60)
    assert "AAPL" not in ev.followed()["stocks"]
    pass_time(env, 60)
    assert "AAPL" in ev.followed()["stocks"]

    def down():
        raise ConnectionError("down")
    monkeypatch.setattr(redis_store, "watchlist_for_update", down)
    pass_time(env, ev.FOLLOWED_KEEP)
    assert "CLSK" in ev.followed()["stocks"] and "AAPL" in ev.followed()["stocks"]          # the one last read counts
    restart(monkeypatch)
    assert "CLSK" in ev.followed()["stocks"] and "AAPL" not in ev.followed()["stocks"]


# ---- filings

def test_a_stock_read_for_the_first_time_is_noted_and_not_told(env, monkeypatch):
    only(monkeypatch, "CLSK")
    env["filings"]["CLSK"] = [filing(1, MONDAY - timedelta(hours=1))]
    assert ev.filings_turn(MONDAY) == [] and env["sent"] == []
    assert json.loads(env["redis"].data[ev.SEEN_KEY])["filings"] == {CLSK: ["0000000001-26-000001"]}


def test_a_new_filing_is_told_once_with_its_time_words_and_link(env, monkeypatch):
    only(monkeypatch, "CLSK")
    ev.filings_turn(MONDAY)
    env["filings"]["CLSK"] = [filing(2, MONDAY + timedelta(minutes=3), items="1.01,2.03,3.02,9.01")]
    pass_time(env)
    assert ev.filings_turn(MONDAY + timedelta(minutes=5)) == ["0000000001-26-000002"]
    assert env["sent"] == ["CLSK (CLSK Inc.), new at the SEC:\n\n8-K, 10:03 ET: signed a major agreement; took on debt; sold shares, "
                           "or notes that can turn into shares, privately; debt and shares together usually mean a sale of convertible notes\n"
                           "https://www.sec.gov/2"]
    pass_time(env)
    assert ev.filings_turn(MONDAY + timedelta(minutes=10)) == [] and len(env["sent"]) == 1


def test_a_restart_does_not_tell_it_again(env, monkeypatch):
    only(monkeypatch, "CLSK")
    ev.filings_turn(MONDAY)
    env["filings"]["CLSK"] = [filing(2, MONDAY)]
    pass_time(env)
    ev.filings_turn(MONDAY)
    restart(monkeypatch)
    only(monkeypatch, "CLSK")
    assert ev.filings_turn(MONDAY) == [] and len(env["sent"]) == 1


def test_a_filing_that_appears_after_a_later_one_is_still_told(env, monkeypatch):
    """Accepted at 17:45, shown the next morning, after one accepted at 20:00."""
    only(monkeypatch, "CLSK")
    late, early = filing(9, datetime(2026, 12, 28, 20, 0, tzinfo=ET)), filing(8, datetime(2026, 12, 28, 17, 45, tzinfo=ET))
    ev.filings_turn(MONDAY)
    env["filings"]["CLSK"] = [late]
    pass_time(env)
    ev.filings_turn(datetime(2026, 12, 28, 20, 1, tzinfo=ET))
    env["filings"]["CLSK"] = [late, early]
    pass_time(env, 40_000)
    assert ev.filings_turn(datetime(2026, 12, 29, 6, 5, tzinfo=ET)) == [early["id"]]
    assert "8-K, Mon Dec 28, 17:45 ET" in env["sent"][-1]


def test_a_filing_from_before_a_holiday_weekend_is_told_and_an_old_one_is_not(env, monkeypatch):
    only(monkeypatch, "CLSK")
    ev.filings_turn(datetime(2026, 12, 24, 16, 0, tzinfo=ET))
    env["filings"]["CLSK"] = [filing(3, datetime(2026, 12, 24, 17, 0, tzinfo=ET)), filing(2, datetime(2026, 12, 20, 17, 0, tzinfo=ET))]
    pass_time(env, 90 * 3600)
    assert ev.filings_turn(datetime(2026, 12, 28, 4, 5, tzinfo=ET)) == ["0000000001-26-000003"]
    pass_time(env)
    assert ev.filings_turn(datetime(2026, 12, 28, 5, 5, tzinfo=ET)) == []


def test_clsk_is_told_of_everything_and_the_others_of_what_matters(env, monkeypatch):
    only(monkeypatch, "CLSK", "MSTR")
    ev.filings_turn(MONDAY)
    weekly = dict(items="7.01,8.01")
    env["filings"] = {"CLSK": [filing(1, MONDAY, **weekly)], "MSTR": [filing(2, MONDAY, sym="MSTR", **weekly), filing(3, MONDAY, "424B5", "", "MSTR")]}
    pass_time(env)
    assert ev.filings_turn(MONDAY) == ["0000000001-26-000001", "0000000001-26-000003"]
    assert [b.split(" ")[0] for b in env["sent"]] == ["CLSK", "MSTR"] and "424B5" in env["sent"][1] and "8-K" not in env["sent"][1]


def test_every_form_clsk_files_is_told_whatever_it_is(env, monkeypatch):
    """The papers for its yearly meeting come each January; a form nobody put in words is named."""
    only(monkeypatch, "CLSK", "MARA")
    ev.filings_turn(MONDAY)
    forms = ["DEF 14A", "DEFA14A", "ARS", "8-A12B", "SOME NEW FORM"]
    env["filings"] = {sym: [filing(n + 10 * k, MONDAY, form, "", sym) for n, form in enumerate(forms, 1)] for k, sym in enumerate(("CLSK", "MARA"))}
    pass_time(env)
    assert len(ev.filings_turn(MONDAY)) == 5 and len(env["sent"]) == 1
    for form in forms:
        assert f"{form}, 10:00 ET: " in env["sent"][0]
    assert "a filing of type SOME NEW FORM" in env["sent"][0]


def test_a_foreign_company_s_news_is_told(env, monkeypatch):
    """BTDR files results, notes and monthly figures all as Form 6-K: 31 in the year to 2026-12-26."""
    only(monkeypatch, "BTDR")
    ev.filings_turn(MONDAY)
    env["filings"]["BTDR"] = [filing(1, MONDAY, "6-K", "", "BTDR")]
    pass_time(env)
    ev.filings_turn(MONDAY)
    assert env["sent"] == ["BTDR (BTDR Inc.), new at the SEC:\n\n6-K, 10:00 ET: a foreign company's news or report "
                           "(the form does not say what it is about)\nhttps://www.sec.gov/1"]


def test_a_holding_in_another_company_is_not_told_as_a_holder_of_this_one(env, monkeypatch):
    only(monkeypatch, "RIOT", "CLSK")
    ev.filings_turn(MONDAY)
    env["filings"] = {"RIOT": [filing(1, MONDAY, "SC 13D", "", "RIOT", number="")], "CLSK": [filing(2, MONDAY, "SC 13D", "", number="")]}
    pass_time(env)
    ev.filings_turn(MONDAY)
    assert len(env["sent"]) == 1 and "SC 13D, 10:00 ET: reports that it holds over 5% of another company" in env["sent"][0]      # CLSK's: every filing
    env["filings"]["RIOT"].append(filing(3, MONDAY, "SC 13D", "", "RIOT", number="005-79102"))
    pass_time(env)
    ev.filings_turn(MONDAY)
    assert len(env["sent"]) == 2 and "SC 13D, 10:00 ET: a holder of over 5% that may seek influence" in env["sent"][1]


def test_two_tickers_of_one_company_make_one_message(env, monkeypatch):
    only(monkeypatch, "GOOGL", "GOOG")
    ev.filings_turn(MONDAY)
    env["filings"] = {sym: [filing(1, MONDAY, sym=sym)] for sym in ("GOOGL", "GOOG")}
    pass_time(env)
    ev.filings_turn(MONDAY)
    assert len(env["reads"]) == 4 and [b.split(" ")[0] for b in env["sent"]] == ["GOOGL"]


def test_many_filings_make_one_message(env, monkeypatch):
    only(monkeypatch, "CLSK")
    ev.filings_turn(MONDAY)
    env["filings"]["CLSK"] = [filing(n, MONDAY) for n in range(9, 0, -1)]
    pass_time(env)
    assert len(ev.filings_turn(MONDAY)) == 9 and len(env["sent"]) == 1
    assert env["sent"][0].count("https://") == ev.LINES_MAX and env["sent"][0].endswith("and 4 more, on the app's Filings and Halts page")


def test_a_short_answer_does_not_make_old_filings_new_again(env, monkeypatch):
    only(monkeypatch, "CLSK")
    both = [filing(2, MONDAY), filing(1, MONDAY - timedelta(hours=2))]
    env["filings"]["CLSK"] = both
    ev.filings_turn(MONDAY)
    new = filing(3, MONDAY)
    for answer, told in (([], []), (both, []), ([new], [new["id"]]), ([new, *both], [])):
        env["filings"]["CLSK"] = answer
        pass_time(env)
        assert ev.filings_turn(MONDAY) == told
    assert len(env["sent"]) == 1


def test_nothing_is_sent_while_what_was_sent_cannot_be_read(env, monkeypatch):
    only(monkeypatch, "CLSK")
    ev.filings_turn(MONDAY)
    env["filings"]["CLSK"] = [filing(2, MONDAY)]
    restart(monkeypatch)
    env["redis"].down = True
    assert ev.filings_turn(MONDAY) == [] and env["sent"] == []
    env["redis"].down = False
    pass_time(env, ev.READ_AGAIN)                       # told at once, not a quarter of an hour later, and with no second reading
    reads = len(env["reads"])
    assert ev.filings_turn(MONDAY) == ["0000000001-26-000002"] and len(env["reads"]) == reads
    assert ev.filings_turn(MONDAY) == [] and len(env["sent"]) == 1


def test_every_stock_is_read_while_redis_is_down_and_told_when_it_is_back(env, monkeypatch):
    """The first four were once read over and over, and no other ever."""
    stocks = ["CLSK", "MARA", "RIOT", "HUT", "IREN", "WULF"]
    only(monkeypatch, *stocks)
    ev.filings_turn(MONDAY)
    pass_time(env, 60)
    ev.filings_turn(MONDAY)
    env["filings"] = {sym: [filing(n, MONDAY, sym=sym)] for n, sym in enumerate(stocks, 1)}
    restart(monkeypatch)
    only(monkeypatch, *stocks)
    env["redis"].down, env["reads"][:] = True, []
    for _ in range(3):
        ev.filings_turn(MONDAY)
        pass_time(env, 60)
    assert env["reads"] == stocks and env["sent"] == [] and sorted(ev._mem["companies"]) == sorted(stocks)     # the page has them all
    env["redis"].down = False
    ev.filings_turn(MONDAY)
    assert [b.split(" ")[0] for b in env["sent"]] == stocks and env["reads"] == stocks


def test_nothing_is_lost_while_the_alert_switch_cannot_be_read(env, monkeypatch):
    """Until its first good reading the dispatcher takes a failed one for "off" and drops the message."""
    only(monkeypatch, "CLSK", "MARA")
    ev.filings_turn(MONDAY)
    env["filings"] = {"CLSK": [filing(1, MONDAY)], "MARA": [filing(2, MONDAY, sym="MARA")]}
    env["feed"]["rows"] = [halt()]
    env["switch_known"] = False
    pass_time(env)
    assert ev.turn(at(10, 33)) == [] and env["sent"] == []
    noted = json.loads(env["redis"].data[ev.SEEN_KEY])
    assert noted["halts"] == {} and noted["filings"][CLSK] == []
    env["switch_known"] = True
    pass_time(env, 60)
    assert len(ev.turn(at(10, 34))) == 3 and [b.split(" ")[0] for b in env["sent"]] == ["CLSK", "CLSK", "MARA"]


def test_the_switch_is_known_or_not(monkeypatch):
    from src.notifications import dispatcher

    def load(strict=False):
        assert strict
        raise dispatcher.ConfigUnavailable("down")
    monkeypatch.setattr(dispatcher, "load_config", load)
    assert CAN_SEND() is False
    monkeypatch.setattr(dispatcher, "load_config", lambda strict=False: dispatcher.NotificationConfig(auto_alerts_enabled=False))
    assert CAN_SEND() is True                           # known to be off: what comes is noted, and not sent later


def test_a_list_that_cannot_be_judged_does_not_hold_up_the_others(env, monkeypatch):
    only(monkeypatch, "CLSK", "MARA")
    ev.filings_turn(MONDAY)
    env["filings"] = {"CLSK": [{**filing(1, MONDAY), "at": "spoiled"}], "MARA": [filing(2, MONDAY, sym="MARA")]}
    pass_time(env)
    ev.turn(MONDAY)
    ev.turn(MONDAY)
    assert [b.split(" ")[0] for b in env["sent"]] == ["MARA"]


def test_a_stock_no_longer_followed_is_forgotten(env, monkeypatch):
    only(monkeypatch, "CLSK", "MARA")
    env["redis"].down = True
    ev.filings_turn(MONDAY)
    only(monkeypatch, "CLSK")
    env["redis"].down = False
    pass_time(env, ev.READ_AGAIN)
    ev.filings_turn(MONDAY)
    assert list(ev._mem["companies"]) == ["CLSK"] and ev._mem["untold"] == []
    assert list(json.loads(env["redis"].data[ev.SEEN_KEY])["filings"]) == [CLSK]


def test_a_failed_save_is_made_again_and_the_filing_is_not_told_twice(env, monkeypatch):
    only(monkeypatch, "CLSK")
    ev.turn(MONDAY)
    env["filings"]["CLSK"] = [filing(2, MONDAY)]
    env["redis"].down = True
    pass_time(env)
    assert ev.turn(MONDAY) == ["0000000001-26-000002"]
    env["redis"].down = False
    pass_time(env, 60)
    assert ev.turn(MONDAY) == [] and len(env["sent"]) == 1
    assert "0000000001-26-000002" in env["redis"].data[ev.SEEN_KEY]
    assert env["redis"].ex[ev.SEEN_KEY] == 30 * 86400           # a server off for a week must not take every filing for an old one


def test_a_failed_save_that_lands_late_is_written_over(env, monkeypatch):
    """Redis may carry out a save after the time given to it, on top of the next one."""
    only(monkeypatch, "CLSK")
    ev.turn(MONDAY)
    before = env["redis"].data[ev.SEEN_KEY]
    env["filings"]["CLSK"] = [filing(2, MONDAY)]
    env["redis"].down = True
    pass_time(env)
    ev.turn(MONDAY)
    env["redis"].down = False
    ev.turn(MONDAY)
    env["redis"].data[ev.SEEN_KEY] = before                     # the late one lands
    ev.turn(MONDAY)
    assert "0000000001-26-000002" in env["redis"].data[ev.SEEN_KEY]
    writes = env["redis"].writes
    ev.turn(MONDAY)
    assert env["redis"].writes == writes                        # and no more after that


def test_a_save_that_hangs_early_in_a_turn_is_written_over_too(env, monkeypatch):
    """Three companies are saved one after the other. The first save fails, and is carried out after the turn's last one."""
    only(monkeypatch, "CLSK", "MARA", "HUT")
    ev.turn(MONDAY)
    for n, sym in enumerate(("CLSK", "MARA", "HUT")):
        env["filings"][sym] = [filing(10 + n, MONDAY, sym=sym)]
    pass_time(env)
    late, save = [], env["redis"].set

    def slow_once(key, value, ex=None):
        if key == ev.SEEN_KEY and not late:
            late.append(value)
            raise TimeoutError("no answer yet")
        save(key, value, ex)
    monkeypatch.setattr(env["redis"], "set", slow_once)
    assert len(ev.turn(MONDAY)) == 3
    env["redis"].data[ev.SEEN_KEY] = late[0]
    ev.turn(MONDAY)
    env["redis"].data[ev.SEEN_KEY] = late[0]                    # or later still
    ev.turn(MONDAY)
    restart(monkeypatch)
    only(monkeypatch, "CLSK", "MARA", "HUT")
    assert ev.turn(MONDAY) == [] and len(env["sent"]) == 3


def test_a_save_that_fails_a_second_time_is_made_twice_more_too(env, monkeypatch):
    only(monkeypatch, "CLSK")
    ev.turn(MONDAY)
    env["filings"]["CLSK"] = [filing(2, MONDAY)]
    env["redis"].down = True
    pass_time(env)
    ev.turn(MONDAY)
    ev.turn(MONDAY)                                             # fails again
    env["redis"].down, before = False, env["redis"].data[ev.SEEN_KEY]
    ev.turn(MONDAY)
    env["redis"].data[ev.SEEN_KEY] = before                     # and the second one lands late
    ev.turn(MONDAY)
    assert "0000000001-26-000002" in env["redis"].data[ev.SEEN_KEY]


@pytest.mark.parametrize("raw", ["not json", "[1, 2]", '{"filings": 5, "halts": []}', '{"filings": {"CLSK": 3}, "halts": {"a": 1}}',
                                 '{"halts": {"CLSK soon": {"said": "", "at": "x"}, "CLSK 2026-12-28T10:00": {"said": "", "at": "x"}}}',
                                 '{"halts": {"CLSK 2026-12-28T10:00:00-05:00": {"said": 5, "at": "x"}, "MARA 2026-12-28T10:00:00-05:00": {"said": ""}, "market 2026-12-28 MWC1": {"said": null}}}'])
def test_a_spoiled_record_is_read_as_nothing_seen(env, monkeypatch, raw):
    only(monkeypatch, "CLSK")
    env["redis"].data[ev.SEEN_KEY] = raw
    env["filings"]["CLSK"] = [filing(2, MONDAY)]
    assert ev.filings_turn(MONDAY) == [] and env["sent"] == []          # noted, not told: it cannot be known to be new
    assert ev._mem["seen"]["halts"] == {}


def test_one_company_that_cannot_be_read_costs_only_itself(env, monkeypatch):
    only(monkeypatch, "MARA", "CLSK")
    env["filings"]["MARA"] = FeedError("HTTP 500")
    ev.filings_turn(MONDAY)
    assert env["reads"] == ["MARA", "CLSK"] and list(ev._mem["companies"]) == ["CLSK"]
    assert ev.view(MONDAY)["unread"] == {"MARA": "HTTP 500"}
    env["filings"]["MARA"] = []
    pass_time(env, ev.FAILED_AGAIN)
    ev.filings_turn(MONDAY)
    assert ev.view(MONDAY)["unread"] == {} and ev._mem["errors"] == {}


def test_a_reading_that_fails_after_a_good_one_is_said_with_the_good_one_s_time(env, monkeypatch):
    only(monkeypatch, "CLSK", "MARA")
    env["filings"]["MARA"] = [filing(1, MONDAY - timedelta(days=1), sym="MARA")]
    ev.filings_turn(MONDAY)
    env["filings"]["MARA"] = FeedError("HTTP 503")
    pass_time(env)
    ev.filings_turn(MONDAY + timedelta(hours=1))
    got = ev.view(MONDAY + timedelta(hours=1))
    assert got["unread"] == {"MARA": "HTTP 503"} and [f["symbol"] for f in got["filings"]] == ["MARA"]
    assert got["read_at"] == {"CLSK": "2026-12-28T11:00-05:00", "MARA": "2026-12-28T10:00-05:00"}


# ---- how often

def test_each_turn_reads_a_few_and_clsk_most_often(env, monkeypatch):
    stocks = ["CLSK", "MARA", "RIOT", "HUT", "IREN", "WULF"]
    only(monkeypatch, *stocks)
    ev.filings_turn(MONDAY)
    assert env["reads"] == stocks[:ev.PER_TURN]
    pass_time(env, 60)
    ev.filings_turn(MONDAY)
    assert env["reads"] == stocks                       # the rest, and nobody twice
    pass_time(env, ev.FIRST_EVERY)
    ev.filings_turn(MONDAY)
    assert env["reads"][len(stocks):] == ["CLSK"]
    pass_time(env, ev.OTHERS_EVERY)
    ev.filings_turn(MONDAY)
    assert env["reads"][-ev.PER_TURN:] == ["CLSK", "MARA", "RIOT", "HUT"]           # the most overdue first
    pass_time(env, 60)
    ev.filings_turn(MONDAY)
    assert env["reads"][-2:] == ["IREN", "WULF"]


@pytest.mark.parametrize("when,hourly", [
    (datetime(2026, 12, 28, 6, 0, tzinfo=ET), True), (datetime(2026, 12, 28, 21, 59, tzinfo=ET), True),
    (datetime(2026, 12, 28, 5, 59, tzinfo=ET), False), (datetime(2026, 12, 28, 22, 0, tzinfo=ET), False),
    (datetime(2026, 12, 26, 12, 0, tzinfo=ET), False)])
def test_the_sec_is_asked_seldom_while_it_takes_nothing_in(env, monkeypatch, when, hourly):
    only(monkeypatch, "CLSK")
    ev.filings_turn(when)
    pass_time(env, 3600)
    ev.filings_turn(when)
    assert len(env["reads"]) == (2 if hourly else 1)
    pass_time(env, ev.CLOSED_EVERY)
    ev.filings_turn(when)
    assert env["reads"][-1] == "CLSK" and len(env["reads"]) == (3 if hourly else 2)


# ---- halts

def halt(sym="CLSK", code="LUDP", at="2026-12-28T10:32:15-05:00", resumes=None, kind="volatility", why="a volatility pause"):
    return {"symbol": sym, "name": sym, "market": "NASDAQ", "code": code, "kind": kind, "why": why, "halted_at": at,
            "quotes_at": None, "resumes_at": resumes}


def at(h, m, s=0, day=28):
    return datetime(2026, 12, day, h, m, s, tzinfo=ET)


def test_a_halt_and_then_its_end_are_each_told_once(env, monkeypatch):
    only(monkeypatch, "CLSK")
    env["feed"]["rows"] = [halt(), halt("ZZZZ")]
    assert len(ev.halts_turn(at(10, 33))) == 1
    assert env["sent"] == ["CLSK halted at 10:32 ET: a volatility pause. No time to resume is set yet."]
    assert ev.halts_turn(at(10, 34)) == []
    env["feed"]["rows"] = [halt(resumes="2026-12-28T10:37:15-05:00")]
    ev.halts_turn(at(10, 35))
    assert env["sent"][1:] == ["CLSK resumes trading at 10:37 ET (halted at 10:32 ET)."]
    assert ev.halts_turn(at(10, 36)) == [] and ev.halts_turn(at(10, 40)) == []


def test_a_halt_seen_with_its_end_is_one_message(env, monkeypatch):
    only(monkeypatch, "CLSK")
    env["feed"]["rows"] = [halt(resumes="2026-12-28T10:37:15-05:00")]
    ev.halts_turn(at(10, 33))
    ev.halts_turn(at(10, 40))
    assert env["sent"] == ["CLSK halted at 10:32 ET: a volatility pause. Trading resumes at 10:37 ET."]


def test_a_halt_over_before_it_was_seen_says_so(env, monkeypatch):
    only(monkeypatch, "CLSK")
    env["feed"]["rows"] = [halt(resumes="2026-12-28T10:37:15-05:00")]
    ev.halts_turn(at(10, 40))
    assert env["sent"] == ["CLSK halted at 10:32 ET: a volatility pause. Trading resumed at 10:37 ET."]


def test_a_time_to_resume_that_is_put_back_is_told_and_the_same_one_is_not(env, monkeypatch):
    only(monkeypatch, "CLSK")
    for resumes in ("10:37:15", "10:37:40", "10:42:15", "10:42:15"):              # the second: the same minute
        env["feed"]["rows"] = [halt(resumes=f"2026-12-28T{resumes}-05:00")]
        ev.halts_turn(at(10, 36))
    assert env["sent"] == ["CLSK halted at 10:32 ET: a volatility pause. Trading resumes at 10:37 ET.",
                           "CLSK now resumes trading at 10:42 ET (halted at 10:32 ET)."]
    env["feed"]["rows"] = [halt(resumes="2026-12-28T10:47:15-05:00")]             # and seen only once it is over
    ev.halts_turn(at(10, 48))
    assert env["sent"][2:] == ["CLSK resumed trading at 10:47 ET (halted at 10:32 ET)."]


def test_the_end_of_a_halt_that_was_told_is_told_however_long_it_lasted(env, monkeypatch):
    only(monkeypatch, "CLSK", "MARA")
    clsk = halt(at="2026-11-10T09:00:00-05:00", code="T12", kind="other", why="asked")
    env["feed"]["rows"] = [clsk, halt("ZZZZ", at="2019-02-22T16:02:01-05:00")]
    ev.halts_turn(datetime(2026, 11, 10, 9, 1, tzinfo=ET))
    env["feed"]["rows"] = [clsk, halt("MARA", at="2026-12-01T10:00:00-05:00")]    # another message in between: old records are dropped then
    ev.halts_turn(datetime(2026, 12, 1, 10, 1, tzinfo=ET))
    assert len(env["sent"]) == 2
    restart(monkeypatch)
    only(monkeypatch, "CLSK", "MARA")
    ev.halts_turn(at(9, 0))                                                         # still halted: not told a second time
    env["feed"]["rows"] = [{**clsk, "resumes_at": "2026-12-28T10:00:00-05:00"}]
    ev.halts_turn(at(9, 30))
    assert env["sent"][2:] == ["CLSK resumes trading at 10:00 ET (halted at Tue Nov 10, 09:00 ET)."]


def test_a_halt_lifted_while_the_server_slept_is_told_when_it_has_left_the_feed(env, monkeypatch):
    """Halted at 16:10, lifted at 17:30, and the server asleep from 16:45: the next day's feed says nothing of it."""
    only(monkeypatch, "CLSK")
    old = halt("ZZZZ", at="2019-02-22T16:02:01-05:00")
    env["feed"]["rows"] = [halt(at="2026-12-28T16:10:00-05:00", code="T1", kind="other", why="news is on its way"), old]
    ev.halts_turn(at(16, 11))
    env["feed"]["rows"] = [old]
    ev.halts_turn(at(16, 12))
    ev.halts_turn(at(16, 13))
    assert len(env["sent"]) == 1                                                    # the same day: a gap in the feed, not an end
    restart(monkeypatch)
    only(monkeypatch, "CLSK")
    assert ev.halts_turn(at(4, 1, day=29)) == []                                   # missing once
    env["feed"]["rows"] = []
    assert ev.halts_turn(at(4, 2, day=29)) == []                                   # an empty feed says nothing
    env["feed"]["rows"] = [old]
    ev.halts_turn(at(4, 3, day=29))
    ev.halts_turn(at(4, 4, day=29))
    ev.halts_turn(at(4, 5, day=29))
    ev.halts_turn(at(4, 6, day=29))
    assert env["sent"][1:] == ["CLSK is no longer on the list of halted stocks (halted at Mon Dec 28, 16:10 ET)."]


OLD = {"at": "2019-02-22T16:02:01-05:00"}                          # one old halt is always on the feed
NIGHT = {"code": "T1", "kind": "other", "why": "news is on its way"}
TOLD = "CLSK halted at 16:10 ET: news is on its way. No time to resume is set yet."


def overnight(env, monkeypatch, *mornings):
    """CLSK halted on Monday at 16:10 and told; then the feed as given at 4:01, 4:02 ... on Tuesday. What was sent then."""
    only(monkeypatch, "CLSK")
    env["feed"].update(rows=[halt(at="2026-12-28T16:10:00-05:00", **NIGHT), halt("ZZZZ", **OLD)])
    ev.halts_turn(at(16, 11))
    assert env["sent"] == [TOLD]
    for n, feed in enumerate(mornings):
        env["feed"].update({"unread": [], "whole": True, **feed})
        before = len(env["sent"])
        assert len(ev.halts_turn(at(4, 1 + n, day=29))) == len(env["sent"]) - before      # what is only noted is not given as sent
    return env["sent"][1:]


@pytest.mark.parametrize("again,clock", [("18:30:00", "18:30"), ("16:10:01", "16:10")])
def test_a_stock_halted_again_is_not_said_to_be_off_the_list(env, monkeypatch, again, clock):
    """The first halt has left the feed, but the stock is on it: a second halt, or the first with its time put right."""
    second = {"rows": [halt(at=f"2026-12-28T{again}-05:00", **NIGHT), halt("ZZZZ", **OLD)]}
    said = overnight(env, monkeypatch, second, second, second)
    assert said == [f"CLSK halted at Mon Dec 28, {clock} ET: news is on its way. No time to resume is set yet."]
    env["feed"]["rows"] = [halt("ZZZZ", **OLD)]
    ev.halts_turn(at(4, 10, day=29))
    ev.halts_turn(at(4, 11, day=29))
    assert env["sent"][2:] == [f"CLSK is no longer on the list of halted stocks (halted at Mon Dec 28, {clock} ET)."]        # once, of the last one


def test_a_stock_halted_by_an_older_row_is_not_said_to_be_off_the_list(env, monkeypatch):
    """The halt told is gone, and an older one of the same stock still lasts: it was not told, being of an earlier day and long."""
    older = {"rows": [halt(at="2026-11-02T09:00:00-05:00", **NIGHT), halt("ZZZZ", **OLD)]}
    assert overnight(env, monkeypatch, older, older, older) == []


@pytest.mark.parametrize("spoiled,said", [({"whole": False}, []), ({"unread": ["CLSK"]}, ["The list of halts has a row for CLSK with a time that could not be read. It may be halted."])],
                         ids=["fewer rows than it says", "its row without a time"])
def test_a_list_that_lost_a_row_does_not_say_a_halt_is_over(env, monkeypatch, spoiled, said):
    without = [halt("ZZZZ", **OLD)]
    assert overnight(env, monkeypatch, *[{"rows": without, **spoiled}] * 3) == said
    env["feed"].update(rows=without, unread=["MARA"], whole=True)
    ev.halts_turn(at(4, 10, day=29))
    ev.halts_turn(at(4, 11, day=29))
    assert env["sent"][1:] == [*said, "CLSK is no longer on the list of halted stocks (halted at Mon Dec 28, 16:10 ET)."]


def test_a_halt_must_be_missing_twice_running(env, monkeypatch):
    without, there = {"rows": [halt("ZZZZ", **OLD)]}, {"rows": [halt(at="2026-12-28T16:10:00-05:00", **NIGHT), halt("ZZZZ", **OLD)]}
    assert overnight(env, monkeypatch, without, there, without, there, without) == []


def test_a_halt_listed_again_after_its_end_was_told_is_put_right(env, monkeypatch):
    without, there = {"rows": [halt("ZZZZ", **OLD)]}, {"rows": [halt(at="2026-12-28T16:10:00-05:00", **NIGHT), halt("ZZZZ", **OLD)]}
    said = overnight(env, monkeypatch, *[without] * 2, *[there] * 2, *[without] * 3, *[there] * 2, *[without] * 3)
    gone = "CLSK is no longer on the list of halted stocks (halted at Mon Dec 28, 16:10 ET)."
    back = "CLSK is listed as halted, with no time to resume now (halted at Mon Dec 28, 16:10 ET)."
    assert said == [gone, back, gone, back, gone]                                       # what was said last is what the list says


def news(resumes=None, began="2026-12-28T10:15:00-05:00", **more):
    """CLSK halted for news on Monday at 10:15."""
    return halt(at=began, resumes=resumes and f"2026-12-28T{resumes}:00-05:00", **{**NIGHT, **more})


def play(env, *steps):
    """The feed's rows as given at each moment; what was sent at each."""
    said = []
    for when, rows, *more in steps:
        env["feed"].update({"rows": [*rows, halt("ZZZZ", **OLD)], "unread": [], "whole": True, **(more[0] if more else {})})
        before = len(env["sent"])
        keys = ev.halts_turn(when)
        said.append(env["sent"][before:])
        assert len(keys) == len(said[-1])
    return said


HALTED = "CLSK halted at 10:15 ET: news is on its way."


def test_a_later_time_to_resume_and_then_the_first_one_again(env, monkeypatch):
    """Somebody corrects a typing error: the last word must not be the wrong one."""
    only(monkeypatch, "CLSK")
    assert play(env, (at(10, 16), [news("11:00")]), (at(10, 30), [news("11:30")]), (at(10, 40), [news("11:00")]), (at(11, 1), [news("11:00")])) == [
        [f"{HALTED} Trading resumes at 11:00 ET."], ["CLSK now resumes trading at 11:30 ET (halted at 10:15 ET)."],
        ["CLSK now resumes trading at 11:00 ET (halted at 10:15 ET)."], []]


def test_the_first_words_again_within_the_half_hour_reach_the_phone(env, monkeypatch):
    """The sender holds back a text it sent within 30 minutes. A stock that trades from 11:00 stayed called halted that way."""
    only(monkeypatch, "CLSK")
    said = play(env, (at(10, 16), [news()]), (at(10, 30), [news("11:00")]), (at(10, 40), [news()]), (at(10, 41), [news()]), (at(10, 42), [news("11:00")]), (at(10, 43), [news("11:00")]))
    resumes = "CLSK resumes trading at 11:00 ET (halted at 10:15 ET)."
    assert said[1:] == [[resumes], [], ["CLSK is listed as halted, with no time to resume now (halted at 10:15 ET)."], [resumes], []]


def test_a_server_that_stops_before_it_notes_what_it_said_does_not_say_it_twice(env, monkeypatch):
    """The sender's guard holds the second one back: it is about the same change."""
    only(monkeypatch, "CLSK")
    for when, rows in ((at(10, 16), [news()]), (at(10, 30), [news("11:00")])):
        env["feed"]["rows"] = rows
        with monkeypatch.context() as m:
            m.setattr(ev, "_save_seen", lambda: None)
            ev.halts_turn(when)
        told = list(env["sent"])
        restart(monkeypatch)
        ev.halts_turn(when + timedelta(minutes=2))
        assert env["sent"] == told
    assert len(told) == 2


def test_a_time_to_resume_missing_from_one_reading_says_nothing(env, monkeypatch):
    only(monkeypatch, "CLSK")
    said = play(env, (at(10, 16), [news()]), (at(10, 30), [news("11:00")]), (at(10, 31), [news()]), (at(10, 32), [news("11:00")]),
                (at(11, 1), [news("11:00")]), (at(13, 0), [news()]), (at(13, 1), [news("11:00")]), (at(4, 1, day=29), []), (at(4, 2, day=29), []))
    assert said == [[f"{HALTED} No time to resume is set yet."], ["CLSK resumes trading at 11:00 ET (halted at 10:15 ET)."]] + [[]] * 7


def test_a_time_to_resume_that_is_taken_back_is_told_each_time_and_the_end_after_it(env, monkeypatch):
    only(monkeypatch, "CLSK")
    said = play(env, (at(10, 30), [news("11:00")]), (at(10, 40), [news()]), (at(10, 41), [news()]), (at(10, 42), [news()]), (at(10, 50), [news("11:30")]),
                (at(11, 0), [news()]), (at(11, 1), [news()]), (at(16, 40), [news()]), (at(4, 1, day=29), [news()]), (at(16, 40, day=29), [news()]),
                (at(4, 1, day=30), []), (at(4, 2, day=30), []), (at(4, 3, day=30), []))
    none = "CLSK is listed as halted, with no time to resume now (halted at 10:15 ET)."
    assert said == [[f"{HALTED} Trading resumes at 11:00 ET."], [], [none], [], ["CLSK resumes trading at 11:30 ET (halted at 10:15 ET)."],
                    [], [none], [], [], [], [], ["CLSK is no longer on the list of halted stocks (halted at Mon Dec 28, 10:15 ET)."], []]


def test_a_time_to_resume_taken_back_while_the_server_slept_is_told(env, monkeypatch):
    only(monkeypatch, "CLSK")
    said = play(env, (at(16, 40), [news("17:30")]), (at(4, 1, day=29), [news()]), (at(4, 2, day=29), [news()]), (at(4, 3, day=29), [news()]))
    assert said[1:] == [[], ["CLSK is listed as halted, with no time to resume now (halted at Mon Dec 28, 10:15 ET)."], []]


def test_two_halts_of_a_stock_at_once_each_have_their_end_told(env, monkeypatch):
    """Halted by its exchange since December 18, then suspended by the SEC until January 12: the exchange's halt outlasts that."""
    only(monkeypatch, "CLSK")
    first = halt(at="2026-12-18T10:00:00-05:00", code="T12", kind="other", why="asked")
    second = halt(at="2026-12-28T09:30:00-05:00", code="H10", kind="other", why="suspended by the SEC", resumes="2027-01-12T09:30:00-05:00")
    january = [datetime(2027, 1, d, h, m, tzinfo=ET) for d, h, m in ((12, 9, 31), (13, 9, 31), (14, 4, 1), (14, 4, 2), (14, 4, 3))]
    said = play(env, (datetime(2026, 12, 18, 10, 1, tzinfo=ET), [first]), (at(9, 31), [first, second]), (january[0], [first, second]), (january[1], [first]),
                *((when, []) for when in january[2:]))
    assert said == [["CLSK halted at 10:00 ET: asked. No time to resume is set yet."],
                    ["CLSK halted at 09:30 ET: suspended by the SEC. Trading resumes at Tue Jan 12, 09:30 ET."], [], [], [],
                    ["CLSK is no longer on the list of halted stocks (halted at Fri Dec 18, 10:00 ET)."], []]


def test_a_stock_whose_other_halt_still_lasts_is_not_said_to_be_off_the_list(env, monkeypatch):
    """Both were told, and the first leaves: the second, without an end, still holds."""
    only(monkeypatch, "CLSK")
    later = news(began="2026-12-28T15:00:00-05:00")
    said = play(env, (at(10, 16), [news()]), (at(15, 1), [news(), later]), (at(4, 1, day=29), [later]), (at(4, 2, day=29), [later]), (at(4, 3, day=29), [later]))
    assert [len(x) for x in said] == [1, 1, 0, 0, 0]


def test_an_older_halt_that_a_cut_list_left_out_is_not_taken_for_over(env, monkeypatch):
    """The new halt is told from a list that lost rows. The older one is still there in the next, and its end is told."""
    only(monkeypatch, "CLSK")
    later = news("15:30", began="2026-12-29T15:00:00-05:00")
    later["resumes_at"] = "2026-12-29T15:30:00-05:00"
    said = play(env, (at(10, 16), [news()]), (at(15, 1, day=29), [later], {"whole": False}), (at(15, 2, day=29), [news(), later]), (at(15, 40, day=29), [news(), later]),
                (at(4, 1, day=30), []), (at(4, 2, day=30), []))
    assert said[2:] == [[], [], [], ["CLSK is no longer on the list of halted stocks (halted at Mon Dec 28, 10:15 ET)."]]


@pytest.mark.parametrize("spoiled", [{"whole": False}, {"unread": ["CLSK"]}])
def test_the_record_of_a_long_halt_outlasts_a_list_without_its_row(env, monkeypatch, spoiled):
    """Halted since November. A message on another stock, sent from a list that lost the row, must not drop the record."""
    only(monkeypatch, "CLSK", "MARA")
    long = halt(at="2026-11-10T09:00:00-05:00", code="T12", kind="other", why="asked")
    said = play(env, (datetime(2026, 11, 10, 9, 1, tzinfo=ET), [long]), (at(10, 33), [halt("MARA", resumes="2026-12-28T10:37:15-05:00")], spoiled), (at(10, 34), [long]),
                (at(4, 1, day=29), []), (at(4, 2, day=29), []))
    assert said[2:] == [[], [], ["CLSK is no longer on the list of halted stocks (halted at Tue Nov 10, 09:00 ET)."]]


def test_a_stock_listed_with_a_time_that_cannot_be_read_is_told_once_a_day(env, monkeypatch):
    only(monkeypatch, "CLSK")
    odd = {"unread": ["AAPL", "CLSK", "CLSK"]}
    said = play(env, (at(10, 16), [], odd), (at(10, 17), []), (at(10, 18), [], odd), (at(10, 19), [], odd), (at(10, 20), [], odd), (at(4, 1, day=29), [], odd))
    text = "The list of halts has a row for CLSK with a time that could not be read. It may be halted."
    assert said == [[], [], [], [text], [], []]
    assert play(env, (at(4, 2, day=29), [], odd), (at(4, 3, day=29), [news()])) == [[text], [
        "CLSK halted at Mon Dec 28, 10:15 ET: news is on its way. No time to resume is set yet."]]


def test_whatever_the_list_goes_through_the_last_thing_said_is_what_it_says(env, monkeypatch):
    """Random lists: times that change, are taken back and come again, halts that leave and return, cut lists,
    restarts. After three whole ones that are alike the last word on every halt is true, and nothing more is sent."""
    only(monkeypatch, "CLSK", "MARA")
    known = [("CLSK", "10:15"), ("CLSK", "12:25"), ("MARA", "09:45")]
    for seed in range(300):
        rng, when, ends, last, final = random.Random(seed), at(12, 30), {}, {}, {}
        env["redis"].data.clear()
        ev._mem.update(ev._start())

        def reading(rows, **more):
            for text in play(env, (when, rows, more))[0]:
                last[text.split(" ")[0], text.split("halted at ")[1].split(" ET")[0][-5:]] = final[text.split(" ")[0]] = text
        for _ in range(rng.randrange(3, 14)):
            for it in known:
                if rng.random() < 0.5:
                    ends[it] = rng.choice([None, None, "13:00", "13:30", "18:00", "off"])
            rows = [{**news(end, began=f"2026-12-28T{began}:00-05:00"), "symbol": sym} for (sym, began), end in ends.items() if end != "off"]
            cut_short = rng.random() < 0.2
            reading([r for r in rows if not cut_short or rng.random() < 0.5], whole=not cut_short)
            if rng.random() < 0.15:
                restart(monkeypatch)
            when += timedelta(minutes=rng.choice([1, 1, 20]))
        for minute in (1, 2, 3, 4):
            when, sent = at(4, minute, day=29), len(env["sent"])
            reading(rows)
        assert len(env["sent"]) == sent, seed
        listed = {(r["symbol"], r["halted_at"][11:16]): r["resumes_at"] for r in rows}
        for it, resumes in listed.items():
            if it in last:
                assert "no time to resume" in last[it].lower() if resumes is None else f"{resumes[11:16]} ET (halted" in last[it] or f"at {resumes[11:16]} ET." in last[it], (seed, last[it])
        for sym, text in final.items():
            if None not in [resumes for (other, _), resumes in listed.items() if other == sym]:         # it trades again
                assert "no time to resume" not in text.lower(), (seed, text)


def test_a_stock_followed_for_halts_only_is_told_of_them(env, monkeypatch):
    only(monkeypatch, "CLSK", others=("SPY",))
    env["feed"]["rows"] = [halt("SPY"), halt("QQQ")]
    ev.halts_turn(at(10, 33))
    assert env["sent"] == ["SPY halted at 10:32 ET: a volatility pause. No time to resume is set yet."]


def test_a_long_halt_that_leaves_the_feed_as_another_begins_is_still_told(env, monkeypatch):
    """Its record is older than what is kept, and the message on the other halt is when old records are dropped."""
    only(monkeypatch, "CLSK", "MARA")
    old = halt("ZZZZ", at="2019-02-22T16:02:01-05:00")
    env["feed"]["rows"] = [halt(at="2026-11-10T09:00:00-05:00", code="T12", kind="other", why="asked"), old]
    ev.halts_turn(datetime(2026, 11, 10, 9, 1, tzinfo=ET))
    env["feed"]["rows"] = [halt("MARA"), old]
    ev.halts_turn(at(10, 33))
    ev.halts_turn(at(10, 34))
    assert env["sent"][1:] == ["MARA halted at 10:32 ET: a volatility pause. No time to resume is set yet.",
                               "CLSK is no longer on the list of halted stocks (halted at Tue Nov 10, 09:00 ET)."]


def test_what_is_not_said_to_have_ended(env, monkeypatch):
    only(monkeypatch, "CLSK")
    before = "2026-12-24T10:06-05:00"
    env["redis"].data[ev.SEEN_KEY] = json.dumps({"filings": {}, "halts": {
        "CLSK 2026-12-24T10:00:00-05:00": {"said": "2026-12-24T10:05", "at": before}, "CLSK 2026-12-24T11:00:00-05:00": {"said": ev.OFF_LIST, "at": before},
        "SPY 2026-12-24T10:00:00-05:00": {"said": "", "at": before}, "CLSK soon": {"said": "", "at": before},
        "market 2026-12-24 MWC1": {"said": None, "at": before}, "CLSK unread 2026-12-24": {"said": None, "at": before}}})
    env["feed"]["rows"] = [halt("ZZZZ", at="2019-02-22T16:02:01-05:00")]
    ev.halts_turn(at(10, 0))
    ev.halts_turn(at(10, 1))
    assert env["sent"] == []                    # two whose end was told, one of a stock not followed, a spoiled record, what is told once


def test_two_halts_of_a_day_are_both_told_oldest_first(env, monkeypatch):
    only(monkeypatch, "CLSK")
    env["feed"]["rows"] = [halt(at="2026-12-28T10:45:00-05:00"), halt(resumes="2026-12-28T10:37:15-05:00")]
    ev.halts_turn(at(10, 46))
    assert [b[:20] for b in env["sent"]] == ["CLSK halted at 10:32", "CLSK halted at 10:45"]


def test_an_earlier_day_s_halt_is_told_only_while_it_lasts(env, monkeypatch):
    only(monkeypatch, "CLSK", "MARA", "RIOT")
    env["feed"]["rows"] = [halt(at="2026-12-24T16:50:00-05:00", code="T12", kind="other", why="asked"),
                           halt("MARA", at="2026-12-24T12:00:00-05:00", resumes="2026-12-24T12:05:00-05:00"),
                           halt("RIOT", at="2019-02-22T16:02:01-05:00", code="T12", kind="other")]
    ev.halts_turn(at(4, 1))
    assert env["sent"] == ["CLSK halted at Thu Dec 24, 16:50 ET: asked. No time to resume is set yet."]


def test_a_halt_of_the_whole_market_is_told_once(env, monkeypatch):
    only(monkeypatch, "CLSK")
    rows = [halt(s, "MWC1", kind="market", why="the whole market is halted") for s in ("AAPL", "CLSK", "MSFT")]
    env["feed"]["rows"] = rows + [halt("AAPL", "MWC1", at="2026-12-24T10:00:00-05:00", kind="market")]
    ev.halts_turn(at(10, 33))
    ev.halts_turn(at(10, 34))
    assert env["sent"] == ["Trading halted at 10:32 ET: the whole market is halted."]
    env["feed"]["rows"] = [halt(s, "MWCQ", kind="market", why="the halt of the whole market is ending") for s in ("AAPL", "CLSK")]
    ev.halts_turn(at(10, 47))
    ev.halts_turn(at(10, 48))
    assert env["sent"][1:] == ["The halt of the whole market that began at 10:32 ET is ending."]


def test_a_stock_halted_with_the_whole_market_is_not_said_to_be_off_the_list(env, monkeypatch):
    """Its own halt was lifted overnight, and then trading stops everywhere: it is halted again, though not by a row of its own."""
    only(monkeypatch, "CLSK")
    whole = lambda resumes=None: halt(code="MWC1", at="2026-12-29T09:39:00-05:00", kind="market", why="the whole market is halted", resumes=resumes)
    said = play(env, (at(10, 16), [news()]), (at(9, 40, day=29), [whole()]), (at(9, 41, day=29), [whole()]),
                *((at(9, m, day=29), [whole("2026-12-29T09:54:00-05:00")]) for m in (50, 55, 56)))
    assert said[1:] == [["Trading halted at 09:39 ET: the whole market is halted."], [], [], [], ["CLSK is no longer on the list of halted stocks (halted at Mon Dec 28, 10:15 ET)."]]


def test_halts_survive_a_restart_and_a_redis_outage_sends_nothing(env, monkeypatch):
    only(monkeypatch, "CLSK")
    env["feed"]["rows"] = [halt()]
    ev.halts_turn(at(10, 33))
    restart(monkeypatch)
    only(monkeypatch, "CLSK")
    env["redis"].down = True
    assert ev.halts_turn(at(10, 34)) == []
    env["redis"].down = False
    pass_time(env, ev.READ_AGAIN)
    assert ev.halts_turn(at(10, 35)) == [] and len(env["sent"]) == 1


@pytest.mark.parametrize("when,read", [(at(4, 0), True), (at(19, 59), True), (at(3, 59), False), (at(20, 0), False),
                                       (at(12, 0, day=25), False), (at(12, 0, day=26), False)])
def test_the_feed_is_read_on_trading_days_from_four_to_eight(env, monkeypatch, when, read):
    only(monkeypatch, "CLSK")
    ev.halts_turn(when)
    assert env["feed_reads"] == int(read)


def test_a_trading_day_is_the_exchange_s(monkeypatch):
    from src.scanner import overnight_picks
    asked = []
    monkeypatch.setattr(overnight_picks, "session_info", lambda day: asked.append(day) or {"trading": day.day == 28})
    assert TRADING_DAY(date(2026, 12, 28)) is True and TRADING_DAY(date(2026, 12, 25)) is False
    assert asked == [date(2026, 12, 28), date(2026, 12, 25)]


def test_a_feed_that_was_not_read_says_nothing(env, monkeypatch):
    only(monkeypatch, "CLSK")
    env["feed"].update(ok=False, rows=[halt()])
    assert ev.halts_turn(at(10, 33)) == [] and env["redis"].writes == 0


def test_old_halt_records_are_dropped(env, monkeypatch):
    only(monkeypatch, "CLSK")
    env["redis"].data[ev.SEEN_KEY] = json.dumps({"filings": {}, "halts": {k: {"said": None, "at": f"2026-12-{day}T10:00-05:00"} for k, day in (("a", "01"), ("b", "22"))}})
    env["feed"]["rows"] = [halt()]
    ev.halts_turn(at(10, 33))
    assert sorted(json.loads(env["redis"].data[ev.SEEN_KEY])["halts"]) == ["CLSK 2026-12-28T10:32:15-05:00", "b"]


# ---- the turn, the thread, the page

def test_a_failing_part_costs_only_itself(env, monkeypatch):
    only(monkeypatch, "CLSK")

    def broken():
        raise RuntimeError("no")
    monkeypatch.setattr(trade_halts, "current", broken)
    ev.turn(MONDAY)
    assert env["reads"] == ["CLSK"]


def test_two_turns_at_once_do_not_send_twice(env, monkeypatch):
    only(monkeypatch, "CLSK")
    ev._lock.acquire()
    assert ev.turn(MONDAY) == [] and env["reads"] == [] and env["feed_reads"] == 0
    ev._lock.release()
    ev.turn(MONDAY)
    assert env["reads"] == ["CLSK"] and not ev._lock.locked()


class Stop:
    """An event that says stop after `turns` waits."""
    def __init__(self, turns):
        self.left, self.waits = turns, []

    def wait(self, seconds):
        self.waits.append(seconds)
        self.left -= 1
        return self.left < 0

    def is_set(self):
        return self.left < 0


def test_the_thread_waits_then_turns_every_minute_and_can_be_switched_off(env, monkeypatch):
    from src.notifications import morning_message
    from src.scanner import next_green_record
    turns, minutes = [], []
    monkeypatch.setattr(ev, "turn", lambda now=None: turns.append(1) or ["x"])
    # The real ones go by the clock: run between 8:30 and 9:25 New York time,
    # this test sent the morning message for real (2026-12-30).
    monkeypatch.setattr(morning_message, "minute", lambda: minutes.append("morning"))
    monkeypatch.setattr(next_green_record, "minute", lambda: minutes.append("forecasts"))
    monkeypatch.setattr(settings, "event_alerts_enabled", True)
    stop = Stop(3)
    ev.run(stop)
    assert stop.waits[:2] == [ev.START_DELAY, ev.TICK] and len(turns) == 3
    monkeypatch.setattr(settings, "event_alerts_enabled", False)
    ev.run(Stop(3))
    assert len(turns) == 3
    assert minutes == ["morning", "forecasts"] * 6      # theirs also while the event alerts are off


def test_the_app_starts_the_thread():
    import inspect
    import src.main as main
    assert "threading.Thread(target=event_alerts.run, args=(_stop_event,), daemon=True).start()" in inspect.getsource(main.lifespan)


def test_the_setting_is_on_unless_told_otherwise():
    from config.settings import Settings
    assert Settings.model_fields["event_alerts_enabled"].default is True


def test_the_message_goes_out_through_the_app_s_alert_switch(env, monkeypatch):
    """Off means off, on means Telegram."""
    from src.notifications import dispatcher
    for on in (False, True):
        monkeypatch.setattr(dispatcher, "load_config", lambda strict=False: dispatcher.NotificationConfig(auto_alerts_enabled=on))
        assert ev._send("x") is on
    assert env["sent"] == ["x"]


def test_the_same_text_is_held_back_unless_it_is_about_something_else(env):
    from src.notifications import dispatcher
    said = [dispatcher.dispatch_stock_alert(*what) for what in (["x"], ["x"], ["x", ""], ["x", "a"], ["x", "a"], ["x", "b"], ["y", "a"], ["x"])]
    assert said == [True, False, False, True, False, True, True, False] and env["sent"] == ["x", "x", "x", "y"]


def test_the_page_s_answer_reads_the_sec_never_and_sends_nothing(env, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.api import routes
    only(monkeypatch, "CLSK", "MARA", others=["SPY"])
    env["filings"]["CLSK"] = [filing(1, MONDAY - timedelta(days=1), items="8.01")]
    env["filings"]["MARA"] = [filing(2, MONDAY, items="8.01", sym="MARA"), filing(3, MONDAY - timedelta(days=2), "424B5", "", "MARA")]
    ev.filings_turn(MONDAY)
    env["reads"].clear()
    env["feed"]["rows"] = [halt("ZZZZ"), halt("SPY", resumes="2026-12-20T10:37:15-05:00")]
    app = FastAPI()
    app.include_router(routes.router)
    got = TestClient(app).get("/filings").json()
    assert env["reads"] == [] and env["sent"] == []
    assert [(f["symbol"], f["name"], f["alerted"]) for f in got["filings"]] == [
        ("MARA", "MARA Inc.", False), ("CLSK", "CLSK Inc.", True), ("MARA", "MARA Inc.", True)]
    assert [(h["symbol"], h["followed"], h["halted_now"]) for h in got["halts"]["rows"]] == [("SPY", True, False), ("ZZZZ", False, True)]
    assert (got["waiting"], got["not_covered"], got["every_filing"], got["halts"]["total"], got["days"]) == ([], ["SPY"], ["CLSK"], 2, 90)


def test_the_page_is_told_when_the_list_is_cut_or_has_times_that_cannot_be_read(env, monkeypatch):
    only(monkeypatch, "CLSK", others=("SPY",))
    assert (ev.view(MONDAY)["halts"]["whole"], ev.view(MONDAY)["halts"]["unread"]) == (True, [])
    env["feed"].update(whole=False, unread=["ZZZ", "SPY", "AAA", "CLSK", "ZZZ"])
    got = ev.view(MONDAY)["halts"]
    assert (got["whole"], got["unread"], got["total"]) == (False, ["CLSK", "SPY", "AAA", "ZZZ"], 0)          # the ones followed first
    env["feed"].update(unread=[f"S{n}" for n in range(9000)])
    assert len(ev.view(MONDAY)["halts"]["unread"]) == ev.HALTS_SENT


def test_a_halt_of_every_stock_does_not_fill_the_page_s_answer(env, monkeypatch):
    only(monkeypatch, "CLSK", others=["SPY"])
    rows = [halt(f"Z{n}", "MWC1", kind="market", resumes="2026-12-28T10:00:00-05:00" if n % 2 else None) for n in range(9000)]
    env["feed"]["rows"] = [*rows, halt("CLSK", resumes="2026-12-28T10:37:15-05:00"), halt("SPY", at="2026-12-28T09:32:15-05:00")]
    got = ev.view(at(10, 40))["halts"]
    assert len(got["rows"]) == ev.HALTS_SENT and got["total"] == 9002
    assert [r["symbol"] for r in got["rows"][:2]] == ["SPY", "CLSK"] and all(r["halted_now"] for r in got["rows"][2:])


def test_the_page_says_what_was_not_read_yet(env, monkeypatch):
    only(monkeypatch, "CLSK", "MARA")
    env["feed"].update(ok=False)
    got = ev.view(MONDAY)
    assert got["waiting"] == ["CLSK", "MARA"] and got["filings"] == [] and got["halts"]["ok"] is False


# ---- what the morning message asks

def test_which_filings_are_not_known_up_to_now(env, monkeypatch):
    now, off_hours = at(8, 30), at(23, 0)
    read = {"CLSK": now, "MARA": now - timedelta(minutes=40), "HUT": now - timedelta(minutes=41), "RIOT": now}
    monkeypatch.setattr(ev, "_mem", {**ev._start(), "companies": {s: {"filings": []} for s in read},
                                     "read_at": {s: t.isoformat(timespec="minutes") for s, t in read.items()}, "errors": {"RIOT": "HTTP 403"}})
    stocks = ["CLSK", "MARA", "HUT", "RIOT", "NVDA"]
    assert ev.behind(stocks, now) == ["HUT", "RIOT", "NVDA"]                # read too long ago, failed at the last attempt, never read
    assert ev.behind(stocks, off_hours) == ["RIOT", "NVDA"]                 # at night the SEC takes nothing in and lists are read rarely
    assert ev.lists() == ev._mem["companies"] and ev.lists() is not ev._mem["companies"]


def test_a_stock_no_longer_followed_is_forgotten_and_read_at_once_when_it_is_again(env, monkeypatch):
    env["filings"] = {"MARA": [], "RIOT": FeedError("HTTP 503")}
    only(monkeypatch, "CLSK", "MARA", "RIOT")
    ev.filings_turn(at(8, 30))
    assert ev.behind(["CLSK", "MARA", "RIOT"], at(8, 31)) == ["RIOT"]
    only(monkeypatch, "CLSK")
    pass_time(env, 60)
    ev.filings_turn(at(8, 31))
    assert ev.behind(["CLSK", "MARA", "RIOT"], at(8, 32)) == ["MARA", "RIOT"] and ev._mem["errors"] == {}
    only(monkeypatch, "CLSK", "MARA", "RIOT")
    env["reads"].clear()
    pass_time(env, 60)
    ev.filings_turn(at(8, 32))
    assert env["reads"] == ["MARA", "RIOT"] and ev.behind(["CLSK", "MARA", "RIOT"], at(8, 33)) == ["RIOT"]


def test_the_real_turn_leaves_nothing_behind(env, monkeypatch):
    """A list read just now is known; one that failed is not, until it is read again."""
    only(monkeypatch, "CLSK")
    ev.filings_turn(at(8, 30))
    assert ev.behind(["CLSK"], at(8, 31)) == [] and list(ev.lists()) == ["CLSK"]
