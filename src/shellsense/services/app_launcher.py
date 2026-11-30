"""'open notepad', 'launch chrome', 'open downloads': app and folder launcher.

Sources are fixed and trusted: a few built-in Windows tools, the user's known
folders, and Start Menu shortcuts. The Start Menu is scanned lazily on first
use (no background work) and cached for the process lifetime.
Result contract matches file_shortcuts_parser: "Opened File: <target>|<name>".
"""
import difflib
import os
import re

_PREFIX = re.compile(r"^(?:open|launch|start|run)\s+(?:the\s+)?(?:app\s+)?(.+)$")

# name -> target understood by os.startfile
BUILTIN = {
    "notepad": "notepad.exe", "calculator": "calc.exe", "calc": "calc.exe",
    "paint": "mspaint.exe", "command prompt": "cmd.exe", "cmd": "cmd.exe",
    "powershell": "powershell.exe", "task manager": "taskmgr.exe",
    "control panel": "control.exe", "file explorer": "explorer.exe",
    "explorer": "explorer.exe", "settings": "ms-settings:", "registry editor": "regedit.exe",
    "snipping tool": "snippingtool.exe", "device manager": "devmgmt.msc",
}
# Everyday spellings -> Start Menu name
ALIASES = {"vs code": "visual studio code", "vscode": "visual studio code",
           "code": "visual studio code", "ms word": "word", "ms excel": "excel",
           "powerpoint": "powerpoint", "terminal": "windows terminal"}
_FOLDERS = {
    "downloads": "Downloads", "documents": "Documents", "desktop": "Desktop",
    "pictures": "Pictures", "music": "Music", "videos": "Videos",
}

_index = None  # name(lowercase) -> shortcut path


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _start_menu_dirs():
    dirs = []
    for base, sub in (("APPDATA", r"Microsoft\Windows\Start Menu\Programs"),
                      ("ProgramData", r"Microsoft\Windows\Start Menu\Programs")):
        root = os.environ.get(base)
        if root:
            dirs.append(os.path.join(root, sub))
    return dirs


def _build_index():
    idx = {}
    for root in _start_menu_dirs():
        for dirpath, _, files in os.walk(root):
            for f in files:
                if f.lower().endswith(".lnk") and "uninstall" not in f.lower():
                    idx.setdefault(f[:-4].lower(), os.path.join(dirpath, f))
    return idx


def _known_folder(name: str):
    home = os.path.expanduser("~")
    folder = _FOLDERS[name]
    candidates = [os.path.join(home, folder)]
    one = os.environ.get("OneDrive")
    if one:
        candidates.insert(0, os.path.join(one, folder))
    return next((p for p in candidates if os.path.isdir(p)), None)


def _find(name: str):
    """Return (display_name, target) or None. Exact beats prefix beats substring beats fuzzy."""
    global _index
    n = _norm(name)
    if not n:
        return None
    key = ALIASES.get(name.strip().lower(), name.strip().lower())
    n = _norm(key)
    if key in BUILTIN:
        return key.title(), BUILTIN[key]
    if key in _FOLDERS:
        path = _known_folder(key)
        return (key.title(), path) if path else None
    if _index is None:
        _index = _build_index()
    names = {_norm(k): k for k in _index}
    if n in names:
        k = names[n]
        return k.title(), _index[k]
    starts = [nk for nk in names if nk.startswith(n)]
    contains = starts or [nk for nk in names if n in nk]
    if contains:
        best = min(contains, key=len)  # shortest = closest to what was typed
        k = names[best]
        return k.title(), _index[k]
    if len(n) >= 4:
        close = difflib.get_close_matches(n, list(names), n=1, cutoff=0.8)
        if close:
            k = names[close[0]]
            return k.title(), _index[k]
    return None


def evaluate_app_launch(query: str, execute: bool = False):
    """Return (handled, result). Only fires on an explicit open/launch/start/run prefix."""
    if not isinstance(query, str):
        return False, None
    m = _PREFIX.match(query.lower().strip())
    if not m:
        return False, None
    found = _find(m.group(1))
    if not found:
        return False, None
    name, target = found
    if not execute:
        return True, f"Press Enter to open {name}"
    return True, f"Opened File: {target}|{name}"
