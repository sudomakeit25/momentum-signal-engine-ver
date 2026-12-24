"""Routes do not keep a failed or empty answer (src/api/routes.py, _keep).

A failed fetch used to be stored like a good answer, so trying again could
not help until it aged out: Global Markets stayed blank for 5 minutes, the
sector map kept its error for 10, a symbol's "fetch failed" for 10, the
regime read "UNKNOWN, SPY: $0" for 5. No network.
"""

import pytest

from src.api import routes


@pytest.fixture
def api(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    monkeypatch.setattr(routes, "_scan_cache", {})
    app = FastAPI()
    app.include_router(routes.router)
    return TestClient(app)


def answers(monkeypatch, name, sequence, takes_args=True):
    """Make routes.<name> answer the values of `sequence` in turn; returns the call counter."""
    calls = {"n": 0}

    def fake(*a, **k):
        calls["n"] += 1
        return sequence[min(calls["n"], len(sequence)) - 1]

    monkeypatch.setattr(routes, name, fake)
    return calls


CASES = [
    # route, the function behind it, a failed answer, a good answer
    ("/market/global", "get_global_markets", {"markets": []}, {"markets": [{"symbol": "^N225", "price": 1.0}]}),
    ("/market/breadth", "compute_market_breadth", {"error": "No data"}, {"total_stocks": 150, "advancing": 90}),
    ("/correlation/scan", "scan_pairs", [], [{"pair": ["AAA", "BBB"], "correlation": 0.9}]),
    ("/sector-map", "get_sector_map", {"error": "no bars"}, {"sectors": [{"sector": "Tech", "points": [1, 2]}]}),
    ("/trends/AAPL", "analyze_long_term", {"symbol": "AAPL", "error": "fetch failed"}, {"symbol": "AAPL", "returns": {"1y_pct": 12.0}}),
    ("/analyzer/AAPL", "analyze_symbol", {"symbol": "AAPL", "error": "fetch failed: timeout"}, {"symbol": "AAPL", "verdict": "buy"}),
    ("/market/regime", "detect_regime", {"regime": "unknown", "spy_price": 0, "description": ""},
     {"regime": "trending_up", "spy_price": 600.0, "description": "up"}),
]


def later(monkeypatch, seconds):
    """Move the routes' clock forward."""
    real = routes.time.time
    monkeypatch.setattr(routes.time, "time", lambda: real() + seconds)


@pytest.mark.parametrize("path, func, failed, good", CASES)
def test_a_failed_answer_is_asked_for_again_a_minute_later(api, monkeypatch, path, func, failed, good):
    calls = answers(monkeypatch, func, [failed, good])
    assert api.get(path).json() == failed
    later(monkeypatch, routes._FAILED_HOLD_SECONDS + 15)
    assert api.get(path).json() == good and calls["n"] == 2          # the failure was not kept for minutes


@pytest.mark.parametrize("path, func, failed, good", CASES)
def test_a_failed_answer_is_held_for_a_moment(api, monkeypatch, path, func, failed, good):
    """A page polling every minute, or repeated views of an unknown ticker,
    must not hammer a source that is down: the failure is served for the hold."""
    calls = answers(monkeypatch, func, [failed, good])
    assert api.get(path).json() == failed
    assert api.get(path).json() == failed and calls["n"] == 1
    later(monkeypatch, routes._FAILED_HOLD_SECONDS - 5)
    assert api.get(path).json() == failed and calls["n"] == 1
    later(monkeypatch, routes._FAILED_HOLD_SECONDS + 5)
    assert api.get(path).json() == good and calls["n"] == 2


@pytest.mark.parametrize("path, func, failed, good", CASES)
def test_a_good_answer_is_kept(api, monkeypatch, path, func, failed, good):
    calls = answers(monkeypatch, func, [good, failed])
    assert api.get(path).json() == good
    assert api.get(path).json() == good and calls["n"] == 1


def test_news_with_no_articles_is_not_kept(api, monkeypatch):
    calls = {"n": 0}

    def fetch_news(symbols):
        calls["n"] += 1
        return [] if calls["n"] == 1 else [{"title": "Fed holds", "sentiment": "neutral"}]

    monkeypatch.setattr(routes, "fetch_news", fetch_news)
    monkeypatch.setattr(routes, "get_market_sentiment", lambda articles: {"label": "NEUTRAL", "count": len(articles)})
    assert api.get("/news/feed").json()["articles"] == []
    assert api.get("/news/feed").json()["articles"] == [] and calls["n"] == 1      # held for a moment
    later(monkeypatch, routes._FAILED_HOLD_SECONDS + 15)
    assert len(api.get("/news/feed").json()["articles"]) == 1 and calls["n"] == 2
    api.get("/news/feed")
    assert calls["n"] == 2                                              # the one with articles is kept


class TestWhatCountsAsData:
    @pytest.mark.parametrize("value", [None, [], (), {}, {"error": "x"}, {"error": "x", "rows": [1]}, {"markets": []},
                                       {"a": [], "b": {}}])
    def test_these_are_not_kept(self, value):
        assert routes._has_data(value) is False

    @pytest.mark.parametrize("value", [[1], {"rows": [1]}, {"a": [], "b": [1]}, {"total": 0}, {"regime": "trending_up"},
                                       "text", 0])
    def test_these_are(self, value):
        assert routes._has_data(value) is True


class TestALateFailureDoesNotReplaceAFreshAnswer:
    '''Two requests miss the cache together; the one that fails finishes after the one that worked.'''

    def test_the_good_answer_stays(self, monkeypatch):
        monkeypatch.setattr(routes, "_scan_cache", {})
        good, failed = {"markets": [{"symbol": "^N225"}]}, {"markets": []}
        assert routes._keep("global_markets", good, 300) == good
        assert routes._keep("global_markets", failed, 300) == good            # the late caller gets the answer that is kept
        assert routes._scan_cache["global_markets"][1] == good

    def test_a_good_answer_past_its_keep_time_is_replaced_by_the_failure(self, monkeypatch):
        monkeypatch.setattr(routes, "_scan_cache", {})
        good, failed = {"markets": [{"symbol": "^N225"}]}, {"markets": []}
        routes._keep("global_markets", good, 300)
        later(monkeypatch, 301)
        routes._keep("global_markets", failed, 300)
        assert routes._scan_cache["global_markets"][1] == failed

    def test_a_second_failure_does_not_restart_the_hold(self, monkeypatch):
        monkeypatch.setattr(routes, "_scan_cache", {})
        failed = {"markets": []}
        routes._keep("global_markets", failed, 300)
        first = routes._scan_cache["global_markets"][0]
        later(monkeypatch, 30)
        routes._keep("global_markets", failed, 300)
        assert routes._scan_cache["global_markets"][0] == first

    def test_a_good_answer_replaces_a_held_failure_at_once(self, monkeypatch):
        """The rule protects a fresh answer from a failure, never the other way round."""
        monkeypatch.setattr(routes, "_scan_cache", {})
        good, failed = {"markets": [{"symbol": "^N225"}]}, {"markets": []}
        routes._keep("global_markets", failed, 300)
        later(monkeypatch, 10)                                   # well inside the failure's hold
        assert routes._keep("global_markets", good, 300) == good
        assert routes._scan_cache["global_markets"][1] == good

    def test_the_hold_outlasts_the_fastest_poll(self):
        assert routes._FAILED_HOLD_SECONDS > 60


def test_multi_timeframe_with_no_data_is_only_held_briefly(api, monkeypatch):
    calls = answers(monkeypatch, "analyze_multi_timeframe",
                    [{"symbol": "AAA", "alignment": "unknown", "timeframes": {}},
                     {"symbol": "AAA", "alignment": "bullish", "timeframes": {"daily": {"trend": "bullish"}}}])
    assert api.get("/multi-tf/AAA").json()["alignment"] == "unknown"
    assert api.get("/multi-tf/AAA").json()["alignment"] == "unknown" and calls["n"] == 1
    later(monkeypatch, routes._FAILED_HOLD_SECONDS + 15)
    assert api.get("/multi-tf/AAA").json()["alignment"] == "bullish" and calls["n"] == 2
