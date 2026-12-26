"""The web app wakes the sleeping backend: frontend/src/app/api/wake/route.ts. No network."""

import pathlib
import shutil
import subprocess

import pytest

FRONTEND = pathlib.Path(__file__).resolve().parent.parent / "frontend"


def test_the_route():
    if not shutil.which("node") or not (FRONTEND / "node_modules" / "typescript").exists():
        pytest.skip("node or the web app's packages are not installed")
    check = pathlib.Path(__file__).resolve().parent / "web" / "wake.check.cjs"
    r = subprocess.run(["node", str(check), str(FRONTEND)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
    assert "7 checks passed" in r.stdout
