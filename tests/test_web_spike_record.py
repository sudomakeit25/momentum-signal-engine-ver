"""What the Spike Watch page says of its failed breakouts and breakdowns
(frontend/src/lib/spike-record.ts) from the server's own answer, by
tests/web/spike_record.check.cjs. The page's check is skipped where node or the
web app's packages are missing; no browser is started."""

import json
import pathlib
import shutil
import subprocess
from datetime import datetime

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from src.scanner import scorecard as sc
from src.scanner.spike_reversal import detect_failed_break

ROOT = pathlib.Path(__file__).resolve().parent.parent
FRONTEND, CHECK = ROOT / "frontend", ROOT / "tests" / "web" / "spike_record.check.cjs"
NEEDED = [FRONTEND / "node_modules" / name for name in ("typescript", "react", "react-dom", "clsx", "tailwind-merge", "lucide-react", "class-variance-authority")]
ASKED = "/scorecard?days=90&refresh=false"           # the page's request: the check compares it with the hook's
LOSS = 3.0
LIVE = {"failed_breakout": (596, 298, 0.10), "failed_breakdown": (639, 294, -0.13)}     # on 2026-12-27


def records(first="2026-11-10", **signals):
    """The Scorecard's records from `first` to 2026-12-24, the newest first, with
    `signals`: kind=(closes on record, how many went the signaled way, the average in %)."""
    days = [str(d.date()) for d in pd.bdate_range(first, "2026-12-24")][::-1]
    out = []
    for kind, (n, right, avg) in signals.items():
        win = (avg * n + LOSS * (n - right)) / right          # with the losses they average to avg
        out += [{"id": f"{kind}{i}", "ts": f"{days[i % len(days)]}T10:30:00-05:00", "date": days[i % len(days)], "symbol": f"S{i}", "kind": kind,
                 "direction": "down" if kind == "failed_breakout" else "up", "price": 10.0, "outcome": {"eod": win if i < right else -LOSS}} for i in range(n)]
    return out


@pytest.fixture
def ask(monkeypatch):
    """The server's answer to `address` with these records, on 2026-12-27; ask.fetched counts the times it went for new results."""
    from src.main import app

    class Now(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 27, 20, 0, tzinfo=tz)
    monkeypatch.setattr(sc, "datetime", Now)

    def ask(rows, address=ASKED):
        monkeypatch.setattr(sc, "_load", lambda: rows)
        got = TestClient(app).get(address)
        assert got.status_code == 200, got.text
        return got.json()
    ask.fetched = []
    monkeypatch.setattr(sc, "refresh_outcomes", lambda *a, **k: ask.fetched.append(1))
    return ask


def test_the_page_says_how_the_failed_breaks_have_done(ask, tmp_path, monkeypatch):
    if not shutil.which("node") or not all(p.exists() for p in NEEDED):
        pytest.skip("node or the web app's packages are not installed")
    n = 400
    good, flat = (n, 260, 0.5), (n, 200, 0.0)
    other = {"breakout": (300, 200, 1.0), "volume_ignition": (300, 240, 2.0)}
    open_, old = {**records(failed_breakdown=(1, 1, 5.0))[0], "id": "open", "outcome": {}}, {**records(failed_breakout=(1, 1, 5.0))[0], "id": "old", "date": "2026-09-01"}
    cards = {
        "live": records(**LIVE), "turned": records(**dict(reversed(LIVE.items()))), "amid": records(**other, **LIVE), "with_open_and_old": [old, open_, *records(**LIVE)],
        "later": records(first="2026-11-27", **LIVE), "many": records(failed_breakout=(1236, 618, 0.0), failed_breakdown=LIVE["failed_breakdown"]),
        "good": records(failed_breakout=good, failed_breakdown=good), "one": records(failed_breakout=good, failed_breakdown=flat), "other": records(failed_breakout=flat, failed_breakdown=good),
        "one_often_for_nothing": records(failed_breakout=(n, 188, -0.27), failed_breakdown=(n, 228, 0.17)),
        "one_alone": records(failed_breakout=good), "at_the_limits": records(failed_breakout=(n, 216, 0.2), failed_breakdown=(n, 216, 0.2)),
        "share_over": records(failed_breakout=(n, 220, 0.2), failed_breakdown=(n, 220, 0.2)), "average_over": records(failed_breakout=(n, 200, 0.21), failed_breakdown=(n, 200, 0.21)),
        "often_and_losing": records(failed_breakout=(n, 260, -0.8), failed_breakdown=(n, 260, -0.8)),
        "few": records(failed_breakout=(99, 90, 5.0), failed_breakdown=(100, 40, -0.4)), "too_few": records(failed_breakout=(99, 90, 5.0), failed_breakdown=(12, 12, 5.0)),
        "empty": [], "no_closes": [{**r, "outcome": {}} for r in records(**LIVE)],
    }
    given = tmp_path / "cards.json"
    answers = {name: ask(rows) for name, rows in cards.items()}
    monkeypatch.setattr(sc, "_older", lambda: 1 / 0)
    answers["unread"] = ask(cards["live"])                  # the alerts put away cannot be read
    answers["none_read"] = ask([])
    assert answers["unread"]["whole"] is answers["none_read"]["whole"] is False and answers["unread"]["total_alerts"] > answers["none_read"]["total_alerts"] == 0
    given.write_text(json.dumps({"asked": ASKED, "cards": answers}))
    r = subprocess.run(["node", str(CHECK), str(FRONTEND), str(given)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
    assert "13 checks passed" in r.stdout


def test_opening_the_page_does_not_make_the_server_fetch_prices(ask):
    answer = ask(records(**LIVE))
    assert not ask.fetched and answer["first_date"] == "2026-11-10"
    assert ask(records(**LIVE), "/scorecard?days=90")["summary"] == answer["summary"] and ask.fetched == [1]        # the Scorecard page does


def test_a_failed_fetch_leaves_the_answer_as_it_stands(ask, monkeypatch):
    def down(*a, **k):
        raise RuntimeError("no prices")
    monkeypatch.setattr(sc, "refresh_outcomes", down)
    assert ask(records(**LIVE), "/scorecard?days=90")["first_date"] == "2026-11-10"


def test_the_names_and_the_directions_are_the_detectors():
    """The sentence says that the price should fall after a failed breakout and rise after a failed breakdown."""
    at = pd.date_range("2026-12-23 14:30", periods=5, freq="5min", tz="UTC")

    def session(*closes):
        return pd.DataFrame({"open": [closes[0], *closes[:-1]], "high": [c + 0.01 for c in closes], "low": [c - 0.01 for c in closes], "close": closes, "volume": 1000.0}, index=at)
    up, down = detect_failed_break("X", session(9.9, 10.1, 10.2, 10.1, 9.9), 10.0, 9.0), detect_failed_break("X", session(9.1, 8.9, 8.8, 8.9, 9.1), 10.0, 9.0)
    assert (up["kind"], up["direction"]) == ("failed_breakout", "down") and (down["kind"], down["direction"]) == ("failed_breakdown", "up")
