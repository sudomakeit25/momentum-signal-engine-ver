"""The web's Next Green Day page, drawn from the server's own answers by
tests/web/next_green.check.cjs. Skipped where node or the web app's packages
are missing; no browser is started."""

import json
import pathlib
import shutil
import subprocess
from datetime import date, datetime, time as dtime

import pytest

from src.scanner import next_green as ng
from src.scanner import next_green_record as rec
from tests.test_next_green_record import AT, DAYS, MONDAY, THURSDAY, TUESDAY, env  # noqa: F401  (env is a fixture)

ROOT = pathlib.Path(__file__).resolve().parent.parent
FRONTEND, CHECK = ROOT / "frontend", ROOT / "tests" / "web" / "next_green.check.cjs"
NEEDED = [FRONTEND / "node_modules" / name for name in ("typescript", "react", "react-dom", "clsx", "tailwind-merge", "lucide-react", "class-variance-authority")]
SUNDAY = date(2026, 12, 27)


@pytest.fixture
def answers(env):  # noqa: F811
    """What the server says before anything is saved, after the first evening, at six moments around the session after
    thirteen evenings, when a stock's prices came in late, and when it first starts during a session. HUT never trades
    before the open."""
    run = DAYS[AT[THURSDAY] - 12:AT[THURSDAY] + 1]
    early = lambda day, hour, minute: env.trades.update(
        {s: (float(env.bars[s][AT[day], 0]), datetime.combine(day, dtime(hour, minute), tzinfo=rec.ET)) for s in (*ng.TRACKED, "AAPL") if s != "HUT"})
    out = {"none": rec.view("CLSK", env.at(run[0], 12, 0))}
    env.evening(run[0])
    out["first"] = rec.view("CLSK", env.now)
    for day in run[1:]:
        early(day, 8, 59)
        env.morning(day)
        env.evening(day)
    sunday = env.at(SUNDAY, 14, 0)
    out.update({s: rec.view(s, sunday) for s in ("CLSK", "AAPL", "ZZZZ")})
    early(MONDAY, 8, 14)
    before = env.at(MONDAY, 8, 30)
    out.update(before_open=rec.view("CLSK", before), not_traded=rec.view("HUT", before))
    env.trades_fail, env.clock = True, env.clock + rec.TRADES_KEPT + 1
    out["failed"] = rec.view("CLSK", env.at(MONDAY, 8, 32))
    env.trades_fail = False
    env.morning(MONDAY)
    during = env.at(MONDAY, 11, 0)
    out.update(open=rec.view("CLSK", during), open_none=rec.view("HUT", during), over=rec.view("CLSK", env.at(MONDAY, 16, 10)))
    env.missing.add(("IREN", MONDAY))
    env.evening(MONDAY)
    env.missing.clear()
    out["late"] = rec.view("IREN", env.at(MONDAY, 17, 0))
    env.redis.data.clear(), rec._mem.update(rec._start())
    env.evening(TUESDAY, 10, 0)
    out["started_late"] = rec.view("CLSK", env.at(TUESDAY, 10, 5))
    return out


def test_the_page_draws_what_the_server_sends(answers, tmp_path):
    if not shutil.which("node") or not all(p.exists() for p in NEEDED):
        pytest.skip("node or the web app's packages are not installed")
    given = tmp_path / "answers.json"
    given.write_text(json.dumps(answers))
    r = subprocess.run(["node", str(CHECK), str(FRONTEND), str(given)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
    assert "24 checks passed" in r.stdout
