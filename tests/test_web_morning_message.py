"""The Notifications page's Morning message card, drawn from the server's own
answer by tests/web/morning_message.check.cjs. Skipped where node or the web
app's packages are missing; no browser is started."""

import json
import pathlib
import shutil
import subprocess

import pytest

from src.notifications import morning_message as mm
from tests.test_morning_message import MONDAY, env  # noqa: F401  (env is a fixture)

ROOT = pathlib.Path(__file__).resolve().parent.parent
FRONTEND, CHECK = ROOT / "frontend", ROOT / "tests" / "web" / "morning_message.check.cjs"
NEEDED = [FRONTEND / "node_modules" / name for name in ("typescript", "react", "react-dom", "clsx", "tailwind-merge", "lucide-react")]


def test_the_card_shows_what_the_server_sends(env, tmp_path):  # noqa: F811
    if not shutil.which("node") or not all(p.exists() for p in NEEDED):
        pytest.skip("node or the web app's packages are not installed")
    answer = tmp_path / "answer.json"
    answer.write_text(json.dumps(mm.preview(MONDAY)))
    r = subprocess.run(["node", str(CHECK), str(FRONTEND), str(answer)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
    assert "7 checks passed" in r.stdout
