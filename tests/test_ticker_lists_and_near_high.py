"""Ticker lists kept in step, and "near 52 week high" as its own filter.

* SQ became XYZ, MMC became MRSH and HES was bought and delisted. Five lists
  held the old tickers (the scan's default universe, two sector maps, the
  profile screener, the web's default universe): scans asked for dead
  tickers, a holding of XYZ or MRSH fell outside its sector, and the chart
  toolbar suggested tickers that open empty charts.
* The plain-language screener's "tech stocks near 52 week high" asked for the
  "flat_base" label. That label now means a tight 20-day base, so the phrase
  has a filter of its own (src/scanner/custom_screener.py, near_high).
No network.
"""

import pathlib
import re

import numpy as np
import pandas as pd
import pytest

from src.data.models import ScanResult
from src.data.sessions import YEAR_OF_BARS_DAYS
from src.scanner import custom_screener, nl_screener, profile_screener, sectors
from src.scanner.screener import get_default_universe

DEAD = {"SQ", "MMC", "HES"}
ROOT = pathlib.Path(__file__).resolve().parents[1]


def web_default_universe() -> list[str]:
    text = (ROOT / "frontend" / "src" / "lib" / "constants.ts").read_text()
    start = text.index("DEFAULT_UNIVERSE")
    return re.findall(r'"([A-Z0-9./]+)"', text[start:text.index("];", start)])


class TestTickerLists:
    def test_no_list_holds_a_renamed_or_delisted_ticker(self):
        every = {
            "the scan's universe": set(get_default_universe()),
            "the sector map": {s for names in sectors.SECTORS.values() for s in names},
            "the web's universe": set(web_default_universe()),
            "the profile screener": {s for value in vars(profile_screener).values() if isinstance(value, dict)
                                     for names in value.values() if isinstance(names, (list, tuple))
                                     for s in names if isinstance(s, str)},
        }
        assert all(names for names in every.values()), {k: len(v) for k, v in every.items()}
        assert {k: sorted(v & DEAD) for k, v in every.items()} == {k: [] for k in every}

    def test_the_new_tickers_have_their_sectors(self):
        assert sectors.get_sector("XYZ") == "Fintech" and sectors.get_sector("MRSH") == "Financials"

    def test_the_web_suggests_the_tickers_the_server_scans(self):
        """Two copies of one list: a ticker changed in one and not the other
        is suggested by the chart toolbar and opens an empty chart."""
        web, server = web_default_universe(), get_default_universe()
        assert sorted(web) == sorted(server)
        assert len(web) == len(set(web))


def frame(closes):
    closes = np.asarray(closes, dtype=float)
    idx = pd.bdate_range(end="2026-12-23", periods=len(closes), tz="UTC") + pd.Timedelta(hours=5)
    return pd.DataFrame({"open": closes, "high": closes * 1.002, "low": closes * 0.998, "close": closes,
                         "volume": 1_000_000}, index=idx)


AT_HIGH = list(np.linspace(40, 60, 240)) + list(np.linspace(60, 75, 20))     # new highs on a wide 20-day range
BASE_UNDER_HIGH = [100.0] * 60 + list(np.linspace(100, 70, 160)) + [70.0, 70.4, 69.8, 70.2] * 10   # a tight base 30% under its high


@pytest.fixture
def scan(monkeypatch):
    asked = []

    def scan_universe(symbols, top_n=20, min_price=0, max_price=0, min_volume=0, return_bars=False):
        return [ScanResult(symbol=s, price=70.0, change_pct=1.0, volume=1, avg_volume=1, relative_strength=1.1,
                           score=score, signals=[], setup_types=[])
                for s, score in (("ATHIGH", 80.0), ("BASE", 75.0), ("NOBARS", 60.0))]

    def get_multi_bars(symbols, days=200, **kw):
        asked.append((tuple(symbols), days))
        return {"ATHIGH": frame(AT_HIGH), "BASE": frame(BASE_UNDER_HIGH)}

    from src.data import client
    monkeypatch.setattr(custom_screener, "scan_universe", scan_universe)
    monkeypatch.setattr(client, "get_multi_bars", get_multi_bars)
    return asked


class TestNearHigh:
    def test_the_phrase_asks_for_the_near_high_filter_not_a_label(self):
        parsed = nl_screener.parse_query("tech stocks near 52 week high")
        assert parsed["parsed_filters"].get("near_high") is True
        assert "setup_types" not in parsed["parsed_filters"]
        assert "52-week high" in parsed["description"]

    def test_other_phrases_do_not_ask_for_it(self):
        assert "near_high" not in nl_screener.parse_query("breakout stocks with high volume")["parsed_filters"]

    def test_a_stock_at_new_highs_is_kept_and_a_base_far_under_its_high_is_not(self, scan):
        """The reviewed pair: the old label had these the right way round, the
        new flat-base label the wrong way."""
        got = custom_screener.run_custom_scan(near_high=True)
        assert [r["symbol"] for r in got] == ["ATHIGH"]

    def test_it_is_measured_on_a_year_of_bars_for_the_rows_kept(self, scan):
        custom_screener.run_custom_scan(near_high=True, min_score=70)
        assert scan == [(("ATHIGH", "BASE"), YEAR_OF_BARS_DAYS)]          # NOBARS was already filtered out by its score

    def test_without_the_filter_nothing_more_is_fetched(self, scan):
        got = custom_screener.run_custom_scan()
        assert [r["symbol"] for r in got] == ["ATHIGH", "BASE", "NOBARS"] and scan == []

    def test_when_the_year_of_bars_cannot_be_fetched_the_route_says_so(self, scan, monkeypatch):
        """It answered HTTP 500. No rows and the reason, not unfiltered rows."""
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from src.api import routes
        from src.data import client

        def broken(symbols, days=200, **kw):
            raise ConnectionError("alpaca down")

        monkeypatch.setattr(client, "get_multi_bars", broken)
        app = FastAPI()
        app.include_router(routes.router)
        r = TestClient(app).get("/screener/nl", params={"q": "tech stocks near 52 week high"})
        assert r.status_code == 200
        assert r.json()["results"] == [] and "could not be applied" in r.json()["note"]

    def test_a_query_without_the_filter_has_no_note(self, scan):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from src.api import routes
        app = FastAPI()
        app.include_router(routes.router)
        body = TestClient(app).get("/screener/nl", params={"q": "strong momentum"}).json()
        assert "note" not in body and [r["symbol"] for r in body["results"]] == ["ATHIGH", "BASE"]

    def test_the_route_passes_the_filter_on(self, scan, monkeypatch):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from src.api import routes
        app = FastAPI()
        app.include_router(routes.router)
        body = TestClient(app).get("/screener/nl", params={"q": "tech stocks near 52 week high"}).json()
        assert [r["symbol"] for r in body["results"]] == ["ATHIGH"] and body["parsed"]["near_high"] is True
