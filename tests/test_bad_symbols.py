"""One name the data API refuses must cost only itself.

Alpaca answers a batched stock-bars request that holds one symbol it cannot
parse with HTTP 400 {"message": "invalid symbol: BRK-B"} and no data at all.
The watchlist took any text from anyone and went straight into both scan
universes, so one such name stopped the daily scan and every intraday cycle.
The fake below copies what the API did on 2026-12-23 (letters and dots pass,
anything else fails the whole batch, naming the first offender).
"""

import inspect
import re
from datetime import datetime, timezone

import pandas as pd
import pytest
from alpaca.common.exceptions import APIError

from src.data import client, redis_store

_API_TAKES = re.compile(r"[A-Za-z.]*\Z")
_CRYPTO_API_TAKES = re.compile(r"[A-Za-z]+x?/[A-Za-z]+\Z")       # the rule its refusal quotes (it ignores case)


def _frame(rows):
    index = pd.MultiIndex.from_tuples(rows, names=["symbol", "timestamp"]) if rows else pd.Index([])
    return pd.DataFrame({"open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 100.0}, index=index)


class Crypto:
    """Crypto bars the way the real API answers them."""

    def __init__(self, known=("BTC/USD", "ETH/USD"), also_refuse=()):
        self.known, self.also_refuse, self.requests = set(known), set(also_refuse), []

    def get_crypto_bars(self, request):
        symbols = list(request.symbol_or_symbols)
        self.requests.append(symbols)
        for s in symbols:
            if not _CRYPTO_API_TAKES.match(s) or s in self.also_refuse:
                raise APIError('{"message":"invalid symbol: %s does not match ^[A-Z]+x?/[A-Z]+$"}\n' % s)
        when = pd.Timestamp("2026-12-23 00:00", tz="UTC")
        return type("BarSet", (), {"df": _frame([(s, when) for s in symbols if s in self.known])})()


class Alpaca:
    """Stock bars the way the real API answers them."""

    def __init__(self, known=("SPY", "AMD", "AAPL", "MSFT", "BRK.B"), also_refuse=()):
        self.known, self.also_refuse, self.requests = set(known), set(also_refuse), []

    def get_stock_bars(self, request):
        symbols = list(request.symbol_or_symbols)
        self.requests.append(symbols)
        for s in symbols:
            if not _API_TAKES.match(s) or s in self.also_refuse:
                raise APIError('{"message":"invalid symbol: %s"}\n' % s)
        when = pd.Timestamp("2026-12-23 15:00", tz="UTC")
        return type("BarSet", (), {"df": _frame([(s, when) for s in symbols if s in self.known])})()


@pytest.fixture
def crypto(monkeypatch):
    fake = Crypto()
    monkeypatch.setattr(client, "_get_crypto_client", lambda: fake)
    return fake


@pytest.fixture
def alpaca(monkeypatch, crypto):
    fake = Alpaca()
    fake.crypto = crypto                                  # no test here may reach the real crypto API either
    monkeypatch.setattr(client, "_get_data_client", lambda: fake)
    monkeypatch.setattr(client._cache, "get", lambda k: None)
    monkeypatch.setattr(client._cache, "set", lambda k, v: None)
    monkeypatch.setattr(client, "_intraday_cache", {})
    monkeypatch.setattr(client, "_refused", set())
    monkeypatch.setattr(client, "_noted", set())
    return fake


BAD = ["BRK-B", "BTC-USD", "$$$", "A B", "005930.KQ", "A1", "1A", "AAPL ", "", "aapl", " "]


class TestTheFakeCopiesTheApi:
    """What the fake does, written down: these are the answers measured from
    the real API on 2026-12-23. They pin the fake, not the API; if Alpaca's
    rule changes, the drop-and-retry path covers it."""

    @pytest.mark.parametrize("bad", ["BRK-B", "A1", "1A", "005930", "$$$", "A B", "AAPL ", "BTC-USD"])
    def test_one_bad_symbol_fails_the_whole_request(self, bad):
        with pytest.raises(APIError) as e:
            Alpaca().get_stock_bars(type("R", (), {"symbol_or_symbols": ["AAPL", bad]})())
        assert f"invalid symbol: {bad}" in str(e.value)

    @pytest.mark.parametrize("fine", ["ZZZZZ", "BRK.B", "CFR.PRB", "AAPL.", "A.B.C", "ABCDEFGHIJKLM", "aapl", ""])
    def test_well_formed_names_pass(self, fine):
        Alpaca().get_stock_bars(type("R", (), {"symbol_or_symbols": ["AAPL", fine]})())


class TestSymbolShape:
    @pytest.mark.parametrize("symbol", ["AAPL", "A", "BRK.B", "BF.B", "CFR.PRB", "ET", "ABCDEFGHIJKL"])
    def test_sent(self, symbol):
        assert client.stock_symbol_ok(symbol) is True

    @pytest.mark.parametrize("symbol", BAD + [None, 5, ["AAPL"], ".A", "ABCDEFGHIJKLM", "BRK_B", "ÅAPL", "AAPL\n", "A\tB"])
    def test_left_out(self, symbol):
        assert client.stock_symbol_ok(symbol) is False

    def test_nothing_the_filter_passes_is_refused_by_the_api(self):
        for symbol in ["AAPL", "A", "BRK.B", "BF.B", "CFR.PRB", "ET", "ABCDEFGHIJKL"]:
            assert _API_TAKES.match(symbol)


class TestDailyBars:
    def test_bad_names_cost_only_themselves(self, alpaca):
        got = client.get_multi_bars(["SPY", "AMD"] + BAD + ["BRK.B"], days=5)
        assert sorted(got) == ["AMD", "BRK.B", "SPY"]
        assert alpaca.requests == [["SPY", "AMD", "BRK.B"]]            # no bad name ever reached the API

    def test_before_the_fix_the_same_list_raised(self, alpaca, monkeypatch):
        """The control: without the filter the request is refused whole."""
        monkeypatch.setattr(client, "_sendable", lambda symbols, ok=None: list(symbols))
        monkeypatch.setattr(client, "_without_refused", lambda fetch, symbols: (symbols, fetch(symbols)))
        with pytest.raises(APIError):
            client.get_multi_bars(["SPY", "AMD", "BRK-B"], days=5)

    def test_only_bad_names_is_an_empty_answer_not_an_error(self, alpaca):
        assert client.get_multi_bars(["BRK-B", "$$$"], days=5) == {}
        assert alpaca.requests == []

    def test_a_name_the_api_refuses_after_all_is_dropped_and_remembered(self, alpaca):
        """Alpaca's rules may change: the answer itself is handled too."""
        alpaca.also_refuse = {"ODD"}
        got = client.get_multi_bars(["SPY", "ODD", "AMD"], days=5)
        assert sorted(got) == ["AMD", "SPY"]
        assert alpaca.requests == [["SPY", "ODD", "AMD"], ["SPY", "AMD"]]
        assert client._refused == {"ODD"} and client.stock_symbol_ok("ODD") is False
        alpaca.requests.clear()
        client.get_multi_bars(["SPY", "ODD", "MSFT"], days=5)
        assert alpaca.requests == [["SPY", "MSFT"]]                       # not sent a second time

    def test_several_refused_names_in_one_request(self, alpaca):
        alpaca.also_refuse = {"ODD", "ODDER", "ODDEST"}
        got = client.get_multi_bars(["ODD", "SPY", "ODDER", "AMD", "ODDEST"], days=5)
        assert sorted(got) == ["AMD", "SPY"] and len(alpaca.requests) == 4

    def test_a_single_refused_name_is_an_empty_answer(self, alpaca):
        alpaca.also_refuse = {"ODD"}
        assert client.get_multi_bars(["ODD"], days=5) == {}
        assert alpaca.requests == [["ODD"]]                              # and no request with nothing in it

    def test_too_many_refusals_gives_up_with_an_error(self, alpaca):
        names = [f"ODD{chr(65 + i)}" for i in range(client._MAX_REFUSALS + 1)]
        alpaca.also_refuse = set(names)
        with pytest.raises(RuntimeError, match="refused more than"):
            client.get_multi_bars(names + ["SPY"], days=5)
        assert len(alpaca.requests) == client._MAX_REFUSALS + 1

    def test_exactly_the_limit_of_refusals_still_answers(self, alpaca):
        """Ten refused and a good one: the good one's bars come back. Ten
        refused and nothing else: an empty answer, not an error."""
        names = [f"ODD{chr(65 + i)}" for i in range(client._MAX_REFUSALS)]
        alpaca.also_refuse = set(names)
        assert sorted(client.get_multi_bars(names + ["SPY"], days=5)) == ["SPY"]
        assert len(alpaca.requests) == client._MAX_REFUSALS + 1
        alpaca.requests.clear()
        client._refused.clear()
        assert client.get_multi_bars(names, days=5) == {}
        assert len(alpaca.requests) == client._MAX_REFUSALS

    def test_any_other_error_is_raised_as_before(self, alpaca, monkeypatch):
        def down(request):
            raise APIError('{"message":"too many requests"}')

        monkeypatch.setattr(alpaca, "get_stock_bars", down)
        with pytest.raises(APIError, match="too many requests"):
            client.get_multi_bars(["SPY", "AMD"], days=5)

    @pytest.mark.parametrize("text", ["read timed out", '{"code": 500}', '{"message": 7}', "[1]",
                                      '{"message":"invalid symbol"}', '{"message":"an invalid symbol: SPY"}'])
    def test_an_error_that_names_no_symbol_is_not_taken_for_one(self, alpaca, monkeypatch, text):
        def down(request):
            raise APIError(text)

        monkeypatch.setattr(alpaca, "get_stock_bars", down)
        with pytest.raises(APIError):
            client.get_multi_bars(["SPY", "AMD"], days=5)
        assert client._refused == set()

    def test_a_refusal_that_names_a_symbol_not_in_the_request_is_raised(self, alpaca, monkeypatch):
        def odd(request):
            raise APIError('{"message":"invalid symbol: OTHER"}')

        monkeypatch.setattr(alpaca, "get_stock_bars", odd)
        with pytest.raises(APIError):
            client.get_multi_bars(["SPY", "AMD"], days=5)
        assert client._refused == set()

    def test_a_left_out_name_is_logged_once(self, alpaca, mse_logs):
        client.get_multi_bars(["SPY", "BRK-B"], days=5)
        client.get_multi_bars(["SPY", "BRK-B"], days=5)
        client.get_intraday_multi_bars(["SPY", "BRK-B"])
        # by identity: the same record can reach the capture through two loggers
        assert len({id(r) for r in mse_logs.records if "BRK-B" in r.getMessage()}) == 1


class TestCryptoBars:
    """A name with a slash goes to the crypto API, which has the same rule:
    one pair it cannot parse and the whole request is refused."""

    BAD_PAIRS = ["A B/USD", "BTC/", "/", "$/USD", "BTC/USD/X", "1INCH/USD", "BTC-USD/", "btc/usd", "BRK/B "]

    @pytest.mark.parametrize("pair", ["BTC/USD", "ETH/USD", "BRK/B", "X/Y", "AAVEx/USD"])
    def test_sent(self, pair):
        assert client.crypto_symbol_ok(pair) is True and _CRYPTO_API_TAKES.match(pair)

    @pytest.mark.parametrize("pair", BAD_PAIRS + ["BTCUSD", "", None, 5, "A" * 13 + "/USD"])
    def test_left_out(self, pair):
        assert client.crypto_symbol_ok(pair) is False

    @pytest.mark.parametrize("bad", ["A B/USD", "BTC/", "/", "$/USD", "BTC/USD/X", "1INCH/USD", "BTC-USD/"])
    def test_the_fake_refuses_what_the_api_refused(self, bad):
        with pytest.raises(APIError) as e:
            Crypto().get_crypto_bars(type("R", (), {"symbol_or_symbols": ["BTC/USD", bad]})())
        assert f"invalid symbol: {bad} does not match" in str(e.value)

    def test_bad_pairs_cost_only_themselves(self, alpaca):
        got = client.get_multi_bars(["SPY", "BTC/USD"] + self.BAD_PAIRS + ["ETH/USD"], days=5)
        assert sorted(got) == ["BTC/USD", "ETH/USD", "SPY"]
        assert alpaca.crypto.requests == [["BTC/USD", "ETH/USD"]]
        assert alpaca.requests == [["SPY"]]

    def test_before_the_fix_one_bad_pair_cost_the_stocks_too(self, alpaca, monkeypatch):
        """The control: the daily scan's fetch raised, stocks and all."""
        monkeypatch.setattr(client, "_sendable", lambda symbols, ok=None: list(symbols))
        monkeypatch.setattr(client, "_without_refused", lambda fetch, symbols: (symbols, fetch(symbols)))
        with pytest.raises(APIError):
            client.get_multi_bars(["SPY", "AMD", "BTC/"], days=5)

    def test_a_pair_the_api_refuses_after_all_is_dropped_and_remembered(self, alpaca):
        alpaca.crypto.also_refuse = {"ODD/USD"}
        got = client.get_multi_bars(["SPY", "BTC/USD", "ODD/USD"], days=5)
        assert sorted(got) == ["BTC/USD", "SPY"]
        assert alpaca.crypto.requests == [["BTC/USD", "ODD/USD"], ["BTC/USD"]]
        assert client._refused == {"ODD/USD"} and client.crypto_symbol_ok("ODD/USD") is False

    def test_only_bad_pairs_asks_nothing(self, alpaca):
        assert client.get_multi_bars(["BTC/", "$/USD"], days=5) == {}
        assert alpaca.crypto.requests == []

    def test_another_crypto_error_is_raised_as_before(self, alpaca, monkeypatch):
        def down(request):
            raise RuntimeError("crypto feed down")

        monkeypatch.setattr(alpaca.crypto, "get_crypto_bars", down)
        with pytest.raises(RuntimeError, match="crypto feed down"):
            client.get_multi_bars(["SPY", "BTC/USD"], days=5)


class TestRefusedSymbol:
    @pytest.mark.parametrize("text, symbol", [
        ('{"message":"invalid symbol: BRK-B"}\n', "BRK-B"),
        ('{"message":"invalid symbol: A B"}', "A B"),
        ('{"message":"invalid symbol: AAPL "}', "AAPL "),                     # the space is part of the name sent
        ('{"message":"invalid symbol: BTC/ does not match ^[A-Z]+x?/[A-Z]+$"}\n', "BTC/"),
        ('{"message":"invalid symbol: A B/USD does not match ^[A-Z]+x?/[A-Z]+$"}', "A B/USD"),
        ('{"code": 1, "message":"invalid symbol: $$$"}', "$$$"),
    ])
    def test_names_the_symbol(self, text, symbol):
        assert client._refused_symbol(APIError(text)) == symbol

    @pytest.mark.parametrize("text", ["", "timed out", "[]", "5", '"invalid symbol: X"', '{"message": null}',
                                      '{"message":"forbidden"}', '{"message":"Invalid Symbol: X"}', '{"msg":"invalid symbol: X"}',
                                      '{"message":"an invalid symbol: SPY"}', '{"message":"SPY: invalid symbol: SPY"}'])
    def test_anything_else_is_none(self, text):
        assert client._refused_symbol(APIError(text)) is None


class TestIntradayCacheKey:
    def test_the_key_leaves_out_what_the_request_leaves_out(self, alpaca):
        client.get_intraday_multi_bars(["SPY", "BRK-B", "BTC/USD", "AMD"], minutes_back=120, timeframe_minutes=5)
        key = client.intraday_cache_key(["SPY", "BRK-B", "BTC/USD", "AMD"], 120, 5)
        assert key == "intraday_AMD_SPY_120_5" and key in client._intraday_cache

    def test_the_whole_market_scan_drops_its_own_entry(self, alpaca):
        """Its key came from the raw chunk, so one left-out name kept the
        chunk's bars in memory."""
        from src.scanner import wide_v
        from src.scanner.intraday_patterns import DEFAULT_TIMEFRAME_MINUTES, DEFAULT_WINDOW_MINUTES
        chunk = ["SPY", "BRK-B", "AMD"]
        client.get_intraday_multi_bars(chunk, minutes_back=DEFAULT_WINDOW_MINUTES + 30,
                                       timeframe_minutes=DEFAULT_TIMEFRAME_MINUTES)
        assert len(client._intraday_cache) == 1
        wide_v._uncache(chunk)
        assert client._intraday_cache == {}


class TestIntradayBars:
    def test_bad_names_cost_only_themselves(self, alpaca):
        got = client.get_intraday_multi_bars(["SPY", "AMD"] + BAD + ["BRK.B"], minutes_back=120)
        assert sorted(got) == ["AMD", "BRK.B", "SPY"]
        assert alpaca.requests == [["SPY", "AMD", "BRK.B"]]

    def test_only_bad_names(self, alpaca):
        assert client.get_intraday_multi_bars(["BRK-B", "A B"]) == {}
        assert alpaca.requests == []

    def test_a_name_the_api_refuses_after_all(self, alpaca):
        alpaca.also_refuse = {"ODD"}
        got = client.get_intraday_multi_bars(["SPY", "ODD", "AMD"])
        assert sorted(got) == ["AMD", "SPY"] and client._refused == {"ODD"}

    def test_the_pattern_scan_runs_with_a_poisoned_universe(self, alpaca):
        from src.scanner.intraday_patterns import scan_intraday_patterns
        now = datetime(2026, 12, 23, 15, 30, tzinfo=timezone.utc)
        assert scan_intraday_patterns(["SPY", "BRK-B", "$$$", "AMD"], now=now) == []     # no pattern in one bar, and no error
        assert alpaca.requests and all(s in ("SPY", "AMD") for req in alpaca.requests for s in req)


class TestWatchlist:
    def test_cleaning(self):
        assert redis_store.clean_watchlist(["aapl", " msft ", "AAPL", "BRK.B", "BRK-B", "BTC/USD", "^GSPC", "GC=F",
                                            "EURUSD", "005930.KS"]) == \
            ["AAPL", "MSFT", "BRK.B", "BRK-B", "BTC/USD", "^GSPC", "GC=F", "EURUSD", "005930.KS"]

    @pytest.mark.parametrize("junk", ["$$$", "A B", "", " ", "AAPL;DROP", "<script>", "A" * 16, "AAPL\nMSFT", "ÅAPL",
                                      "../x", "A,B", "'", None, 5, ["AAPL"], {"a": 1}])
    def test_junk_is_left_out(self, junk):
        assert redis_store.clean_watchlist(["AAPL", junk, "MSFT"]) == ["AAPL", "MSFT"]

    @pytest.mark.parametrize("not_a_list", [None, "AAPL", 5, {"AAPL": 1}])
    def test_something_that_is_not_a_list(self, not_a_list):
        assert redis_store.clean_watchlist(not_a_list) == []

    def test_the_list_is_capped_keeping_the_first(self):
        names = ["".join(chr(65 + (i // 26 ** k) % 26) for k in range(3)) for i in range(5000)]
        got = redis_store.clean_watchlist(names)
        assert len(got) == redis_store.WATCHLIST_MAX == 200 and got == names[:200]

    def test_repeats_do_not_use_up_the_cap(self):
        assert redis_store.clean_watchlist(["AAPL"] * 500 + ["MSFT"]) == ["AAPL", "MSFT"]

    def test_empty_and_order(self):
        assert redis_store.clean_watchlist([]) == []
        assert redis_store.clean_watchlist(["MSFT", "AAPL"]) == ["MSFT", "AAPL"]          # the order given, not sorted


class _Redis:
    def __init__(self, data=None):
        self.data = dict(data or {})

    def get(self, k):
        return self.data.get(k)

    def set(self, k, v, **kw):
        self.data[k] = v


class TestWatchlistStorage:
    @pytest.fixture
    def store(self, monkeypatch):
        r = _Redis()
        monkeypatch.setattr(redis_store, "_get_redis", lambda: r)
        return r

    def test_a_list_saved_before_the_check_is_cleaned_when_read(self, store):
        store.data[redis_store._WATCHLIST_KEY] = '["$$$", "AAPL", "A B", "BRK-B", "msft"]'
        assert redis_store.get_watchlist() == ["AAPL", "BRK-B", "MSFT"]

    @pytest.mark.parametrize("stored", ['"AAPL"', "{}", "5", "null", '[["AAPL"]]', "[5, null]"])
    def test_a_stored_value_of_the_wrong_kind_reads_as_empty(self, store, stored):
        store.data[redis_store._WATCHLIST_KEY] = stored
        assert redis_store.get_watchlist() == []

    def test_a_value_the_client_already_decoded(self, store):
        store.data[redis_store._WATCHLIST_KEY] = ["AAPL", "$$$"]
        assert redis_store.get_watchlist() == ["AAPL"]

    def test_saving_cleans(self, store):
        import json
        assert redis_store.save_watchlist(["aapl", "$$$", "AAPL"] + [f"X{i}" for i in range(400)]) is True
        saved = json.loads(store.data[redis_store._WATCHLIST_KEY])
        assert saved[:2] == ["AAPL", "X0"] and len(saved) == 200

    def test_the_intraday_universe_takes_the_cleaned_list(self, store, monkeypatch):
        import src.main as main
        store.data[redis_store._WATCHLIST_KEY] = '["$$$", "AAPL", "A B"]'
        monkeypatch.setattr(main, "_scan_cache", {})
        assert main._intraday_universe() == ["AAPL"]


class TestWatchlistRoutes:
    @pytest.fixture
    def api(self, monkeypatch):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from src.api.routes import router
        r = _Redis()
        monkeypatch.setattr(redis_store, "_get_redis", lambda: r)
        app = FastAPI()
        app.include_router(router)
        return TestClient(app), r

    def test_sync_keeps_only_ticker_shaped_names(self, api):
        c, r = api
        got = c.post("/watchlist/sync", params={"symbols": "$$$,aapl,BRK-B, msft ,AAPL,A B,,"})
        assert got.status_code == 200 and got.json() == {"status": "synced", "count": 3}
        assert c.get("/watchlist/server").json() == ["AAPL", "BRK-B", "MSFT"]

    def test_save_answers_with_what_was_kept(self, api):
        c, _ = api
        got = c.post("/watchlist/server", params={"symbols": "nvda,$$$,NVDA,tsla"})
        assert got.json() == {"status": "saved", "symbols": ["NVDA", "TSLA"]}

    def test_the_poison_request_saves_nothing_harmful(self, api):
        """POST /watchlist/sync?symbols=$$$ used to save ["$$$"]."""
        c, _ = api
        assert c.post("/watchlist/sync", params={"symbols": "$$$"}).json() == {"status": "synced", "count": 0}
        assert c.get("/watchlist/server").json() == []

    def test_a_very_long_list_is_refused_and_a_long_one_is_cut(self, api):
        c, _ = api
        assert c.post("/watchlist/sync", params={"symbols": ",".join(["AAPL"] * 2000)}).status_code == 422
        assert c.post("/watchlist/server", params={"symbols": ",".join(["AAPL"] * 2000)}).status_code == 422
        many = ",".join("".join(chr(65 + (i // 26 ** k) % 26) for k in range(3)) for i in range(900))
        assert len(many) < 4000
        assert c.post("/watchlist/sync", params={"symbols": many}).json() == {"status": "synced", "count": 200}


def test_a_failed_pattern_scan_does_not_end_the_cycle():
    """In the intraday loop the pattern scan runs inside its own guard, so the
    movers screen, spike watch and the rest still run when it fails."""
    import src.main as main
    src = inspect.getsource(main._intraday_scan_loop)
    call = src.index('heavy.run("intraday patterns", scan_intraday_patterns, pattern_symbols)')
    guard = src.rindex("try:", 0, call)
    handler = src.index("except Exception", call)
    assert src[guard:call].count("\n") == 1                                # the try is the line before the call
    assert "patterns = []" in src[handler:handler + 200]
    assert handler < src.index('heavy.run("intraday movers"')
