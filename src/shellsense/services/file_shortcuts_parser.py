import os
import json
import re
import ctypes
from ctypes import wintypes
from shellsense.core.logger import logger

EXECUTABLE_EXTENSIONS = frozenset({
    '.exe', '.bat', '.cmd', '.msi', '.ps1', '.vbs', '.js', '.scr', '.com', '.lnk'
})


def _is_executable_file(filepath: str) -> bool:
    _, ext = os.path.splitext(filepath.rstrip(". "))
    return ext.lower() in EXECUTABLE_EXTENSIONS

class DROPFILES(ctypes.Structure):
    _fields_ = [
        ("pFiles", wintypes.DWORD),
        ("pt", wintypes.POINT),
        ("fNC", wintypes.BOOL),
        ("fWide", wintypes.BOOL)
    ]

# Define kernel32 prototypes to prevent pointer truncation on 64-bit Windows
kernel32 = getattr(ctypes, 'windll', None)
if kernel32:
    try:
        kernel32 = kernel32.kernel32
        kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalUnlock.restype = wintypes.BOOL
    except Exception:
        pass

def copy_file_to_clipboard(filepath: str):
    if not filepath or not str(filepath).strip():
        raise ValueError("Invalid file path: path cannot be empty.")
    
    resolved_path = os.path.abspath(os.path.expandvars(os.path.expanduser(str(filepath).strip())))
    if not os.path.exists(resolved_path):
        raise FileNotFoundError(f"File not found: {resolved_path}")

    # Lazy guarded imports for pywin32
    try:
        import win32clipboard
        import win32con
    except ImportError as e:
        raise RuntimeError("pywin32 is not installed. File clipboard operations are unavailable.") from e

    if not kernel32:
        raise RuntimeError("Windows kernel32 is unavailable on this platform.")

    # Unicode file list double-null terminated
    files_str = resolved_path + "\0\0"
    files_data = files_str.encode("utf-16-le")
    
    offset = ctypes.sizeof(DROPFILES)
    
    dropfiles = DROPFILES()
    dropfiles.pFiles = offset
    dropfiles.pt = wintypes.POINT(0, 0)
    dropfiles.fNC = False
    dropfiles.fWide = True
    
    data = bytes(dropfiles) + files_data
    
    win32clipboard.OpenClipboard()
    try:
        win32clipboard.EmptyClipboard()
        hGlobal = kernel32.GlobalAlloc(win32con.GMEM_MOVEABLE, len(data))
        if not hGlobal:
            raise OSError("GlobalAlloc failed to allocate memory.")
        pGlobal = kernel32.GlobalLock(hGlobal)
        if not pGlobal:
            raise OSError("GlobalLock failed to lock memory.")
        try:
            ctypes.memmove(pGlobal, data, len(data))
        finally:
            kernel32.GlobalUnlock(hGlobal)
        win32clipboard.SetClipboardData(win32con.CF_HDROP, hGlobal)
    finally:
        win32clipboard.CloseClipboard()

def load_file_shortcuts():
    from shellsense.core.config import FILE_SHORTCUTS_PATH
    shortcuts_path = FILE_SHORTCUTS_PATH
    
    if not os.path.exists(shortcuts_path):
        default_shortcuts = {
            "resume": "C:\\Users\\example\\Documents\\resume.pdf",
            "notes": "D:\\notes.txt"
        }
        try:
            with open(shortcuts_path, 'w', encoding='utf-8') as f:
                json.dump(default_shortcuts, f, indent=4)
        except Exception as e:
            logger.warning(f"Failed to write default file shortcuts to {shortcuts_path}: {e}")
            return default_shortcuts
        return default_shortcuts
        
    try:
        with open(shortcuts_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if not isinstance(data, dict):
            logger.error(f"Invalid file shortcuts format in {shortcuts_path}: expected dict, got {type(data).__name__}")
            return {}
        return data
    except Exception as e:
        logger.error(f"Error loading file shortcuts from {shortcuts_path}: {e}")
        return {}

def evaluate_file_shortcuts(query: str, execute: bool = False):
    if not isinstance(query, str) or not query.strip():
        return False, None

    q = query.lower().strip()
    
    # Supported commands:
    # "copy file [alias]"
    # "copy path [alias]"
    # "open file [alias]" / "open [alias]"
    
    action = "open"
    clean_q = q
    
    if q.startswith("copy file "):
        action = "copy_file"
        clean_q = q[10:]
    elif q.startswith("copy path "):
        action = "copy_path"
        clean_q = q[10:]
    elif q.startswith("open file "):
        action = "open"
        clean_q = q[10:]
    elif q.startswith("open "):
        action = "open"
        clean_q = q[5:]
    else:
        # Check exact key lookup without prefix to be user-friendly
        pass
        
    clean_q = clean_q.strip()
    norm_q = re.sub(r'[^a-z0-9]', '', clean_q)
    if not norm_q:
        return False, None
        
    shortcuts = load_file_shortcuts()
    if not shortcuts or not isinstance(shortcuts, dict):
        return False, None
        
    norm_shortcuts = {}
    for k, v in shortcuts.items():
        if isinstance(k, str) and isinstance(v, str):
            norm_k = re.sub(r'[^a-z0-9]', '', k.lower())
            if norm_k:
                norm_shortcuts[norm_k] = (k, v)
        
    # If no action prefix used, only match if it is an exact shortcut alias
    if q == clean_q and norm_q not in norm_shortcuts:
        return False, None
        
    matched_norm_key = None
    
    # 1. Exact match
    if norm_q in norm_shortcuts:
        matched_norm_key = norm_q
        
    # 2. Substring match
    if not matched_norm_key:
        matches = []
        for norm_key in norm_shortcuts:
            if norm_q in norm_key or norm_key in norm_q:
                matches.append(norm_key)
        if len(matches) == 1:
            matched_norm_key = matches[0]
        elif len(matches) > 1:
            keys_str = ", ".join(f"'{norm_shortcuts[m][0]}'" for m in matches)
            return True, f"Error: Multiple matches found ({keys_str}). Please be more specific."
            
    # 3. Fuzzy match
    if not matched_norm_key:
        import difflib
        best_match = None
        highest_ratio = 0.0
        for norm_key in norm_shortcuts:
            ratio = difflib.SequenceMatcher(None, norm_q, norm_key).ratio()
            if ratio > highest_ratio:
                highest_ratio = ratio
                best_match = norm_key
        if highest_ratio >= 0.75 and best_match:
            matched_norm_key = best_match
            
    if not matched_norm_key:
        return False, None
        
    orig_key, raw_filepath = norm_shortcuts[matched_norm_key]
    
    # Validate path format
    if not raw_filepath or not str(raw_filepath).strip():
        return True, f"Error: Path for shortcut '{orig_key}' is empty."

    if not execute:
        if action == "copy_file":
            return True, f"Press Enter to copy file {orig_key}"
        elif action == "copy_path":
            return True, f"Press Enter to copy path {orig_key}"
        return True, f"Press Enter to open {orig_key}"
    
    # Expand user/environment variables and resolve path
    try:
        resolved_path = os.path.abspath(os.path.expandvars(os.path.expanduser(str(raw_filepath).strip())))
    except Exception:
        return True, f"Error: Invalid file path '{raw_filepath}' for shortcut '{orig_key}'."

    # Shortcuts are registered by the user on purpose (apps, scripts), so launching is allowed.
    # Resolve Windows shortcut (.lnk) if pywin32/win32com is available
    if resolved_path.lower().endswith(".lnk") and os.path.exists(resolved_path):
        try:
            import win32com.client
            shell = win32com.client.Dispatch("WScript.Shell")
            shortcut = shell.CreateShortCut(resolved_path)
            target = shortcut.TargetPath
            if target and os.path.exists(target):
                resolved_path = os.path.abspath(target)
        except Exception as e:
            logger.debug(f"Failed resolving shortcut '{resolved_path}': {e}")

    # Validate file existence
    if not os.path.exists(resolved_path):
        return True, f"Error: File not found at {resolved_path}"

    # Check if pywin32 is needed for copy_file and available
    if action == "copy_file":
        try:
            import win32clipboard
            import win32con
        except ImportError:
            return True, "Error: pywin32 is not installed. File clipboard operations are unavailable."
        return True, f"Copied File: {resolved_path}|{orig_key}"
    elif action == "copy_path":
        return True, f"Copied Path: {resolved_path}|{orig_key}"
    else:
        return True, f"Opened File: {resolved_path}|{orig_key}"
