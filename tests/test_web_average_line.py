"""The box "Under its 20-day average?" of the Next Green Day page, drawn from
the server's own answers by tests/web/average_line.check.cjs. Skipped where
node or the web app's packages are missing; no browser is started."""

import json
import pathlib
import shutil
import subprocess
from datetime import date, timedelta

import pytest

from src.scanner import average_line as al

ROOT = pathlib.Path(__file__).resolve().parent.parent
FRONTEND, CHECK = ROOT / "frontend", ROOT / "tests" / "web" / "average_line.check.cjs"
NEEDED = [FRONTEND / "node_modules" / name for name in ("typescript", "react", "react-dom", "clsx", "tailwind-merge")]


def answers() -> dict:
    """What the server says of made-up closes, one a day up to Monday, 2026-12-28."""
    def of(closes):
        got = al.read(closes, [date(2026, 12, 28) - timedelta(days=i) for i in range(len(closes))][::-1])
        return {"ok": True, "symbol": "CLSK", "note": None, **got}
    # over it for 25 closes, then the sign; a month later the price is `then` times what it was
    spell = lambda then: [10.0] * 24 + [9.0] + [9.0 * then] * 21
    many = sum((spell(then) for then in (0.8, 0.7, 1.0, 1.2, 1.0, 0.9, 1.1) * 3), [])
    quiet = [10.0] * 30
    return {
        "over": of(many + [10.0] * 24 + [11.0]),
        "sign": of(many + [10.0] * 24 + [9.5]),
        "sign_runs_on": of(many + [10.0] * 24 + [9.5, 9.4, 9.3]),
        "no_new_sign": of(many + [10.0] * 24 + [9.5, 9.4, 11.0, 11.0, 9.0]),
        "first_over": of(many + [10.0] * 24 + [9.5, 9.4, 11.0]),
        "falling": of([100 * 0.99 ** i for i in range(60)]),
        "first_ever": of(quiet + [9.5]),
        "quiet": of(quiet),
        "once": of(quiet + spell(0.7)[24:]),
        "few": of(spell(1.0) + spell(1.1)),
        "close_by": of([10.0] * 24 + [9.998]),
        "closer": of([10.0] * 24 + [9.9998]),
        "cheap": of([0.55] * 24 + [0.56]),
        "cheap_under": of([0.55] * 24 + [0.531]),
    }


def test_the_box_says_what_the_server_sends(tmp_path):
    if not shutil.which("node") or not all(p.exists() for p in NEEDED):
        pytest.skip("node or the web app's packages are not installed")
    given = tmp_path / "answers.json"
    given.write_text(json.dumps(answers()))
    r = subprocess.run(["node", str(CHECK), str(FRONTEND), str(given)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
    assert "9 checks passed" in r.stdout
