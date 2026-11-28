import ctypes
import os
import re
import stat
import winreg
from shellsense.core.logger import logger
from shellsense.services.phrasing import normalize_tuner

def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False

def get_startup_apps():
    apps = []
    
    # 1. HKCU Registry
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_READ) as key:
            i = 0
            while True:
                try:
                    name, val, _ = winreg.EnumValue(key, i)
                    apps.append({"name": name, "command": val, "source": "HKCU Registry"})
                    i += 1
                except OSError:
                    break
    except FileNotFoundError:
        pass
    except Exception as e:
        logger.debug(f"Error reading HKCU startup apps: {e}")
        
    # 2. HKLM Registry
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_READ) as key:
            i = 0
            while True:
                try:
                    name, val, _ = winreg.EnumValue(key, i)
                    apps.append({"name": name, "command": val, "source": "HKLM Registry"})
                    i += 1
                except OSError:
                    break
    except FileNotFoundError:
        pass
    except Exception as e:
        logger.debug(f"Error reading HKLM startup apps: {e}")

    # 3. Startup folders
    user_startup = os.path.join(os.environ.get('APPDATA', ''), 'Microsoft\\Windows\\Start Menu\\Programs\\Startup')
    common_startup = os.path.join(os.environ.get('ProgramData', 'C:\\ProgramData'), 'Microsoft\\Windows\\Start Menu\\Programs\\Startup')
    
    for folder, source in [(user_startup, "User Startup Folder"), (common_startup, "Common Startup Folder")]:
        if os.path.exists(folder):
            try:
                for f in os.listdir(folder):
                    if f.lower() == 'desktop.ini':
                        continue
                    filepath = os.path.join(folder, f)
                    if os.path.isfile(filepath):
                        apps.append({"name": f, "command": filepath, "source": source})
            except Exception as e:
                logger.debug(f"Error reading startup folder '{folder}': {e}")
                
    return apps

def disable_startup_app(app_name: str):
    apps = get_startup_apps()
    norm_target = re.sub(r'[^a-z0-9]', '', app_name.lower())
    if not norm_target:
        return f"Error: Could not find any startup app matching '{app_name}'"
    
    # Find matching apps
    matches = []
    for a in apps:
        norm_name = re.sub(r'[^a-z0-9]', '', a["name"].lower())
        if norm_name and (norm_target in norm_name or norm_name in norm_target):
            matches.append(a)
            
    if not matches:
        return f"Error: Could not find any startup app matching '{app_name}'"
        
    if len(matches) > 1:
        names_str = ", ".join(f"'{m['name']}' ({m['source']})" for m in matches)
        return f"Error: Multiple matches found ({names_str}). Please be more specific."
        
    app = matches[0]
    source = app["source"]
    name = app["name"]
    command = app["command"]
    
    if source == "HKCU Registry":
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, name)
            return f"Disabled '{name}' from startup successfully."
        except PermissionError:
            return f"Error: Permission denied disabling '{name}' from HKCU Registry."
        except Exception as e:
            logger.error(f"Error disabling HKCU registry key '{name}': {e}")
            return f"Error disabling registry key: {e}"
            
    elif source == "HKLM Registry":
        if not is_admin():
            return "Error: Disabling registry keys in HKLM requires administrator privileges. Please run ShellSense as Administrator."
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, name)
            return f"Disabled '{name}' from startup successfully."
        except PermissionError:
            return f"Error: Disabling '{name}' from HKLM Registry requires administrator privileges. Please run ShellSense as Administrator."
        except Exception as e:
            logger.error(f"Error disabling HKLM registry key '{name}': {e}")
            return f"Error disabling registry key: {e}"
            
    elif source in ("User Startup Folder", "Common Startup Folder"):
        if source == "Common Startup Folder" and not is_admin():
            return f"Error: Disabling '{name}' from Common Startup Folder requires administrator privileges. Please run ShellSense as Administrator."
        try:
            os.remove(command)
            return f"Disabled '{name}' from startup by removing shortcut."
        except PermissionError:
            return f"Error: Disabling '{name}' requires administrator privileges. Please run ShellSense as Administrator."
        except Exception as e:
            logger.error(f"Error removing startup shortcut '{command}': {e}")
            return f"Error removing shortcut: {e}"
            
    return f"Error: Unknown startup source '{source}'"

def _is_reparse_point(path: str) -> bool:
    """Returns True if path is a symlink, NTFS junction, or other Windows reparse point."""
    if os.path.islink(path):
        return True
    try:
        st = os.lstat(path)
    except OSError:
        return True
    if stat.S_ISLNK(st.st_mode):
        return True
    attrs = getattr(st, "st_file_attributes", 0)
    reparse_attr = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
    return bool(attrs & reparse_attr)

def _is_within_dir(path: str, base_real: str) -> bool:
    """Returns True only if path resolves (following links/junctions) inside base_real."""
    try:
        resolved = os.path.realpath(path)
        base_norm = os.path.normcase(os.path.abspath(base_real))
        res_norm = os.path.normcase(os.path.abspath(resolved))
        return os.path.commonpath([base_norm, res_norm]) == base_norm
    except (ValueError, OSError):
        return False

def _clean_directory_contents(dir_path: str, base_real: str, stats: dict) -> None:
    try:
        with os.scandir(dir_path) as it:
            entries = list(it)
    except (PermissionError, OSError) as e:
        logger.debug(f"Skipping unreadable temp directory '{dir_path}': {e}")
        return

    for entry in entries:
        entry_path = entry.path
        if _is_reparse_point(entry_path) or not _is_within_dir(entry_path, base_real):
            logger.debug(f"Skipping reparse point or out-of-bounds path in temp: {entry_path}")
            continue

        try:
            is_dir = entry.is_dir(follow_symlinks=False)
        except OSError:
            continue

        if is_dir:
            _clean_directory_contents(entry_path, base_real, stats)
            try:
                os.rmdir(entry_path)
                stats["deleted_dirs"] += 1
            except (PermissionError, OSError) as e:
                logger.debug(f"Skipping temp directory in use or non-empty '{entry_path}': {e}")
        else:
            try:
                size = entry.stat(follow_symlinks=False).st_size
            except OSError:
                size = 0
            try:
                os.unlink(entry_path)
                stats["freed_bytes"] += size
                stats["deleted_files"] += 1
            except (PermissionError, OSError) as e:
                logger.debug(f"Skipping temp file in use '{entry_path}': {e}")

def clean_temp_files():
    user_temp = os.environ.get('TEMP') or os.environ.get('TMP')
    if not user_temp or not os.path.exists(user_temp):
        return "Error: User TEMP directory not found."
    if _is_reparse_point(user_temp):
        logger.warning(f"Refusing to clean TEMP because '{user_temp}' is a reparse point.")
        return "Error: User TEMP directory is a reparse point and cannot be cleaned safely."

    base_real = os.path.realpath(user_temp)
    if not os.path.isdir(base_real) or os.path.dirname(base_real) == base_real:
        return "Error: Invalid user TEMP directory."

    stats = {"freed_bytes": 0, "deleted_files": 0, "deleted_dirs": 0}
    _clean_directory_contents(base_real, base_real, stats)

    freed_mb = stats["freed_bytes"] / (1024 * 1024)
    return f"Cleaned {stats['deleted_files']} files and {stats['deleted_dirs']} folders. Freed {freed_mb:.2f} MB of space."

def evaluate_system_tuner(query: str, execute: bool = False):
    q = query.lower().strip()
    canon = normalize_tuner(q)            # "my pc is laggy", "stop chrome from starting at startup", ...
    if canon:
        q = canon
    
    clean_phrases = (
        "clean my temp files", "clean temp files", "clean temp", "clean temp cache", "free temp space",
        "delete temp files", "remove temp files", "delete temp", "remove temp",
        "system speed is slow", "system lags", "system lag", "pc is slow", "pc lags", "slow pc", "pc lag", "system slow",
        "system is slow", "my system is slow", "my system lags", "computer is slow", "computer lags"
    )
    if q in clean_phrases:
        if not execute:
            return True, "Press Enter to clean temp files"
        return True, clean_temp_files()
        
    # 2. Show startup apps (read-only)
    if q in ("show my startup apps", "show startup apps", "list startup apps", "list startup", "get startup apps"):
        apps = get_startup_apps()
        if not apps:
            return True, "Startup Apps: No active startup apps found."
        
        # Format HTML list
        html = (
            "<div style='line-height: 1.6; font-family: \"Segoe UI\", \"Inter\", sans-serif; color: #e0e0e0; font-size: 14px;'>"
            "<b style='color: #ffffff; font-size: 16px;'>Active Windows Startup Applications:</b><br><br>"
        )
        for a in apps:
            name_clean = a["name"].replace(".lnk", "")
            html += f"<span style='color: #888888;'>•</span> <b>{name_clean}</b> <span style='color: #888888; font-size: 12px;'>({a['source']})</span><br>"
        html += "</div>"
        return True, html
        
    # 3. Disable startup app
    disable_match = re.match(r'^disable\s+(.+?)\s+from\s+startup$', q)
    if not disable_match:
        disable_match = re.match(r'^disable\s+startup\s+(.+?)$', q)
    if not disable_match:
        disable_match = re.match(r'^remove\s+(.+?)\s+from\s+startup$', q)
        
    if disable_match:
        target_app = disable_match.group(1).strip()
        if not execute:
            return True, f"Press Enter to disable '{target_app}' from startup"
        return True, disable_startup_app(target_app)
        
    return False, None
