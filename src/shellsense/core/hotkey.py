"""Global hotkey via the native Win32 RegisterHotKey API.

Why not a keyboard hook: low-level hooks (the `keyboard` package) are silently removed by
Windows when the callback is slow (LowLevelHooksTimeout), which happens on weak PCs and
after sleep/unlock. RegisterHotKey is owned by the OS and is never dropped.

Why a dedicated thread: Qt's idle event loop is not woken by WM_HOTKEY, so a Qt native event
filter never sees it while the app is idle. A tiny thread blocked in GetMessage costs no CPU,
and `callback` (a Qt signal emit) is safe to call from it.
"""
import ctypes
import threading
from ctypes import wintypes

from shellsense.core.logger import logger

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
VK_SPACE = 0x20
ERROR_HOTKEY_ALREADY_REGISTERED = 1409
_HOTKEY_ID = 0x5353  # "SS"

DEFAULT_HOTKEY = "Ctrl+Shift+Space"
# The names double as `keyboard` library combos (case-insensitive) for the fallback hook.
HOTKEYS = {
    DEFAULT_HOTKEY: MOD_CONTROL | MOD_SHIFT,
    "Ctrl+Alt+Space": MOD_CONTROL | MOD_ALT,
    "Alt+Shift+Space": MOD_ALT | MOD_SHIFT,
    "Alt+Space": MOD_ALT,
}


def current_hotkey() -> str:
    from shellsense.core.preferences import get_pref
    name = get_pref("hotkey", DEFAULT_HOTKEY)
    return name if name in HOTKEYS else DEFAULT_HOTKEY


class NativeHotkey:
    """Registers one of HOTKEYS for the whole session."""

    def __init__(self, callback, name=DEFAULT_HOTKEY):
        self._callback = callback
        self.name = name
        self.registered = False
        self.last_error = 0
        self._thread = None
        self._thread_id = 0

    def register(self) -> bool:
        """Idempotent: safe to call again; stops any previous listener and registers cleanly."""
        self.unregister()
        ready = threading.Event()
        state = {}
        modifiers = HOTKEYS[self.name] | MOD_NOREPEAT

        def run():
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
            user32.RegisterHotKey.restype = wintypes.BOOL
            user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
            user32.GetMessageW.restype = ctypes.c_int
            state["tid"] = ctypes.windll.kernel32.GetCurrentThreadId()
            ok = bool(user32.RegisterHotKey(None, _HOTKEY_ID, modifiers, VK_SPACE))
            state["ok"] = ok
            state["err"] = 0 if ok else ctypes.get_last_error()
            ready.set()
            if not ok:
                return
            msg = wintypes.MSG()
            try:
                while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    if msg.message == WM_HOTKEY and msg.wParam == _HOTKEY_ID:
                        try:
                            self._callback()
                        except Exception as e:  # never kill the listener
                            logger.error(f"Hotkey callback error: {e}")
            finally:
                user32.UnregisterHotKey(None, _HOTKEY_ID)

        t = threading.Thread(target=run, name="ShellSenseHotkey", daemon=True)
        t.start()
        ready.wait(3.0)
        self.registered = bool(state.get("ok"))
        self.last_error = state.get("err", -1)
        if self.registered:
            self._thread, self._thread_id = t, state["tid"]
            logger.info(f"Native hotkey {self.name} registered.")
        elif self.last_error == ERROR_HOTKEY_ALREADY_REGISTERED:
            logger.warning(f"{self.name} is already taken by another app or input method.")
        else:
            logger.warning(f"RegisterHotKey failed, error {self.last_error}.")
        return self.registered

    def unregister(self):
        if self._thread is not None and self._thread.is_alive() and self._thread_id:
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
            self._thread.join(1.0)
        self._thread, self._thread_id, self.registered = None, 0, False
