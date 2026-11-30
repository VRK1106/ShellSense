import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from shellsense.services import app_launcher  # noqa: E402
from shellsense.services.math_parser import evaluate_math  # noqa: E402


@pytest.fixture(autouse=True)
def fake_start_menu(monkeypatch):
    monkeypatch.setattr(app_launcher, "_index", {
        "visual studio code": r"C:\sm\Visual Studio Code.lnk",
        "word": r"C:\sm\Word.lnk",
        "google chrome": r"C:\sm\Google Chrome.lnk",
        "google chrome beta": r"C:\sm\Google Chrome Beta.lnk",
    })


def test_builtin_preview_and_execute():
    assert evaluate_math("open notepad") == (True, "Press Enter to open Notepad")
    assert evaluate_math("open notepad", execute=True) == (True, "Opened File: notepad.exe|Notepad")


def test_start_menu_prefers_shortest_and_alias():
    assert evaluate_math("launch chrome", execute=True)[1].endswith(r"Google Chrome.lnk|Google Chrome")
    assert "Visual Studio Code.lnk" in evaluate_math("open vs code", execute=True)[1]


def test_needs_explicit_prefix_and_known_target():
    assert evaluate_math("notepad xyz") == (False, None)
    assert evaluate_math("open qqqzzz999") == (False, None)


def test_preview_never_launches(monkeypatch):
    monkeypatch.setattr(os, "startfile", lambda *a: (_ for _ in ()).throw(AssertionError("launched")), raising=False)
    assert evaluate_math("open word")[0] is True
