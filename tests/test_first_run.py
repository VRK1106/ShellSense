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


def test_start_with_windows_runs_the_installed_app_in_the_background(monkeypatch):
    monkeypatch.setattr(startup.sys, "frozen", True, raising=False)
    assert startup.launch_command().endswith('.exe" --background') and "main.py" not in startup.launch_command()


@pytest.mark.parametrize("ours", [True, False])
def test_old_start_with_windows_value_gets_the_background_flag(monkeypatch, ours):
    import winreg
    key_path = r"Software\ShellSenseTest"
    monkeypatch.setattr(startup, "RUN_KEY", key_path)
    old = startup._app_command().swapcase() if ours else '"C:\\Other\\ShellSense.exe"'
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            winreg.SetValueEx(key, startup.VALUE_NAME, 0, winreg.REG_SZ, old)
        startup.upgrade_run_value()
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            assert winreg.QueryValueEx(key, startup.VALUE_NAME)[0] == (startup.launch_command() if ours else old)
    finally:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key_path)


@pytest.mark.parametrize("text, seconds, words", [
    ("shutdown in 1 hour", 3600, "in 1 hour"),
    ("shut down in 90 minutes", 5400, "in 1 hour 30 minutes"),
    ("shutdown in 45 seconds", 45, "in 45 seconds"),
])
def test_scheduled_shutdown_asks_and_names_the_delay(text, seconds, words):
    from shellsense.services.executor import CommandExecutor
    for intent in ("POWER_OFF_TIMER", "SHUTDOWN_TIMER"):
        assert CommandExecutor.is_destructive(intent)
        assert CommandExecutor.get_destructive_description(intent, text).endswith(words)
    assert CommandExecutor.shutdown_delay_seconds(text) == seconds


@pytest.mark.parametrize("text", ["shutdown at 10 pm", "shutdown at 22:30", "shutdown at 10", "shutdown later"])
def test_clock_times_never_become_a_short_delay(text, monkeypatch):
    from shellsense.services import executor
    monkeypatch.setattr(executor.subprocess, "Popen", lambda *a, **k: pytest.fail("must not run"))
    assert not executor.CommandExecutor.execute("SHUTDOWN_TIMER", text)


def test_late_feedback_reply_does_not_touch_a_newer_answer():
    from shellsense.ui.interface import ShellSenseUI
    window = SimpleNamespace(_feedback_request_id=2)  # any other attribute access would fail
    ShellSenseUI.on_feedback_submitted(window, 1, True, True)


def test_saved_shell_choice_picks_the_shell():
    from shellsense.ui.widgets import DEFAULT_SHELL, build_shell_command
    assert build_shell_command("dir", DEFAULT_SHELL)[0] == "powershell.exe"
    assert build_shell_command("dir", "Command Prompt (cmd.exe)") == ["cmd.exe", "/c", "dir"]
    assert build_shell_command("ls", "WSL (wsl.exe)")[0] == "wsl.exe"


@pytest.mark.parametrize("text,intent", [
    ("shut down", "POWER_OFF"),
    ("shutdown", "POWER_OFF"),
    ("Shut down my computer", "POWER_OFF"),
    ("please shut the laptop down now", "POWER_OFF"),
    ("shut down in 1 hour", "SHUTDOWN_TIMER"),
    ("shut down at 10 pm", "SHUTDOWN_TIMER"),
    ("shut down shellsense", "QUIT_PROGRAM"),
    ("don't shut down", "NEUTRAL"),
    ("shut down chrome", "NEUTRAL"),
    ("shut down instagram", "NEUTRAL"),
    ("quit", "QUIT_PROGRAM"),
])
def test_shut_down_means_the_pc_not_shellsense(text, intent):
    from shellsense.services.brain_service import get_brain
    assert get_brain().predict(text)[0] == intent
