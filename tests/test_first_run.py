"""A new install: no sign-up, working commands, anonymous feedback, a changeable hotkey."""
from types import SimpleNamespace

import pytest

from shellsense.core import config, hotkey, preferences, startup


@pytest.fixture(autouse=True)
def prefs(tmp_path, monkeypatch):
    path = tmp_path / "preferences.json"
    monkeypatch.setattr(preferences, "PREFERENCES_PATH", str(path))
    return path


def test_new_install_can_run_every_predictable_command(tmp_path, monkeypatch):
    from shellsense.services.brain_service import get_brain
    monkeypatch.setattr(config, "COMMANDS_PATH", str(tmp_path / "missing.json"))
    commands = config.load_safe_commands()
    brain = get_brain()
    brain.load_model()
    assert set(brain.le.classes_) - {"NEUTRAL", "QUIT_PROGRAM"} <= set(commands)


def test_user_commands_override_builtin_ones(tmp_path, monkeypatch):
    path = tmp_path / "commands.json"
    path.write_text('{"OPEN_CALCULATOR": "mycalc.exe"}')
    monkeypatch.setattr(config, "COMMANDS_PATH", str(path))
    commands = config.load_safe_commands()
    assert commands["OPEN_CALCULATOR"] == "mycalc.exe"
    assert commands["LOCK_SCREEN"] == config.BUILTIN_COMMANDS["LOCK_SCREEN"]


def feedback(share):
    from shellsense.ui.interface import ShellSenseUI
    window = SimpleNamespace(feedback_share_checkbox=SimpleNamespace(isChecked=lambda: share),
                             last_category="Snippets", last_query="copy email", last_output="me@example.com",
                             selected_rating=4)
    return ShellSenseUI._feedback_payload(window, "")


def test_feedback_hides_query_and_answer_unless_shared():
    private = feedback(share=False)
    assert "copy email" not in private.values() and "me@example.com" not in private.values()
    assert feedback(share=True)["query"] == "copy email"


def test_feedback_never_has_identity_or_blank_answers():
    payload = feedback(share=False)
    assert not {"name", "email"} & set(payload)
    assert all(payload.values())  # the form rejects blank answers


def test_preferences_keep_other_keys(prefs):
    preferences.set_pref("preferred_shell", "WSL (wsl.exe)")
    preferences.set_pref("welcomed", True)
    assert preferences.get_pref("preferred_shell") == "WSL (wsl.exe)"
    assert preferences.get_pref("missing", "x") == "x"


def test_hotkey_choice_is_saved_and_bad_values_fall_back():
    assert hotkey.current_hotkey() == hotkey.DEFAULT_HOTKEY
    preferences.set_pref("hotkey", "Ctrl+Alt+Space")
    assert hotkey.current_hotkey() == "Ctrl+Alt+Space"
    preferences.set_pref("hotkey", "nonsense")
    assert hotkey.current_hotkey() == hotkey.DEFAULT_HOTKEY


def test_fallback_hook_understands_every_hotkey_name():
    import keyboard
    for name in hotkey.HOTKEYS:
        keyboard.parse_hotkey(name.lower())


def test_installed_app_starts_without_a_script_argument(monkeypatch):
    monkeypatch.setattr(startup.sys, "frozen", True, raising=False)
    assert startup.launch_command().endswith('.exe"') and "main.py" not in startup.launch_command()
