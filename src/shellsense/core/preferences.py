"""Small typed-by-use key/value preferences, stored in preferences.json."""
import os

from shellsense.core.config import USER_DIR
from shellsense.core.config_manager import ConfigManager

PREFERENCES_PATH = os.path.join(USER_DIR, "preferences.json")
_COLLECTION = "config_preferences"


def get_pref(key: str, default=None):
    return ConfigManager.read_data(PREFERENCES_PATH, _COLLECTION).get(key, default)


def set_pref(key: str, value) -> bool:
    prefs = dict(ConfigManager.read_data(PREFERENCES_PATH, _COLLECTION))
    prefs[key] = value
    return ConfigManager.write_data(PREFERENCES_PATH, _COLLECTION, prefs)
