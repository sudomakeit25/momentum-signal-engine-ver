"""The web's graph for the Recent performance card.

The web app has no test runner of its own, so the checks are a node script
(tests/web/recent_performance_graph.check.cjs) that compiles the TypeScript
in memory, checks the helpers that decide what is drawn, and draws the real
component with React's server renderer. This test runs it, and hands it
answers made by the server's own code, so the graph is checked against what
the server really sends and not against a hand-made copy.

Skipped where node or the web app's installed packages are missing."""

import json
import pathlib
import shutil
import subprocess

import pytest

from src.scanner import recent_performance as rp
from tests.test_recent_performance import SHOWN, TINY, bars, flat_then

ROOT = pathlib.Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
CHECK = ROOT / "tests" / "web" / "recent_performance_graph.check.cjs"
NEEDED = [FRONTEND / "node_modules" / name for name in ("typescript", "react", "react-dom", "clsx", "tailwind-merge")]

needs_node = pytest.mark.skipif(
    shutil.which("node") is None or not all(p.exists() for p in NEEDED),
    reason="needs node and the web app's installed packages (npm install in frontend/)")


def _answer(moves, sessions=None, in_progress=False, base=100.0):
    s = rp.summarize(bars(flat_then(moves, base=base)), sessions or len(moves))
    assert s is not None
    return {**s, "in_progress": in_progress}


def _boom(*a, **kw):
    raise RuntimeError("no runs")


def _server_answers(monkeypatch) -> dict:
    forty = [(1 if i % 3 else -1) * (1 + i / 10) for i in range(40)]
    out = {
        "shown": _answer(SHOWN),
        "shown_still_trading": _answer(SHOWN, in_progress=True),
        "forty": _answer(forty, 40),
        "twenty": _answer(forty, 20),
        "two": _answer([1, -1], 2),
        "level_days": _answer([3, 0, 0, -2, 0, 4, 4, -1]),
        "tiny_moves": _answer(TINY),
        "nothing_moved": _answer([0] * 6),
        "all_green_and_before": _answer([1] * 12, 10),
        "red_run_began_before": _answer([-1, -1, -1, -1, 1, 1], 4),
        "under_a_dollar": _answer([3, 3, -2, 5], base=0.1234),
    }

    with monkeypatch.context() as m:          # only this change is undone: the suite's own stand-ins stay
        m.setattr(rp, "turns", _boom)
        out["runs_failed"] = _answer(SHOWN)
    return out


def _route_answers(monkeypatch) -> dict:
    """What the route sends the card, market data and headlines stood in for."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.api import routes
    from src.data import client, news
    data = {"CLSK": bars(flat_then(SHOWN)), "SPY": bars(flat_then([-0.2] * 10))}
    app = FastAPI()
    app.include_router(routes.router)
    get = lambda n: TestClient(app).get("/recent-performance/CLSK", params={"sessions": n}).json()   # noqa: E731
    with monkeypatch.context() as m:
        m.setattr(client, "get_multi_bars",
                  lambda symbols, days=200, **kw: {s: data[s] for s in symbols if s in data})
        m.setattr(news, "headlines_between", lambda *a, **kw: [])
        rp._cache.clear()
        out = {"ten": get(10), "forty": get(40), "two": get(2)}
        m.setattr(rp, "turns", _boom)
        rp._cache.clear()
        out["runs_failed"] = get(10)
    rp._cache.clear()
    return out


def _run(*args):
    return subprocess.run(["node", str(CHECK), str(FRONTEND), *map(str, args)],
                          capture_output=True, text=True, timeout=180)


def test_the_check_script_is_where_this_test_looks_for_it():
    assert CHECK.is_file()


def test_the_answers_handed_over_are_the_cases_they_claim_to_be(monkeypatch):
    """The node script trusts these: a case that quietly stopped being its case would check nothing."""
    a = _server_answers(monkeypatch)
    shape = lambda d: [(b["colour"], b["days"]) for b in d["turns"]["blocks"]]     # noqa: E731
    assert shape(a["shown"]) == [("red", 2), ("green", 4), ("red", 2), ("green", 2)]
    assert a["shown_still_trading"]["in_progress"] is True and a["shown"]["in_progress"] is False
    assert len(a["forty"]["rows"]) == 40 and len(a["twenty"]["rows"]) == 20 and len(a["two"]["rows"]) == 2
    assert ("level", 2) in shape(a["level_days"]) and shape(a["nothing_moved"]) == [("level", 6)]
    assert a["tiny_moves"]["up_days"] == 4 and a["tiny_moves"]["down_days"] == 3
    assert a["all_green_and_before"]["turns"]["current"]["began_earlier"] is True
    assert a["red_run_began_before"]["turns"]["longest_red"]["began_earlier"] is True
    assert a["under_a_dollar"]["rows"][-1]["close"] < 1
    assert a["runs_failed"]["turns"] is None and len(a["runs_failed"]["rows"]) == 10
    assert rp.summarize(bars(flat_then(SHOWN)), 10)["turns"] is not None       # the stand-in was put back
    json.dumps(a, allow_nan=False)
    c = _route_answers(monkeypatch)
    assert [len(c[k]["rows"]) for k in ("ten", "forty", "two", "runs_failed")] == [10, 40, 2, 10]
    assert all(d["data_ok"] is True and d["symbol"] == "CLSK" for d in c.values())
    assert shape(c["ten"]) == [("red", 2), ("green", 4), ("red", 2), ("green", 2)]
    assert c["runs_failed"]["turns"] is None and c["forty"]["turns"] is not None
    assert [x["symbol"] for x in c["ten"]["compared"]] == ["SPY"]
    assert rp.turns is not _boom and not rp._cache
    json.dumps(c, allow_nan=False)


def _checks(r) -> int:
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
    assert "all ok" in r.stdout
    return int(r.stdout.strip().rsplit("(", 1)[1].split()[0])


@needs_node
def test_the_graph_on_the_page(tmp_path, monkeypatch):
    cases, cards = _server_answers(monkeypatch), _route_answers(monkeypatch)
    answers = tmp_path / "answers.json"
    answers.write_text(json.dumps({"answers": cases, "cards": cards}, allow_nan=False))
    with_answers, alone = _checks(_run(answers)), _checks(_run())
    assert alone >= 60
    # every server answer was looked at, the owner's ten sessions on their own, and every route answer in the card
    assert with_answers == alone + len(cases) + 1 + len(cards)


@needs_node
def test_the_script_fails_when_a_server_answer_and_the_graph_disagree(tmp_path, monkeypatch):
    """A check that cannot fail checks nothing: hand it an answer whose runs do not match its days."""
    a = _server_answers(monkeypatch)
    wrong = a["shown"]
    wrong["turns"]["blocks"][0]["colour"] = "green"            # the first two days are red
    answers = tmp_path / "answers.json"
    answers.write_text(json.dumps({"answers": {"shown": wrong}, "cards": {}}))
    r = _run(answers)
    assert r.returncode != 0
    assert 'server answer "shown"' in r.stderr
