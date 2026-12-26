"""The web's Index Outlook page.

The web app has no test runner of its own, so the checks are two node
scripts in tests/web:

* index_outlook.check.cjs compiles the TypeScript in memory and draws the
  real card and page with React's server renderer. It is handed cards made
  by the server's own code and the route's own answer, so the page is
  checked against what the server really sends, not a hand-made copy.
* index_outlook.layout.cjs opens the drawn page in headless Chrome, with
  the app's own stylesheet, at widths from 320 to 1536 px, and measures it:
  nothing wider than the screen or cut off, one column of cards and two on
  a wide screen, each average's parts in line. Looking at the page in a
  browser found two layout faults that reading class names had passed.
  Chrome is started once for all of it: every start can flash an icon in
  the Dock of a Mac. CHROME_BIN set to a file that is not there skips it.

Skipped, and said so in the run's summary of skips, where node or the web
app's installed packages are missing (both scripts) or there is no Chrome
(the second). Nothing else runs them: the project has no test CI."""

import copy
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time
from datetime import datetime

import pytest

from src.api import routes
from src.scanner import index_outlook as io
from src.scanner import recent_performance as rp
from tests.test_index_outlook import (  # noqa: F401  (market is a fixture)
    AFTER_THE_CLOSE, DURING_THE_SESSION, frame, market, pattern, real, real_card, sessions, two_highs,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
CHECK = ROOT / "tests" / "web" / "index_outlook.check.cjs"
LAYOUT = ROOT / "tests" / "web" / "index_outlook.layout.cjs"
NEEDED = [FRONTEND / "node_modules" / name for name in (
    "typescript", "react", "react-dom", "clsx", "tailwind-merge", "next", "lucide-react", "tailwindcss", "postcss")]


def _chrome():
    """A Chrome or Chromium to measure the page in: $CHROME_BIN, the usual place on a Mac, or one on the path."""
    named = os.environ.get("CHROME_BIN")
    if named:
        return named if pathlib.Path(named).is_file() else None
    mac = pathlib.Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    if mac.is_file():
        return str(mac)
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        if shutil.which(name):
            return shutil.which(name)
    return None


CHROME = _chrome()
_no_node = shutil.which("node") is None or not all(p.exists() for p in NEEDED)
needs_node = pytest.mark.skipif(
    _no_node, reason="needs node and the web app's installed packages (npm install in frontend/)")
needs_chrome = pytest.mark.skipif(
    _no_node or CHROME is None,
    reason="needs node, the web app's installed packages, and Chrome or Chromium (or $CHROME_BIN) to measure the page")


def _server_cards() -> dict:
    highs, _, _ = two_highs()
    bearish = {"patterns": [pattern(highs, pattern_type="double_top", bias="bearish", confirmed=False,
                                    trigger_price=95.0, target_price=60.0)],
               "projections": [{"price": 121.0, "kind": "resistance", "label": "Double Top (unconfirmed)",
                                "reason": "Its two highs & the level <between> them"}],
               "support_levels": [{"price": 99.0, "touches": 1}], "resistance_levels": []}
    days = sessions(24 * 7 + 2)                      # ends on Tuesday 2026-11-17
    one_week = [100.0 if d.weekday() == 4 else 50.0 for d in days]
    one_week[-1] = 130.0
    return {
        "spy": real_card("SPY"),
        "qqq": real_card("QQQ"),
        "spy_still_open": real_card("SPY", now=DURING_THE_SESSION),
        "unreadable": io.outlook("IWM", "Russell 2000", None, None),
        "no_analysis": io.outlook("SPY", "S&P 500", real("SPY"), None, now=AFTER_THE_CLOSE),
        "two_bars": io.outlook("IWM", "Russell 2000", frame([100, 101]), None, now=AFTER_THE_CLOSE),
        "always_above": io.outlook("SPY", "S&P 500", frame([100.0 + i for i in range(260)]), {}, now=AFTER_THE_CLOSE),
        "bearish": io.outlook("QQQ", "Nasdaq 100", highs, bearish, now=AFTER_THE_CLOSE),
        "this_week": io.outlook("IWM", "Russell 2000", frame(one_week, days=days), {},
                                now=datetime(2026, 11, 17, 20, tzinfo=rp.ET)),
        "a_week_read_later": io.outlook("IWM", "Russell 2000", frame(one_week, days=days), {}, now=AFTER_THE_CLOSE),
    }


def _run(script, *args, timeout=180):
    return subprocess.run(["node", str(script), str(FRONTEND), *map(str, args)],
                          capture_output=True, text=True, timeout=timeout)


def _checks(r) -> int:
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
    assert "all ok" in r.stdout
    return int(r.stdout.strip().rsplit("(", 1)[1].split()[0])


def test_the_scripts_are_where_this_test_looks_for_them():
    assert CHECK.is_file() and LAYOUT.is_file()


def test_the_cards_handed_over_are_the_cases_they_claim_to_be():
    """The node scripts trust these: a case that quietly stopped being its case would check nothing."""
    c = _server_cards()
    assert c["spy"]["patterns"][0]["type"] == "double_bottom" and c["spy"]["patterns"][0]["confirmed"] is True
    assert c["spy"]["rsi"]["divergence"]["kind"] == "bullish" and c["spy"]["in_progress"] is False
    second = c["spy"]["rsi"]["divergence"]["second"]
    assert second["rsi_day"] != second["day"]                     # RSI's low a session from the price's
    assert [len(c["spy"]["levels"][side]) for side in ("above", "below")] == [3, 3]
    assert any(level["reason"] for level in c["spy"]["levels"]["above"])
    assert c["qqq"]["rsi"]["divergence"] is None and [p["confirmed"] for p in c["qqq"]["patterns"]] == [True, False]
    still_open = c["spy_still_open"]
    assert still_open["in_progress"] is True and [p["so_far"] for p in still_open["patterns"]] == [True, True]
    assert [a["under_way"] for a in still_open["averages"]] == [False, True, False]
    assert not any(p["so_far"] for p in c["spy"]["patterns"]) and not any(a["under_way"] for a in c["spy"]["averages"])
    assert c["unreadable"] == {"symbol": "IWM", "name": "Russell 2000", "ok": False,
                               "note": "Its daily bars could not be read."}
    assert c["no_analysis"]["analysis"] is False and c["no_analysis"]["patterns"] == []
    assert len(c["no_analysis"]["averages"]) == 3
    assert c["two_bars"]["averages"] == [] and c["two_bars"]["rsi"] == {"value": None, "divergence": None}
    assert c["two_bars"]["levels"] == {"above": [], "below": []}
    assert all(a["whole_history"] and a["above"] for a in c["always_above"]["averages"])
    assert c["always_above"]["analysis"] is True and c["always_above"]["patterns"] == []
    bear = c["bearish"]
    assert bear["rsi"]["divergence"]["kind"] == "bearish"
    assert [(p["bias"], p["confirmed"]) for p in bear["patterns"]] == [("bearish", False)]
    assert bear["patterns"][0]["to_target_pct"] < 0
    assert "&" in bear["levels"]["above"][0]["reason"] and "<" in bear["levels"]["above"][0]["reason"]
    assert "Support level (1 touch)" in [level["label"] for level in bear["levels"]["below"]]
    assert c["this_week"]["averages"][0]["distance_pct"] > 100    # a figure longer than usual: "+111.54%"
    week = c["this_week"]["averages"][-1]
    assert (week["unit"], week["periods"], week["whole_history"], week["under_way"]) == ("week", 1, False, True)
    later = c["a_week_read_later"]["averages"][-1]
    assert (later["unit"], later["periods"], later["whole_history"], later["under_way"]) == ("week", 1, False, False)
    json.dumps(c, allow_nan=False)


def _answers(tmp_path, market, cards=None):
    cards = _server_cards() if cards is None else cards
    market.bars["IWM"] = None                       # one index with no bars: the route's answer has a card that says so
    answer = market.get("/market/outlook").json()
    assert [card["ok"] for card in answer["indexes"]] == [True, True, False]
    answers = tmp_path / "answers.json"
    answers.write_text(json.dumps({"cards": cards, "answer": answer, "page_holds_seconds": routes._OUTLOOK_PAGE_HOLDS},
                                  allow_nan=False))
    return answers, cards


@needs_node
def test_the_page(tmp_path, market):
    answers, cards = _answers(tmp_path, market)
    with_answers, alone = _checks(_run(CHECK, answers)), _checks(_run(CHECK))
    assert alone >= 19
    # every server card was looked at, the route's answer on the page, and how long the page holds an answer
    assert with_answers == alone + len(cards) + 2


@needs_node
def test_the_script_fails_when_the_page_holds_an_answer_another_time_than_the_server_counts(tmp_path, market):
    """The age a card states for a price so far counts the time the page
    shows a whole answer before it asks again: the two figures are one."""
    answers, _ = _answers(tmp_path, market, cards={})
    told = json.loads(answers.read_text())
    assert told["page_holds_seconds"] == routes._OUTLOOK_PAGE_HOLDS == 600
    _checks(_run(CHECK, answers))
    for seconds in (300, 900, None):
        answers.write_text(json.dumps({**told, "page_holds_seconds": seconds}))
        r = _run(CHECK, answers)
        assert r.returncode != 0, seconds
        assert "FAILED: the page shows a whole answer just as long as the server counts on" in r.stderr, (seconds, r.stderr[-500:])


@needs_node
@pytest.mark.parametrize("name, spoil", [
    ("a pattern without its level", lambda c: c["patterns"][0].pop("level")),
    ("a pattern without its target", lambda c: c["patterns"][0].pop("target")),
    ("an average without its value", lambda c: c["averages"][0].pop("value")),
    ("an average without its side", lambda c: c["averages"][0].pop("above")),
    ("a divergence without its second reading", lambda c: c["rsi"]["divergence"].pop("second")),
    ("a level without its distance", lambda c: c["levels"]["above"][0].pop("distance_pct")),
    ("no price", lambda c: c.pop("price")),
    ("no day", lambda c: c.pop("day")),
    ("the sentences under another name", lambda c: c.update(sentences=c.pop("reading"))),
    ("a side sent as a word", lambda c: c["averages"][0].update(above="yes")),
    ("a confirmation sent as nothing", lambda c: c["patterns"][0].update(confirmed=None)),
    ("a price sent as text", lambda c: c.update(price="740.23")),
    ("a day sent with its time", lambda c: c.update(day="2026-12-24T05:00:00Z")),
    ("an average counted in months", lambda c: c["averages"][0].update(unit="month")),
    ("whether the session is over left out", lambda c: c.pop("in_progress")),
    ("whether there was an analysis left out", lambda c: c.pop("analysis")),
    ("the day an RSI reading was read on left out", lambda c: c["rsi"]["divergence"]["second"].pop("rsi_day")),
    ("whether a level is only crossed so far left out", lambda c: c["patterns"][0].pop("so_far")),
    ("so far said of a session that is over", lambda c: c["patterns"][0].update(so_far=True)),
    ("whether a run began in the session still open left out", lambda c: c["averages"][0].pop("under_way")),
    ("how many bars it was read from left out", lambda c: c.pop("sessions")),
])
def test_the_script_fails_when_the_server_stops_sending_what_the_page_reads(tmp_path, name, spoil):
    """A check that cannot fail checks nothing: hand it a card with a field the page reads gone."""
    card = copy.deepcopy(real_card("SPY"))
    spoil(card)
    answers = tmp_path / "answers.json"
    answers.write_text(json.dumps({"cards": {"spoiled": card}, "answer": {"ok": True, "indexes": [], "missing": [], "note": "n"},
                                   "page_holds_seconds": routes._OUTLOOK_PAGE_HOLDS}))
    r = _run(CHECK, answers)
    assert r.returncode != 0, name
    assert 'FAILED: server card "spoiled"' in r.stderr, (name, r.stderr[-500:])


@needs_node
def test_the_script_fails_without_the_web_app(tmp_path):
    r = subprocess.run(["node", str(CHECK), str(tmp_path)], capture_output=True, text=True, timeout=60)
    assert r.returncode != 0


# ---------------------------------------------------------------- the page, measured in a browser

FAULTS = [
    ("two columns of cards on a phone", "xl:grid-cols-2=>grid-cols-2", 320),
    ("two columns of cards on a tablet", "xl:grid-cols-2=>md:grid-cols-2", 768),
    ("three columns on a desktop", "xl:grid-cols-2=>xl:grid-cols-3", 1280),
    ("a card that will not shrink (the fault first seen: 26rem)", "min-w-0 rounded-lg=>min-w-[26rem] rounded-lg", 320),
    ("the long part of an average not on its own line on a phone", "basis-full =>", 320),
    ("the long part of an average not beside the rest on a wide screen", " sm:flex-1=>", 640),
    ("an average's parts that cannot wrap", "flex flex-wrap items-baseline gap-x-2=>flex items-baseline gap-x-2", 320),
    ("a part with a fixed width too narrow for its words", "min-w-24 whitespace-nowrap=>w-8 whitespace-nowrap", 320),
    ("a part without its least width", "min-w-24 whitespace-nowrap=>whitespace-nowrap", 320),
    ("a part too wide for the row", "min-w-14 =>min-w-40 ", 320),
    ("the two lists of levels side by side on a phone", "sm:grid-cols-2=>grid-cols-2", 320),
    ("the sentences on one line each", "space-y-1.5 text-xs leading-relaxed=>space-y-1.5 text-xs leading-relaxed whitespace-nowrap", 320),
    ("the averages in two columns", 'mt-1 text-xs" data-part="averages"=>mt-1 text-xs columns-2" data-part="averages"', 320),
    ("the page narrower than its space", "space-y-4=>space-y-4 max-w-md", 600),
]


def _measure(folder, pages, chrome=CHROME, **environment):
    (folder / "pages.json").write_text(json.dumps(pages))
    return subprocess.run(["node", str(LAYOUT), str(FRONTEND), str(folder / "pages.json"), str(chrome), str(folder / "chrome")],
                          capture_output=True, text=True, timeout=240, env={**os.environ, **environment})


@pytest.fixture(scope="module")
def measured(tmp_path_factory):
    """What the script says of every page the tests below ask about, from one
    start of Chrome: the server's cards, the hand-made ones, and each fault."""
    folder = tmp_path_factory.mktemp("layout")
    cards = _server_cards()
    words = io.build(lambda symbol: None, lambda bars: None)              # the page's fixed words, as the server has them
    (folder / "answers.json").write_text(json.dumps({"cards": cards, "answer": words}, allow_nan=False))
    pages = [{"name": "the server's cards", "answers": str(folder / "answers.json")}, {"name": "the hand-made cards"}]
    pages += [{"name": fault, "spoil": spoil} for fault, spoil, _ in FAULTS]
    r = _measure(folder, pages)
    found = folder / "chrome" / "results.json"
    assert found.is_file(), (r.stdout + r.stderr)[-3000:]
    results = json.loads(found.read_text())
    assert list(results) == [p["name"] for p in pages]
    assert r.returncode == 1                                             # the faults are among them
    return results, len(cards)


@needs_chrome
def test_the_page_measured_in_a_browser(measured):
    """Every server card, in real Chrome, from a 320 px phone to a 1536 px desktop."""
    results, cards = measured
    server, by_hand = results["the server's cards"], results["the hand-made cards"]
    assert server["ok"] is True, server["said"]
    assert server["said"].startswith(f"layout ok (12 widths, {cards} cards, "), server["said"]
    assert by_hand["ok"] is True and by_hand["said"].startswith("layout ok (12 widths, 4 cards, "), by_hand["said"]
    # measurements taken, not a page with nothing on it, and each page's own: four cards need fewer than ten
    server_took, by_hand_took = (int(page["said"].rsplit(", ", 1)[1].split()[0]) for page in (server, by_hand))
    assert server_took > 2000 and 500 < by_hand_took < server_took, (server["said"], by_hand["said"])


@needs_chrome
@pytest.mark.parametrize("fault, spoil, seen_at", FAULTS)
def test_the_measurement_fails_when_the_layout_is_broken(measured, fault, spoil, seen_at):
    """Each of these draws the same words with the same class names almost
    everywhere: only a measurement tells them from the page as meant."""
    found = measured[0][fault]
    assert found["ok"] is False, fault
    assert found["said"].startswith(f"FAILED at {seen_at} px: "), (fault, found["said"][-600:])
    assert "could not be measured" not in found["said"], (fault, found["said"])      # that is no fault found


def _stand_in_chrome(folder, body):
    """A program that is started like Chrome and writes down each start."""
    program = folder / "stand-in-chrome"
    program.write_text(f"#!{sys.executable} -I\nimport json, os, pathlib, signal, sys, time\n"
                       f"with open({str(folder / 'starts')!r}, 'a') as f:\n"
                       "    f.write(json.dumps([os.getpid(), sys.argv[1:]]) + '\\n')\n" + body)
    program.chmod(0o755)
    return program, lambda: [json.loads(line) for line in (folder / "starts").read_text().splitlines()]


@needs_node
def test_chrome_is_started_once_however_many_pages_there_are(tmp_path):
    # it answers for as many pages as it is handed, so the script goes on to its end however it hands them over
    chrome, starts = _stand_in_chrome(tmp_path, (
        "page = pathlib.Path(sys.argv[-1].removeprefix('file://')).read_text()\n"
        "handed = page.split('<script id=\"documents\" type=\"application/json\">')[1].split('</script>')[0]\n"
        "print('<pre id=\"result\">' + json.dumps([[None] * 12 for _ in json.loads(handed)]) + '</pre>')\n"))
    names = [f"page {i}" for i in range(16)]
    r = _measure(tmp_path, [{"name": name} for name in names], chrome=chrome)
    assert r.returncode == 1, r.stderr[-600:]
    results = json.loads((tmp_path / "chrome" / "results.json").read_text())
    assert list(results) == names                                        # it went through all of them
    assert {page["said"] for page in results.values()} == {"FAILED at 320 px: could not be measured: null"}
    assert len(starts()) == 1
    (_, arguments), = starts()
    assert "--headless=new" in arguments and "--host-resolver-rules=MAP * ~NOTFOUND" in arguments
    assert f"--user-data-dir={tmp_path / 'chrome' / 'chrome-profile'}" in arguments      # not the user's own


@needs_node
def test_a_chrome_that_measures_nothing_is_a_failure(tmp_path):
    chrome, _ = _stand_in_chrome(tmp_path, "print('<pre id=\"result\">pending</pre>')\n")
    r = _measure(tmp_path, [{"name": "a page"}], chrome=chrome)
    assert r.returncode == 1 and "Chrome gave no measurements" in r.stderr
    assert not (tmp_path / "chrome" / "results.json").exists()


@needs_node
def test_a_chrome_that_hangs_is_not_left_running(tmp_path):
    """One that did not end on the plain signal was found three hours later."""
    chrome, starts = _stand_in_chrome(tmp_path, "signal.signal(signal.SIGTERM, signal.SIG_IGN)\ntime.sleep(40)\n")
    began = time.monotonic()
    r = _measure(tmp_path, [{"name": "a page"}], chrome=chrome, LAYOUT_CHROME_MS="1500")
    assert r.returncode == 1 and "ETIMEDOUT" in r.stderr, r.stderr[-600:]
    assert time.monotonic() - began < 30
    (pid, _), = starts()
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
