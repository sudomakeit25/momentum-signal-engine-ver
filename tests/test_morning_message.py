"""The message before the open (src/notifications/morning_message.py). No
network, no Telegram, no real Redis: the parts are read from stand-ins of the
pages' own answers."""

import copy
import threading
import time
from datetime import date, datetime, time as dtime, timedelta, timezone

import pytest

from config.settings import settings
from src.data import sec_filings, trade_halts
from src.notifications import dispatcher, event_alerts as ev, morning_message as mm, telegram

ET = sec_filings.ET
SEND, HELD_BACK, SESSIONS, OPEN_VIEW, OUTLOOK_READ, CALENDAR_READ = mm._send, mm.held_back, mm._sessions, mm._open_view, mm._outlook, mm._calendar
MONDAY = datetime(2026, 12, 28, 8, 30, tzinfo=ET)
CLOSE = datetime(2026, 12, 24, 13, 0, tzinfo=ET)

OPEN = {"ok": True, "phase": "before_open", "last_close_at": "2026-12-24T13:00-05:00", "next_open_at": "2026-12-28T09:30-05:00",
        "coins": {"BTC/USD": {"name": "bitcoin", "move_pct": 2.31}, "ETH/USD": {"name": "ether", "move_pct": -0.04}},
        "chip": {"name": "chip stocks", "move_pct": 0.8, "as_of": "2026-12-28T08:13-05:00"},
        "markets": {"QQQ": {"name": "the Nasdaq 100", "move_pct": 0.42, "as_of": "2026-12-28T08:14-05:00"}},
        "stocks": [{"symbol": "CLSK", "group": "crypto", "gap_pct": 2.9, "open": 5.44, "low": 5.2, "high": 5.68, "last_close": 5.29, "method": "model"},
                   {"symbol": "MSTR", "group": "crypto", "gap_pct": 3.4, "open": 68.14, "last_close": 65.9, "method": "model"},
                   {"symbol": "MARA", "group": "crypto", "gap_pct": -4.1, "open": 9.59, "last_close": 10.0, "method": "model"},
                   {"symbol": "COIN", "group": "crypto", "gap_pct": 1.0, "open": 202.0, "last_close": 200.0, "method": "model"},
                   {"symbol": "HUT", "group": "crypto", "gap_pct": 1.2, "open": 20.24, "last_close": 20.0, "method": "model"},
                   {"symbol": "RIOT", "group": "crypto", "gap_pct": 0.99, "open": 10.1, "last_close": 10.0, "method": "model"},
                   {"symbol": "RKLB", "group": "space", "gap_pct": 9.0, "open": 50.0, "last_close": 45.0, "method": "model"},
                   {"symbol": "ASTS", "group": "space"}]}
OUTLOOK = {"ok": True, "indexes": [
    {"symbol": "SPY", "name": "S&P 500", "ok": True, "price": 740.23, "day": "2026-12-24", "in_progress": False, "averages": [
        {"name": "200-day", "above": True}, {"name": "55-day", "above": True}, {"name": "20-week", "above": False}],
     "levels": {"above": [{"price": 740.75, "label": "Downtrend line"}, {"price": 748.07, "label": "20-week average"}],
                "below": [{"price": 739.78, "label": "55-day average"}]}},
    {"symbol": "QQQ", "name": "Nasdaq 100", "ok": True, "price": 680.84, "day": "2026-12-24", "in_progress": False, "averages": [], "levels": {}}]}
CALENDAR = {date(2026, 12, 28): [{"symbol": "MARA", "time": "time-after-hours", "market_cap": 4e9}, {"symbol": "BIG", "time": "time-pre-market", "market_cap": 90e9},
                                 {"symbol": "HUGE", "time": "time-not-supplied", "market_cap": 300e9}, {"symbol": "TINY", "time": "", "market_cap": 1e9},
                                 {"symbol": "NOCAP", "time": "", "market_cap": None}],
            date(2026, 7, 6): [], date(2026, 7, 7): [], date(2026, 12, 30): [],
            date(2026, 12, 29): [{"symbol": "CLSK", "time": "time-after-hours", "market_cap": 1e9}, {"symbol": "BIG2", "time": "", "market_cap": 1e12}]}


class FakeRedis:
    def __init__(self):
        self.data, self.ex, self.down, self.meanwhile, self.writes = {}, {}, False, None, 0

    def get(self, key):
        if self.down:
            raise ConnectionError("down")
        value = self.data.get(key)
        if self.meanwhile:                      # something that happens while this read is under way
            self.meanwhile, act = None, self.meanwhile
            act()
        return value

    def set(self, key, value, ex=None):
        if self.down:
            raise ConnectionError("down")
        self.writes += 1
        self.data[key], self.ex[key] = value, ex


@pytest.fixture(autouse=True)
def env(monkeypatch):
    from src.data import redis_store, sessions as calendar
    fake, clock = FakeRedis(), {"t": 5000.0}
    st = {"redis": fake, "clock": clock, "sent": [], "takes": True, "tries": 0, "open": copy.deepcopy(OPEN), "outlook": copy.deepcopy(OUTLOOK),
          "calendar": copy.deepcopy(CALENDAR), "feed": {"ok": True, "rows": [], "unread": [], "whole": True}, "behind": [], "asked_for": [], "composed": 0, "held_back": None,
          "companies": {s: {"symbol": s, "name": s, "filings": []} for s in ("CLSK", "MARA")}}

    def give(key):
        def read(*a):
            if key == "open":
                st["composed"] += 1
            if isinstance(st[key], Exception):
                raise st[key]
            return st[key]
        return read

    def send(body):
        st["tries"] += 1
        if st["takes"]:
            st["sent"].append(body)
        return st["takes"]

    def sessions(d):
        after = {date(2026, 12, 24): 4}.get(d, 3 if d.weekday() == 4 else 1)
        return {"trading": d.weekday() < 5 and d != date(2026, 12, 25), "close": dtime(16, 0), "next_session": d + timedelta(days=after)}
    monkeypatch.setattr(mm, "_mem", mm._start())
    monkeypatch.setattr(mm, "_left", {"tick": {}, "preview": {}})
    monkeypatch.setattr(mm, "_lock", threading.Lock())
    monkeypatch.setattr(mm, "_preview_lock", threading.Lock())
    monkeypatch.setattr(mm.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(redis_store, "_get_redis", lambda: fake)
    monkeypatch.setattr(mm, "_send", send)
    monkeypatch.setattr(mm, "held_back", lambda: st["held_back"])
    monkeypatch.setattr(mm, "_open_view", give("open"))
    monkeypatch.setattr(mm, "_outlook", give("outlook"))
    monkeypatch.setattr(mm, "_calendar", lambda day: st["calendar"].get(day))
    monkeypatch.setattr(mm, "_sessions", sessions)
    monkeypatch.setattr(calendar, "close_of", lambda d: dtime(13, 0) if d == date(2026, 12, 24) else dtime(16, 0) if sessions(d)["trading"] else None)
    monkeypatch.setattr(trade_halts, "current", give("feed"))
    monkeypatch.setattr(ev, "followed", lambda: {"stocks": ["CLSK", "MARA"], "others": ["OTHR"], "known": True})
    monkeypatch.setattr(ev, "_mem", {**ev._start(), "companies": st["companies"]})
    monkeypatch.setattr(ev, "behind", lambda stocks, now: st["asked_for"].append(now) or [s for s in stocks if s in st["behind"] or s not in st["companies"]])
    monkeypatch.setattr(settings, "event_alerts_enabled", True)
    monkeypatch.setattr(settings, "morning_message_enabled", True)
    monkeypatch.setattr(settings, "morning_message_et", "08:30")
    mm._time_set.cache_clear()
    return st


def filing(n, at, sym="CLSK", form="8-K", items="2.02"):
    return {"id": f"0000000001-26-{n:06d}", "symbol": sym, "form": form, "at": at.isoformat(timespec="minutes"), "url": "u",
            **sec_filings.describe(form, items)}


def halt(sym="CLSK", code="T1", at="2026-12-28T08:00:00-05:00", resumes=None):
    return {"symbol": sym, "code": code, "kind": trade_halts._kind(code), "why": trade_halts.REASONS[code], "halted_at": at, "resumes_at": resumes}


# ---- the whole message

def test_the_message(env):
    env["companies"]["CLSK"]["filings"] = [filing(1, datetime(2026, 12, 24, 16, 5, tzinfo=ET))]
    text, missing = mm.compose(MONDAY)
    assert missing == [] and env["asked_for"] == [MONDAY]                       # which filings are not known up to now, not up to the close
    assert text == """Morning message, Mon Dec 28, 08:30 ET

Since Thursday's close: bitcoin +2.3%, ether 0.0%, Nasdaq 100 +0.4% (at 08:14), chip stocks +0.8% (at 08:13).

CLSK: about $5.44 at the open, +2.9% from $5.29 (range $5.20 to $5.68).
Largest estimated gaps among the other coin stocks: MARA -4.1% ($9.59), MSTR +3.4% ($68.14), HUT +1.2% ($20.24).

S&P 500 (SPY) closed at $740.23 on Thu Dec 24, above its 200-day and 55-day averages, below its 20-week average. Nearest levels: $739.78 below, 55-day average; $740.75 above, downtrend line.
Nasdaq 100 (QQQ) closed at $680.84 on Thu Dec 24.

Reporting today: MARA (after the close). Large companies reporting: HUGE, BIG (before the open). Next session, Tue Dec 29: CLSK (after the close).

Filed with the SEC since Thu Dec 24, 13:00:
CLSK 8-K, Thu Dec 24, 16:05: reported results

None of the stocks followed is halted.

Estimates from past mornings, not a forecast."""


def test_the_time_may_be_given_in_any_zone(env):
    assert mm.compose(MONDAY.astimezone(timezone.utc)) == mm.compose(MONDAY)


def test_each_part_that_fails_costs_only_itself_and_is_named(env):
    env.update(open=RuntimeError("x"), outlook=RuntimeError("x"), feed=RuntimeError("x"))
    env["calendar"].clear()
    env["companies"].clear()
    text, missing = mm.compose(MONDAY)
    assert missing == ["the moves since the close", "CLSK's open", "the other coin stocks' opens", "the indexes", "the earnings calendar of Mon Dec 28",
                       "the earnings calendar of Tue Dec 29", "the latest filings of CLSK and MARA", "the trading halts"]
    assert text.split("\n\n") == ["Morning message, Mon Dec 28, 08:30 ET", f"Not known: {', '.join(missing)}.",
                                  "Estimates from past mornings, not a forecast."]


def spoil_stock(env, symbol):
    for s in env["open"]["stocks"]:
        if s["symbol"] == symbol or (symbol == "others" and s["symbol"] != "CLSK"):
            s.pop("gap_pct", None)


PIECES = {
    "the move of bitcoin": lambda e: e["open"]["coins"]["BTC/USD"].update(move_pct=None),
    "the move of ether": lambda e: e["open"]["coins"]["ETH/USD"].update(move_pct=None),
    "the move of the Nasdaq 100": lambda e: e["open"]["markets"]["QQQ"].update(move_pct=None, as_of=None),
    "the move of chip stocks": lambda e: e["open"].update(chip=None),
    "CLSK's open": lambda e: spoil_stock(e, "CLSK"),
    "the open of HUT": lambda e: spoil_stock(e, "HUT"),
    "the other coin stocks' opens": lambda e: spoil_stock(e, "others"),
    "S&P 500 (SPY)": lambda e: e["outlook"]["indexes"][0].update(ok=False),
    "the last close of Nasdaq 100 (QQQ)": lambda e: e["outlook"]["indexes"][1].update(day="2026-12-23"),
    "the indexes": lambda e: e.update(outlook={"ok": False, "indexes": []}),
    "the earnings calendar of Mon Dec 28": lambda e: e["calendar"].pop(date(2026, 12, 28)),
    "the earnings calendar of Tue Dec 29": lambda e: e["calendar"].pop(date(2026, 12, 29)),
    "the latest filings of MARA": lambda e: e["behind"].append("MARA"),
    "the nearest levels of S&P 500 (SPY)": lambda e: e["outlook"]["indexes"][0].update(analysis=False),
    "the trading halts": lambda e: e.update(feed={"ok": False, "rows": [], "unread": [], "whole": False}),
}


@pytest.mark.parametrize("piece", PIECES)
def test_one_piece_that_is_not_known_is_waited_for_and_named(env, piece):
    whole, _ = mm.compose(MONDAY)
    PIECES[piece](env)
    text, missing = mm.compose(MONDAY)
    assert missing == [piece] and f"\n\nNot known: {piece}.\n\n" in text
    assert len(set(whole.split("\n\n")) - set(text.split("\n\n"))) <= 1                      # the other parts are as they were
    assert mm.tick(MONDAY) is None and mm.tick(MONDAY + timedelta(minutes=11, seconds=59)) is None and env["sent"] == []
    assert mm.tick(MONDAY + timedelta(minutes=12)).split("\n\n")[1:] == text.split("\n\n")[1:]


# ---- the parts

def test_clsk_s_own_trade_is_quoted_with_its_time_and_its_range_is_the_open_s(env):
    env["open"]["stocks"][0].update(method="own", own_price=5.41, own_at="2026-12-28T08:12-05:00", gap_pct=2.27)
    assert mm.the_open(env["open"], MONDAY)[0].split("\n")[0] == "CLSK last traded at $5.41 at 08:12, +2.3% from $5.29. Range for the open: $5.20 to $5.68."


def test_no_large_gap_is_said_only_of_the_stocks_with_an_estimate(env):
    env["open"]["stocks"] = [s for s in env["open"]["stocks"] if s["symbol"] in ("CLSK", "RIOT")]
    assert mm.the_open(env["open"], MONDAY)[0].endswith("\nNo other coin stock is estimated to open 1% or more away from its close.")
    env["open"]["stocks"].append({"symbol": "HUT", "group": "crypto"})
    text, gaps = mm.the_open(env["open"], MONDAY)
    assert text.endswith("\nNone of the other coin stocks with an estimate is estimated to open 1% or more away from its close.") and gaps == ["the open of HUT"]
    env["open"]["stocks"] = [env["open"]["stocks"][0], env["open"]["stocks"][-1]]            # none of the others has one: nothing is said of them
    text, gaps = mm.the_open(env["open"], MONDAY)
    assert "other" not in text and gaps == ["the other coin stocks' opens"]


def test_many_stocks_are_counted_not_named(env):
    env["open"]["stocks"] += [{"symbol": f"C{i}", "group": "crypto"} for i in range(5)]
    assert mm.the_open(env["open"], MONDAY)[1] == ["the open of 5 of 11 stocks"]
    env["open"]["stocks"].pop()
    assert mm.the_open(env["open"], MONDAY)[1] == ["the open of C0, C1, C2 and C3"]
    five = [f"S{i}" for i in range(5)]
    assert mm.filed({}, five, (), CLOSE, five, MONDAY) == (None, ["the latest filings of all 5 stocks"])


@pytest.mark.parametrize("spoil", [{"ok": False}, {"stocks": []}, {"stocks": None}])
def test_no_estimates_at_all_are_not_guessed(env, spoil):
    assert mm.the_open({**env["open"], **spoil}, MONDAY) == (None, ["CLSK's open", "the other coin stocks' opens"])


def test_moves(env):
    v = env["open"]
    v["markets"]["QQQ"]["as_of"] = "2026-12-24T16:59-05:00"
    assert "Nasdaq 100 +0.4% (at Thu Dec 24, 16:59)" in mm.since_the_close(v, MONDAY)[0]
    for m in (v["coins"]["BTC/USD"], v["coins"]["ETH/USD"], v["markets"]["QQQ"], v["chip"]):
        m["move_pct"] = None
    for nothing in (v, {}, {"ok": False}, {**OPEN, "last_close_at": None}):
        assert mm.since_the_close(nothing, MONDAY) == (None, ["the moves since the close"])


def test_reports(env):
    names, day, today, nxt = {"CLSK", "MARA"}, CALENDAR[date(2026, 12, 28)], date(2026, 12, 28), date(2026, 12, 29)
    assert mm.reports([], [], today, nxt, names) == ("None of the stocks followed report today.", [])
    soon = [{"symbol": "CLSK", "time": ""}]
    assert mm.reports(None, soon, today, nxt, names) == ("Next session, Tue Dec 29: CLSK.", ["the earnings calendar of Mon Dec 28"])     # unread is not "nobody"
    many = [{"symbol": f"L{i}", "time": "", "market_cap": 30e9 + i} for i in range(9)]
    assert mm.reports(many, [], today, nxt, names)[0].endswith("Large companies reporting: L8, L7, L6, L5.")
    assert "TINY" not in mm.reports(day, [], today, nxt, names)[0] and "NOCAP" not in mm.reports(day, [], today, nxt, names)[0]


def test_the_next_session_is_the_exchange_s_not_tomorrow(env):
    env["calendar"].update({date(2026, 12, 24): [], date(2026, 12, 25): None})
    assert "Next session, Mon Dec 28: MARA (after the close)." in mm.compose(datetime(2026, 12, 24, 8, 30, tzinfo=ET))[0]


def test_filings_since_the_close_only_and_only_what_an_alert_goes_for(env):
    env["companies"].update(
        CLSK={"symbol": "CLSK", "filings": [filing(1, CLOSE + timedelta(hours=1), items="8.01"), filing(2, CLOSE - timedelta(minutes=1))]},
        MARA={"symbol": "MARA", "filings": [filing(3, CLOSE + timedelta(hours=2), "MARA", items="8.01"), filing(4, CLOSE + timedelta(hours=3), "MARA", "424B5", "")]})
    lines = next(p for p in mm.compose(MONDAY)[0].split("\n\n") if p.startswith("Filed")).split("\n")
    assert lines[0] == "Filed with the SEC since Thu Dec 24, 13:00:" and [x[:11] for x in lines[1:]] == ["MARA 424B5,", "CLSK 8-K, T"]


def test_no_filing_is_said_only_of_the_stocks_that_were_read(env):
    c = {s: {"symbol": s, "filings": []} for s in ("CLSK", "MARA", "HUT")}
    assert mm.filed(c, list(c), ("CLSK",), CLOSE, [], MONDAY) == ("No filing worth an alert since Thu Dec 24, 13:00.", [])
    assert mm.filed(c, list(c), ("CLSK",), CLOSE, ["CLSK"], MONDAY) == ("No filing worth an alert by the other 2 since Thu Dec 24, 13:00.", ["the latest filings of CLSK"])
    assert mm.filed(c, list(c), ("CLSK",), CLOSE, list(c), MONDAY) == (None, ["the latest filings of CLSK, MARA and HUT"])
    c["CLSK"]["filings"] = [filing(n, CLOSE + timedelta(minutes=n)) for n in range(1, 9)]           # what is known of one that fell behind is told
    text, gaps = mm.filed(c, list(c), ("CLSK",), CLOSE, ["CLSK"], MONDAY)
    assert text.count("CLSK 8-K") == 5 and text.endswith("\nand 3 more") and gaps == ["the latest filings of CLSK"]


def test_filings_that_nobody_reads_are_left_out_not_missing(env, monkeypatch):
    env["companies"].clear()
    monkeypatch.setattr(settings, "event_alerts_enabled", False)
    text, missing = mm.compose(MONDAY)
    assert missing == [] and "SEC" not in text and "filing" not in text


@pytest.mark.parametrize("now,since", [(MONDAY, "Thu Dec 24, 13:00"), (MONDAY + timedelta(days=1), "Mon Dec 28, 16:00"),
                                       (datetime(2026, 12, 26, 12, 0, tzinfo=ET), "Thu Dec 24, 13:00"), (datetime(2026, 12, 28, 16, 0, tzinfo=ET), "16:00"),
                                       (datetime(2026, 12, 24, 12, 59, tzinfo=ET), "Wed Dec 23, 16:00")])
def test_without_the_open_s_page_filings_count_from_the_last_close_by_the_calendar(env, now, since):
    """Christmas on a Friday, and the day before it a half day: a filing of Thursday at 13:30 is one since the close."""
    env["open"] = {"ok": False}
    env["companies"]["CLSK"]["filings"] = [filing(1, datetime(2026, 12, 24, 13, 30, tzinfo=ET), form="424B5", items="")]
    text = mm.compose(now)[0]
    assert f"since {since}" in text and ("CLSK 424B5" in text) is (since == "Thu Dec 24, 13:00")


def test_a_watchlist_that_was_never_read_is_named_and_so_is_who_is_followed(env, monkeypatch):
    """Else "none of the stocks followed reports" would be said of a list nobody has seen."""
    monkeypatch.setattr(ev, "followed", lambda: {"stocks": ["CLSK", "MARA"], "others": [], "known": False})
    assert mm.compose(MONDAY)[1] == ["which stocks are on the watchlist"]

    def broken():
        raise RuntimeError("down")
    monkeypatch.setattr(ev, "followed", broken)
    env["feed"]["rows"] = [halt()]
    text, missing = mm.compose(MONDAY)
    assert missing == ["which stocks are on the watchlist"] and "Halted: CLSK since 08:00" in text and "No filing worth an alert since" in text        # CLSK at least


def test_halts(env):
    env["feed"]["rows"] = [halt(), halt("ZZZZ"), halt("MARA", resumes="2026-12-28T08:05:00-05:00"), halt("OTHR", at="2026-12-24T16:50:00-05:00"),
                           halt("OTHR", "LUDP", resumes="2026-12-28T09:45:00-05:00")]
    assert "\n\nHalted: CLSK since 08:00 (news from the company is on its way); OTHR since Thu Dec 24, 16:50 (news from the company is on its way); " \
           "OTHR since 08:00 (a volatility pause after a fast price move, usually five minutes), resuming at 09:45. " \
           "The estimates of the open do not take that into account.\n\n" in mm.compose(MONDAY)[0]
    env["feed"]["rows"] = [halt("OTHR")]                                        # nothing is estimated for this one
    assert mm.compose(MONDAY)[0].split("\n\n")[-2] == "Halted: OTHR since 08:00 (news from the company is on its way)."
    env["feed"]["rows"] = [halt()]
    env["open"]["phase"] = "session"                                            # no estimate is shown then
    assert "Halted: CLSK since 08:00 (news from the company is on its way).\n" in mm.compose(MONDAY.replace(hour=11))[0]


def test_what_a_cut_list_or_a_time_that_cannot_be_read_leaves_open(env):
    """"None is halted" is said only by a list that is whole and has a time for each stock followed."""
    env["feed"]["whole"] = False
    text, missing = mm.compose(MONDAY)
    assert missing == ["some of the trading halts"] and "halted" not in text and "Not known: some of the trading halts." in text
    env["feed"].update(whole=True, unread=["CLSK", "ZZZZ"])
    text, missing = mm.compose(MONDAY)
    assert missing == ["whether CLSK is still halted"] and "None of the stocks followed is halted" not in text
    env["feed"].update(rows=[halt("OTHR")], unread=["MARA", "CLSK", "MARA"], whole=False)
    text, missing = mm.compose(MONDAY)
    assert missing == ["whether CLSK and MARA are still halted", "some of the trading halts"] and "Halted: OTHR since 08:00" in text       # what is known is said
    env["feed"].update(rows=[], unread=["ZZZZ"], whole=True)                    # one that nobody follows
    text, missing = mm.compose(MONDAY)
    assert missing == [] and "None of the stocks followed is halted." in text


def test_a_halt_of_the_whole_market_is_said_whatever_stock_carries_it():
    noon, at, list_ = MONDAY.replace(hour=12, minute=0), "2026-12-28T10:15:00-05:00", {"ok": True, "unread": [], "whole": True}
    stop = halt("ZZZZ", "MWC1", at)
    assert mm.halted({**list_, "rows": [stop, halt()]}, {"CLSK"}, noon) == ("The whole market is halted after a 7% fall in the S&P 500, since 10:15.", [])
    soon = {**stop, "resumes_at": "2026-12-28T12:05:00-05:00"}
    assert mm.halted({**list_, "rows": [soon]}, set(), noon)[0].endswith(", since 10:15, resuming at 12:05.")
    for rows in ([halt("ZZZZ", "MWCQ", at), stop], [stop, halt("ZZZZ", "MWCQ", at)], [halt("ZZZZ", "MWC1", at, "2026-12-28T10:30:00-05:00")],
                 [halt("ZZZZ", "MWC1", "2026-12-24T10:15:00-05:00")]):                       # ending, over, or an earlier day's
        assert mm.halted({**list_, "rows": rows}, {"CLSK", "ZZZZ"}, noon) == ("None of the stocks followed is halted.", [])
    assert mm.halted({**list_, "rows": [halt("ZZZZ", "MWC0", "2026-12-24T10:15:00-05:00")]}, set(), noon)[0].startswith("The whole market is still halted")


def test_an_index_without_levels_or_averages_and_one_still_moving():
    card = {"ok": True, "symbol": "IWM", "name": "Russell 2000", "price": 268.07}
    pattern = {"above": [{"price": 684.33, "label": "Inverse Head And Shoulders (unconfirmed)"}, {"price": 690.0, "label": "x"}], "below": [{"price": 1.0}]}
    assert mm.index_line({**card, "levels": pattern}).endswith("Nearest levels: $1.00 below; $684.33 above, inverse head and shoulders (unconfirmed).")
    assert mm.the_indexes({"indexes": [card]}, None) == ("Russell 2000 (IWM) closed at $268.07.", [])
    assert "Nearest levels" not in mm.index_line({**card, "levels": pattern, "analysis": False})            # they are the averages alone then
    assert mm.index_line({**card, "day": "2026-12-28", "in_progress": True}) == "Russell 2000 (IWM) is at $268.07 so far on Mon Dec 28 (not a final close)."
    assert mm.the_indexes({}, None) == (None, ["the indexes"])


def test_small_numbers():
    assert mm._pct(-0.04) == "0.0%" and mm._pct(0.04) == "0.0%" and mm._pct(-0.06) == "-0.1%"
    assert mm._money(0.4321) == "$0.4321" and mm._money(5.1) == "$5.10"


# ---- where the parts come from

def test_each_part_is_read_from_its_own_page_s_source(monkeypatch):
    """The other tests put stand-ins in place of these four."""
    from src.api import routes
    from src.data import earnings_calendar
    from src.scanner import btc_open, overnight_picks
    asked = []
    monkeypatch.setattr(overnight_picks, "session_info", lambda today: asked.append(today) or "sessions")
    monkeypatch.setattr(btc_open, "view", lambda now=None: asked.append(now) or "open")
    monkeypatch.setattr(routes, "market_outlook", lambda: "outlook")
    monkeypatch.setattr(earnings_calendar, "nasdaq_day", lambda day: asked.append(day) or "calendar")
    day = MONDAY.date()
    assert (SESSIONS(day), OPEN_VIEW(MONDAY), OUTLOOK_READ(), CALENDAR_READ(day)) == ("sessions", "open", "outlook", "calendar")
    assert asked == [day, MONDAY, day]


def hang_no_more(let_go):
    let_go.set()
    for t in [t for left in mm._left.values() for some in left.values() for t in some]:
        t.join(5)


def test_one_lost_answer_does_not_cost_a_part_for_the_morning(env, monkeypatch):
    let_go, asked = threading.Event(), []

    def silent_once():
        asked.append(1)
        if len(asked) == 1:
            let_go.wait(20)
        return OUTLOOK
    monkeypatch.setattr(mm, "PART_SECONDS", 0.05)
    monkeypatch.setattr(mm, "_outlook", silent_once)
    try:
        assert mm.tick(MONDAY) is None                                          # it waits for the indexes
        assert "Not known" not in mm.tick(MONDAY + timedelta(minutes=1))
    finally:
        hang_no_more(let_go)


def test_a_calendar_that_hangs_does_not_cost_the_message(env, monkeypatch):
    let_go, sessions = threading.Event(), mm._sessions
    first = {"hangs": True}

    def silent(day):
        if first.pop("hangs", False):
            assert let_go.wait(5)               # whoever waits for it gets no answer
        return sessions(day)
    monkeypatch.setattr(mm, "PART_SECONDS", 0.05)
    monkeypatch.setattr(mm, "_sessions", silent)
    try:
        assert mm.tick(MONDAY) == env["sent"][0]
        first["hangs"] = True
        assert mm._trading(date(2026, 12, 26)) is False                         # a Saturday is no session, whatever does not answer
        assert mm._trading(MONDAY.date()) is True and mm._trading(date(2026, 12, 27)) is False          # not asked a third time
    finally:
        hang_no_more(let_go)


def test_a_source_that_does_not_answer_costs_its_lines_and_is_asked_twice_at_most(env, monkeypatch):
    let_go, asked = threading.Event(), []

    def silent():
        asked.append(1)
        let_go.wait(20)
        return OUTLOOK
    monkeypatch.setattr(mm, "PART_SECONDS", 0.05)
    monkeypatch.setattr(mm, "_outlook", silent)
    began = time.perf_counter()
    try:
        for _ in range(4):
            assert mm.compose(MONDAY)[1] == ["the indexes"]
        assert asked == [1, 1]
        assert mm.preview(MONDAY)["missing"] == ["the indexes"]         # the page's own reading is another matter
        assert asked == [1, 1, 1] and time.perf_counter() - began < 4
    finally:
        hang_no_more(let_go)
    monkeypatch.setattr(mm, "PART_SECONDS", 20)
    assert mm.compose(MONDAY)[1] == []


# ---- when it goes

def test_it_goes_once_a_day(env, monkeypatch):
    assert mm.tick(MONDAY) == env["sent"][0]
    assert mm.tick(MONDAY + timedelta(minutes=1)) is None
    monkeypatch.setattr(mm, "_mem", mm._start())                                # a restart
    assert mm.tick(MONDAY + timedelta(minutes=2)) is None and len(env["sent"]) == 1
    env["outlook"]["indexes"].clear()
    env["outlook"]["indexes"].append({"symbol": "SPY", "name": "S&P 500", "ok": True, "price": 1.0})
    assert mm.tick(MONDAY + timedelta(days=1)) is not None
    assert env["redis"].data == {mm.SENT_KEY: "2026-12-29"} and env["redis"].ex == {mm.SENT_KEY: 4 * 86400}


@pytest.mark.parametrize("when,goes", [
    ("08:29:59", False), ("08:30:00", True), ("09:24:59", True), ("09:25:00", False), ("12:00:00", False), ("20:30:00", False)])
def test_the_hour(env, when, goes):
    at = datetime.fromisoformat(f"2026-12-28T{when}-05:00")
    assert bool(mm.tick(at.astimezone(timezone.utc))) is goes and (goes or env["composed"] == 0)            # whatever zone it is given in


@pytest.mark.parametrize("day,goes", [("2026-12-25", False), ("2026-12-26", False), ("2026-12-27", False), ("2026-07-06", True)])
def test_the_day(env, day, goes):
    env["calendar"].update({date.fromisoformat(day) + timedelta(days=n): [] for n in range(5)})             # nothing else would hold it back
    at = datetime.fromisoformat(f"{day}T08:30:00").replace(tzinfo=ET)
    assert mm.compose(at)[1] == []
    env["composed"] = 0
    assert bool(mm.tick(at)) is goes and bool(env["composed"]) is goes


@pytest.mark.parametrize("set_to,first,last", [("07:15", "07:15", "08:09"), ("09:00", "09:00", "09:29"), (" 8:05 ", "08:05", "08:59"),
                                               ("09:25", "09:25", "09:29"), ("09:26", "08:30", "09:24"),
                                               ("8.30", "08:30", "09:24"), ("early", "08:30", "09:24"), ("10:00", "08:30", "09:24"),
                                               ("09:30", "08:30", "09:24"), ("03:59", "08:30", "09:24"), ("04:00", "04:00", "04:54")])
def test_another_time_can_be_set_never_after_the_open_and_a_wrong_one_is_half_past_eight(env, monkeypatch, mse_logs, set_to, first, last):
    monkeypatch.setattr(settings, "morning_message_et", set_to)
    goes = []
    for minute in range(3 * 60, 11 * 60):
        at = MONDAY.replace(hour=minute // 60, minute=minute % 60)
        monkeypatch.setattr(mm, "_mem", mm._start())
        env["redis"].data.clear()
        if mm._window(at)[0] <= at < mm._window(at)[1]:
            goes.append(f"{at:%H:%M}")
    assert (goes[0], goes[-1]) == (first, last)
    assert mm.preview(MONDAY)["at"] == first                                    # the page says when it goes, not what was typed
    assert len([m for m in mse_logs.messages if "using 08:30" in m]) == (first == "08:30")          # warned about once


def test_the_wait_counts_from_the_first_try_not_from_the_hour(env):
    env["outlook"] = RuntimeError("busy")
    late = MONDAY.replace(minute=50)                                            # the server came up at 08:50
    assert mm.tick(late) is None and mm.tick(late + timedelta(minutes=11)) is None
    env["outlook"] = copy.deepcopy(OUTLOOK)
    assert "Not known" not in mm.tick(late + timedelta(minutes=11, seconds=30))


def test_near_the_end_it_goes_with_what_there_is(env):
    env["outlook"] = RuntimeError("down")
    assert mm.tick(MONDAY.replace(hour=9, minute=15)) is None and mm.tick(MONDAY.replace(hour=9, minute=21, second=59)) is None
    assert "Not known: the indexes." in mm.tick(MONDAY.replace(hour=9, minute=22))


def test_the_wait_starts_anew_the_next_day(env):
    env["outlook"] = RuntimeError("busy")
    assert mm.tick(MONDAY - timedelta(days=4)) is None and mm.tick(MONDAY) is None and mm.tick(MONDAY + timedelta(minutes=12)) is not None


def test_one_that_took_too_long_is_not_sent_after_the_open(env, monkeypatch):
    monkeypatch.setattr(settings, "morning_message_et", "09:00")

    def slow(now):
        env["clock"]["t"] += 90
        return env["open"]
    monkeypatch.setattr(mm, "_open_view", slow)
    assert mm.tick(MONDAY.replace(hour=9, minute=28, second=30)) is None and env["tries"] == 0
    assert mm.tick(MONDAY.replace(hour=9, minute=28, second=29)) is not None


@pytest.mark.parametrize("set_to", ["08:30", "09:10", "09:15", "09:18", "09:20", "09:22", "09:25"])
@pytest.mark.parametrize("slow", [0, 60, 120, 240])
def test_a_silent_source_does_not_cost_the_message_whatever_its_time(env, monkeypatch, set_to, slow):
    """Every try lasts as long as the sources that do not answer are waited for. It goes before the open, without them."""
    monkeypatch.setattr(settings, "morning_message_et", set_to)

    def silent(now):
        env["clock"]["t"] += slow
        raise TimeoutError("no answer")
    monkeypatch.setattr(mm, "_open_view", silent)
    start = at = datetime.fromisoformat(f"2026-12-28T{set_to}:00-05:00")
    while at.time() < dtime(9, 30):
        before = env["clock"]["t"]
        sent, took = mm.tick(at), env["clock"]["t"] - before
        if sent:
            break
        env["clock"]["t"] += max(0, 60 - took)                                  # the next minute the thread is free
        at += timedelta(seconds=max(60, took))
    ended = at + timedelta(seconds=took)
    assert sent and "Not known: the moves since the close" in sent and ended.time() < dtime(9, 30)
    assert ended - start >= min(mm.PATIENCE, timedelta(minutes=9 * 60 + 27 - start.hour * 60 - start.minute) - timedelta(seconds=2 * slow))       # it was waited for


def test_time_spent_before_it_is_put_together_counts_too(env, monkeypatch):
    """The calendar, Redis and the switch are asked first, and each can be slow."""
    monkeypatch.setattr(settings, "morning_message_et", "09:00")

    def slow(day):
        env["clock"]["t"] += 60
        return True
    monkeypatch.setattr(mm, "_trading", slow)
    assert mm.tick(MONDAY.replace(hour=9, minute=29)) is None and env["tries"] == 0
    assert mm.tick(MONDAY.replace(hour=9, minute=28, second=59)) is not None


def test_nothing_goes_while_it_was_never_known_whether_it_went(env):
    env["redis"].down = True
    assert mm.tick(MONDAY) is None and env["composed"] == 0
    env["redis"].down = False
    assert mm.tick(MONDAY + timedelta(seconds=10)) is None                      # asked again after half a minute
    env["clock"]["t"] += 30
    assert mm.tick(MONDAY + timedelta(minutes=1)) is not None


def test_a_server_that_knew_it_had_not_gone_sends_it_though_redis_is_down(env):
    env["redis"].data[mm.SENT_KEY] = "2026-12-24"
    assert mm._sent_on() == "2026-12-24"
    env["redis"].down = True
    assert mm.tick(MONDAY) is not None


def test_one_that_another_copy_of_the_app_sent_meanwhile_is_not_sent_again(env):
    env["redis"].data[mm.SENT_KEY] = "2026-12-24"
    mm._sent_on()
    env["redis"].data[mm.SENT_KEY] = "2026-12-28"
    assert mm.tick(MONDAY) is None and env["tries"] == 0 and mm._sent_on() == "2026-12-28"


def test_a_slow_read_does_not_put_an_older_day_over_today_s(env):
    env["redis"].data[mm.SENT_KEY] = "2026-12-24"
    env["redis"].meanwhile = lambda: mm._mark("2026-12-28")                     # it goes while a page's read is under way
    assert mm._sent_on() == "2026-12-28" and mm.tick(MONDAY) is None


@pytest.mark.parametrize("why", ["auto alerts are off", "the auto-alert switch could not be read", "no Telegram bot is set up"])
def test_what_holds_it_back_leaves_the_day_unmarked(env, why):
    env["held_back"] = why
    assert mm.tick(MONDAY) is None and env["composed"] == 0 and env["redis"].data == {}
    assert mm.preview(MONDAY)["held_back"] == why and mm.preview(MONDAY)["last_sent"] is None
    env["held_back"] = None                                                     # put right at 08:45
    env["feed"] = {"ok": False, "rows": [], "unread": [], "whole": False}
    assert mm.tick(MONDAY.replace(minute=45)) is None and mm.tick(MONDAY.replace(minute=56)) is None        # the wait counts from now
    assert mm.tick(MONDAY.replace(minute=57)) == env["sent"][0]


def test_what_holds_it_back(monkeypatch):
    """With the real alert switch and the real check for a bot."""
    switch, bot = {"on": False}, {"there": False}

    def config(strict=False):
        assert strict                                                           # else a failed read passes for "off"
        if switch["on"] is None:
            raise dispatcher.ConfigUnavailable("down")
        return dispatcher.NotificationConfig(auto_alerts_enabled=switch["on"])
    monkeypatch.setattr(dispatcher, "load_config", config)
    monkeypatch.setattr(telegram, "configured", lambda: bot["there"])
    assert HELD_BACK() == "auto alerts are off"
    switch["on"] = None
    assert HELD_BACK() == "the auto-alert switch could not be read"
    switch["on"] = True
    assert HELD_BACK() == "no Telegram bot is set up"
    bot["there"] = True
    assert HELD_BACK() is None


def test_the_day_is_marked_only_once_telegram_took_it(env):
    env["takes"] = False
    assert mm.tick(MONDAY) is None and env["redis"].data == {} and mm.preview(MONDAY)["last_sent"] is None
    env["takes"] = True
    env["clock"]["t"] += 179
    assert mm.tick(MONDAY + timedelta(minutes=2)) is None and env["tries"] == 1                     # not asked every minute
    env["clock"]["t"] += 1
    sent = mm.tick(MONDAY + timedelta(minutes=3))
    assert sent.startswith("Morning message, Mon Dec 28, 08:33 ET") and env["sent"] == [sent]       # made anew, not the old one
    assert env["redis"].data == {mm.SENT_KEY: "2026-12-28"}


def test_one_telegram_took_without_saying_so_does_not_come_every_few_minutes(env):
    """Its answer lost all morning: each try may have been a message. Six at most, and as many again the next day."""
    env["takes"], tried = False, []
    for day in (0, 1):
        for minute in range(60):
            before = env["tries"]
            mm.tick(MONDAY + timedelta(days=day, minutes=minute))
            env["clock"]["t"] += 60
            if env["tries"] > before:
                tried.append((day, minute))
        env["clock"]["t"] += 23 * 3600
    assert tried == [(day, minute) for day in (0, 1) for minute in (0, 3, 9, 21, 33, 45)]


def test_it_is_sent_straight_to_telegram(monkeypatch):
    """Not through the alerts' queue, which drops a message after half an hour."""
    got = []
    monkeypatch.setattr(telegram, "send_text", lambda body: got.append(body) or len(got) > 1)
    assert SEND("x") is False and SEND("x") is True and got == ["x", "x"] and dispatcher.telegram_pending() == 0


def test_a_save_that_fails_does_not_send_it_twice_and_is_made_again(env, monkeypatch):
    mm._sent_on()
    env["redis"].down = True
    assert mm.tick(MONDAY) is not None and mm.tick(MONDAY + timedelta(minutes=1)) is None
    env["redis"].down = False
    for minute in (2, 3, 4):
        mm.tick(MONDAY + timedelta(minutes=minute))
    assert env["redis"].writes == 1                                             # once it was saved, no more
    monkeypatch.setattr(mm, "_mem", mm._start())                                # a restart after that
    assert mm.tick(MONDAY + timedelta(minutes=3)) is None and len(env["sent"]) == 1


def test_switched_off_and_two_at_once(env, monkeypatch):
    mm._lock.acquire()
    assert mm.tick(MONDAY) is None
    mm._lock.release()
    monkeypatch.setattr(settings, "morning_message_enabled", False)
    assert mm.tick(MONDAY) is None and env["composed"] == 0
    monkeypatch.setattr(settings, "morning_message_enabled", True)
    assert mm.tick(MONDAY) is not None and not mm._lock.locked()


def test_it_never_raises(env, monkeypatch):
    def broken(d):
        raise RuntimeError("calendar")
    monkeypatch.setattr(mm, "_sessions", broken)
    assert mm.tick(MONDAY) is None and not mm._lock.locked()
    monkeypatch.setattr(mm, "_window", broken)
    assert mm.minute(MONDAY) is None


# ---- its own thread

def started():
    return [t for t in threading.enumerate() if t.name == "morning-message"]


def test_a_source_that_hangs_does_not_hold_up_the_alerts_thread(env, monkeypatch):
    let_go, asked = threading.Event(), threading.Event()

    def silent(now):
        asked.set()
        let_go.wait(20)
        return env["open"]
    monkeypatch.setattr(mm, "_open_view", silent)
    try:
        mm.minute(MONDAY)                                       # comes back though nothing has answered
        assert asked.wait(5) and len(started()) == 1 and env["sent"] == []
        mm.minute(MONDAY + timedelta(minutes=1))                # and starts no second one beside it
        assert len(started()) == 1
    finally:
        let_go.set()
        for t in started():
            t.join(5)
    assert len(env["sent"]) == 1


def test_the_thread_is_started_only_when_there_is_something_to_do(env, monkeypatch):
    runs = []
    monkeypatch.setattr(mm, "tick", runs.append)

    def ran(now):
        runs.clear()
        mm.minute(now)
        for t in started():
            t.join(5)
        return runs == [now]
    assert ran(MONDAY) and ran(MONDAY.replace(hour=9, minute=24)) and not ran(MONDAY - timedelta(minutes=1)) and not ran(MONDAY.replace(hour=9, minute=25))
    mm._mem["sent"] = "2026-12-28"
    assert not ran(MONDAY)
    mm._mem["unsaved"] = "2026-12-28"
    assert ran(MONDAY.replace(hour=11))                         # that it went is still to be saved
    monkeypatch.setattr(settings, "morning_message_enabled", False)
    assert not ran(MONDAY)


def test_the_alerts_thread_gives_it_its_minute_even_when_event_alerts_are_off(monkeypatch):
    calls = []
    monkeypatch.setattr(mm, "minute", lambda now=None: calls.append("morning"))
    monkeypatch.setattr(ev, "turn", lambda now=None: calls.append("events") or [])

    class Stop:
        left = 2

        def wait(self, seconds):
            calls.append(seconds)
            self.left -= 1
            return False

        def is_set(self):
            return self.left <= 0
    monkeypatch.setattr(settings, "event_alerts_enabled", False)
    ev.run(Stop())
    assert calls == [ev.START_DELAY, "morning", 60]             # before the minute's wait, not after it


# ---- the page's preview

def test_the_preview_sends_nothing_and_is_kept_a_few_minutes(env, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.api import routes
    app = FastAPI()
    app.include_router(routes.router)
    client = TestClient(app)
    env["feed"] = {"ok": False, "rows": [], "unread": [], "whole": False}
    got = client.get("/morning-message").json()
    assert got["ok"] and got["text"].startswith("Morning message, ") and "the trading halts" in got["missing"]
    assert (got["at"], got["wait_minutes"], got["last_sent"], got["last_sent_known"], got["held_back"], got["enabled"]) == ("08:30", 12, None, True, None, True)
    client.get("/morning-message")
    assert env["composed"] == 1 and env["tries"] == 0 and env["redis"].data == {}
    env["clock"]["t"] += 299
    client.get("/morning-message")
    assert env["composed"] == 1
    env["clock"]["t"] += 1
    env["redis"].data[mm.SENT_KEY] = "2026-12-28"
    monkeypatch.setitem(mm._mem, "sent", None)
    assert client.get("/morning-message").json()["last_sent"] == "2026-12-28" and env["composed"] == 2


def test_the_preview_says_when_it_is_not_known_whether_one_went(env):
    env["redis"].down = True
    got = mm.preview(MONDAY)
    assert (got["last_sent"], got["last_sent_known"]) == (None, False)


def test_nobody_waits_for_another_s_preview(env):
    mm._preview_lock.acquire()                                  # one is being put together
    began = time.perf_counter()
    first = mm.preview(MONDAY)
    assert first["ok"] is False and "text" not in first and "being put together" in first["note"] and first["at"] == "08:30"
    assert time.perf_counter() - began < 1
    mm._preview_lock.release()
    text = mm.preview(MONDAY)["text"]
    mm._preview_lock.acquire()
    env["clock"]["t"] += 899                                    # the last one stands in for a while
    assert mm.preview(MONDAY)["text"] == text and env["composed"] == 1
    env["clock"]["t"] += 1
    assert mm.preview(MONDAY)["ok"] is False
    mm._preview_lock.release()
    assert mm.preview(MONDAY)["ok"] and env["composed"] == 2 and not mm._preview_lock.locked()


@pytest.mark.parametrize("view", [{"ok": True, "phase": "session", "last_close_at": "2026-12-24T13:00-05:00", "stocks": [{"symbol": "CLSK"}], "coins": {}},
                                  {"ok": False}, RuntimeError("down")])
def test_during_the_session_nothing_is_called_a_close_or_missing_that_is_not(env, view):
    env["open"] = view
    env["outlook"]["indexes"] = [{**c, "day": "2026-12-28", "in_progress": True} for c in env["outlook"]["indexes"]]
    text, missing = mm.compose(MONDAY.replace(hour=11, minute=0))
    assert missing == [] and "closed at" not in text and "S&P 500 (SPY) is at $740.23 so far on Mon Dec 28 (not a final close), above" in text
    assert text.split("\n\n")[1] == "The moves since the close and the estimates of the open are left out: the session has begun."


@pytest.mark.parametrize("now", [MONDAY, MONDAY.replace(hour=16, minute=0), datetime(2026, 12, 26, 11, 0, tzinfo=ET)])
def test_outside_the_session_the_estimates_are_missing_when_they_cannot_be_read(env, now):
    env["open"] = {"ok": False}
    assert mm.compose(now)[1][:3] == ["the moves since the close", "CLSK's open", "the other coin stocks' opens"]


def test_a_part_gets_a_minute():
    """A part can make several requests, and a page of the server's can take half a minute when nothing is kept."""
    assert mm.PART_SECONDS == 60


def test_the_settings_are_declared():
    from config.settings import Settings
    assert Settings.model_fields["morning_message_enabled"].default is True
    assert Settings.model_fields["morning_message_et"].default == "08:30"
