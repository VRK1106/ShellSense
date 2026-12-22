import os
import sys

# Base paths
if getattr(sys, 'frozen', False):
    BASE_DIR = getattr(sys, '_MEIPASS', os.path.dirname(sys.executable))
    local_app_data = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    USER_DIR = os.path.join(local_app_data, "ShellSense")
    try:
        os.makedirs(USER_DIR, exist_ok=True)
    except OSError:
        pass
else:
    BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    USER_DIR = BASE_DIR

PROJECT_ROOT = BASE_DIR

DATA_DIR = os.path.join(BASE_DIR, "data")
MODEL_PATH = os.path.join(BASE_DIR, "shellsense_v3.pkl")
FILE_SHORTCUTS_PATH = os.path.join(USER_DIR, "file_shortcuts.json")
SNIPPETS_PATH = os.path.join(USER_DIR, "snippets.json")
if getattr(sys, 'frozen', False):
    TIMERS_PATH = os.path.join(USER_DIR, "timers.json")
else:
    TIMERS_PATH = os.path.join(USER_DIR, "src", "timers.json")

COMMANDS_PATH = os.path.join(USER_DIR, "commands.json")

# What each recognised phrase runs. commands.json can override any of these; a new install has no such file.
BUILTIN_COMMANDS = {
    "POWER_OFF": ["shutdown", "/s", "/t", "0"],
    "POWER_OFF_TIMER": ["shutdown", "/s", "/t", "{s}"],
    "SHUTDOWN_TIMER": ["shutdown", "/s", "/t", "{s}"],
    "RESTART": ["shutdown", "/r", "/t", "0"],
    "LOCK_SCREEN": ["rundll32.exe", "user32.dll,LockWorkStation"],
    "CHECK_RESOURCES": ["taskmgr.exe", "/7"],
    "PROCESS_KILL": ["taskkill", "/F", "/PID", "{pid}"],
    "STORAGE_INFO": ["explorer.exe", "ms-settings:storagesense"],
    "SHOW_SYSTEM_INFO": ["msinfo32.exe"],
    "DRIVER_MGMT": ["cmd", "/c", "start", "devmgmt.msc"],
    "OPEN_CALCULATOR": ["calc.exe"],
    "OPEN_CMD": ["cmd", "/c", "start", "cmd"],
    "OPEN_TASK_MANAGER": ["taskmgr.exe"],
    "SHOW_TASKS": ["taskmgr.exe"],
    "OPEN_NETWORK_SETTINGS": ["explorer.exe", "ms-settings:network-wifi"],
    "OPEN_NET": ["explorer.exe", "ms-settings:network-wifi"],
    "CHECK_IP": ["cmd", "/c", "ipconfig /all & pause"],
    "PING_GOOGLE": ["cmd", "/c", "ping 8.8.8.8 & pause"],
    "DNS_LOOKUP": ["cmd", "/c", "nslookup google.com & pause"],
    "TRACE_ROUTE": ["cmd", "/c", "tracert 8.8.8.8 & pause"],
}


def load_safe_commands():
    import json
    commands = dict(BUILTIN_COMMANDS)
    if os.path.exists(COMMANDS_PATH):
        try:
            with open(COMMANDS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    commands.update(data)
        except Exception as e:
            print(f"Error loading commands.json: {e}")
    return commands

SAFE_COMMANDS = load_safe_commands()

# Feedback Configuration (Centralized Google Sheets/Forms or local backup log)
FEEDBACK_URL = "https://docs.google.com/forms/u/0/d/e/1FAIpQLSeOPykvnD1_GHa5zGlvbbOlKBehc7FaOU_8Jm383SBfQwW-VQ/formResponse"
FEEDBACK_ENTRY_CATEGORY = "entry.1060351434"
FEEDBACK_ENTRY_QUERY = "entry.1031596501"
FEEDBACK_ENTRY_OUTPUT = "entry.55134923"
FEEDBACK_ENTRY_RATING = "entry.1053210131"
FEEDBACK_ENTRY_COMMENT = "entry.1635821479"
# The form marks its name and email questions as required, so they get a fixed answer.
FEEDBACK_ANONYMOUS_FIELDS = {"entry.2142960445": "Anonymous", "entry.1486106542": "not collected"}


