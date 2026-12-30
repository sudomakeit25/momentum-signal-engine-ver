"""The strip of prices at the top of every page, drawn from the server's own
answer by tests/web/price_strip.check.cjs. Skipped where node or the web app's
packages are missing; no browser is started."""

import json
import pathlib
import shutil
import subprocess

import pytest

from tests.test_price_strip import TEN, bars, feed  # noqa: F401  (feed is a fixture)

ROOT = pathlib.Path(__file__).resolve().parent.parent
FRONTEND, CHECK = ROOT / "frontend", ROOT / "tests" / "web" / "price_strip.check.cjs"
NEEDED = [FRONTEND / "node_modules" / name for name in ("typescript", "react", "react-dom", "clsx", "tailwind-merge")]
CLOSES = [(686.70, 690.126), (620.0, 612.0), (250.0, 250.0), (480.0, 480.5), (188.23, 188.22), (406.25, 455.0), (231.4, 232.1), (662.65, 660.0),
          (86310.93, 88123.456), (3041.24, 2950.0)]


def test_the_page_draws_what_the_server_sends(feed, tmp_path):  # noqa: F811
    if not shutil.which("node") or not all(p.exists() for p in NEEDED):
        pytest.skip("node or the web app's packages are not installed")
    feed["bars"] = {symbol: bars(*closes) for symbol, closes in zip(TEN, CLOSES)}
    given = tmp_path / "rows.json"
    given.write_text(json.dumps(feed["get"]().json()))
    r = subprocess.run(["node", str(CHECK), str(FRONTEND), str(given)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
    assert "4 checks passed" in r.stdout


def test_the_page_has_no_list_of_its_own():
    """The server's list decides: a second one here could only leave symbols out."""
    source = (FRONTEND / "src" / "components" / "layout" / "ticker-bar.tsx").read_text()
    assert not [s for s in TEN if f'"{s}"' in source] and '"/scan"' not in source
