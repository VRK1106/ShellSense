import os
import sys

# Ensure src root is in sys.path so 'shellsense' can be resolved
src_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
if src_dir not in sys.path:
    sys.path.insert(0, src_dir)

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from urllib.parse import urlparse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Dict, Any
from shellsense.core.config_manager import ConfigManager

app = FastAPI(title="ShellSense Web API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:8000",
        "http://localhost:8000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Trust model: the API is bound to 127.0.0.1 and has no login, so any program already running as this
# user can call it. What it must stop is a *web page* doing so: a hostile site posting to localhost
# (cross-site request) or rebinding its own DNS name to 127.0.0.1. Both are rejected below.
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}


def _split_host(value: str):
    host, _, port = value.rpartition(":") if not value.endswith("]") and ":" in value else (value, "", "")
    return host.lower(), port


@app.middleware("http")
async def local_only_guard(request, call_next):
    if request.url.path.startswith("/api/"):
        host, port = _split_host(request.headers.get("host", ""))
        if host not in _LOCAL_HOSTS:
            return JSONResponse({"detail": "Forbidden host"}, status_code=403)
        origin = request.headers.get("origin")
        if origin:
            parsed = urlparse(origin)
            same_origin = (parsed.hostname or "").lower() in {h.strip("[]") for h in _LOCAL_HOSTS} and \
                str(parsed.port or "") == port
            if not same_origin:
                return JSONResponse({"detail": "Cross-origin request blocked"}, status_code=403)
    return await call_next(request)


class ConfigData(BaseModel):
    data: Dict[str, Any]

# Endpoints for Snippets
@app.get("/api/snippets")
def get_snippets():
    return ConfigManager.get_snippets()

@app.post("/api/snippets")
def update_snippets(payload: ConfigData):
    if ConfigManager.update_snippets(payload.data):
        return {"status": "success"}
    raise HTTPException(status_code=500, detail="Failed to update snippets")

# Endpoints for Shortcuts
@app.get("/api/shortcuts")
def get_shortcuts():
    return ConfigManager.get_shortcuts()

@app.post("/api/shortcuts")
def update_shortcuts(payload: ConfigData):
    if ConfigManager.update_shortcuts(payload.data):
        return {"status": "success"}
    raise HTTPException(status_code=500, detail="Failed to update shortcuts")

# Endpoints for Commands
@app.get("/api/commands")
def get_commands():
    return ConfigManager.get_commands()

@app.post("/api/commands")
def update_commands(payload: ConfigData):
    if ConfigManager.update_commands(payload.data):
        return {"status": "success"}
    raise HTTPException(status_code=500, detail="Failed to update commands")

# Endpoints for Vault (Zero-Knowledge Architecture)
@app.post("/api/vault/encrypt")
def vault_encrypt():
    raise HTTPException(
        status_code=410,
        detail="Zero-knowledge architecture: Master passwords are never sent to the server. Encryption must be performed client-side using WebCrypto."
    )

@app.post("/api/vault/decrypt")
def vault_decrypt():
    raise HTTPException(
        status_code=410,
        detail="Zero-knowledge architecture: Master passwords are never sent to the server. Decryption must be performed client-side using WebCrypto."
    )

# --- SQLite Persistence Endpoints ---
class RecordPayload(BaseModel):
    category: str  # 'vault', 'file', 'command'
    key: str
    value: str

class RecordDeletePayload(BaseModel):
    category: str
    key: str

@app.get("/api/records")
def get_all_records():
    from shellsense.core.db import DatabaseManager
    db = DatabaseManager.get_instance()
    return {
        "vault_passwords": db.get_vault_passwords(),
        "file_shortcuts": db.get_file_shortcuts(),
        "terminal_commands": db.get_terminal_commands()
    }

@app.post("/api/records")
def save_record(payload: RecordPayload):
    from shellsense.core.db import DatabaseManager
    db = DatabaseManager.get_instance()
    success = db.save_entry(payload.category, payload.key, payload.value)
    if success:
        return {"status": "success", "category": payload.category, "key": payload.key}
    raise HTTPException(status_code=500, detail="Failed to save record to SQLite")

@app.delete("/api/records")
def delete_record(payload: RecordDeletePayload):
    from shellsense.core.db import DatabaseManager
    db = DatabaseManager.get_instance()
    success = db.delete_entry(payload.category, payload.key)
    if success:
        return {"status": "success", "category": payload.category, "key": payload.key}
    raise HTTPException(status_code=500, detail="Failed to delete record from SQLite")

# --- Local AI Pipeline & Intent Disambiguation Endpoints ---
class QueryPayload(BaseModel):
    query: str
    top_k: int = 5

class PromptPayload(BaseModel):
    prompt: str

@app.post("/api/ai/classify")
def classify_intent(payload: QueryPayload):
    from shellsense.services.local_model_service import LocalModelService
    svc = LocalModelService.get_instance()
    candidates = svc.get_ranked_intent_candidates(payload.query, top_k=payload.top_k)
    return {"query": payload.query, "candidates": candidates}

@app.post("/api/ai/synthesize")
def synthesize_command(payload: PromptPayload):
    from shellsense.services.local_model_service import LocalModelService
    svc = LocalModelService.get_instance()
    syntax = svc.generate_shell_syntax(payload.prompt)
    return {"prompt": payload.prompt, "syntax": syntax}

# --- Native File Chooser Dialog Endpoint ---
import asyncio
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

_dialog_pool = ThreadPoolExecutor(max_workers=2)
_DEFAULT_DIALOG_TITLE = "Select Target File for Shortcut"
_MAX_DIALOG_TITLE_LEN = 120


def _sanitize_dialog_title(title: Optional[str]) -> str:
    if not title:
        return _DEFAULT_DIALOG_TITLE
    cleaned = re.sub(r"[\r\n\x00]+", " ", str(title)).strip()
    return cleaned[:_MAX_DIALOG_TITLE_LEN] or _DEFAULT_DIALOG_TITLE


def _open_native_file_dialog(title: str = _DEFAULT_DIALOG_TITLE) -> Optional[str]:
    safe_title = _sanitize_dialog_title(title)
    # 1. Try tkinter (standard Python GUI)
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        selected = filedialog.askopenfilename(title=safe_title)
        root.destroy()
        if selected:
            return os.path.normpath(selected)
    except Exception as e:
        from shellsense.core.logger import logger
        logger.warning(f"Tkinter file dialog failed: {e}")

    # 2. Windows PowerShell fallback
    try:
        import subprocess
        ps_script = (
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$f = New-Object System.Windows.Forms.OpenFileDialog; "
            "$f.Title = $env:SHELLSENSE_DIALOG_TITLE; "
            "$f.Filter = 'All Files (*.*)|*.*'; "
            "if ($f.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $f.FileName }"
        )
        env = os.environ.copy()
        env["SHELLSENSE_DIALOG_TITLE"] = safe_title
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
        )
        output = res.stdout.strip()
        if output:
            return os.path.normpath(output)
    except Exception as e:
        from shellsense.core.logger import logger
        logger.warning(f"PowerShell file dialog failed: {e}")

    return None

class FileDialogPayload(BaseModel):
    title: Optional[str] = _DEFAULT_DIALOG_TITLE

@app.post("/api/choose-file")
async def api_choose_file(payload: Optional[FileDialogPayload] = None):
    title = _sanitize_dialog_title(payload.title if payload else None)
    loop = asyncio.get_running_loop()
    chosen_path = await loop.run_in_executor(_dialog_pool, _open_native_file_dialog, title)
    return {
        "file_path": chosen_path,
        "cancelled": not bool(chosen_path)
    }

import sys
# Mount static files for the frontend
if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
    # We are running in a PyInstaller bundle
    static_dir = os.path.join(sys._MEIPASS, "static")
else:
    # We are running in a normal Python environment
    static_dir = os.path.join(os.path.dirname(__file__), "static")

if not os.path.exists(static_dir):
    try:
        os.makedirs(static_dir)
    except Exception:
        pass

app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
