"""Global hotkey via the native Win32 RegisterHotKey API.

Why not a keyboard hook: low-level hooks (the `keyboard` package) are silently removed by
Windows when the callback is slow (LowLevelHooksTimeout), which happens on weak PCs and
after sleep/unlock. RegisterHotKey is owned by the OS, is never dropped, and costs no CPU.
"""
import ctypes
from ctypes import wintypes

from PyQt6.QtCore import QAbstractNativeEventFilter
from PyQt6.QtWidgets import QApplication

from shellsense.core.logger import logger

WM_HOTKEY = 0x0312
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
VK_SPACE = 0x20
ERROR_HOTKEY_ALREADY_REGISTERED = 1409
_HOTKEY_ID = 0x5353  # "SS"


class _HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, callback):
        super().__init__()
        self._callback = callback

    def nativeEventFilter(self, event_type, message):
        try:
            if event_type == b"windows_generic_MSG":
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == WM_HOTKEY and msg.wParam == _HOTKEY_ID:
                    self._callback()
                    return True, 0
        except Exception as e:  # never let a bad event reach Qt as an exception
            logger.error(f"Hotkey filter error: {e}")
        return False, 0


class NativeHotkey:
    """Registers Ctrl+Shift+Space (default) for the whole session on the GUI thread."""

    def __init__(self, callback, modifiers=MOD_CONTROL | MOD_SHIFT, vk=VK_SPACE):
        self._filter = _HotkeyFilter(callback)
        self._modifiers = modifiers | MOD_NOREPEAT
        self._vk = vk
        self.registered = False
        self.last_error = 0
        self._installed = False

    def register(self) -> bool:
        """Idempotent: safe to call again (for example after unlock); re-registers cleanly."""
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        user32.RegisterHotKey.restype = wintypes.BOOL
        user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        if self.registered:
            user32.UnregisterHotKey(None, _HOTKEY_ID)
            self.registered = False
        if not self._installed:
            app = QApplication.instance()
            if app is None:
                return False
            app.installNativeEventFilter(self._filter)
            self._installed = True
        ok = bool(user32.RegisterHotKey(None, _HOTKEY_ID, self._modifiers, self._vk))
        self.last_error = 0 if ok else ctypes.get_last_error()
        self.registered = ok
        if ok:
            logger.info("Native hotkey Ctrl+Shift+Space registered.")
        elif self.last_error == ERROR_HOTKEY_ALREADY_REGISTERED:
            logger.warning("Ctrl+Shift+Space is already taken by another app or input method.")
        else:
            logger.warning(f"RegisterHotKey failed, error {self.last_error}.")
        return ok

    def unregister(self):
        if self.registered:
            try:
                ctypes.WinDLL("user32").UnregisterHotKey(None, _HOTKEY_ID)
            except Exception:
                pass
            self.registered = False
