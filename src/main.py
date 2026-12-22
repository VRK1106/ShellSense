import sys
import os
import threading
import logging
import multiprocessing

from shellsense.core.single_instance import ensure_single_instance

logger = logging.getLogger(__name__)

def start_server():
    try:
        import uvicorn
        from shellsense.web.server import app

        # Run FastAPI web server on port 8000
        config = uvicorn.Config(app, host="127.0.0.1", port=8000, log_level="error")
        server = uvicorn.Server(config)
        server.run()
    except Exception as e:
        logger.error(f"Optional web server failed to start: {e}", exc_info=True)

def _log_uncaught(exc_type, exc, tb):
    # PyQt6 aborts the process on an unhandled exception inside a slot; log instead.
    logger.error("Uncaught exception", exc_info=(exc_type, exc, tb))


if __name__ == '__main__':
    sys.excepthook = _log_uncaught
    # Required for multiprocessing in PyInstaller bundles on Windows
    multiprocessing.freeze_support()
    
    # Redirect stdout and stderr to a log file to avoid crashes in windowed mode
    if getattr(sys, 'frozen', False):
        log_dir = os.path.dirname(sys.executable)
    else:
        log_dir = os.path.dirname(os.path.abspath(__file__))
    
    log_file_path = os.path.join(log_dir, "app_startup.log")
    try:
        log_file = open(log_file_path, "a", encoding="utf-8")
        sys.stdout = log_file
        sys.stderr = log_file
    except Exception as e:
        logger.warning(f"Failed to redirect stdout/stderr to {log_file_path}: {e}")

    # Enforce single-instance lock early to prevent duplicate tray icons/processes
    if not ensure_single_instance():
        sys.exit(0)

    # Start the web server only if explicitly requested via --web flag or env var
    if "--web" in sys.argv or os.environ.get("SHELLSENSE_ENABLE_WEB") == "1":
        try:
            server_thread = threading.Thread(target=start_server, daemon=True)
            server_thread.start()
        except Exception as e:
            logger.error(f"Failed to launch optional web server thread: {e}", exc_info=True)

    # Start the PyQt UI. Imported here so that clicking an icon while the app runs exits without loading Qt.
    from shellsense.ui.interface import main as run_ui
    run_ui()
