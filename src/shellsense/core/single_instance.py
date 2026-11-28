import sys
import os
import logging

logger = logging.getLogger("ShellSense.SingleInstance")

_mutex_handle = None

def ensure_single_instance(app_id: str = "ShellSense_Application_Mutex") -> bool:
    """
    Guarantees only one instance of ShellSense is running at any time.
    Uses a Windows named mutex via kernel32.CreateMutexW.
    Returns True if this is the only/primary instance, False if another instance is already running.
    """
    global _mutex_handle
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

        mutex_name = f"Local\\{app_id}"

        ctypes.set_last_error(0)
        handle = kernel32.CreateMutexW(None, False, mutex_name)
        last_error = ctypes.get_last_error()

        if not handle:
            logger.error(f"CreateMutexW failed with error code {last_error}; allowing start.")
            return True

        if last_error == ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            logger.warning("Another instance of ShellSense is already running. Exiting.")
            return False

        _mutex_handle = handle
        return True
    except Exception as e:
        logger.error(f"Failed to check/acquire single instance mutex: {e}")
        return True  # Fallback: let app run if mutex creation unexpectedly fails
