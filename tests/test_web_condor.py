"""The web's arithmetic for sold condors (frontend/src/lib/condor.ts), held
against the server's own, and the two parts of the Options Builder that show it,
by tests/web/condor.check.cjs. Skipped where node or the web app's packages are
missing; no browser is started."""

import json
import pathlib
import random
import shutil
import subprocess
from dataclasses import asdict

import pytest

from src.trading.options_strategies import OptionLeg, _limits, _pnl, _premium, build_strategy

ROOT = pathlib.Path(__file__).resolve().parent.parent
FRONTEND, CHECK = ROOT / "frontend", ROOT / "tests" / "web" / "condor.check.cjs"
NEEDED = [FRONTEND / "node_modules" / name for name in ("typescript", "react", "react-dom", "clsx", "tailwind-merge")]


def premiums():
    for option in ("call", "put"):
        for price in (0.01, 0.6, 5.26, 100, 680.84, 1e7):
            for part in (0.3, 0.5, 0.85, 0.95, 1, 1.02, 1.3, 2, 3):
                strike = round(price * part, 4)
                for days in (1, 7, 20, 45, 365, 1100):
                    for volatility in (1, 5, 24, 40, 96.5, 250, 500):
                        yield [option, strike, price, days, volatility, _premium(price, strike, option, days, volatility)]


def trades(rng):
    """Condors, strangles, and from one to four options thrown together."""
    def option(kind, side, strike):
        return OptionLeg(kind, strike, rng.randint(1, 2000) / 100, side)
    for i in range(600):
        a, b, c, d = sorted(rng.sample(range(40, 320), 4))
        legs = [
            [option("put", "buy", a / 2), option("put", "sell", b / 2), option("call", "sell", c / 2), option("call", "buy", d / 2)],
            [option("put", "sell", b / 2), option("call", "sell", c / 2)],
            [option(rng.choice(["call", "put"]), rng.choice(["buy", "sell"]), rng.choice([a, b, c, d]) / 2) for _ in range(rng.randint(1, 4))],
        ][i % 3]
        most, least, even = _limits(legs, 0, 100)
        yield {
            "legs": [asdict(leg) for leg in legs],
            "credit": round(sum(leg.premium * (1 if leg.side == "sell" else -1) for leg in legs), 2),
            "most": most, "least": least, "even": even,
            "made": [[at, round(_pnl(at, legs, 0, 100), 2)] for at in (0, 19.99, 35, 62.25, 80, 100, 131.07, 400)],
        }


def test_condors_and_strangles_as_the_server_has_them(tmp_path):
    if not shutil.which("node") or not all(p.exists() for p in NEEDED):
        pytest.skip("node or the web app's packages are not installed")
    sent = {
        "premiums": list(premiums()),
        "trades": list(trades(random.Random(8))),
        "qqq": build_strategy("iron_condor", 680.84, 45, 24),
        "clsk": build_strategy("iron_condor", 5.26, 45, 96),
        "wild": build_strategy("iron_condor", 5.26, 1100, 250),
        "day": build_strategy("iron_condor", 100, 1, 300),
        "jumped": {f"{way} {kind}": _premium(680.84 * by, strike, kind, 45, 24)
                   for way, by in (("up", 1.1), ("down", 0.9)) for kind, strike in (("put", 645), ("call", 715))},
    }
    answers = tmp_path / "answers.json"
    answers.write_text(json.dumps(sent))
    r = subprocess.run(["node", str(CHECK), str(FRONTEND), str(answers)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
    assert "42 checks passed" in r.stdout
