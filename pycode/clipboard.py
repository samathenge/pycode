"""Read plain text from the Windows clipboard (stdlib ctypes only). Elsewhere the terminal itself pastes, so this returns None.

The text is untrusted: the caller sanitizes and caps it. It is never logged."""
import ctypes
import sys
import time

CF_UNICODETEXT = 13
TRIES = 5
RETRY_DELAY = 0.02              # seconds; another program may hold the clipboard for a moment
MAX_CHARS = 400_000             # most characters copied out (the input line caps again after cleaning)


def is_windows():
    return sys.platform == "win32"


def read_clipboard_text():
    """The clipboard's text, or None (not Windows, empty, not text, or any error)."""
    if not is_windows():
        return None
    try:
        return _read_windows()
    except Exception:
        return None


def _read_windows():
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    handle, pointer = ctypes.c_void_p, ctypes.c_void_p
    for fn, args, res in (
        (user32.OpenClipboard, [handle], ctypes.c_int),
        (user32.GetClipboardData, [ctypes.c_uint], handle),
        (user32.CloseClipboard, [], ctypes.c_int),
        (kernel32.GlobalLock, [handle], pointer),
        (kernel32.GlobalUnlock, [handle], ctypes.c_int),
        (kernel32.GlobalSize, [handle], ctypes.c_size_t),
    ):
        fn.argtypes, fn.restype = args, res
    for attempt in range(TRIES):
        if user32.OpenClipboard(None):
            break
        if attempt < TRIES - 1:
            time.sleep(RETRY_DELAY)
    else:
        return None
    try:
        data = user32.GetClipboardData(CF_UNICODETEXT)
        if not data:
            return None
        ptr = kernel32.GlobalLock(data)
        if not ptr:
            return None
        try:
            size = min(kernel32.GlobalSize(data) // ctypes.sizeof(ctypes.c_wchar), MAX_CHARS)
            text = ctypes.wstring_at(ptr, size).split("\0", 1)[0]
        finally:
            kernel32.GlobalUnlock(data)
        return text or None
    finally:
        user32.CloseClipboard()
