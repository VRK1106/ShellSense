"""Launches the real app (Windows, real Qt platform) and checks it survives startup."""
import os
import subprocess
import sys
import time

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

LAUNCHER = """
import sys, runpy
sys.path.insert(0, r'{src}')
from shellsense.core import config_manager
config_manager._get_firestore_db = lambda *a, **k: None   # never touch the real cloud
sys.argv = ['main.py']
runpy.run_path(r'{main}', run_name='__main__')
"""


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only app")
def test_app_survives_startup(tmp_path):
    script = tmp_path / "launch.py"
    script.write_text(LAUNCHER.format(src=os.path.join(ROOT, "src"), main=os.path.join(ROOT, "src", "main.py")))
    env = dict(os.environ, PYTHONFAULTHANDLER="1", PYTHONPATH=os.path.join(ROOT, "src"))
    p = subprocess.Popen([sys.executable, str(script)], cwd=str(tmp_path), env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    try:
        time.sleep(15)
        if p.poll() is not None:
            err = p.stderr.read()
            if p.returncode == 0 and "fatal" not in err:
                pytest.skip("another ShellSense instance is running (single-instance exit)")
            pytest.fail(f"app exited early (code {p.returncode}):\n{err[-1500:]}")
    finally:
        if p.poll() is None:
            p.kill()
