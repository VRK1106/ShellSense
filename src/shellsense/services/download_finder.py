import os
import re
from shellsense.core.logger import logger
from shellsense.services.phrasing import normalize_download

EXECUTABLE_EXTENSIONS = frozenset({
    '.exe', '.bat', '.cmd', '.msi', '.ps1', '.vbs', '.js', '.scr', '.lnk', '.com'
})


def _is_executable_file(filepath: str) -> bool:
    _, ext = os.path.splitext(filepath.rstrip(". "))
    return ext.lower() in EXECUTABLE_EXTENSIONS


def get_last_downloaded_file():
    # 1. First, try reading Windows Recent Files folder (.lnk shortcuts)
    recent_dir = os.path.join(os.environ.get('APPDATA', ''), 'Microsoft\\Windows\\Recent')
    if os.path.isdir(recent_dir):
        try:
            import win32com.client
            recent_entries = []
            try:
                names = os.listdir(recent_dir)
            except PermissionError as e:
                logger.warning(f"Permission denied accessing Recent directory '{recent_dir}': {e}")
                names = []
            except OSError as e:
                logger.debug(f"Error listing Recent directory '{recent_dir}': {e}")
                names = []

            for f in names:
                if not f.lower().endswith('.lnk'):
                    continue
                fp = os.path.join(recent_dir, f)
                try:
                    recent_entries.append((os.path.getmtime(fp), fp))
                except (PermissionError, OSError):
                    continue

            recent_entries.sort(key=lambda item: item[0], reverse=True)

            if recent_entries:
                shell = win32com.client.Dispatch("WScript.Shell")
                ignored_exts = ('.crdownload', '.tmp', '.part', '.download', '.lnk', '.log', '.git', '.py', '.json')
                ignored_paths = ['\\appdata\\', '\\.git\\', '\\commandgenerator\\', '\\desktop\\']

                for _, lnk in recent_entries:
                    try:
                        shortcut = shell.CreateShortCut(lnk)
                        target = shortcut.Targetpath
                        if target and os.path.isfile(target):
                            # Filter out system, temp, code, and project files
                            _, ext = os.path.splitext(target)
                            if ext.lower() in ignored_exts:
                                continue
                            path_lower = target.lower()
                            if any(p in path_lower for p in ignored_paths):
                                continue
                            return target
                    except (PermissionError, OSError) as e:
                        logger.debug(f"Skipping inaccessible shortcut '{lnk}': {e}")
                    except Exception as e:
                        logger.debug(f"Failed resolving shortcut '{lnk}': {e}")
        except ImportError:
            logger.debug("win32com.client unavailable; falling back to download directories")
        except Exception as e:
            logger.debug(f"Error scanning Recent shortcuts: {e}")

    # 2. Fallback: Scan standard folders (Downloads, Documents)
    user_profile = os.path.expanduser('~')
    search_dirs = [
        os.path.join(user_profile, 'Downloads'),
        os.path.join(user_profile, 'Documents')
    ]
    
    ignored_extensions = ('.crdownload', '.tmp', '.part', '.download')
    fallback_entries = []
    
    for d in search_dirs:
        if not os.path.isdir(d):
            logger.debug(f"Search directory missing or not a directory: '{d}'")
            continue
        try:
            names = os.listdir(d)
        except PermissionError as e:
            logger.warning(f"Permission denied accessing '{d}': {e}")
            continue
        except OSError as e:
            logger.warning(f"Error accessing directory '{d}': {e}")
            continue

        for f in names:
            filepath = os.path.join(d, f)
            try:
                if os.path.isfile(filepath):
                    _, ext = os.path.splitext(f)
                    if ext.lower() not in ignored_extensions:
                        mtime = os.path.getmtime(filepath)
                        fallback_entries.append((mtime, filepath))
            except (PermissionError, OSError) as e:
                logger.debug(f"Skipping inaccessible file '{filepath}': {e}")
                continue
            
    if not fallback_entries:
        return None
        
    fallback_entries.sort(key=lambda item: item[0], reverse=True)
    return fallback_entries[0][1]


def evaluate_last_download(query: str, execute: bool = False):
    if not isinstance(query, str) or not query.strip():
        return False, None

    q = query.lower().strip()
    q = normalize_download(q) or q      # "my latest download", "show the most recent downloaded file"
    
    # Match "open last download", "open last downloaded file", etc.
    open_match = re.match(r'^open\s+last\s+download(ed)?(\s+file)?$', q)
    # Match "copy last download", "copy last downloaded file", etc.
    copy_match = re.match(r'^copy\s+last\s+download(ed)?(\s+file)?$', q)
    
    if not open_match and not copy_match:
        return False, None

    if not execute:
        if open_match:
            return True, "Press Enter to open last downloaded file"
        return True, "Press Enter to copy last downloaded file"
        
    filepath = get_last_downloaded_file()
    if not filepath:
        downloads_dir = os.path.join(os.path.expanduser('~'), 'Downloads')
        if not os.path.isdir(downloads_dir):
            return True, "Error: Downloads directory not found and no downloaded files found"
        try:
            os.listdir(downloads_dir)
        except PermissionError:
            return True, "Error: Permission denied accessing Downloads directory"
        except OSError as e:
            logger.warning(f"Error accessing Downloads directory '{downloads_dir}': {e}")
            return True, "Error: Unable to access Downloads directory"
        return True, "Error: No downloaded files found in search directories"
        
    filename = os.path.basename(filepath)
    
    if open_match:
        if _is_executable_file(filepath):
            logger.warning(f"Blocked opening executable download '{filename}'")
            return True, f"Preview only (executable file not launched): {filename}"
        return True, f"Opened File: {filepath}|{filename}"
    else:
        return True, f"Copied File: {filepath}|{filename}"
