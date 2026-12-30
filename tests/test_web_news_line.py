"""The line of news at the top of every page, drawn from the server's own answer
by tests/web/news_line.check.cjs. Skipped where node or the web app's packages
are missing; no browser is started."""

import json
import os
import pathlib
import shutil
import subprocess
from datetime import date

import pytest

from src.scanner import news_line as nl
from tests.test_news_line import article, at, feeds  # noqa: F401  (feeds is a fixture)

ROOT = pathlib.Path(__file__).resolve().parent.parent
FRONTEND, CHECK = ROOT / "frontend", ROOT / "tests" / "web" / "news_line.check.cjs"
NEEDED = [FRONTEND / "node_modules" / name for name in ("typescript", "react", "react-dom", "clsx", "tailwind-merge", "lucide-react", "tailwindcss")]


def test_the_page_draws_what_the_server_sends(feeds, calendar, tmp_path):  # noqa: F811
    if not shutil.which("node") or not all(p.exists() for p in NEEDED):
        pytest.skip("node or the web app's packages are not installed")
    calendar({date(2027, 1, 1): None})
    feeds["articles"] = [article("Oil & bitcoin: the S&P 500's <week>", when="Wed, 30 Dec 2026 02:41:00 GMT", source="MarketWatch", link="https://www.marketwatch.com/x?a=1&b=2"),
                         article("Stocks seesaw as traders brace for Fed minutes: Live updates", when="Wed, 30 Dec 2026 14:41:00 GMT")]
    answer = tmp_path / "answer.json"
    answer.write_text(json.dumps(nl.view(at(2026, 12, 30, 9, 50))))
    r = subprocess.run(["node", str(CHECK), str(FRONTEND), str(answer)], capture_output=True, text=True, timeout=120, env={**os.environ, "TZ": "America/Chicago"})
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
    assert "17 checks passed" in r.stdout


def test_it_stands_on_every_page_under_the_prices():
    frame = (FRONTEND / "src" / "app" / "layout.tsx").read_text()
    assert "<TickerBar />\n            <NewsLine />\n            {children}\n" in frame
