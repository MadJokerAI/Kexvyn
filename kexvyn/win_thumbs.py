"""Asks Windows for a file's thumbnail: the same one File Explorer shows.

Windows keeps the thumbnails it has made in its own cache, so a file that was already shown in Explorer
(or here before) comes back in a few milliseconds, and clips need no FFmpeg. This uses Python's built-in
ctypes to call Windows directly; no extra package is needed.

How it works, in short: Windows gives every file a "shell item". We ask that item for its
IShellItemImageFactory (the part that makes pictures of it), ask that for a picture of the size we want,
and copy the picture Windows hands back (a GDI bitmap) into a QImage.

On Mac and Linux, or when Windows has no thumbnail for a file, thumbnail() returns a null QImage, and
the Feed makes one itself instead.
"""
import ctypes
import sys

from PySide6.QtGui import QImage

AVAILABLE = sys.platform == "win32"

if AVAILABLE:
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [("data1", ctypes.c_uint32), ("data2", ctypes.c_uint16), ("data3", ctypes.c_uint16),
                    ("data4", ctypes.c_ubyte * 8)]

    class SIZE(ctypes.Structure):
        _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]

    class BITMAP(ctypes.Structure):
        _fields_ = [("bmType", ctypes.c_long), ("bmWidth", ctypes.c_long), ("bmHeight", ctypes.c_long),
                    ("bmWidthBytes", ctypes.c_long), ("bmPlanes", wintypes.WORD), ("bmBitsPixel", wintypes.WORD),
                    ("bmBits", ctypes.c_void_p)]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", ctypes.c_long),
                    ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]

    # IShellItemImageFactory's id: {bcc18b79-ba16-442f-80c4-8a59c30c463b}
    IID_IMAGE_FACTORY = GUID(0xbcc18b79, 0xba16, 0x442f, (ctypes.c_ubyte * 8)(0x80, 0xc4, 0x8a, 0x59, 0xc3, 0x0c, 0x46, 0x3b))
    THUMBNAIL_ONLY = 0x08  # a real thumbnail or nothing; never the file type's icon
    IN_CACHE_ONLY = 0x10  # only one Windows has already made; never make a new one (slower than our own way)
    COINIT_APARTMENTTHREADED = 0x2

    _shell32, _gdi32, _user32, _ole32 = ctypes.windll.shell32, ctypes.windll.gdi32, ctypes.windll.user32, ctypes.windll.ole32
    _shell32.SHCreateItemFromParsingName.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(GUID),
                                                     ctypes.POINTER(ctypes.c_void_p)]
    _shell32.SHCreateItemFromParsingName.restype = ctypes.HRESULT
    _gdi32.GetObjectW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p]
    _gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                                 ctypes.c_void_p, wintypes.UINT]
    _gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
    _user32.GetDC.restype = wintypes.HDC
    _user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    # the two functions of the factory we call, by their place in its table: Release (2) and GetImage (3)
    _Release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
    _GetImage = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, SIZE, ctypes.c_int, ctypes.POINTER(wintypes.HBITMAP))


def start_thread():
    """Call once in each thread that asks for thumbnails, before the first one."""
    if AVAILABLE:
        _ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)


def end_thread():
    if AVAILABLE:
        _ole32.CoUninitialize()


def thumbnail(path, side, cached_only=False):
    """Windows' thumbnail of the file, at most side pixels on its longer side. Null if there is none.
    cached_only: only one Windows already has (from File Explorer, say), which comes back in a few
    milliseconds. Making a new one takes Windows longer than the Feed's own way, as it also stores it."""
    if not AVAILABLE:
        return QImage()
    factory = ctypes.c_void_p()
    try:
        _shell32.SHCreateItemFromParsingName(str(path), None, ctypes.byref(IID_IMAGE_FACTORY), ctypes.byref(factory))
    except OSError:  # no such file, or Windows can't open it
        return QImage()
    table = ctypes.cast(ctypes.cast(factory, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    bitmap = wintypes.HBITMAP()
    try:
        _GetImage(table[3])(factory, SIZE(side, side), THUMBNAIL_ONLY | (IN_CACHE_ONLY if cached_only else 0),
                            ctypes.byref(bitmap))
    except OSError:  # no thumbnail for this kind of file, or thumbnails are turned off
        return QImage()
    finally:
        _Release(table[2])(factory)
    try:
        return _to_image(bitmap)
    finally:
        _gdi32.DeleteObject(bitmap)


def _to_image(bitmap):
    """Copy a Windows bitmap into a QImage, top row first, 4 bytes a pixel (blue, green, red, alpha)."""
    info = BITMAP()
    if not _gdi32.GetObjectW(bitmap, ctypes.sizeof(info), ctypes.byref(info)) or info.bmWidth <= 0 or info.bmHeight <= 0:
        return QImage()
    width, height = info.bmWidth, abs(info.bmHeight)
    header = BITMAPINFOHEADER(biSize=ctypes.sizeof(BITMAPINFOHEADER), biWidth=width, biHeight=-height,  # minus: top row first
                              biPlanes=1, biBitCount=32, biCompression=0)
    pixels = ctypes.create_string_buffer(width * height * 4)
    screen = _user32.GetDC(None)
    try:
        rows = _gdi32.GetDIBits(screen, bitmap, 0, height, pixels, ctypes.byref(header), 0)
    finally:
        _user32.ReleaseDC(None, screen)
    if rows != height:
        return QImage()
    data = pixels.raw
    # Pictures without see-through parts often come with an alpha of 0 everywhere: then alpha is not used
    see_through = bool(data[3::4].strip(b"\0"))  # every 4th byte is alpha; strip() checks them all quickly
    kind = QImage.Format.Format_ARGB32_Premultiplied if see_through else QImage.Format.Format_RGB32
    return QImage(data, width, height, width * 4, kind).copy()  # copy: the QImage gets its own pixels
