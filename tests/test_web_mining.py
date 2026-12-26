"""The web's Mining Earnings page, drawn from the server's own answer by
tests/web/mining.check.cjs. Skipped where node or the web app's packages are
missing; no browser is started."""

import json
import pathlib
import shutil
import subprocess

import pytest

from src.scanner import mining_earnings as me
from tests.test_mining_earnings import NOW, env  # noqa: F401  (env is a fixture)

ROOT = pathlib.Path(__file__).resolve().parent.parent
FRONTEND, CHECK = ROOT / "frontend", ROOT / "tests" / "web" / "mining.check.cjs"
NEEDED = [FRONTEND / "node_modules" / name for name in ("typescript", "react", "react-dom", "clsx", "tailwind-merge", "lucide-react")]


def test_the_page_draws_what_the_server_sends(env, tmp_path):  # noqa: F811
    if not shutil.which("node") or not all(p.exists() for p in NEEDED):
        pytest.skip("node or the web app's packages are not installed")
    answer = tmp_path / "answer.json"
    answer.write_text(json.dumps(me.view(NOW)))
    r = subprocess.run(["node", str(CHECK), str(FRONTEND), str(answer)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
    assert "17 checks passed" in r.stdout
