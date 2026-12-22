"""Start-with-Windows switch: an HKCU Run value, or the shortcut the installer can create."""
import os
import sys
import winreg

from shellsense.core.single_instance import BACKGROUND_FLAG

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "ShellSense"


def _app_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    main_py = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "main.py"))
    return f'"{sys.executable}" "{main_py}"'


def launch_command() -> str:
    return f"{_app_command()} {BACKGROUND_FLAG}"


def upgrade_run_value() -> None:
    """Versions up to 1.6.1 saved the command without the flag, which would now open the bar at sign-in."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                            winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as key:
            if str(winreg.QueryValueEx(key, VALUE_NAME)[0]).strip().lower() == _app_command().lower():
                winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, launch_command())
    except OSError:
        pass


def _startup_shortcut() -> str:
    return os.path.join(os.environ.get("APPDATA", ""),
                        r"Microsoft\Windows\Start Menu\Programs\Startup\ShellSense.lnk")


def is_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            if winreg.QueryValueEx(key, VALUE_NAME)[0]:
                return True
    except OSError:
        pass
    return os.path.exists(_startup_shortcut())


def set_enabled(enabled: bool) -> None:
    """Raises OSError when Windows refuses the change."""
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, launch_command())
        else:
            try:
                winreg.DeleteValue(key, VALUE_NAME)
            except FileNotFoundError:
                pass
    # Either way the Run value is now the only switch, so the app never starts twice.
    shortcut = _startup_shortcut()
    if os.path.exists(shortcut):
        os.remove(shortcut)
