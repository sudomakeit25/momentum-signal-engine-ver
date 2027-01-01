"""The last session in the chart page's Probability map (what it said, what
happened), drawn from the server's own answers by
tests/web/probability_map.check.cjs. Skipped where node or the web app's
packages are missing; no browser is started."""

import json
import pathlib
import shutil
import subprocess

import numpy as np
import pandas as pd
import pytest

from src.scanner import probability_map as pm

ROOT = pathlib.Path(__file__).resolve().parent.parent
FRONTEND, CHECK = ROOT / "frontend", ROOT / "tests" / "web" / "probability_map.check.cjs"
NEEDED = [FRONTEND / "node_modules" / name for name in ("typescript", "react", "react-dom", "clsx", "tailwind-merge")]


def answers() -> dict:
    """The server's map of a made-up stock whose last session, Monday
    2026-12-28, went as given; it closed at `before` on Thursday the 24th."""
    rng = np.random.default_rng(5)
    past = pd.bdate_range(end="2026-12-24", periods=600, tz="America/New_York")
    walked = np.exp(np.cumsum(rng.normal(0, 0.05, 600)))

    def of(before, high, low, close):
        c = walked / walked[-1] * before
        d = pd.DataFrame({"open": c, "high": c * 1.03, "low": c * 0.97, "close": c, "volume": 1e6}, index=past)
        day = pd.DataFrame({"open": before, "high": high, "low": low, "close": close, "volume": 1e6},
                           index=[pd.Timestamp("2026-12-28", tz="America/New_York")])
        out = pm.build(pd.concat([d, day]))
        assert out["data_ok"] and out["calibration"]
        return {"symbol": "CLSK", **out, "in_progress": False, "earnings": {"known": False, "date": None, "sessions_away": None}, "live": None}

    return {"calm": of(5.29, 5.395, 5.08, 5.34), "both": of(5.98, 6.84, 5.632, 5.7), "jump": of(6.24, 7.79, 5.99, 7.64),
            "crash": of(13.48, 13.6, 9.34, 12.1), "cheap": of(0.55, 0.57, 0.54, 0.56)}


def test_the_strip_says_what_the_server_sends(tmp_path):
    if not shutil.which("node") or not all(p.exists() for p in NEEDED):
        pytest.skip("node or the web app's packages are not installed")
    given = tmp_path / "answers.json"
    given.write_text(json.dumps(answers(), allow_nan=False))
    r = subprocess.run(["node", str(CHECK), str(FRONTEND), str(given)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
    assert "16 checks passed" in r.stdout
