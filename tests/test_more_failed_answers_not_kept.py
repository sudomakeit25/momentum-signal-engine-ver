"""More routes that kept a failed answer like a good one, and the news tags.

Seasonality and the indicator series kept "fetch failed" for 10 and 2
minutes; the signal backtest kept "Insufficient data" (also what a failed
fetch reads as) for 10; sector rotation kept a ranking with sectors missing,
on disk for 15 minutes; sector flow kept 13 rows of zeros built from no scans
for 5; a stock's news kept "0 articles" after every feed failed. And the news
articles were cached with the tags of whoever asked first. No network.
"""

import time

import pandas as pd
import pytest

from src.api import routes
from src.scanner import extra_data, news_sentiment

HOLD = routes._FAILED_HOLD_SECONDS


@pytest.fixture
def api(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    monkeypatch.setattr(routes, "_scan_cache", {})
    app = FastAPI()
    app.include_router(routes.router)
    return TestClient(app)


def answers(monkeypatch, target, name, sequence):
    calls = {"n": 0}

    def fake(*a, **k):
        calls["n"] += 1
        return sequence[min(calls["n"], len(sequence)) - 1]

    monkeypatch.setattr(target, name, fake)
    return calls


REAL_CLOCK = time.time


def later(monkeypatch, seconds):
    """Set the routes' clock to `seconds` from now. (Counted from the real
    clock each time: added to the last call's, 85 then 95 would be 180, past
    the two-minute routes' whole keep time, and the hold would go untested.)"""
    monkeypatch.setattr(routes.time, "time", lambda: REAL_CLOCK() + seconds)


FULL_RANKING = {
    "rankings": [{"symbol": s, "sector": n, "momentum_20d": 1.0} for s, n in extra_data.ROTATION_ETFS.items()],
    "recommendation": {"buy": {"symbol": "XLK"}, "avoid": {"symbol": "XLU"}},
}
NO_RANKING = {"rankings": [], "recommendation": {"buy": None, "avoid": None}}
PARTIAL_RANKING = {"rankings": FULL_RANKING["rankings"][:-1], "recommendation": FULL_RANKING["recommendation"]}

CASES = [
    ("/instrument/AAPL/seasonality", "analyze_seasonality",
     {"symbol": "AAPL", "error": "fetch failed: timed out"}, {"symbol": "AAPL", "months": [{"month": 1, "avg_return": 1.2}]}),
    ("/instrument/AAPL/indicators", "get_indicator_series",
     {"symbol": "AAPL", "error": "insufficient history"}, {"symbol": "AAPL", "rsi": [51.0, 52.0]}),
    ("/backtest/signals/AAPL", "backtest_signals",
     {"symbol": "AAPL", "error": "Insufficient data", "signals": [], "stats": {}},
     {"symbol": "AAPL", "signals": [{"date": "2026-12-01", "outcome": "win"}], "stats": {"total": 1}}),
    ("/market/sector-rotation", "get_sector_rotation_signal", NO_RANKING, FULL_RANKING),
    ("/market/sector-rotation", "get_sector_rotation_signal", PARTIAL_RANKING, FULL_RANKING),
]


@pytest.mark.parametrize("path, func, failed, good", CASES)
def test_a_failed_answer_is_held_briefly_then_asked_for_again(api, monkeypatch, path, func, failed, good):
    calls = answers(monkeypatch, routes, func, [failed, good])
    assert api.get(path).json() == failed
    later(monkeypatch, HOLD - 5)
    assert api.get(path).json() == failed and calls["n"] == 1      # held: a source that is down is not hammered
    later(monkeypatch, HOLD + 5)
    assert api.get(path).json() == good and calls["n"] == 2        # and not kept for minutes


@pytest.mark.parametrize("path, func, failed, good", CASES)
def test_a_good_answer_is_kept_its_whole_time(api, monkeypatch, path, func, failed, good):
    calls = answers(monkeypatch, routes, func, [good, failed])
    assert api.get(path).json() == good
    later(monkeypatch, HOLD + 20)
    assert api.get(path).json() == good and calls["n"] == 1


class TestSignalBacktest:
    def test_a_run_that_found_no_signals_is_an_answer_and_is_kept(self, api, monkeypatch):
        none_found = {"symbol": "AAPL", "signals": [], "stats": {}}
        calls = answers(monkeypatch, routes, "backtest_signals", [none_found])
        assert api.get("/backtest/signals/AAPL").json() == none_found
        later(monkeypatch, 500)
        assert api.get("/backtest/signals/AAPL").json() == none_found and calls["n"] == 1

    def test_the_symbol_as_typed_is_one_entry(self, api, monkeypatch):
        calls = answers(monkeypatch, routes, "backtest_signals", [{"symbol": "AAPL", "signals": [{"x": 1}], "stats": {"n": 1}}])
        api.get("/backtest/signals/aapl")
        api.get("/backtest/signals/AAPL")
        api.get("/backtest/signals/Aapl")
        assert calls["n"] == 1


class TestSectorFlow:
    MOMENTUM_SLOT = "scan_20_5.0_500.0_500000"

    def test_built_from_no_scans_it_is_not_kept_five_minutes(self, api, monkeypatch):
        zeros = [{"sector": "Technology", "flow_direction": "neutral", "flow_strength": 0.0}]
        calls = answers(monkeypatch, routes, "compute_sector_flow", [zeros])
        api.get("/sectors/flow")
        later(monkeypatch, HOLD - 5)
        api.get("/sectors/flow")
        assert calls["n"] == 1
        later(monkeypatch, HOLD + 5)
        api.get("/sectors/flow")
        assert calls["n"] == 2                                          # asked again once the scans may have arrived

    @pytest.mark.parametrize("slot", ["dp_scan_20_20", "of_scan_20", MOMENTUM_SLOT])
    def test_built_from_any_one_scan_it_is_kept(self, api, monkeypatch, slot):
        rows = [{"sector": "Technology", "flow_direction": "inflow", "flow_strength": 0.4}]
        calls = answers(monkeypatch, routes, "compute_sector_flow", [rows])
        routes._scan_cache[slot] = (time.time() + 600, [{"symbol": "AAPL"}])   # stamped ahead so it stays fresh below
        api.get("/sectors/flow")
        later(monkeypatch, HOLD + 20)
        api.get("/sectors/flow")
        assert calls["n"] == 1


class FakeDisk:
    def __init__(self):
        self.kept, self.age = {}, 0             # and the seconds since anything was kept

    def get(self, key, max_age=None):
        return None if max_age is not None and self.age > max_age else self.kept.get(key)

    def set(self, key, value):
        self.kept[key], self.age = value, 0


class TestSectorRotationOnDisk:
    @staticmethod
    def bars(_sym=None, days=60):
        return pd.DataFrame({"close": [100.0 + i for i in range(30)]})

    def run(self, monkeypatch, failing=()):
        disk = FakeDisk()
        monkeypatch.setattr(extra_data, "_cache", disk)

        def get_bars(sym, days=60):
            if sym in failing:
                raise RuntimeError("bars failed")
            return self.bars()

        monkeypatch.setattr(extra_data.alpaca_client, "get_bars", get_bars)
        return extra_data.get_sector_rotation_signal(), disk

    def test_a_full_ranking_is_kept(self, monkeypatch):
        result, disk = self.run(monkeypatch)
        assert extra_data.sector_rotation_is_complete(result) and disk.kept == {"sector_rotation": result}

    @pytest.mark.parametrize("failing", [("XLRE",), ("XLK", "XLF"), tuple(extra_data.ROTATION_ETFS)])
    def test_a_ranking_with_sectors_missing_is_not(self, monkeypatch, failing):
        result, disk = self.run(monkeypatch, failing=failing)
        assert len(result["rankings"]) == len(extra_data.ROTATION_ETFS) - len(failing)
        assert not extra_data.sector_rotation_is_complete(result) and disk.kept == {}

    @pytest.mark.parametrize("value", [None, {}, {"rankings": None}, {"rankings": []}])
    def test_nothing_is_not_complete(self, value):
        assert extra_data.sector_rotation_is_complete(value) is False


ARTICLES = [
    {"title": "AAPL beats on services", "description": "Record quarter", "link": "a", "pub_date": "x"},
    {"title": "NVDA falls after guidance", "description": "ZZZZ also mentioned", "link": "b", "pub_date": "y"},
    {"title": "Markets drift", "description": "Nothing in particular", "link": "c", "pub_date": "z"},
]


@pytest.fixture
def feeds(monkeypatch):
    """One feed with three articles, and a disk cache that is a dict."""
    state = {"fetches": 0, "articles": ARTICLES}
    disk = FakeDisk()
    monkeypatch.setattr(news_sentiment, "_cache", disk)
    monkeypatch.setattr(news_sentiment, "RSS_FEEDS", [("Test Wire", "http://feed.invalid/rss")])

    def fetch(url):
        state["fetches"] += 1
        return [dict(a) for a in state["articles"]]

    monkeypatch.setattr(news_sentiment, "_fetch_rss", fetch)
    state["disk"] = disk
    return state


def tags(articles):
    return {a["title"].split()[0]: sorted(a["symbols"]) for a in articles}


class TestNewsTagsBelongToTheCaller:
    def test_each_caller_gets_its_own_tags_whoever_asked_first(self, feeds):
        assert tags(news_sentiment.fetch_news(["AAPL"])) == {"AAPL": ["AAPL"], "NVDA": [], "Markets": []}
        assert tags(news_sentiment.fetch_news(["AAPL", "NVDA", "MSFT"])) == {"AAPL": ["AAPL"], "NVDA": ["NVDA"], "Markets": []}
        assert tags(news_sentiment.fetch_news(["ZZZZ"])) == {"AAPL": [], "NVDA": ["ZZZZ"], "Markets": []}
        assert feeds["fetches"] == 1                                    # the articles themselves are kept

    def test_the_other_order_gives_the_same_answers(self, feeds):
        assert tags(news_sentiment.fetch_news(["ZZZZ"])) == {"AAPL": [], "NVDA": ["ZZZZ"], "Markets": []}
        assert tags(news_sentiment.fetch_news(["AAPL", "NVDA", "MSFT"])) == {"AAPL": ["AAPL"], "NVDA": ["NVDA"], "Markets": []}
        assert tags(news_sentiment.fetch_news(["AAPL"])) == {"AAPL": ["AAPL"], "NVDA": [], "Markets": []}

    def test_no_symbols_means_no_tags_even_after_a_tagged_call(self, feeds):
        news_sentiment.fetch_news(["AAPL", "NVDA"])
        assert all(a["symbols"] == [] for a in news_sentiment.fetch_news())
        assert all(a["symbols"] == [] for a in news_sentiment.fetch_news([]))

    def test_what_is_kept_carries_no_tags_and_a_caller_cannot_change_it(self, feeds):
        out = news_sentiment.fetch_news(["AAPL"])
        assert all("symbols" not in a for a in feeds["disk"].kept["news_sentiment_all"])
        out[0]["symbols"].append("HACK")
        out[0]["title"] = "changed"
        again = news_sentiment.fetch_news(["AAPL"])
        assert "HACK" not in sum((a["symbols"] for a in again), []) and "changed" not in [a["title"] for a in again]

    def test_articles_kept_by_the_older_code_with_someone_elses_tags_are_retagged(self, feeds):
        feeds["disk"].kept["news_sentiment_all"] = [
            {**a, "source": "Test Wire", "sentiment_score": 0.0, "sentiment": "neutral", "symbols": ["TSLA"]} for a in ARTICLES
        ]
        assert tags(news_sentiment.fetch_news(["AAPL"])) == {"AAPL": ["AAPL"], "NVDA": [], "Markets": []}
        assert feeds["fetches"] == 0

    def test_a_caller_may_ask_for_newer_ones_and_leaves_them_for_the_others(self, feeds):
        news_sentiment.fetch_news()
        feeds["articles"] = [{**ARTICLES[0], "title": "GOOG splits"}]
        feeds["disk"].age = 200
        assert len(news_sentiment.fetch_news()) == len(news_sentiment.fetch_news(max_age=300)) == 3 and feeds["fetches"] == 1
        assert [a["title"] for a in news_sentiment.fetch_news(max_age=150)] == ["GOOG splits"] and feeds["fetches"] == 2
        assert [a["title"] for a in news_sentiment.fetch_news()] == ["GOOG splits"] and feeds["fetches"] == 2

    def test_the_feeds_asked_for(self):
        assert [name for name, _ in news_sentiment.RSS_FEEDS] == ["MarketWatch", "CNBC"]

    def test_every_feed_failing_is_nothing_and_is_asked_again(self, feeds):
        feeds["articles"] = []
        assert news_sentiment.fetch_news(["AAPL"]) == []
        assert feeds["disk"].kept == {}
        feeds["articles"] = ARTICLES
        assert len(news_sentiment.fetch_news(["AAPL"])) == 3 and feeds["fetches"] == 2

    def test_a_symbol_outside_the_default_list_is_counted(self, feeds, monkeypatch):
        import src.scanner.screener as screener
        monkeypatch.setattr(screener, "get_default_universe", lambda: ["AAPL", "NVDA"])
        assert news_sentiment.get_symbol_sentiment("ZZZZ")["article_count"] == 1


class TestNewsRoutes:
    def test_a_stock_outside_the_default_list_has_its_news_counted(self, api, feeds, monkeypatch):
        monkeypatch.setattr(routes, "get_default_universe", lambda: ["AAPL", "NVDA"])
        assert api.get("/news/zzzz").json()["article_count"] == 1

    def test_a_stocks_news_is_right_after_the_feed_page_loaded_first(self, api, feeds, monkeypatch):
        monkeypatch.setattr(routes, "get_default_universe", lambda: ["AAPL", "NVDA"])
        assert len(api.get("/news/feed").json()["articles"]) == 3
        out = api.get("/instrument/ZZZZ/news").json()
        assert out["count"] == 1 and out["articles"][0]["title"].startswith("NVDA falls")

    def test_the_feed_is_right_after_a_stocks_page_loaded_first(self, api, feeds, monkeypatch):
        monkeypatch.setattr(routes, "get_default_universe", lambda: ["AAPL", "NVDA"])
        api.get("/instrument/ZZZZ/news")
        assert tags(api.get("/news/feed").json()["articles"]) == {"AAPL": ["AAPL"], "NVDA": ["NVDA"], "Markets": []}

    def test_every_feed_failing_is_held_for_a_moment(self, api, feeds):
        feeds["articles"] = []
        assert api.get("/instrument/AAPL/news").json()["count"] == 0
        feeds["articles"] = ARTICLES
        assert api.get("/instrument/AAPL/news").json()["count"] == 0     # still inside the hold: the feeds are not asked again
        assert feeds["fetches"] == 1

    def test_after_the_hold_the_news_is_asked_for_again(self, api, feeds, monkeypatch):
        feeds["articles"] = []
        assert api.get("/instrument/AAPL/news").json()["count"] == 0
        feeds["articles"] = ARTICLES
        later(monkeypatch, HOLD + 5)
        assert api.get("/instrument/AAPL/news").json()["count"] == 1

    def test_nothing_mentioning_the_stock_is_an_answer_and_is_kept(self, api, feeds, monkeypatch):
        assert api.get("/instrument/MSFT/news").json()["count"] == 0
        fetched = feeds["fetches"]
        feeds["disk"].kept.clear()
        later(monkeypatch, HOLD + 20)
        assert api.get("/instrument/MSFT/news").json()["count"] == 0 and feeds["fetches"] == fetched
