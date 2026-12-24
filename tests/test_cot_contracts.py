"""COT markets are asked for by their CFTC code, so a renamed market still answers.

Four of the 21 buttons read "no data for that contract" because the CFTC had
renamed the market the code matched by name, and the Dow button named an S&P
MidCap 400 market. The codes and names below were read from the CFTC's data
on 2026-12-24.
"""

import re

import pytest

from src.scanner import cot

# key: (code, the name the CFTC gave that code on 2026-12-24)
ON_THE_CFTC = {
    "gold": ("088691", "GOLD - COMMODITY EXCHANGE INC."),
    "silver": ("084691", "SILVER - COMMODITY EXCHANGE INC."),
    "wti": ("067411", "CRUDE OIL, LIGHT SWEET-WTI - ICE FUTURES EUROPE"),
    "wti_nymex": ("067651", "WTI-PHYSICAL - NEW YORK MERCANTILE EXCHANGE"),
    "natgas": ("023651", "NAT GAS NYME - NEW YORK MERCANTILE EXCHANGE"),
    "copper": ("085692", "COPPER- #1 - COMMODITY EXCHANGE INC."),
    "corn": ("002602", "CORN - CHICAGO BOARD OF TRADE"),
    "wheat": ("001602", "WHEAT-SRW - CHICAGO BOARD OF TRADE"),
    "soybeans": ("005602", "SOYBEANS - CHICAGO BOARD OF TRADE"),
    "sp500": ("13874A", "E-MINI S&P 500 - CHICAGO MERCANTILE EXCHANGE"),
    "nasdaq": ("209742", "NASDAQ MINI - CHICAGO MERCANTILE EXCHANGE"),
    "dow": ("124603", "DJIA x $5 - CHICAGO BOARD OF TRADE"),
    "vix": ("1170E1", "VIX FUTURES - CBOE FUTURES EXCHANGE"),
    "eurusd": ("099741", "EURO FX - CHICAGO MERCANTILE EXCHANGE"),
    "gbpusd": ("096742", "BRITISH POUND - CHICAGO MERCANTILE EXCHANGE"),
    "jpy": ("097741", "JAPANESE YEN - CHICAGO MERCANTILE EXCHANGE"),
    "audusd": ("232741", "AUSTRALIAN DOLLAR - CHICAGO MERCANTILE EXCHANGE"),
    "cadusd": ("090741", "CANADIAN DOLLAR - CHICAGO MERCANTILE EXCHANGE"),
    "bitcoin": ("133741", "BITCOIN - CHICAGO MERCANTILE EXCHANGE"),
    "ten_year": ("043602", "UST 10Y NOTE - CHICAGO BOARD OF TRADE"),
    "two_year": ("042601", "UST 2Y NOTE - CHICAGO BOARD OF TRADE"),
}
SP_MIDCAP_400 = "33874A"          # what the Dow button's old name pointed at


class Answer:
    def __init__(self, rows, status=200):
        self._rows, self.status_code = rows, status

    def json(self):
        return self._rows


def row(date, long_, short, name="ANY NAME", comm_long=10, comm_short=40, oi=500):
    return {
        "market_and_exchange_names": name,
        "report_date_as_yyyy_mm_dd": f"{date}T00:00:00.000",
        "open_interest_all": str(oi),
        "noncomm_positions_long_all": str(long_),
        "noncomm_positions_short_all": str(short),
        "comm_positions_long_all": str(comm_long),
        "comm_positions_short_all": str(comm_short),
    }


@pytest.fixture
def cftc(monkeypatch):
    """A stand-in for the CFTC: records each request, answers what the test set."""
    monkeypatch.setattr(cot, "_cache", {})
    calls = []
    state = {"answer": Answer([])}

    def get(url, params=None, timeout=None):
        calls.append(params)
        answer = state["answer"]
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(cot.requests, "get", get)
    state["calls"] = calls
    return state


class TestTheTable:
    def test_every_button_names_the_code_the_cftc_gives_that_market(self):
        assert {k: v["code"] for k, v in cot.CONTRACTS.items()} == {k: v[0] for k, v in ON_THE_CFTC.items()}

    def test_the_dow_button_is_the_dow_not_the_midcap_400(self):
        assert cot.CONTRACTS["dow"]["code"] == "124603"
        assert SP_MIDCAP_400 not in {v["code"] for v in cot.CONTRACTS.values()}

    def test_no_two_buttons_share_a_code_or_a_label(self):
        codes = [v["code"] for v in cot.CONTRACTS.values()]
        labels = [v["label"] for v in cot.CONTRACTS.values()]
        assert len(set(codes)) == len(codes)
        assert len(set(labels)) == len(labels)          # two crude buttons used to differ only by one having no venue

    def test_each_crude_button_names_its_exchange(self):
        labels = {c["key"]: c["label"] for c in cot.list_contracts()}
        assert labels["wti"] == "WTI Crude (ICE)" and labels["wti_nymex"] == "WTI Crude (NYMEX)"

    def test_a_code_is_six_capitals_or_digits(self):
        for key, entry in cot.CONTRACTS.items():
            assert re.fullmatch(r"[0-9A-Z]{6}", entry["code"]), key

    def test_the_list_for_the_page_has_every_button_once(self):
        listed = cot.list_contracts()
        assert [c["key"] for c in listed] == list(cot.CONTRACTS)
        assert all(set(c) == {"key", "label"} for c in listed)


class TestTheRequest:
    @pytest.mark.parametrize("key", sorted(ON_THE_CFTC))
    def test_a_market_is_asked_for_by_code_and_never_by_name(self, cftc, key):
        cftc["answer"] = Answer([row("2026-12-15", 100, 40)])
        cot.get_cot(key)
        where = cftc["calls"][0]["$where"]
        assert f"cftc_contract_market_code = '{ON_THE_CFTC[key][0]}'" in where
        assert "market_and_exchange_names" not in where

    @pytest.mark.parametrize("years", [1, 3, 5, 10])
    def test_the_row_limit_covers_the_years_asked(self, cftc, years):
        cftc["answer"] = Answer([row("2026-12-15", 100, 40)])
        cot.get_cot("gold", years=years)
        weeks = (years * 365 + 30) // 7 + 1             # one report a week over the look-back
        assert cftc["calls"][0]["$limit"] >= weeks

    def test_the_look_back_starts_the_years_asked_plus_thirty_days_ago(self, cftc):
        from datetime import datetime, timedelta, timezone
        cftc["answer"] = Answer([row("2026-12-15", 100, 40)])
        cot.get_cot("gold", years=3)
        expected = (datetime.now(timezone.utc) - timedelta(days=3 * 365 + 30)).strftime("%Y-%m-%dT00:00:00")
        assert f"report_date_as_yyyy_mm_dd >= '{expected}'" in cftc["calls"][0]["$where"]

    def test_an_unknown_key_asks_nothing(self, cftc):
        out = cot.get_cot("lumber")
        assert "unknown contract" in out["error"] and cftc["calls"] == []


class TestTheAnswer:
    def test_rows_from_before_and_after_a_rename_are_one_series(self, cftc):
        cftc["answer"] = Answer([
            row("2022-02-08", 300, 100, name="DJIA x $5 - CHICAGO BOARD OF TRADE"),
            row("2022-02-01", 250, 100, name="DOW JONES INDUSTRIAL AVG- x $5 - CHICAGO BOARD OF TRADE"),
            row("2022-01-25", 200, 100, name="DOW JONES INDUSTRIAL AVG- x $5 - CHICAGO BOARD OF TRADE"),
        ])
        out = cot.get_cot("dow")
        assert [r["date"] for r in out["series"]] == ["2022-01-25", "2022-02-01", "2022-02-08"]
        assert out["label"] == "Dow E-mini"

    @pytest.mark.parametrize("order", [(0, 1, 2), (2, 1, 0), (1, 2, 0)])
    def test_the_snapshot_is_the_newest_week_whatever_order_the_rows_come_in(self, cftc, order):
        rows = [row("2026-12-01", 100, 40), row("2026-12-08", 120, 40), row("2026-12-15", 90, 40)]
        cftc["answer"] = Answer([rows[i] for i in order])
        snap = cot.get_cot("gold")["snapshot"]
        assert snap["report_date"] == "2026-12-15"
        assert snap["noncomm_net"] == 50
        assert snap["noncomm_net_change"] == 50 - 80          # against the week before, not the first row sent

    def test_one_week_alone_has_no_change(self, cftc):
        cftc["answer"] = Answer([row("2026-12-15", 100, 40)])
        snap = cot.get_cot("gold")["snapshot"]
        assert snap["noncomm_net_change"] == 0 and snap["comm_net_change"] == 0

    def test_no_rows_is_an_error_and_is_asked_again(self, cftc):
        assert cot.get_cot("copper") == {"error": "no data for that contract"}
        cftc["answer"] = Answer([row("2026-12-15", 100, 40)])
        assert cot.get_cot("copper")["snapshot"]["noncomm_net"] == 60
        assert len(cftc["calls"]) == 2

    def test_a_refusal_or_a_dead_line_is_an_error_and_is_asked_again(self, cftc):
        cftc["answer"] = Answer([], status=503)
        assert cot.get_cot("copper") == {"error": "CFTC API returned 503"}
        cftc["answer"] = TimeoutError("timed out")
        assert "fetch failed" in cot.get_cot("copper")["error"]
        assert len(cftc["calls"]) == 2

    def test_a_good_answer_is_kept_and_not_asked_twice(self, cftc):
        cftc["answer"] = Answer([row("2026-12-15", 100, 40)])
        first = cot.get_cot("copper")
        assert cot.get_cot("copper") is first and len(cftc["calls"]) == 1

    def test_a_row_that_cannot_be_read_is_left_out_not_fatal(self, cftc):
        bad = row("2026-12-08", 100, 40)
        bad["open_interest_all"] = "n/a"
        cftc["answer"] = Answer([bad, row("2026-12-15", 100, 40)])
        assert [r["date"] for r in cot.get_cot("gold")["series"]] == ["2026-12-15"]
