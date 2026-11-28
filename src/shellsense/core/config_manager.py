import copy
import json
import os
import shutil
import tempfile
import threading
import time
from .config import SNIPPETS_PATH, FILE_SHORTCUTS_PATH, COMMANDS_PATH, USER_DIR
from .logger import logger

# Lazy Firebase configuration (initialized only in background threads when needed)
FIREBASE_CREDENTIALS = os.environ.get("FIREBASE_CREDENTIALS")
key_file_paths = [
    os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))), "firebase_key.json"),
    os.path.join(USER_DIR, "firebase_key.json"),
    "firebase_key.json",
]

FIREBASE_TIMEOUT_SECONDS = 5.0
# Cloud sync is OFF. Everything is stored locally. Opt in only with SHELLSENSE_CLOUD_SYNC=1.
CLOUD_SYNC_ENABLED = os.environ.get("SHELLSENSE_CLOUD_SYNC") == "1"
db = None
cred = None
_firebase_lock = threading.Lock()
_firebase_init_attempted = False


def _has_firebase_config() -> bool:
    if not CLOUD_SYNC_ENABLED:
        return False
    if db is not None:
        return True
    if _firebase_init_attempted:
        return False
    if os.environ.get("FIREBASE_CREDENTIALS") or FIREBASE_CREDENTIALS:
        return True
    return any(os.path.exists(kp) for kp in key_file_paths)


def _get_firestore_db():
    global db, cred, _firebase_init_attempted
    if not CLOUD_SYNC_ENABLED:
        return None
    if db is not None:
        return db
    with _firebase_lock:
        if db is not None:
            return db
        if _firebase_init_attempted:
            return None
        _firebase_init_attempted = True

        try:
            import firebase_admin
            from firebase_admin import credentials, firestore
        except Exception as e:
            logger.info(f"Firebase SDK unavailable, running locally: {e}")
            return None

        env_creds = os.environ.get("FIREBASE_CREDENTIALS") or FIREBASE_CREDENTIALS
        loaded_cred = None
        if env_creds:
            try:
                cred_dict = json.loads(env_creds)
                loaded_cred = credentials.Certificate(cred_dict)
            except Exception as e:
                logger.warning(f"Failed to load FIREBASE_CREDENTIALS from env: {e}")
        else:
            for kp in key_file_paths:
                if os.path.exists(kp):
                    try:
                        loaded_cred = credentials.Certificate(kp)
                        break
                    except Exception as e:
                        logger.warning(f"Failed to load key from {kp}: {e}")

        if not loaded_cred:
            return None

        try:
            if not firebase_admin._apps:
                firebase_admin.initialize_app(loaded_cred)
            cred = loaded_cred
            db = firestore.client()
            logger.info("Firebase initialized successfully.")
            return db
        except Exception as e:
            logger.warning(f"Failed to initialize Firebase, continuing locally: {e}")
            return None


class ConfigManager:
    _sync_threads = {}
    _last_sync = {}
    _file_lock = threading.RLock()

    @classmethod
    def _read_json_file(cls, path):
        if not os.path.exists(path):
            return None
        try:
            with open(path, 'r', encoding='utf-8') as f:
                raw = f.read()
            if not raw or not raw.strip():
                logger.warning(f"Empty JSON file at {path}")
                return None
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                logger.warning(f"Unexpected JSON root type in {path}: {type(parsed).__name__}")
                return None
            return parsed
        except Exception as e:
            logger.warning(f"Error reading local cache {path}: {e}")
            return None

    @classmethod
    def _atomic_write_json(cls, local_path, data) -> bool:
        tmp_path = None
        try:
            abs_path = os.path.abspath(local_path)
            parent_dir = os.path.dirname(abs_path)
            os.makedirs(parent_dir, exist_ok=True)
            bak_path = abs_path + ".bak"

            with cls._file_lock:
                if os.path.exists(abs_path):
                    existing = cls._read_json_file(abs_path)
                    if existing is not None:
                        try:
                            shutil.copyfile(abs_path, bak_path)
                        except Exception as bak_err:
                            logger.warning(f"Failed to update backup {bak_path}: {bak_err}")

                fd, tmp_path = tempfile.mkstemp(
                    dir=parent_dir,
                    prefix=os.path.basename(abs_path) + ".",
                    suffix=".tmp",
                )
                try:
                    f = os.fdopen(fd, 'w', encoding='utf-8')
                except Exception:
                    os.close(fd)
                    raise
                with f:
                    json.dump(data, f, indent=4)
                    f.flush()
                    os.fsync(f.fileno())

                os.replace(tmp_path, abs_path)
                tmp_path = None

                if not os.path.exists(bak_path):
                    try:
                        shutil.copyfile(abs_path, bak_path)
                    except Exception as bak_err:
                        logger.warning(f"Failed to create initial backup {bak_path}: {bak_err}")
            return True
        except Exception as e:
            logger.error(f"Error writing local {local_path}: {e}")
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass
            return False

    @classmethod
    def _async_sync_from_firebase(cls, local_path, collection_name, doc_id, default_data):
        key = f"{collection_name}:{doc_id}"
        if cls._sync_threads.get(key) and cls._sync_threads[key].is_alive():
            return
        # Throttle: autocomplete reads config on every keystroke; sync at most once a minute per key.
        now = time.monotonic()
        if now - cls._last_sync.get(key, -1e9) < 60:
            return
        cls._last_sync[key] = now

        def _worker():
            try:
                firestore_db = _get_firestore_db()
                if firestore_db is None:
                    return
                doc_ref = firestore_db.collection(collection_name).document(doc_id)
                doc = doc_ref.get(timeout=FIREBASE_TIMEOUT_SECONDS)
                if doc.exists:
                    remote_data = (doc.to_dict() or {}).get("data", {})
                    if isinstance(remote_data, dict) and remote_data:
                        cls._atomic_write_json(local_path, remote_data)
                elif default_data:
                    doc_ref.set({"data": default_data}, timeout=FIREBASE_TIMEOUT_SECONDS)
            except Exception as ex:
                logger.warning(f"Background Firebase sync failed for {collection_name}: {ex}")

        t = threading.Thread(target=_worker, daemon=True)
        cls._sync_threads[key] = t
        t.start()

    @classmethod
    def read_data(cls, local_path, collection_name, doc_id="default", default_data=None):
        if default_data is None:
            default_data = {}

        bak_path = os.path.abspath(local_path) + ".bak"
        with cls._file_lock:
            # 1. Immediate local cache read (sub-millisecond instant UI)
            data = cls._read_json_file(local_path)

            # 2. Fallback to .bak copy if missing, empty, or corrupt
            if data is None and os.path.exists(bak_path):
                data = cls._read_json_file(bak_path)
                if data is not None:
                    logger.warning(f"Recovered {local_path} from backup {bak_path}")
                    cls._atomic_write_json(local_path, data)

            # 3. If no valid local or backup file exists, initialize with default data
            if data is None:
                data = copy.deepcopy(default_data)
                if default_data:
                    cls._atomic_write_json(local_path, data)

        # 4. Non-blocking asynchronous sync from Firebase if configured
        if _has_firebase_config():
            cls._async_sync_from_firebase(local_path, collection_name, doc_id, default_data)

        return data if data is not None else {}

    @classmethod
    def write_data(cls, local_path, collection_name, data, doc_id="default"):
        # Always write local file atomically first
        if not cls._atomic_write_json(local_path, data):
            return False

        if _has_firebase_config():
            def _bg_write():
                try:
                    firestore_db = _get_firestore_db()
                    if firestore_db is None:
                        return
                    doc_ref = firestore_db.collection(collection_name).document(doc_id)
                    doc_ref.set({"data": data}, timeout=FIREBASE_TIMEOUT_SECONDS)
                except Exception as e:
                    logger.warning(f"Error writing to Firebase ({collection_name}): {e}")
            threading.Thread(target=_bg_write, daemon=True).start()
        return True

    @classmethod
    def get_snippets(cls):
        default_snippets = {
            "clear_temp_ps": "Remove-Item -Path $env:TEMP\\* -Recurse -Force -ErrorAction SilentlyContinue",
            "flush_dns": "ipconfig /flushdns",
            "reset_network": "netsh winsock reset"
        }
        return cls.read_data(SNIPPETS_PATH, "config_snippets", default_data=default_snippets)

    @classmethod
    def update_snippets(cls, data, sync_sqlite=True):
        success = cls.write_data(SNIPPETS_PATH, "config_snippets", data)
        if success and sync_sqlite:
            try:
                from shellsense.core.db import DatabaseManager
                db = DatabaseManager.get_instance()
                existing_keys = {row["key_name"] for row in db.get_vault_passwords()}
                for k, v in data.items():
                    db.save_entry("vault", k, str(v), sync_json=False)
                for k in existing_keys - set(data.keys()):
                    db.delete_entry("vault", k, sync_json=False)
            except Exception as e:
                print(f"Error syncing snippets to SQLite: {e}")
        return success

    @classmethod
    def get_shortcuts(cls):
        default_shortcuts = {
            "wifi_settings": "ms-settings:network-wifi",
            "display_settings": "ms-settings:display",
            "task_manager": "taskmgr.exe",
            "control_panel": "control"
        }
        return cls.read_data(FILE_SHORTCUTS_PATH, "config_shortcuts", default_data=default_shortcuts)

    @classmethod
    def update_shortcuts(cls, data, sync_sqlite=True):
        success = cls.write_data(FILE_SHORTCUTS_PATH, "config_shortcuts", data)
        if success and sync_sqlite:
            try:
                from shellsense.core.db import DatabaseManager
                db = DatabaseManager.get_instance()
                existing_keys = {row["shortcut_name"] for row in db.get_file_shortcuts()}
                for k, v in data.items():
                    db.save_entry("file", k, str(v), sync_json=False)
                for k in existing_keys - set(data.keys()):
                    db.delete_entry("file", k, sync_json=False)
            except Exception as e:
                print(f"Error syncing shortcuts to SQLite: {e}")
        return success

    @classmethod
    def get_commands(cls):
        default_commands = {
            "clear_temp": "del /q/f/s %TEMP%\\*",
            "wifi_profiles": "netsh wlan show profiles",
            "system_info": "systeminfo",
            "restart_explorer": "taskkill /f /im explorer.exe & start explorer.exe"
        }
        return cls.read_data(COMMANDS_PATH, "config_commands", default_data=default_commands)

    @classmethod
    def update_commands(cls, data, sync_sqlite=True):
        import shellsense.core.config as config
        success = cls.write_data(COMMANDS_PATH, "config_commands", data)
        if success:
            config.SAFE_COMMANDS = data
            if sync_sqlite:
                try:
                    from shellsense.core.db import DatabaseManager
                    db = DatabaseManager.get_instance()
                    existing_keys = {row["command_name"] for row in db.get_terminal_commands()}
                    for k, v in data.items():
                        cmd_str = " ".join(v) if isinstance(v, list) else str(v) if v is not None else ""
                        if cmd_str:
                            db.save_entry("command", k, cmd_str, sync_json=False)
                    for k in existing_keys - set(data.keys()):
                        db.delete_entry("command", k, sync_json=False)
                except Exception as e:
                    print(f"Error syncing commands to SQLite: {e}")
        return success
