# PyInstaller recipe. Run it through build.py.
import os
import sys
from pathlib import Path

ROOT = Path(SPECPATH).parent
sys.path.insert(0, str(ROOT))
from kexvyn import __version__
from kexvyn.gallery import IMAGE_EXTS
from kexvyn.video import VIDEO_EXTS

ICON = str(ROOT / "kexvyn" / "assets" / "app.ico")
version = None
if sys.platform == "win32":
    from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct, StringTable,
                                                     VarFileInfo, VarStruct, VSVersionInfo)
    numbers = tuple(int(n) for n in __version__.split(".")) + (0,)
    version = VSVersionInfo(
        ffi=FixedFileInfo(filevers=numbers, prodvers=numbers),
        kids=[StringFileInfo([StringTable("040904B0", [
                  StringStruct("CompanyName", "MadJokerAI"),
                  StringStruct("FileDescription", "Kexvyn"),
                  StringStruct("FileVersion", __version__),
                  StringStruct("InternalName", "Kexvyn"),
                  StringStruct("LegalCopyright", "© MadJokerAI 2026"),
                  StringStruct("OriginalFilename", "Kexvyn.exe"),
                  StringStruct("ProductName", "Kexvyn"),
                  StringStruct("ProductVersion", __version__)])]),
              VarFileInfo([VarStruct("Translation", [1033, 1200])])])

DATAS = [(str(ROOT / "kexvyn" / "ui"), "kexvyn/ui"), (str(ROOT / "kexvyn" / "assets"), "kexvyn/assets")]
EXIFTOOL = os.environ.get("KEXVYN_EXIFTOOL_BUILD")
if EXIFTOOL:  # exiftool.find looks in exiftool/; exiftool_files (Windows) or lib (Mac, Linux) stays beside it
    DATAS.append((EXIFTOOL, "exiftool"))
    for folder in ("exiftool_files", "lib"):
        if (Path(EXIFTOOL).parent / folder).is_dir():
            DATAS.append((str(Path(EXIFTOOL).parent / folder), f"exiftool/{folder}"))

# FFmpeg goes in a folder of its own, with its DLLs, as data so PyInstaller doesn't spread its DLLs among Qt's
# (PySide6 brings its own avcodec-63.dll). video.find_tool looks in ffmpeg/.
FFMPEG_DIR = Path(os.environ["KEXVYN_FFMPEG"]).parent
DATAS += [(os.environ["KEXVYN_FFMPEG"], "ffmpeg"), (os.environ["KEXVYN_FFPROBE"], "ffmpeg")]
DATAS += [(str(dll), "ffmpeg") for dll in FFMPEG_DIR.glob("*.dll")]  # a shared build's libraries
RIFE = os.environ.get("KEXVYN_RIFE_BUILD")
if RIFE:  # video.find_rife looks in rife/
    DATAS += [(str(Path(RIFE) / name), "rife") for name in ("rife-ncnn-vulkan.exe", "vcomp140.dll", "rife-ncnn-vulkan")
              if (Path(RIFE) / name).is_file()]
    DATAS += [(str(model), f"rife/{model.name}") for model in Path(RIFE).glob("rife-v*") if model.is_dir()]

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=DATAS,
    hiddenimports=["kexvyn.selftest"],
    excludes=["tkinter", "PIL", "PySide6.QtWebEngineCore", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtOpenGL",
              "PySide6.QtOpenGLWidgets", "PySide6.QtPdf"],
)
# PyInstaller also copies the DLLs it finds in ffmpeg/ and rife/ to the main folder. Those copies are not used,
# and FFmpeg's avcodec-63.dll there could be taken for the one Qt brings, so they are left out.
OWN_FOLDERS = {name.lower() for name in [p.name for p in FFMPEG_DIR.glob("*.dll")] + (["vcomp140.dll"] if RIFE else [])}
a.binaries = [entry for entry in a.binaries if entry[0].lower() not in OWN_FOLDERS]

exe = EXE(PYZ(a.pure), a.scripts, [], exclude_binaries=True, name="Kexvyn", console=False, upx=False,
          icon=ICON if sys.platform == "win32" else None, version=version)
folder = COLLECT(exe, a.binaries, a.datas, name="Kexvyn", upx=False)
if sys.platform == "darwin":  # the Mac app, Kexvyn.app, made from that folder
    # what Finder offers Kexvyn for under "Open With". Alternate: it never makes itself the default
    types = [{"CFBundleTypeName": name, "CFBundleTypeRole": "Viewer", "LSHandlerRank": "Alternate",
              "CFBundleTypeExtensions": [ext[1:] for ext in exts]}
             for name, exts in (("Picture", IMAGE_EXTS), ("Video clip", VIDEO_EXTS))]
    BUNDLE(folder, name="Kexvyn.app", icon=os.environ.get("KEXVYN_ICNS"), bundle_identifier="com.madjokerai.kexvyn",
           version=__version__, info_plist={"CFBundleDisplayName": "Kexvyn", "NSHighResolutionCapable": True,
                                            "LSMinimumSystemVersion": "12.0", "CFBundleDocumentTypes": types})
