"""Windows only: the message of Kexvyn's icon beside the clock, without Windows' own sound.

Qt can show the message, but Windows then always plays its sound too, on top of the one chosen in Kexvyn. So we ask
Windows ourselves, with "no sound" in it. Qt still has the icon, and still hears it when the message is clicked.
"""
import ctypes
from ctypes import wintypes

QT_WINDOW = "QTrayIconMessageWindow"  # the hidden window Qt makes for its icon
CHANGE, INFO = 1, 0x10  # NIM_MODIFY, NIF_INFO
OWN_ICON, NO_SOUND, LARGE_ICON = 0x4, 0x10, 0x20  # NIIF_...
_icons = {}  # an icon file -> Windows' handle for it, loaded once


class NotifyIconData(ctypes.Structure):
    """Windows' NOTIFYICONDATAW."""
    _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT), ("uFlags", wintypes.UINT),
                ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON), ("szTip", wintypes.WCHAR * 128),
                ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD), ("szInfo", wintypes.WCHAR * 256),
                ("uVersion", wintypes.UINT), ("szInfoTitle", wintypes.WCHAR * 64), ("dwInfoFlags", wintypes.DWORD),
                ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", wintypes.HICON)]


def _qt_window():
    """The hidden window of Qt's icon, in this program."""
    user32, found = ctypes.windll.user32, []
    Each = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def look(window, _):
        text = ctypes.create_unicode_buffer(64)
        user32.GetWindowTextW(wintypes.HWND(window), text, 64)
        if text.value == QT_WINDOW:
            found.append(window)
        return not found
    user32.EnumThreadWindows(ctypes.windll.kernel32.GetCurrentThreadId(), Each(look), 0)
    return found[0] if found else None


def _icon(file):
    if file not in _icons:
        load = ctypes.windll.user32.LoadImageW
        load.restype = wintypes.HANDLE
        load.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        _icons[file] = load(None, str(file), 1, 64, 64, 0x10)  # an icon, from a file
    return _icons[file]


def _fits(text, room):
    """text, cut to what fits. An emoji takes two places in Windows' texts, so those are counted."""
    while len(text.encode("utf-16-le")) // 2 > room - 1:
        text = text[:-1]
    return text


def show(title, text, icon_file):
    """Show the message. False when it couldn't be asked for, so Qt can show it instead."""
    try:
        window = _qt_window()
        if not window:
            return False
        icon = _icon(icon_file)
        data = NotifyIconData(cbSize=ctypes.sizeof(NotifyIconData), hWnd=window, uID=0, uFlags=INFO, szInfo=_fits(text, 256),
                              szInfoTitle=_fits(title, 64), hBalloonIcon=icon,
                              dwInfoFlags=NO_SOUND | (OWN_ICON | LARGE_ICON if icon else 0))
        return bool(ctypes.windll.shell32.Shell_NotifyIconW(CHANGE, ctypes.byref(data)))
    except (OSError, ValueError, AttributeError):
        return False
