"""The web's import of a broker's file on the Journal page (tests/web/broker_file.check.cjs
reads the files, tests/web/my_trades.check.cjs pairs and shows the trades), and the
alerts it matches them to (GET /scorecard/alerts). The pages are skipped where node or
the web app's packages are missing; no browser is started."""

import pathlib
import shutil
import subprocess

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import routes
from src.notifications import alert_mute, map_alerts
from src.scanner import buy_check, group_moves, overnight_picks, scorecard, wide_v

ROOT = pathlib.Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
NEEDED = [FRONTEND / "node_modules" / name for name in ("typescript", "react", "react-dom", "clsx", "tailwind-merge", "lucide-react")]


@pytest.mark.parametrize("name, count", [("broker_file", 50), ("my_trades", 61)])
def test_the_import(name, count):
    if not shutil.which("node") or not all(p.exists() for p in NEEDED):
        pytest.skip("node or the web app's packages are not installed")
    r = subprocess.run(["node", str(ROOT / "tests" / "web" / f"{name}.check.cjs"), str(FRONTEND)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
    assert f"{count} checks passed" in r.stdout


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(routes.router)
    return TestClient(app)


def record(**more):
    return {"symbol": "CLSK", "kind": "breakout", "direction": "up", "price": 12.5, "ts": "2026-12-21T09:35:00-05:00", **more}


def alerts(client, monkeypatch, *records):
    monkeypatch.setattr(scorecard, "_load", lambda store=None: list(records))
    got = client.get("/scorecard/alerts")
    assert got.status_code == 200
    return got.json()["alerts"]


def test_the_alerts_oldest_first_at_the_time_they_went_out(client, monkeypatch):
    got = alerts(
        client, monkeypatch,
        record(ts="2026-12-22T09:35:00-05:00", direction="down"),
        record(),
        record(kind="higher_low", logged_at="2026-12-21T09:52:00-05:00"),           # stamped with its bar's start
        record(kind="v_bottom", ts="2026-12-21T16:00:00-05:00", logged_at="2026-12-21T17:10:00-05:00"),   # with the close
        record(kind="range_breakout"))                                              # an old one: no time of its own, 20 minutes after its bar's start
    assert got == [["CLSK", "breakout", 1, 1797863700, 12.5], ["CLSK", "higher_low", 1, 1797864720, 12.5], ["CLSK", "range_breakout", 1, 1797864900, 12.5],
                   ["CLSK", "v_bottom", 1, 1797891000, 12.5], ["CLSK", "breakout", 0, 1797950100, 12.5]]


@pytest.mark.parametrize("spoiled", [
    {"ts": "never"}, {"price": None}, {"price": "high"}, {"kind": None}, {"symbol": ...}, {"kind": ...}, {"direction": ...}, {"price": ...}, {"ts": ...},
    {"kind": "higher_low", "logged_at": "late"}, {"ts": 5}], ids=str)
def test_a_spoiled_record_is_left_out_alone(client, monkeypatch, spoiled):
    bad = {k: v for k, v in record(**spoiled).items() if v is not ...}
    assert alerts(client, monkeypatch, bad, record()) == [["CLSK", "breakout", 1, 1797863700, 12.5]]


def test_no_record_no_alerts(client, monkeypatch):
    assert alerts(client, monkeypatch) == []


def test_it_gives_the_kinds_that_go_to_telegram_and_none_that_are_only_measured(client, monkeypatch):
    """The page tells the user which kinds count: each scanner's own name for what it sends is asked for here,
    so that a new kind cannot be left out of both."""
    sent = alert_mute.SENT_KINDS | {wide_v.WIDE_KIND, "v_bottom", overnight_picks.KIND, overnight_picks.BIG_KIND} | {f"deep_dip_{int(level)}" for level in map_alerts.DIP_LEVELS}
    assert scorecard.TELEGRAM_KINDS == sent
    measured = {buy_check.KIND, "premarket_gap", "volume_ignition", "failed_breakout", "failed_breakdown", "exhaustion_top", "capitulation_low",
                *(f"{group}_move" for group in group_moves.groups())}
    got = alerts(client, monkeypatch, *(record(kind=kind) for kind in sorted(sent | measured)))
    assert {row[1] for row in got} == sent


def test_the_journal_takes_no_trades_from_the_apps_broker_account(client):
    """It would have written the paper account's trades into a journal that anybody can read."""
    assert client.post("/journal/import-alpaca").status_code in (404, 405)
    assert not any("alpaca" in route.path for route in routes.router.routes if route.path.startswith("/journal"))
