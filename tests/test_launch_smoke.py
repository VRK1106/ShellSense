"""Launches the real app (Windows, real Qt platform): it survives startup, and icons open the bar.

Runs a copy of src/ with its own records, instance name and hotkey, so it neither needs the
user's running copy to be closed nor touches its data.
"""
import json
import os
import shutil
import subprocess
import sys
import time

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

LAUNCHER = """
import sys, runpy
sys.path.insert(0, r'{src}')
from shellsense.core import single_instance
single_instance.ensure_single_instance.__defaults__ = ('ShellSense_Smoke_{pid}',)
sys.argv = ['main.py'] + sys.argv[1:]
runpy.run_path(r'{main}', run_name='__main__')
"""

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows-only app")


class App:
    def __init__(self, home):
        self.home = home
        src = home / "src"
        shutil.copytree(os.path.join(ROOT, "src"), src, ignore=shutil.ignore_patterns("*.json", "*.log", "__pycache__"))
        (home / "preferences.json").write_text(json.dumps({"welcomed": True, "hotkey": "Alt+Shift+Space"}))
        self.script = home / "launch.py"
        self.script.write_text(LAUNCHER.format(src=src, main=src / "main.py", pid=os.getpid()))
        self.processes = []

    def launch(self, *args):
        env = {k: v for k, v in os.environ.items() if k not in ("QT_QPA_PLATFORM", "PYTHONPATH")}
        p = subprocess.Popen([sys.executable, str(self.script), *args], cwd=str(self.home),
                             env=dict(env, PYTHONFAULTHANDLER="1"),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.processes.append(p)
        return p

    def log(self):
        path = self.home / "shellsense.log"
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def wait_for(self, text, count=1, seconds=20):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.log().count(text) >= count:
                return True
            time.sleep(0.1)
        return False


@pytest.fixture
def app(tmp_path):
    running = App(tmp_path)
    yield running
    for p in running.processes:
        if p.poll() is None:
            p.kill()
            p.wait()


SHOWN = "Window shown and focused."


def test_sign_in_start_is_silent_and_icons_open_the_bar(app):
    first = app.launch("--background")
    assert app.wait_for("Starting Event Loop"), app.log()[-1500:]
    time.sleep(2)
    assert first.poll() is None, app.log()[-1500:]
    assert SHOWN not in app.log()

    assert app.launch("--background").wait(20) == 0
    time.sleep(0.5)
    assert SHOWN not in app.log()

    assert app.launch().wait(20) == 0
    assert app.wait_for(SHOWN, 1, 5)

    # A second click keeps the bar open; it never toggles it away.
    assert app.launch().wait(20) == 0
    assert app.wait_for(SHOWN, 2, 5)
    assert "Window hidden." not in app.log()
    assert first.poll() is None


def test_first_click_on_an_icon_opens_the_bar(app):
    p = app.launch()
    assert app.wait_for(SHOWN), app.log()[-1500:]
    time.sleep(1)
    assert p.poll() is None
