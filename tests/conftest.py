"""Safety net for every test: real system actions and network calls must never run."""
import os
import sys
import urllib.request

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))


@pytest.fixture(autouse=True)
def _no_real_side_effects(monkeypatch):
    from shellsense.services import system_tuner

    def boom(*a, **k):
        raise AssertionError("real side effect attempted during a test")
    monkeypatch.setattr(system_tuner, "clean_temp_files", boom)
    monkeypatch.setattr(system_tuner, "disable_startup_app", boom)
    monkeypatch.setattr(urllib.request, "urlopen", boom)
