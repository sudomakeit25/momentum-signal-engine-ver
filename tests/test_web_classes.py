"""Every size and spacing class the web app uses is one its Tailwind knows,
checked by tests/web/classes.check.cjs. `pt-18` was not: on a phone the top of
every page lay under the bar with the menu button. No browser is started."""

import pathlib
import shutil
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
FRONTEND, CHECK = ROOT / "frontend", ROOT / "tests" / "web" / "classes.check.cjs"


def test_the_web_app_s_size_and_spacing_classes_exist():
    if not shutil.which("node") or not (FRONTEND / "node_modules" / "tailwindcss").exists():
        pytest.skip("node or the web app's packages are not installed")
    r = subprocess.run(["node", str(CHECK), str(FRONTEND)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
    assert r.stdout.strip().endswith("classes known")


def test_a_page_starts_below_the_phone_s_top_bar():
    """The bar is fixed over the page: 3.5rem high, and the page keeps 1rem of space under it."""
    bar = (FRONTEND / "src/components/layout/sidebar.tsx").read_text()
    frame = (FRONTEND / "src/app/layout.tsx").read_text()
    assert 'className="fixed left-0 right-0 top-0 z-50 flex h-14 ' in bar and " md:hidden" in bar
    assert 'className="min-h-screen p-4 pt-[4.5rem] md:ml-60 md:p-6 md:pt-6"' in frame
