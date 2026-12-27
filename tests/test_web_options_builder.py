"""The web's Options Builder, drawn from the server's own answers by
tests/web/options_builder.check.cjs. Skipped where node or the web app's
packages are missing; no browser is started."""

import json
import pathlib
import shutil
import subprocess

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import routes

ROOT = pathlib.Path(__file__).resolve().parent.parent
FRONTEND, CHECK = ROOT / "frontend", ROOT / "tests" / "web" / "options_builder.check.cjs"
NEEDED = [FRONTEND / "node_modules" / name for name in ("typescript", "react", "react-dom", "clsx", "tailwind-merge", "lucide-react")]


def test_the_page_draws_what_the_server_sends(tmp_path):
    if not shutil.which("node") or not all(p.exists() for p in NEEDED):
        pytest.skip("node or the web app's packages are not installed")
    app = FastAPI()
    app.include_router(routes.router)
    api = TestClient(app)

    def ask(key, price, days=45, volatility=24):
        return api.get(f"/options/strategy/{key}", params={"stock_price": price, "days": days, "volatility": volatility})
    typed = [(p, 45, 40) for p in (0, 0.0099, 0.01, 100, 1e7, 1e7 + 1)] + [(100, d, 40) for d in (0, 1, 45.5, 1100, 1101)] + [(100, 45, v) for v in (0, 0.99, 1, 500, 500.01)]
    sent = {key: ask(key, 680.84).json() for key in ("iron_condor", "long_call", "covered_call")}
    sent |= {"cheap": ask("covered_call", 0.6).json(), "cheap_condor": ask("iron_condor", 5.26, 30, 96).json(), "strategies": api.get("/options/strategies").json(), "taken": [[*t, ask("long_call", *t).status_code == 200] for t in typed]}
    answers = tmp_path / "answers.json"
    answers.write_text(json.dumps(sent))
    r = subprocess.run(["node", str(CHECK), str(FRONTEND), str(answers)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
    assert "18 checks passed" in r.stdout
