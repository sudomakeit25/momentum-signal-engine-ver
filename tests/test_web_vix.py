"""The web's two cards on the size of the next day, drawn from the server's own
answers by tests/web/vix.check.cjs. Skipped where node or the web app's
packages are missing; no browser is started."""

import json
import math
import pathlib
import random
import shutil
import subprocess
from datetime import date, datetime

import pandas as pd
import pytest

from src.scanner import vix_range as vr
from tests.test_vix_range import ET, calendar, ending, spx_file, vix_file, walk  # noqa: F401  (calendar is a fixture)

ROOT = pathlib.Path(__file__).resolve().parent.parent
FRONTEND, CHECK = ROOT / "frontend", ROOT / "tests" / "web" / "vix.check.cjs"
NEEDED = [FRONTEND / "node_modules" / name for name in ("typescript", "react", "react-dom", "clsx", "tailwind-merge")]


def made_up(seed=6):
    """Fifteen years of a VIX, an index whose days follow it, and two stocks: one that follows it and one with quiet and wild
    spells of its own. No real figure is in it."""
    draw = random.Random(seed).random
    noise = lambda: (draw() + draw() + draw() + draw() - 2) * math.sqrt(3)                 # close to a bell curve, never past 3.5
    days = ending(date(2026, 12, 24), 3900)
    level, own, vix, moves = 0.0, 0.0, [], {"SPX": [], "CLSK": [], "NVDA": []}
    for _ in days:
        level, own = 0.97 * level + 0.075 * noise(), 0.97 * own + 0.06 * noise()
        vix.append(round(17 * math.exp(level), 2))
        moves["SPX"].append(vix[-1] / 21 * noise())
        moves["NVDA"].append(vix[-1] / 8 * noise())
        moves["CLSK"].append(5 * math.exp(own) * noise())
    vix1d = {d: round(v * 0.8 * math.exp(0.1 * noise()), 2) for d, v in zip(days, vix) if d >= date(2022, 5, 13)}
    return dict(zip(days, vix)), vix1d, {name: walk(days, m, 1000.0) for name, m in moves.items()}


@pytest.fixture
def answers(monkeypatch, calendar):  # noqa: F811
    """What the server says on a Sunday after such years."""
    from src.data import client
    vix, vix1d, closes = made_up()
    files = {"VIX": vix_file(vix), "VIX1D": vix_file(vix1d), "SPX": spx_file(closes["SPX"])}
    closes["SPY"] = {d: v / 10 for d, v in list(closes["SPX"].items())[-60:]}

    def bars(symbol, days=0):
        rows = [(d, v) for d, v in closes[symbol].items() if d >= date(2021, 12, 23)]
        return pd.DataFrame({"close": [v for _, v in rows]}, index=pd.to_datetime([f"{d}T05:00:00Z" for d, _ in rows]))
    monkeypatch.setattr(vr, "get_bytes", lambda url, most, seconds: files[url.rsplit("/", 1)[1].split("_")[0]])
    monkeypatch.setattr(vr, "_mem", {})
    monkeypatch.setattr(client, "get_bars", bars)
    now = datetime(2026, 12, 27, 6, 0, tzinfo=ET)
    return {"vix": vr.view(now), "CLSK": vr.stock_view("CLSK", now), "NVDA": vr.stock_view("NVDA", now)}


def test_what_was_put_in_is_found(answers):
    """The index's days were made in step with the VIX, one stock's too, the other's with its own spells alone."""
    typical = [z["typical_pct"] for z in answers["vix"]["size"]["zones"]]
    assert None not in typical and typical == sorted(typical) and typical[4] > 2 * typical[0]
    assert (answers["NVDA"]["vix_word"], answers["CLSK"]["vix_word"], answers["CLSK"]["own_word"]) == ("a lot", "nothing", "a little")
    assert max(z["up_pct"] for z in answers["vix"]["size"]["zones"]) < 60


def test_the_cards_draw_what_the_server_sends(answers, tmp_path):
    if not shutil.which("node") or not all(p.exists() for p in NEEDED):
        pytest.skip("node or the web app's packages are not installed")
    given = tmp_path / "answers.json"
    given.write_text(json.dumps(answers))
    r = subprocess.run(["node", str(CHECK), str(FRONTEND), str(given)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
    assert "17 checks passed" in r.stdout
