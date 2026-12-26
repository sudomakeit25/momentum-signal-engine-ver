"""Company filings in plain words (src/data/sec_filings.py). No network: the
SEC's own answer for CLSK, read on 2026-12-26 and cut to a few filings."""

import copy
import json
import pathlib
from datetime import datetime, timedelta

import pytest

from src.data import sec_filings as sf
from src.data.public_feeds import FeedError

ET = sf.ET
NOW = datetime(2026, 12, 26, 9, 0, tzinfo=ET)
FIXTURES = pathlib.Path(__file__).parent / "fixtures"
REAL = json.loads((FIXTURES / "sec_clsk_2026-12-26.json").read_text())


@pytest.fixture
def real():
    return copy.deepcopy(REAL)


def company(*filings, tickers=("CLSK",)):
    """An SEC answer from (accession, form, items, accepted, document) and, where it matters, the file number."""
    cols = list(zip(*[(*f, "001-39187")[:6] for f in filings])) or [[]] * 6
    keys = ("accessionNumber", "form", "items", "acceptanceDateTime", "primaryDocument", "fileNumber")
    return {"cik": "0000827876", "name": "CLEANSPARK, INC.", "tickers": list(tickers),
            "filings": {"recent": {k: list(c) for k, c in zip(keys, cols)}}}


# ---- the real answer

def test_the_real_answer(real):
    got = sf.parse("CLSK", real, NOW)
    assert got["name"] == "CLEANSPARK, INC."
    assert [(f["form"], f["at"], f["kind"], f["important"]) for f in got["filings"]] == [
        ("S-3ASR", "2026-11-24T17:10-05:00", "sale", True),
        ("10-K", "2026-11-24T17:00-05:00", "report", False),
        ("8-K", "2026-11-24T16:10-05:00", "news", True)]
    assert got["filings"][2]["what"] == "reported results"
    assert got["filings"][1]["url"] == "https://www.sec.gov/Archives/edgar/data/827876/000119312526476040/clsk-20260930.htm"


def test_a_fee_table_named_as_the_document_is_not_what_the_link_opens(real):
    shelf = sf.parse("CLSK", real, NOW)["filings"][0]
    recent = real["filings"]["recent"]
    assert "filingfees" in recent["primaryDocument"][recent["form"].index("S-3ASR")]            # as the SEC sent it
    assert shelf["url"] == "https://www.sec.gov/Archives/edgar/data/827876/000119312526476092/0001193125-26-476092-index.htm"


def test_insiders_and_funds_are_left_out(real):
    forms = set(real["filings"]["recent"]["form"])
    assert {"4", "144", "SCHEDULE 13G"} <= forms
    assert not {"4", "144", "SCHEDULE 13G", "SCHEDULE 13G/A"} & {f["form"] for f in sf.parse("CLSK", real, NOW)["filings"]}


# ---- the words

@pytest.mark.parametrize("form,items,kind,important,says", [
    ("8-K", "2.02,9.01", "news", True, "reported results"),
    ("8-K", "1.01,2.03,7.01,9.01", "news", True, "signed a major agreement; took on debt; information for investors"),
    ("8-K", "7.01,8.01,9.01", "news", False, "information for investors; other news the company chose to report"),
    ("8-K", "9.01", "news", False, "news from the company"),
    ("8-K", "", "news", False, "news from the company"),
    ("8-K", "3.01", "news", True, "a delisting notice, or a move to another exchange"),
    ("8-k", " 2.02 , 9.01", "news", True, "reported results"),
    ("424B5", "", "sale", True, "terms of a sale of shares or other securities"),
    ("424B7", "", "sale", True, "a prospectus, often for holders selling their shares rather than the company"),
    ("S-8", "", "sale", False, "shares for employees' pay plans"),
    ("NT 10-Q", "", "report", True, "will file its quarterly report late"),
    ("6-K", "", "report", True, "a foreign company's news or report (the form does not say what it is about)"),
    ("DEF 14A", "", "report", False, "papers for a shareholder vote"),
    ("SD", "", "news", False, "a filing of type SD"),
    ("8-K12B", "", "news", False, "a filing of type 8-K12B"),
    ("A FORM NOBODY HAS SEEN YET", "", "news", False, "a filing of type A FORM NOBODY HAS SE"),
])
def test_what_a_filing_says(form, items, kind, important, says):
    assert sf.describe(form, items) == {"kind": kind, "what": says, "important": important}


@pytest.mark.parametrize("sym,row,holds", [
    ("HUT", ("0000950170-25-114068", "SCHEDULE 13D", "", "2025-09-11T00:38:09.000Z", "xslSCHEDULE_13D_X01/primary_doc.xml", ""), "another"),
    ("RIOT", ("0001104659-24-065417", "SC 13D", "", "2024-05-28T15:04:37.000Z", "tm2415618d3_sc13d.htm", ""), "another"),
    ("BTDR", ("0001104659-24-068877", "SC 13D", "", "2024-06-06T11:00:32.000Z", "tm2416467d1_sc13d.htm", "005-94078"), "it"),
    ("HUT", ("0001104659-23-124090", "SC 13D", "", "2023-12-07T01:15:23.000Z", "tm2332027d1_sc13d.htm", "005-94244"), "it"),
])
def test_who_holds_whom_in_the_sec_s_own_rows(sym, row, holds):
    """HUT and RIOT were the buyers in the first two: "a holder of over 5%
    that may seek influence" would have said the opposite."""
    at = datetime.fromisoformat(row[3].replace("Z", "+00:00"))
    got, = sf.parse(sym, company(row, tickers=(sym,)), at + timedelta(hours=1))["filings"]
    assert (got["what"], got["important"]) == {"another": ("reports that it holds over 5% of another company", False),
                                               "it": ("a holder of over 5% that may seek influence", True)}[holds]


def test_an_offer_for_shares_is_told_from_the_side_the_company_is_on():
    assert sf.describe("SC TO-T", "", "005-12345")["what"] == "an offer to buy its shares"
    bidder = sf.describe("SC TO-T", "", " ")
    assert (bidder["what"], bidder["important"]) == ("offers to buy another company's shares", True)
    assert sf.describe("SC 13D/A", "", None) == {"kind": "holder", "what": "reports that it holds over 5% of another company (amended)", "important": False}
    assert sf.describe("10-K", "", "") == sf.describe("10-K", "", "001-39187")          # other forms do not depend on it


def test_what_an_alert_is_sent_for_on_any_stock():
    """The whole list, so that none changes sides unseen."""
    assert {c for c, (_, important) in sf.ITEMS.items() if important} == {
        "1.01", "1.02", "1.03", "1.05", "2.01", "2.02", "2.03", "2.04", "2.05", "2.06", "3.01", "3.02", "3.03", "4.01", "4.02", "5.01", "5.02"}
    assert {f for f, (_, _, important) in sf.FORMS.items() if important} == {
        "S-1", "F-1", "S-3", "F-3", "S-3ASR", "F-3ASR", "424B1", "424B2", "424B3", "424B4", "424B5", "424B7", "FWP", "RW", "D",
        "S-4", "F-4", "DEFM14A", "SC TO-T", "SC TO-I", "6-K", "NT 10-K", "NT 10-Q", "SC 13D", "SCHEDULE 13D", "25", "25-NSE"}


@pytest.mark.parametrize("code,word", [
    ("1.01", "agreement"), ("1.02", "ended"), ("1.03", "bankruptcy"), ("1.05", "cybersecurity"), ("2.01", "completed"), ("2.02", "results"),
    ("2.03", "debt"), ("2.04", "early"), ("2.05", "job cuts"), ("2.06", "write-down"), ("3.01", "delisting"), ("3.02", "privately"),
    ("3.03", "rights"), ("4.01", "auditor"), ("4.02", "not be relied"), ("5.01", "control"), ("5.02", "directors"), ("5.03", "bylaws"),
    ("5.07", "vote"), ("7.01", "investors"), ("8.01", "other news")])
def test_each_item_says_what_the_sec_means_by_it(code, word):
    """Against Form 8-K's own headings."""
    assert word in sf.ITEMS[code][0] and len(sf.ITEMS) == 21


def test_convertible_notes_are_named_when_debt_and_shares_come_together():
    both = sf.describe("8-K", "1.01,2.03,3.02,7.01,9.01")
    assert both["kind"] == "sale" and both["important"]
    assert both["what"].endswith("debt and shares together usually mean a sale of convertible notes")
    for one in ("1.01,2.03", "3.02,9.01"):
        assert "convertible" not in sf.describe("8-K", one)["what"]


def test_an_amendment_says_so_and_is_not_marked():
    assert sf.describe("S-1/A") == {"kind": "sale", "what": "registered shares or other securities for sale (amended)", "important": False}
    assert sf.describe("8-K/A", "2.02")["important"] is False


@pytest.mark.parametrize("form", ["3", "4", "4/A", "5", "144", "144/A", "SCHEDULE 13G", "SCHEDULE 13G/A", "SC 13G", "SC 13G/A", "", None])
def test_only_insiders_trades_and_funds_holdings_are_left_out(form):
    assert sf.describe(form) is None


def test_every_form_and_item_reads_on_after_the_form_s_name():
    for what in [w for w, _ in sf.ITEMS.values()] + [w for _, w, _ in (*sf.FORMS.values(), *sf.ABOUT_ANOTHER.values())]:
        assert what and what[0].islower() and not what.endswith(".") and "\u2014" not in what and "\u2013" not in what


# ---- times and order

def test_times_are_new_york_s_and_winter_and_summer_differ():
    got = sf.parse("CLSK", company(("0000000001-26-000001", "8-K", "2.02", "2026-12-07T21:03:18.000Z", "a.htm"),
                                   ("0000000001-26-000002", "8-K", "2.02", "2026-10-05T20:03:18.000Z", "b.htm")), NOW)
    assert [f["at"] for f in got["filings"]] == ["2026-12-07T16:03-05:00", "2026-10-05T16:03-04:00"]


def test_newest_first_whatever_order_the_sec_lists():
    rows = [("0000000001-26-00000%d" % n, "8-K", "2.02", f"2026-12-0{n}T15:00:00.000Z", "a.htm") for n in (3, 1, 5, 2, 4)]
    for order in (rows, rows[::-1]):
        assert [f["id"][-1] for f in sf.parse("CLSK", company(*order), NOW)["filings"]] == ["5", "4", "3", "2", "1"]


def test_only_the_last_ninety_days_are_kept():
    edge = NOW - timedelta(days=sf.KEEP_DAYS)
    inside, outside = [(edge + timedelta(minutes=m)).astimezone(sf.timezone.utc).isoformat() for m in (1, -1)]
    got = sf.parse("CLSK", company(("0000000001-26-000001", "8-K", "2.02", inside, "a.htm"),
                                   ("0000000001-26-000002", "8-K", "2.02", outside, "a.htm")), NOW)
    assert [f["id"] for f in got["filings"]] == ["0000000001-26-000001"]


# ---- answers that are not usable

def test_another_company_s_filings_are_refused():
    """BITF's number now answers as KEEL: it must not be shown as BITF."""
    with pytest.raises(FeedError, match="lists this company as KEEL, not BITF"):
        sf.parse("BITF", company(tickers=("KEEL",)), NOW)
    with pytest.raises(FeedError, match="having no ticker"):
        sf.parse("CLSK", company(tickers=()), NOW)


def test_no_filings_at_all_is_an_empty_list():
    assert sf.parse("CLSK", company(), NOW)["filings"] == []


@pytest.mark.parametrize("spoil", [
    lambda d: d["filings"]["recent"].pop("form"),
    lambda d: d["filings"]["recent"].pop("fileNumber"),
    lambda d: d["filings"]["recent"]["form"].pop(),
    lambda d: d["filings"]["recent"].update(items="2.02"),
    lambda d: d.update(filings=None),
    lambda d: d.update(cik="none"),
])
def test_a_list_with_parts_missing_is_refused(real, spoil):
    spoil(real)
    with pytest.raises(FeedError):
        sf.parse("CLSK", real, NOW)


@pytest.mark.parametrize("data", [None, [], "text", 3])
def test_something_else_is_refused(data):
    with pytest.raises(FeedError):
        sf.parse("CLSK", data, NOW)


def test_one_spoiled_row_costs_only_itself():
    good = ("0000000001-26-000001", "8-K", "2.02", "2026-12-07T21:03:18.000Z", "a.htm")
    bad = [("0000000001-26-000002", "8-K", "2.02", "soon", "a.htm"), ("../../x", "8-K", "2.02", "2026-12-07T21:03:18.000Z", "a.htm"),
           (None, "8-K", None, None, None), ("0000000001-26-000003", None, None, "2026-12-07T21:03:18.000Z", None, None)]
    assert [f["id"] for f in sf.parse("CLSK", company(bad[0], good, *bad[1:]), NOW)["filings"]] == [good[0]]


@pytest.mark.parametrize("document", ["", None, "/etc/x", "../../../evil.htm"])
def test_a_link_never_leaves_the_filing_s_folder(document):
    assert sf._link(5, "0000000001-26-000001", document) == "https://www.sec.gov/Archives/edgar/data/5/000000000126000001/0000000001-26-000001-index.htm"
    assert sf._link(5, "0000000001-26-000001", 'x y"/a.htm').endswith("/000000000126000001/x%20y%22/a.htm")


# ---- reading

def test_read_asks_the_sec_for_the_company_s_number(monkeypatch, real):
    asked = []
    monkeypatch.setattr(sf, "get_bytes", lambda url, most: asked.append((url, most)) or json.dumps(real).encode())
    assert len(sf.read("clsk", NOW)["filings"]) == 3
    assert asked == [("https://data.sec.gov/submissions/CIK0000827876.json", sf.MAX_BYTES)]


def test_the_company_numbers_are_the_sec_s():
    """Against the tickers the SEC gave for each number on 2026-12-26."""
    listed = json.loads((FIXTURES / "sec_numbers_2026-12-26.json").read_text())
    assert {str(cik) for cik in sf.CIKS.values()} == set(listed)
    assert not [s for s, cik in sf.CIKS.items() if s not in listed[str(cik)]]


def test_read_refuses_a_stock_without_a_number_and_an_answer_that_is_not_json(monkeypatch):
    with pytest.raises(FeedError, match="no company number"):
        sf.read("SPY")
    monkeypatch.setattr(sf, "get_bytes", lambda url, most: b"<html>busy</html>")
    with pytest.raises(FeedError, match="not JSON"):
        sf.read("CLSK")
