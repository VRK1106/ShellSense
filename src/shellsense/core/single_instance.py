import sys
import os
import logging
import threading

logger = logging.getLogger("ShellSense.SingleInstance")

_mutex_handle = None
_show_event = None

# Passed when Windows starts the app at sign-in, so the bar does not open by itself.
BACKGROUND_FLAG = "--background"
_ASFW_ANY = 0xFFFFFFFF
_INFINITE = 0xFFFFFFFF


def started_in_background() -> bool:
    return BACKGROUND_FLAG in sys.argv


def on_show_request(callback) -> None:
    """Run callback each time another copy is launched from an icon. It runs on its own thread,
    so pass something thread-safe such as a Qt signal's emit. The blocked wait costs no CPU."""
    if _show_event is None:
        return

    def wait():
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        while kernel32.WaitForSingleObject(_show_event, _INFINITE) == 0:
            try:
                callback()
            except Exception as e:  # never kill the listener
                logger.error(f"Show request callback error: {e}")

    threading.Thread(target=wait, name="ShellSenseShowRequest", daemon=True).start()


def ensure_single_instance(app_id: str = "ShellSense_Application_Mutex") -> bool:
    """
    Guarantees only one instance of ShellSense is running at any time.
    Uses a Windows named mutex via kernel32.CreateMutexW.
    Returns True if this is the only/primary instance, False if another instance is already running.
    In that case the running copy is asked to open its bar, unless Windows started this one at sign-in.
    """
    global _mutex_handle, _show_event
    if sys.platform != "win32":
        return True

    if _mutex_handle is not None:
        return True

    try:
        import ctypes
        from ctypes import wintypes

        ERROR_ALREADY_EXISTS = 183

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateEventW.restype = wintypes.HANDLE
        kernel32.SetEvent.argtypes = [wintypes.HANDLE]

        # Auto-reset, and created before the mutex: a click while the first copy still loads is kept.
        event = kernel32.CreateEventW(None, False, False, f"Local\\{app_id}_Show")

        mutex_name = f"Local\\{app_id}"

        ctypes.set_last_error(0)
        handle = kernel32.CreateMutexW(None, False, mutex_name)
        last_error = ctypes.get_last_error()

        if not handle:
            logger.error(f"CreateMutexW failed with error code {last_error}; allowing start.")
            return True

        if last_error == ERROR_ALREADY_EXISTS:
            if event:
                if not started_in_background():
                    # This process was just clicked, so it may hand its right to take focus to the other copy.
                    user32 = ctypes.WinDLL("user32")
                    user32.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
                    user32.AllowSetForegroundWindow(_ASFW_ANY)
                    kernel32.SetEvent(event)
                kernel32.CloseHandle(event)
            kernel32.CloseHandle(handle)
            logger.warning("Another instance of ShellSense is already running. Exiting.")
            return False

        _mutex_handle = handle
        _show_event = event
        return True
    except Exception as e:
        logger.error(f"Failed to check/acquire single instance mutex: {e}")
        return True  # Fallback: let app run if mutex creation unexpectedly fails
