"""GET /sectors averages every member of a sector, not only the stocks that
came through the momentum scan (src/api/routes.sector_performance).

The scan keeps the strong ones (a score of 20 or more, the top 100), so the
averages left the weak stocks out: with half of each sector up 1% today and
half down 2%, sectors showed +0.3% to +1.0% where the average is -0.5%. On
a red day a sector showed green. No network.
"""

import numpy as np
import pandas as pd
import pytest

from src.api import routes


def bars(today_pct: float, drift: float = 0.0, n: int = 200, last_price: float = 100.0,
         end: str = "2026-12-23") -> pd.DataFrame:
    """Daily bars ending on `end` in a day of `today_pct`, after a steady `drift` a day."""
    idx = pd.bdate_range(end=end, periods=n, tz="UTC") + pd.Timedelta(hours=5)     # stamped as Alpaca stamps them
    closes = [last_price / (1 + today_pct / 100)]
    for _ in range(n - 2):
        closes.append(closes[-1] / (1 + drift))
    closes = list(reversed(closes)) + [last_price]
    c = np.array(closes)
    return pd.DataFrame({"open": c, "high": c * 1.01, "low": c * 0.99, "close": c, "volume": 2_000_000}, index=idx)


@pytest.fixture
def api(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    world = {"bars": {}, "calls": 0, "spy": bars(0.1, 0.0005)}

    def multi(symbols, days=200, **kw):
        world["calls"] += 1
        world["asked"] = list(symbols)
        return {s: world["bars"][s] for s in symbols if s in world["bars"]}

    monkeypatch.setattr(routes.client, "get_multi_bars", multi)
    monkeypatch.setattr(routes.client, "get_bars", lambda symbol, days=200, **kw: world["spy"])
    monkeypatch.setattr(routes, "_scan_cache", {})
    monkeypatch.setattr(routes, "SECTOR_MAP", {"Tech": ["AAA", "BBB", "CCC", "DDD"], "Energy": ["EEE", "FFF"],
                                               "Empty": ["ZZZ"]})
    app = FastAPI()
    app.include_router(routes.router)
    return TestClient(app), world


def by_sector(rows):
    return {r["sector"]: r for r in rows}


class TestEveryMemberCounts:
    def test_the_reviewed_case_a_red_sector_is_red(self, api):
        """Half up 1%, half down 2%, the losers in a downtrend the scan drops."""
        client, world = api
        world["bars"] = {"AAA": bars(1.0, 0.003), "BBB": bars(1.0, 0.003),
                         "CCC": bars(-2.0, -0.003), "DDD": bars(-2.0, -0.003),
                         "EEE": bars(1.0, 0.003), "FFF": bars(-2.0, -0.003)}
        got = by_sector(client.get("/sectors").json())
        assert got["Tech"]["avg_change_pct"] == -0.5 and got["Tech"]["count"] == 4 and got["Tech"]["of"] == 4
        assert got["Energy"]["avg_change_pct"] == -0.5 and got["Energy"]["count"] == 2

    def test_the_weak_stocks_the_scan_drops_are_in_the_average(self, api):
        """The control: the scan itself keeps only the two strong ones."""
        client, world = api
        world["bars"] = {"AAA": bars(1.0, 0.003), "BBB": bars(1.0, 0.003),
                         "CCC": bars(-2.0, -0.003), "DDD": bars(-2.0, -0.003)}
        from src.scanner.momentum import compute_momentum_score
        scores = {s: compute_momentum_score(df, world["spy"]) for s, df in world["bars"].items()}
        assert scores["CCC"] < 20 and scores["DDD"] < 20 <= scores["AAA"]      # the old average was of AAA and BBB: +1.0
        tech = by_sector(client.get("/sectors").json())["Tech"]
        assert tech["avg_change_pct"] == -0.5
        assert tech["avg_score"] == round(sum(scores.values()) / 4, 1)

    def test_a_cheap_or_thinly_traded_stock_counts_too(self, api):
        """The scan's price and volume floors ($5, 500,000 shares) do not apply to an average."""
        client, world = api
        cheap = bars(-4.0, -0.001, last_price=3.0)
        cheap["volume"] = 10_000
        world["bars"] = {"AAA": bars(2.0, 0.001), "BBB": cheap}
        tech = by_sector(client.get("/sectors").json())["Tech"]
        assert tech["count"] == 2 and tech["avg_change_pct"] == -1.0

    def test_the_leader_is_the_biggest_gainer_and_sectors_are_sorted(self, api):
        client, world = api
        world["bars"] = {"AAA": bars(0.5), "BBB": bars(3.0), "CCC": bars(-1.0), "EEE": bars(4.0), "FFF": bars(2.0)}
        rows = client.get("/sectors").json()
        assert [r["sector"] for r in rows] == ["Energy", "Tech"]            # best first, not the map's order
        assert by_sector(rows)["Tech"]["top_stock"] == "BBB" and by_sector(rows)["Energy"]["top_stock"] == "EEE"

    def test_strength_against_spy_is_averaged_over_the_members_that_have_one(self, api):
        client, world = api
        world["spy"] = bars(0.0, 0.0)                                           # SPY flat: RS is the stock's own 3-month move
        world["bars"] = {"AAA": bars(0.0, 0.0), "BBB": bars(0.0, 0.0), "CCC": bars(1.0, 0.0, n=30)}   # CCC too new for an RS
        tech = by_sector(client.get("/sectors").json())["Tech"]
        assert tech["count"] == 3 and tech["avg_rs"] == 1.0                     # CCC's missing RS is not counted as 0


class TestMissingData:
    def test_a_member_without_bars_is_left_out_and_the_answer_says_how_many_counted(self, api):
        client, world = api
        world["bars"] = {"AAA": bars(1.0), "BBB": bars(3.0)}
        tech = by_sector(client.get("/sectors").json())["Tech"]
        assert tech["count"] == 2 and tech["of"] == 4 and tech["avg_change_pct"] == 2.0

    def test_a_sector_with_no_data_at_all_is_not_listed(self, api):
        client, world = api
        world["bars"] = {"AAA": bars(1.0)}
        assert [r["sector"] for r in client.get("/sectors").json()] == ["Tech"]

    @pytest.mark.parametrize("frame", [pd.DataFrame(), bars(1.0, n=2).iloc[:1], None])
    def test_a_stock_with_fewer_than_two_closes_is_left_out(self, api, frame):
        client, world = api
        world["bars"] = {"AAA": bars(1.0)}
        if frame is not None:
            world["bars"]["BBB"] = frame
        assert by_sector(client.get("/sectors").json())["Tech"]["count"] == 1

    def test_a_bad_close_does_not_break_the_page(self, api):
        client, world = api
        nan = bars(1.0)
        nan.iloc[-1, nan.columns.get_loc("close")] = float("nan")
        zero = bars(1.0)
        zero.iloc[-2, zero.columns.get_loc("close")] = 0.0
        world["bars"] = {"AAA": bars(2.0), "BBB": nan, "CCC": zero}
        tech = by_sector(client.get("/sectors").json())["Tech"]
        assert tech["count"] == 1 and tech["avg_change_pct"] == 2.0

    def test_no_data_anywhere_is_an_empty_list(self, api):
        client, _ = api
        assert client.get("/sectors").json() == []

    def test_without_spy_the_change_is_still_shown_and_the_answer_is_not_kept(self, api):
        """Every strength and score reads 0 then, which looks neutral, not
        missing: the next request must ask again."""
        client, world = api
        world["spy"] = pd.DataFrame()
        world["bars"] = {"AAA": bars(1.0), "BBB": bars(3.0)}
        tech = by_sector(client.get("/sectors").json())["Tech"]
        assert tech["avg_change_pct"] == 2.0 and tech["avg_rs"] == 0.0 and tech["avg_score"] == 0.0
        world["spy"] = bars(0.1, 0.0005)                                         # SPY is back
        tech = by_sector(client.get("/sectors").json())["Tech"]
        assert world["calls"] == 2 and tech["avg_rs"] != 0.0
        client.get("/sectors")
        assert world["calls"] == 2                                               # now it is kept


class TestOneSessionForEveryMember:
    """Every member is measured on the day most members' bars end on."""

    def test_the_reviewed_case_a_stale_gain_does_not_turn_a_red_sector_green(self, api):
        """Every live member down 1% today; one member's bars ended 30
        sessions ago on a +40% day. The sector showed +1.93% with that stock
        as its leader."""
        client, world = api
        world["bars"] = {"AAA": bars(-1.0), "BBB": bars(-1.0), "CCC": bars(-1.0),
                         "DDD": bars(40.0, end="2026-11-10")}
        tech = by_sector(client.get("/sectors").json())["Tech"]
        assert tech["avg_change_pct"] == -1.0 and tech["count"] == 3 and tech["of"] == 4
        assert tech["top_stock"] != "DDD"

    def test_a_member_one_session_behind_is_left_out(self, api):
        """Halted today: it has no change today to average."""
        client, world = api
        world["bars"] = {"AAA": bars(2.0), "CCC": bars(4.0), "BBB": bars(-9.0, end="2026-12-22")}
        tech = by_sector(client.get("/sectors").json())["Tech"]
        assert tech["count"] == 2 and tech["avg_change_pct"] == 3.0

    def test_spy_being_a_session_ahead_does_not_empty_the_page(self, api):
        """SPY is fetched and cached on its own. In the morning it can have
        today's bar while the members' cached bars still end yesterday: the
        page was empty until the members were fetched again."""
        client, world = api
        world["spy"] = bars(0.1, 0.0005, end="2026-12-23")
        world["bars"] = {"AAA": bars(2.0, 0.001, end="2026-12-22"), "BBB": bars(4.0, 0.001, end="2026-12-22"),
                         "CCC": bars(40.0, end="2026-11-10")}
        tech = by_sector(client.get("/sectors").json())["Tech"]
        assert tech["count"] == 2 and tech["avg_change_pct"] == 3.0
        assert tech["avg_rs"] != 0.0                                # strength on the days both have

    def test_spy_being_a_session_behind_still_gives_a_strength(self, api):
        client, world = api
        world["spy"] = bars(0.1, 0.0005, end="2026-12-22")
        world["bars"] = {"AAA": bars(2.0, 0.001), "BBB": bars(4.0, 0.001), "CCC": bars(40.0, end="2026-11-10")}
        tech = by_sector(client.get("/sectors").json())["Tech"]
        assert tech["count"] == 2 and tech["avg_change_pct"] == 3.0 and tech["avg_rs"] != 0.0

    @pytest.mark.parametrize("spy_end, spy_bars", [("2026-12-23", 201), ("2026-12-21", 199)])
    def test_the_score_compares_the_stock_with_spy_on_the_days_both_have(self, api, spy_end, spy_bars):
        """The score compares the stock with SPY over one, three and six
        months. With SPY a session ahead (or behind) those parts all read 0:
        a sector's score fell from 32 to 22 until the bars were fetched again."""
        from src.scanner.momentum import compute_momentum_score
        client, world = api
        members = {"AAA": bars(1.0, 0.002, end="2026-12-22"), "BBB": bars(2.0, 0.003, end="2026-12-22")}
        spy = bars(0.1, 0.0005, n=spy_bars, end=spy_end)
        world["bars"], world["spy"] = members, spy

        def mean_score(cut: bool) -> float:
            scores = []
            for df in members.values():
                own, s = (df[df.index.isin(spy.index)], spy[spy.index.isin(df.index)]) if cut else (df, spy)
                scores.append(compute_momentum_score(own, s))
            return round(sum(scores) / len(scores), 1)

        on_shared_days, as_fetched = mean_score(True), mean_score(False)
        assert on_shared_days >= as_fetched + 10                                 # as fetched, the strength parts are lost
        tech = by_sector(client.get("/sectors").json())["Tech"]
        assert tech["avg_score"] == on_shared_days and tech["avg_rs"] > 1.0

    def test_an_answer_made_with_too_little_of_spy_is_not_kept(self, api):
        client, world = api
        world["spy"] = bars(0.1, 0.0005, n=50)
        world["bars"] = {"AAA": bars(2.0, 0.001)}
        client.get("/sectors")
        client.get("/sectors")
        assert world["calls"] == 2

    def test_when_a_few_members_already_have_todays_bar_everyone_is_measured_on_yesterday(self, api):
        """The first bars of a session arrive stock by stock. With the newest
        day as the session, one early member was the whole sector."""
        client, world = api
        early = bars(5.0)                                            # has today's bar: +5% today, flat yesterday
        world["bars"] = {"AAA": early, "BBB": bars(2.0, end="2026-12-22"), "CCC": bars(2.0, end="2026-12-22"),
                         "DDD": bars(2.0, end="2026-12-22"), "EEE": bars(1.0, end="2026-12-22"),
                         "FFF": bars(3.0, end="2026-12-22")}
        got = by_sector(client.get("/sectors").json())
        assert got["Tech"]["count"] == 4 and got["Tech"]["avg_change_pct"] == 1.5      # AAA counts with its flat yesterday
        assert got["Energy"]["count"] == 2 and got["Energy"]["avg_change_pct"] == 2.0

    def test_one_bar_dated_after_everyone_elses_does_not_become_the_session(self, api):
        client, world = api
        world["bars"] = {"AAA": bars(2.0), "BBB": bars(4.0), "CCC": bars(9.0, end="2026-12-24"),
                         "EEE": bars(1.0), "FFF": bars(3.0)}
        got = by_sector(client.get("/sectors").json())
        assert got["Energy"]["count"] == 2 and got["Tech"]["count"] == 3
        assert got["Tech"]["avg_change_pct"] == 2.0                  # CCC measured on the 23rd (flat), not its +9%

    def test_on_an_even_split_the_newer_session_wins(self, api):
        client, world = api
        # the older day comes first in the map, so "first seen" would pick it
        world["bars"] = {"AAA": bars(-7.0, end="2026-12-22"), "BBB": bars(-7.0, end="2026-12-22"),
                         "CCC": bars(2.0), "DDD": bars(4.0)}
        tech = by_sector(client.get("/sectors").json())["Tech"]
        assert tech["count"] == 2 and tech["avg_change_pct"] == 3.0

    def test_without_spy_it_works_the_same(self, api):
        client, world = api
        world["spy"] = pd.DataFrame()
        world["bars"] = {"AAA": bars(2.0), "CCC": bars(4.0), "BBB": bars(40.0, end="2026-11-10")}
        tech = by_sector(client.get("/sectors").json())["Tech"]
        assert tech["count"] == 2 and tech["avg_change_pct"] == 3.0

    def test_on_a_weekend_the_last_session_counts_for_everyone(self, api):
        client, world = api
        world["spy"] = bars(0.1, 0.0005, end="2026-12-18")
        world["bars"] = {"AAA": bars(2.0, end="2026-12-18"), "BBB": bars(4.0, end="2026-12-18")}
        assert by_sector(client.get("/sectors").json())["Tech"]["avg_change_pct"] == 3.0

    def test_an_empty_answer_is_not_kept(self, api):
        """A failed fetch: the next request must ask again, not show "no data" for two minutes."""
        client, world = api
        assert client.get("/sectors").json() == []
        world["bars"] = {"AAA": bars(2.0)}
        assert by_sector(client.get("/sectors").json())["Tech"]["count"] == 1 and world["calls"] == 2


class TestTheRealMap:
    def test_renamed_and_delisted_names_are_brought_up_to_date(self):
        """Not in Alpaca's asset list of 2026-11-30: SQ (now XYZ), MMC (now MRSH), HES (bought by Chevron)."""
        every = [s for symbols in routes.SECTOR_MAP.values() for s in symbols]
        assert not {"SQ", "MMC", "HES"} & set(every)
        assert "XYZ" in routes.SECTOR_MAP["Fintech"] and "MRSH" in routes.SECTOR_MAP["Financials"]

    def test_no_stock_is_in_two_sectors(self):
        every = [s for symbols in routes.SECTOR_MAP.values() for s in symbols]
        assert len(every) == len(set(every))


class TestCost:
    def test_every_member_is_asked_for_once_and_the_answer_is_kept(self, api):
        """It ran a full scan on every request; the page asks every minute."""
        client, world = api
        world["bars"] = {"AAA": bars(1.0)}
        first = client.get("/sectors").json()
        assert client.get("/sectors").json() == first and world["calls"] == 1
        assert sorted(world["asked"]) == ["AAA", "BBB", "CCC", "DDD", "EEE", "FFF", "ZZZ"]

    def test_every_symbol_of_the_real_map_is_one_the_price_fetch_accepts(self):
        """A name the fetch refuses (BRK-B for BRK.B) would be left out of its sector without a word."""
        from src.data import client
        every = [s for symbols in routes.SECTOR_MAP.values() for s in symbols]
        assert len(every) > 100
        assert [s for s in every if not client.stock_symbol_ok(s)] == []
