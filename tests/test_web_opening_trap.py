"""The Scorecard page's opening trap, drawn from the server's own answers by
tests/web/opening_trap.check.cjs. Skipped where node or the web app's packages
are missing; no browser is started."""

import json
import pathlib
import shutil
import subprocess
from datetime import date, timedelta

import pytest

from src.data import sessions as calendar
from src.scanner import opening_trap as ot, scorecard
from tests.test_opening_trap import KEPT, MONDAY, THURSDAY, TUESDAY, WEDNESDAY, env  # noqa: F401  (env is a fixture)

ROOT = pathlib.Path(__file__).resolve().parent.parent
FRONTEND, CHECK = ROOT / "frontend", ROOT / "tests" / "web" / "opening_trap.check.cjs"
NEEDED = [FRONTEND / "node_modules" / name for name in ("typescript", "react", "react-dom", "clsx", "tailwind-merge", "lucide-react", "class-variance-authority")]


@pytest.fixture
def answers(env):  # noqa: F811
    """What the server says before the first session, when its morning is over, and then while the calendar cannot be read,
    after one and after four, after sixty that pass and sixty that do not, long after those, on a first day without a
    trade, after sixty without one and sixty with hardly any, and when its record cannot be read."""
    env.at(MONDAY, 8)
    out = {"before": env.view()}
    env.at(MONDAY)
    env.calendar_to = date(2026, 1, 1)
    out["lost"] = env.view()
    env.calendar_to, calendar._retry_at = date(2099, 1, 1), 0.0
    out["due"] = env.view()
    for n, day in enumerate((MONDAY, TUESDAY, WEDNESDAY, THURSDAY)):
        env.run(day)
        if n in (0, 3):
            out[("one", "", "", "four")[n]] = env.view()

    def after(*pcts):
        """A session for each of these, with one trade of that result; None: without one."""
        days = [str(ot.SINCE + timedelta(days=n)) for n in range(len(pcts))]
        one = {"symbol": "CLSK", "up": True, "in": "9:55", "price": 5.0, "stop": 4.9, "goal": 5.4, "out": "11:00", "exit": 5.0, "how": "time"}
        env.redis.data[KEPT] = scorecard._pack([{"id": d, "date": d, "stocks": 14, "trades": [] if p is None else [{**one, "pct": p}]} for d, p in zip(days, pcts)])
        env.restart()
        env.at(ot.SINCE, 8)
        return env.view()
    out.update(holds=after(*[0.9, 0.3] * 30), fails=after(*[2.0, -1.9] * 30), later=after(*[0.9, 0.3] * 30, *[-3.0] * 40), quiet=after(None),
               none=after(*[None] * 60), few=after(*[5.0] * 9, *[None] * 51))
    env.redis.broken = {"get"}
    env.restart()
    out["unread"] = env.view()
    assert out["unread"]["ok"] is False and date.fromisoformat(out["four"]["latest"]) == THURSDAY
    return out


def test_the_page_draws_what_the_server_sends(answers, tmp_path):
    if not shutil.which("node") or not all(p.exists() for p in NEEDED):
        pytest.skip("node or the web app's packages are not installed")
    given = tmp_path / "answers.json"
    given.write_text(json.dumps(answers))
    r = subprocess.run(["node", str(CHECK), str(FRONTEND), str(given)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
    assert "22 checks passed" in r.stdout
