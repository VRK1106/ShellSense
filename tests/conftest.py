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


@pytest.fixture(autouse=True)
def _own_records(tmp_path, monkeypatch):
    """From source the app keeps its records in the repo folder; tests must never touch those."""
    from shellsense.core import config, config_manager, db, preferences
    for name in ("SNIPPETS_PATH", "FILE_SHORTCUTS_PATH", "COMMANDS_PATH"):
        path = str(tmp_path / f"{name.lower()}.json")
        monkeypatch.setattr(config, name, path)
        monkeypatch.setattr(config_manager, name, path)
    monkeypatch.setattr(preferences, "PREFERENCES_PATH", str(tmp_path / "preferences.json"))
    monkeypatch.setattr(db, "DEFAULT_DB_PATH", str(tmp_path / "default.db"))
    monkeypatch.setattr(db.DatabaseManager, "_instance", None)
