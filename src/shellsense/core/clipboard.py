"""Asks Windows what the clipboard holds without reading it.

ShellSense reads copied text only when the user asks to save it, so everything here works from
format names and counters alone.
"""
import ctypes
from ctypes import wintypes

CF_UNICODETEXT = 13
# Password managers set one of these to ask other apps to leave the clipboard alone.
_PRIVATE_FORMATS = ("ExcludeClipboardContentFromMonitorProcessing", "Clipboard Viewer Ignore")

_user32 = ctypes.WinDLL("user32")
_user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
_user32.RegisterClipboardFormatW.restype = wintypes.UINT
_user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
_user32.GetClipboardSequenceNumber.restype = wintypes.DWORD


def holds_text() -> bool:
    """True when there is text that its source did not mark as private."""
    if not _user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return False
    return not any(_user32.IsClipboardFormatAvailable(_user32.RegisterClipboardFormatW(name))
                   for name in _PRIVATE_FORMATS)


def change_count() -> int:
    """Goes up every time anything is copied."""
    return _user32.GetClipboardSequenceNumber()
