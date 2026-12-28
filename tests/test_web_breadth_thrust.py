"""The Index Outlook page's breadth thrust, drawn from the server's own answers
by tests/web/breadth_thrust.check.cjs. Skipped where node or the web app's
packages are missing; no browser is started."""

import json
import pathlib
import shutil
import subprocess
from datetime import date

import pytest

from src.scanner import breadth_thrust as bt
from tests.test_breadth_thrust import MONDAY, THURSDAY, TUESDAY, WEDNESDAY, env  # noqa: F401  (env is a fixture)

ROOT = pathlib.Path(__file__).resolve().parent.parent
FRONTEND, CHECK = ROOT / "frontend", ROOT / "tests" / "web" / "breadth_thrust.check.cjs"
NEEDED = [FRONTEND / "node_modules" / name for name in ("typescript", "react", "react-dom", "clsx", "tailwind-merge")]

FALL = (0.44, 0.385)
RISE = (*FALL, 0.45, 0.51, 0.55, 0.57, 0.58, 0.585, 0.593)              # seven sessions after the fall


@pytest.fixture
def answers(env, monkeypatch):  # noqa: F811
    """What the server says in every state the card has."""
    from src.data import sessions as calendar

    def after(last, *avg, now=None):
        """The averages end so at the close of `last`; asked in that evening, or in the one of `now`."""
        env.redis.data.clear(), env.restart(), env.share.clear()
        env.follow(last, *avg)
        env.run(last)
        env.at(now or last, 18)
        return env.view()
    env.at(MONDAY, 10)
    out = {
        "first": env.view(),
        "armed": after(THURSDAY, *RISE), "low": after(THURSDAY, *FALL), "far": after(THURSDAY, *RISE[:3]),
        "last": after(TUESDAY, *RISE, 0.595, 0.60), "close": after(TUESDAY, *RISE, 0.60, 0.609),
        "fired": after(TUESDAY, *RISE, 0.61, 0.63), "thin": after(TUESDAY, *RISE, 0.61, 0.62), "rose": after(WEDNESDAY, *RISE, 0.61, 0.62, 0.63),
        "missed": after(WEDNESDAY, *RISE, 0.60, 0.609, 0.58), "edge": after(TUESDAY, *RISE, 0.60, 0.6147),
        "over": after(WEDNESDAY, *FALL, 0.45, *[0.50] * 8), "lapsed": after(WEDNESDAY, *RISE, 0.58, 0.57, 0.56, 0.55),
        "long_ago": after(WEDNESDAY, *RISE, 0.61, 0.62, *[0.55] * 25),
        "again": after(WEDNESDAY, *RISE, 0.61, 0.63, *[0.55] * 8, 0.47, 0.385, 0.45, 0.52, *[0.50] * 10),        # it fired, and the next fall came to nothing
        "never": after(WEDNESDAY, *[0.52] * 5),
        "behind": after(THURSDAY, *RISE, now=MONDAY), "far_behind": after(THURSDAY, *RISE, now=WEDNESDAY),
    }
    after(date(2026, 10, 16), *RISE[:8])                                 # a fall that is older than the sessions shown
    env.run(WEDNESDAY)
    out["older"] = env.view()
    after(THURSDAY, *RISE)
    env.calendar_to = date(2026, 12, 1)
    for name, fresh in (("_known", None), ("_closes", {}), ("_retry_at", 0.0)):
        monkeypatch.setattr(calendar, name, fresh)
    out["lost"] = env.view()
    env.redis.broken = {"get"}
    env.restart()
    out["unread"] = env.view()
    return out


def test_the_states_are_what_they_are_called(answers):
    of = lambda key: {name: a["now"] and a["now"][key] for name, a in answers.items()}
    assert {name: s for name, s in of("state").items() if s != "armed"} == {
        "first": None, "unread": None, "fired": "fired", "thin": "fired", "rose": "fired", "missed": "close", **dict.fromkeys(("over", "lapsed", "long_ago", "again", "older", "never"), "waiting")}
    assert {name: n for name, n in of("left").items() if n} == {"armed": 3, "low": 10, "far": 9, "last": 1, "close": 1, "edge": 1, "over": 1, "behind": 3, "far_behind": 3, "lost": 3}
    assert [name for name, a in answers.items() if not a["ok"]] == ["unread"] and bt.SHOWN == 40
    assert {name: a["now"]["fired"]["clear"] for name, a in answers.items() if a["now"] and a["now"]["state"] == "fired"} == {"fired": True, "thin": False, "rose": True}


def test_the_card_draws_what_the_server_sends(answers, tmp_path):
    if not shutil.which("node") or not all(p.exists() for p in NEEDED):
        pytest.skip("node or the web app's packages are not installed")
    given = tmp_path / "answers.json"
    given.write_text(json.dumps(answers))
    r = subprocess.run(["node", str(CHECK), str(FRONTEND), str(given)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
    assert "20 checks passed" in r.stdout
