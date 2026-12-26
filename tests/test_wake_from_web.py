"""The web app wakes the sleeping backend: frontend/src/app/api/wake/route.ts,
called by Vercel on the schedule in frontend/vercel.json. No network."""

import json
import pathlib
import re
import shutil
import subprocess
from datetime import datetime, time, timedelta, timezone

import pytest

from src import keepalive

FRONTEND = pathlib.Path(__file__).resolve().parent.parent / "frontend"
VERCEL = json.loads((FRONTEND / "vercel.json").read_text())
JOBS = [tuple(int(n) for n in c["schedule"].split()[:2]) for c in VERCEL["crons"]]     # (minute, hour), UTC


def test_the_route():
    if not shutil.which("node") or not (FRONTEND / "node_modules" / "typescript").exists():
        pytest.skip("node or the web app's packages are not installed")
    check = pathlib.Path(__file__).resolve().parent / "web" / "wake.check.cjs"
    r = subprocess.run(["node", str(check), str(FRONTEND)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
    assert "8 checks passed" in r.stdout


def test_the_file_sets_the_schedule_and_nothing_else():
    """Anything else in it changes how the whole site is built or served."""
    assert set(VERCEL) == {"$schema", "crons"} and "trailingSlash" not in (FRONTEND / "next.config.mjs").read_text()


def test_each_job_calls_the_route_once_a_day_at_most():
    """Vercel's free plan refuses the whole deployment for a job that could run twice a day."""
    assert (FRONTEND / "src/app/api/wake/route.ts").exists() and {c["path"] for c in VERCEL["crons"]} == {"/api/wake"}
    assert all(set(c) == {"path", "schedule"} and re.fullmatch(r"\d{1,2} \d{1,2} \* \* 1-5", c["schedule"]) for c in VERCEL["crons"])
    assert all(m < 60 and h < 24 for m, h in JOBS) and len(set(JOBS)) == len(JOBS) <= 100


def test_calls_are_turned_away_until_the_backends_day_opens():
    """In New York's winter the jobs of 8:00 UTC come at 3:00: the backend would be up twice every morning."""
    opens = re.search(r"const OPENS = (\d+);", (FRONTEND / "src/app/api/wake/route.ts").read_text())
    assert time(int(opens[1])) == keepalive.DEFAULT_START


WINTER, SUMMER = datetime(2026, 12, 28, tzinfo=timezone.utc), datetime(2027, 6, 28, tzinfo=timezone.utc)       # Mondays


def new_york(monday, day, runs):
    """The New York times, in the hours in which the backend keeps itself awake, of runs at (hour, minute) UTC."""
    when = sorted(monday + timedelta(days=day, hours=h, minutes=m) for h, m in runs)
    return [w.astimezone(keepalive.ET).time() for w in when if keepalive.in_window(w)]


@pytest.mark.parametrize("monday", [WINTER, SUMMER], ids=["winter", "summer"])
@pytest.mark.parametrize("missed", [None, *range(len(JOBS))])
@pytest.mark.parametrize("minute", [0, 59])
def test_the_backend_is_up_within_the_first_hour_even_if_one_call_is_missed(monday, missed, minute):
    """On the free plan a job runs at any minute of the hour it is set for."""
    for day in range(5):
        times = new_york(monday, day, [(h, minute) for i, (_, h) in enumerate(JOBS) if i != missed])
        assert time(4, 0) <= times[0] < time(5, 0)              # from then on the backend holds itself awake
        assert missed is not None or {t.hour for t in times} >= set(range(4, 16))


@pytest.mark.parametrize("monday", [WINTER, SUMMER], ids=["winter", "summer"])
def test_a_plan_that_keeps_to_the_minute_wakes_it_as_the_window_opens(monday):
    assert new_york(monday, 0, [(h, m) for m, h in JOBS])[:2] == [time(4, 0), time(4, 30)]
