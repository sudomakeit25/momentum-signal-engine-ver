"""The web's Filings and Halts page, drawn from the server's own answer by
tests/web/filings.check.cjs. Skipped where node or the web app's packages are
missing; no browser is started."""

import json
import pathlib
import shutil
import subprocess
from datetime import datetime

import pytest

from src.data import sec_filings, trade_halts
from src.notifications import event_alerts as ev
from tests.test_sec_filings import NOW, REAL
from tests.test_trade_halts import feed

ROOT = pathlib.Path(__file__).resolve().parent.parent
FRONTEND, CHECK = ROOT / "frontend", ROOT / "tests" / "web" / "filings.check.cjs"
NEEDED = [FRONTEND / "node_modules" / name for name in ("typescript", "react", "react-dom", "clsx", "tailwind-merge", "next", "lucide-react")]


def test_the_page_draws_what_the_server_sends(monkeypatch, tmp_path):
    if not shutil.which("node") or not all(p.exists() for p in NEEDED):
        pytest.skip("node or the web app's packages are not installed")
    halts = trade_halts.parse(feed(
        ("ZZZZ", "T12", "12/24/2026", "16:50:00.000", "", "", ""),
        ("CLSK", "LUDP", "12/24/2026", "10:32:15.000", "12/24/2026", "10:32:15", "10:37:15"),
        ("YYYY", "LUDP", "12/24/2026", "11:00:00.000", "12/24/2026", "11:00:00", "11:05:00")))
    monkeypatch.setattr(trade_halts, "current", lambda: {"ok": True, **halts, "read_at": "2026-12-26T09:00:00-05:00", "error": None})
    monkeypatch.setattr(ev, "followed", lambda: {"stocks": ["CLSK"], "others": []})
    monkeypatch.setattr(ev, "_mem", {**ev._start(), "companies": {"CLSK": sec_filings.parse("CLSK", REAL, NOW)},
                                     "read_at": {"CLSK": "2026-12-26T08:55-05:00", "GONE": "2026-12-26T01:00-05:00"}})
    answer = tmp_path / "answer.json"
    answer.write_text(json.dumps(ev.view(datetime(2026, 12, 26, 9, 0, tzinfo=ev.ET))))
    r = subprocess.run(["node", str(CHECK), str(FRONTEND), str(answer)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
    assert "22 checks passed" in r.stdout
