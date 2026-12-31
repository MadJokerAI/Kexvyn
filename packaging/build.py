"""Build the program, test it, and make the installer, and on Windows the small update:  py packaging/build.py
It first runs check_user_data.py, so a version that could harm people's Gallery or Notes is never built. check_versions.py tells
when a program inside Kexvyn, such as ExifTool, is outdated."""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "packaging")]
import small_update  # noqa: E402
from kexvyn import __version__, updates  # noqa: E402

DIST = ROOT / "dist"
WINDOWS = sys.platform == "win32"
LINUX = sys.platform.startswith("linux")
MAC = sys.platform == "darwin"
APP = DIST / "Kexvyn.app"  # Mac: the program, as one app


# Linux: what the desktop file offers Kexvyn for, by file ending (IMAGE_EXTS and VIDEO_EXTS; a test compares them)
MIME_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
              ".bmp": "image/bmp", ".gif": "image/gif", ".mp4": "video/mp4", ".mov": "video/quicktime",
              ".m4v": "video/x-m4v", ".mkv": "video/x-matroska", ".avi": "video/x-msvideo", ".webm": "video/webm",
              ".wmv": "video/x-ms-wmv", ".mpg": "video/mpeg", ".mpeg": "video/mpeg", ".flv": "video/x-flv",
              ".ts": "video/mp2t"}


def desktop_file():
    """Linux: kexvyn.desktop, which names the program in menus and in "Open With"."""
    types = "".join(f"{kind};" for kind in dict.fromkeys(MIME_TYPES.values()))
    return ("[Desktop Entry]\nType=Application\nName=Kexvyn\nComment=Finish videos and pictures before sharing them\n"
            f"Exec=Kexvyn %F\nIcon=kexvyn\nCategories=AudioVideo;Video;Graphics;\nMimeType={types}\nTerminal=false\n")


def tool(name):
    """FFmpeg's shared build in tools/ffmpeg (small programs and their DLLs), or else one on PATH."""
    own = ROOT / "tools" / "ffmpeg" / (f"{name}.exe" if WINDOWS else name)
    found = own if own.is_file() else shutil.which(name)
    if not found:
        sys.exit(f"{name} was not found. Put FFmpeg's shared build in tools/ffmpeg, or install FFmpeg.")
    return Path(found).resolve()


def rife():
    """RIFE for smooth motion: its program, DLL, licence and models (every rife-v* folder), or None."""
    folder = ROOT / "tools" / "rife"
    program = "rife-ncnn-vulkan.exe" if WINDOWS else "rife-ncnn-vulkan"
    if not (folder / program).is_file() or not (folder / "rife-v4.6").is_dir():
        print("Note: RIFE was not found in tools/rife, so smooth motion will use FFmpeg's slower way.")
        return None
    return folder


def exiftool():
    """ExifTool's program, with exiftool_files beside it on Windows (both are needed), or None."""
    from kexvyn.exiftool import find

    found = find()
    if not found:
        print("Note: ExifTool was not found, so the program shows FFmpeg's shorter metadata list.\n"
              "      Put exiftool.exe and its exiftool_files folder in tools/exiftool to include it.")
        return None
    found = Path(found).resolve()
    if WINDOWS and not (found.parent / "exiftool_files" / "exiftool.pl").is_file():
        sys.exit(f"{found} has no exiftool_files folder beside it. Both come from the ExifTool zip.")
    return found


def build():
    ffmpeg, ffprobe = tool("ffmpeg"), tool("ffprobe")
    exif = exiftool()
    extra = {"KEXVYN_EXIFTOOL_BUILD": str(exif)} if exif else {}
    if rife():
        extra["KEXVYN_RIFE_BUILD"] = str(rife())
    if MAC and mac_icon():
        extra["KEXVYN_ICNS"] = str(mac_icon())
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN",
                    "--distpath", str(DIST), "--workpath", str(ROOT / "build"), str(ROOT / "packaging" / "Kexvyn.spec")],
                   check=True, env=os.environ | {"KEXVYN_FFMPEG": str(ffmpeg), "KEXVYN_FFPROBE": str(ffprobe)} | extra)
    licenses(ffmpeg, exif)
    if WINDOWS:
        trim()
    else:  # programs kept as data lose their "may run" mark on the way
        places = [DIST / "Kexvyn" / "_internal"]
        if MAC:
            places += [APP / "Contents" / "Resources", APP / "Contents" / "Frameworks"]
        for place in places:
            for folder in ("ffmpeg", "rife", "exiftool"):
                for path in (place / folder).glob("*"):
                    if path.is_file() and not path.is_symlink() and path.suffix not in (".bin", ".param", ".txt", ".dll"):
                        path.chmod(0o755)
    if MAC:  # sign it again, without an Apple account ("ad hoc"), after the changes above
        subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(APP)], check=True)
    return exif


def mac_icon():
    """Mac: the K icon as an .icns file, made from app.ico with Qt. None if Qt can't write .icns."""
    from PySide6.QtGui import QGuiApplication, QIcon, QImageWriter

    icns = ROOT / "build" / "app.icns"
    if icns.is_file():
        return icns
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    application = QGuiApplication.instance() or QGuiApplication([])
    if b"icns" not in [bytes(name) for name in QImageWriter.supportedImageFormats()]:
        print("Note: Qt can't write .icns here, so the Mac app gets the standard icon.")
        return None
    icns.parent.mkdir(parents=True, exist_ok=True)
    image = QIcon(str(ROOT / "kexvyn" / "assets" / "app.ico")).pixmap(512, 512).toImage()
    return icns if QImageWriter(str(icns), b"icns").write(image) else None


def trim():
    """Remove Qt parts Kexvyn never uses. The self-test afterwards shows nothing needed went with them."""
    qt = DIST / "Kexvyn" / "_internal" / "PySide6"
    unused = ["opengl32sw.dll",  # drawing without a graphics card, for OpenGL; Kexvyn draws without OpenGL
              "translations",  # Qt's own texts in other languages; Kexvyn is in English
              "Qt6Quick.dll", "Qt6Qml.dll", "Qt6QmlModels.dll", "Qt6QmlMeta.dll", "Qt6QmlWorkerScript.dll",
              "Qt6Pdf.dll", "QtOpenGL.pyd", "Qt6VirtualKeyboard.dll",  # Qt6OpenGL*.dll stay: QtUiTools needs them
              "plugins/imageformats/qpdf.dll", "plugins/platforminputcontexts",
              "plugins/tls/qopensslbackend.dll", "libcrypto-3-x64.dll", "libssl-3-x64.dll"]  # Windows' own TLS is used
    saved = 0
    for name in unused:
        path = qt / name
        if path.is_dir():
            saved += sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
            shutil.rmtree(path)
        elif path.is_file():
            saved += path.stat().st_size
            path.unlink()
    print(f"Removed {saved / 1e6:.0f} MB of unused Qt parts")


def licenses(ffmpeg, exif):
    """Put the license texts of what ships with Kexvyn in a licenses folder (opened from About)."""
    import numpy
    import PySide6

    folder = DIST / "Kexvyn" / "licenses"
    folder.mkdir(exist_ok=True)
    shutil.copy(ROOT / "LICENSE", folder / "Kexvyn-LICENSE.txt")  # Kexvyn's own: GPL-3.0
    if rife():
        shutil.copy(rife() / "LICENSE", folder / "RIFE-ncnn-vulkan-LICENSE.txt")
        (folder / "RIFE-NOTICE.txt").write_text(
            "Smooth motion uses rife-ncnn-vulkan by nihui (MIT License, see RIFE-ncnn-vulkan-LICENSE.txt),\n"
            "as built by TNTwise with the newer models: https://github.com/TNTwise/rife-ncnn-vulkan\n"
            "(from https://github.com/nihui/rife-ncnn-vulkan). The RIFE v4.6 and v4.26 models are by\n"
            "hzwer et al. (MIT License): https://github.com/hzwer/Practical-RIFE. vcomp140.dll is\n"
            "Microsoft's OpenMP runtime, part of the Visual C++ Redistributable.\n", encoding="utf-8")
    found = {"FFmpeg-LICENSE.txt": [ffmpeg.parent.parent / "LICENSE", ffmpeg.parent / "LICENSE",
                                    ffmpeg.parent.parent / "LICENSE.txt"],
             "Python-LICENSE.txt": [Path(sys.base_prefix) / "LICENSE.txt", Path(sys.base_prefix) / "LICENSE",
                                   Path(sys.base_prefix) / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "LICENSE.txt"]}
    for name, places in found.items():
        place = next((path for path in places if path.is_file()), None)
        if place:
            shutil.copy(place, folder / name)
        else:
            print(f"Note: {name} was not found. Add it before sharing the program.")
    for text in (ROOT / "packaging" / "licenses").glob("*.txt"):  # kept in the project, e.g. Qt's LGPL-3.0
        shutil.copy(text, folder / text.name)
    if exif:
        (folder / "ExifTool-NOTICE.txt").write_text(
            "Kexvyn includes ExifTool by Phil Harvey, which reads the full metadata list.\n"
            "ExifTool is free software; you can redistribute it and/or modify it under the same terms as Perl\n"
            "itself (the GNU General Public License or the Artistic License).\n"
            "Source code and license: https://exiftool.org/\n"
            "On Windows it runs with Strawberry Perl (https://strawberryperl.com/). Its files, with their\n"
            "license texts, are in _internal/exiftool/exiftool_files.\n", encoding="utf-8")
    numpy_info = Path(numpy.__file__).parent.parent / f"numpy-{numpy.__version__}.dist-info" / "licenses"
    if numpy_info.is_dir():
        shutil.copytree(numpy_info, folder / "NumPy", dirs_exist_ok=True)
    (folder / "Qt-NOTICE.txt").write_text(
        f"Kexvyn uses Qt for Python (PySide6) {PySide6.__version__}, which includes the Qt libraries.\n"
        "They are used under the GNU Lesser General Public License version 3 (LGPL-3.0).\n"
        "The LGPL-3.0 adds to the GNU General Public License version 3, whose text is in FFmpeg-LICENSE.txt.\n\n"
        "LGPL-3.0 text:   LGPL-3.0.txt in this folder (from https://www.gnu.org/licenses/lgpl-3.0.txt)\n"
        "Source code:     https://code.qt.io/  and  https://download.qt.io/official_releases/QtForPython/\n\n"
        "You may replace the Qt files in the program folder (the PySide6 folder and the Qt6*.dll files)\n"
        "with your own build of the same version.\n", encoding="utf-8")


def check(program, exif, home=None, update=None):
    """Run the program's self-test without Python or FFmpeg on PATH, as on someone else's computer.
    home: the folder the report must show the tools were found in (normally the program's own);
    False when it runs from somewhere else, as an AppImage or an app on a mounted .dmg does.
    update: a small update to start it with, unpacked as Kexvyn itself does."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        report = Path(temp) / "report.txt"
        clean = {key: value for key, value in os.environ.items() if not key.upper().startswith(("PYTHON", "QT_"))}
        clean["PATH"] = r"C:\Windows\System32;C:\Windows" if WINDOWS else "/usr/bin:/bin"
        if WINDOWS:
            clean["LOCALAPPDATA"] = temp  # where winget's FFmpeg would be found, and the small updates
            if update:
                updates.unpack(update, __version__, Path(temp) / "Kexvyn Qt" / "updates")
            clean["QT_QPA_FONTDIR"] = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
        clean["QT_QPA_PLATFORM"] = "offscreen"  # drawn in memory: a build never takes the focus from another window
        clean["APPIMAGE_EXTRACT_AND_RUN"] = "1"  # an AppImage runs without FUSE, which GitHub's computers lack
        try:
            code = subprocess.run([str(program), "--self-test", str(report)], env=clean, timeout=300, cwd=temp).returncode
        except subprocess.TimeoutExpired:  # run() has stopped it
            code = "timeout"
        text = report.read_text(encoding="utf-8") if report.is_file() else "It did not start."
        if code == "timeout":
            text += "It stopped answering after the last step above (a message box may have been waiting).\n"
    print(text)
    home = program.parent if home is None else home
    if code != 0 or home and str(home).casefold() not in text.casefold():
        sys.exit("The packaged program failed its self-test.")
    if (f"Kexvyn {__version__}, packaged: True" + (", a small update" if update else "")) not in text.splitlines():
        sys.exit("The self-test was done by another version of Kexvyn.")
    if exif and "ExifTool: ok" not in text:
        sys.exit("The packaged program could not use its ExifTool.")
    if rife() and "smooth motion: ok, with RIFE" not in text:
        print("Note: the packaged RIFE did not run here, so smooth motion fell back to FFmpeg. "
              "That is expected only on a computer without a Vulkan graphics card.")


def installer(update=None):
    folders = [os.environ.get("LOCALAPPDATA", "") + r"\Programs", os.environ.get("ProgramFiles(x86)", ""),
               os.environ.get("ProgramFiles", "")]
    compilers = [Path(folder) / f"Inno Setup {n}" / "ISCC.exe" for n in (6, 7) for folder in folders]
    compiler = next((path for path in compilers if path.is_file()), None)
    if not compiler:
        print("Inno Setup was not found, so there is no installer. The program itself is in dist/Kexvyn.")
        return
    subprocess.run([str(compiler), "/Qp", f"/DAppVersion={__version__}", str(ROOT / "packaging" / "installer.iss")], check=True)
    release_files(DIST / "Kexvyn-Setup.exe", update)


def release_files(setup, update=None):
    """What a GitHub release needs besides the installer: its checksum, which the update check
    insists on, and notes to fill in (shown in Kexvyn before an update). The same for the small update, when there is one."""
    files = []
    for path in [setup, update] if update else [setup]:
        checksum = path.with_name(path.name + ".sha256")
        checksum.write_text(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n", encoding="utf-8")
        files += [path, checksum]
    notes = DIST / f"release-notes-{__version__}.md"
    if not notes.exists():  # never overwrite notes already written
        notes.write_text(
            f"## What's new in Kexvyn {__version__}\n\n- \n\n## Fixed\n\n- \n\n"
            "Your Gallery and Notes folders are safe: updates never change or remove them.\n\n"
            "<!-- Paste this into the release on GitHub. Tag it v" + __version__ + " and attach "
            f"{', '.join(path.name for path in files)}. -->\n", encoding="utf-8")
    print("To attach to the release:", *files, "Its notes:", notes, sep="\n")


def appimage():
    """Linux: pack dist/Kexvyn into one file, dist/Kexvyn-x86_64.AppImage, with appimagetool."""
    from PySide6.QtGui import QGuiApplication, QIcon

    tool = ROOT / "build" / "appimagetool-x86_64.AppImage"
    if not tool.is_file():
        print("Downloading appimagetool …", flush=True)
        urllib.request.urlretrieve(
            "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage", tool)
        tool.chmod(0o755)
    appdir = ROOT / "build" / "Kexvyn.AppDir"
    shutil.rmtree(appdir, ignore_errors=True)
    shutil.copytree(DIST / "Kexvyn", appdir / "usr" / "lib" / "kexvyn", symlinks=True)
    run = appdir / "AppRun"  # what starts when the AppImage is opened
    run.write_text('#!/bin/sh\nHERE="$(dirname "$(readlink -f "$0")")"\nexec "$HERE/usr/lib/kexvyn/Kexvyn" "$@"\n')
    run.chmod(0o755)
    (appdir / "kexvyn.desktop").write_text(desktop_file())
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    application = QGuiApplication.instance() or QGuiApplication([])  # needed to draw the icon
    QIcon(str(ROOT / "kexvyn" / "assets" / "app.ico")).pixmap(256, 256).save(str(appdir / "kexvyn.png"))
    output = DIST / "Kexvyn-x86_64.AppImage"
    subprocess.run([str(tool), str(appdir), str(output)], check=True,
                   env=os.environ | {"ARCH": "x86_64", "APPIMAGE_EXTRACT_AND_RUN": "1"})
    return output


def dmg():
    """Mac: put Kexvyn.app in dist/Kexvyn.dmg, beside a shortcut to Applications to drag it onto."""
    stage = ROOT / "build" / "dmg"
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)
    subprocess.run(["ditto", str(APP), str(stage / "Kexvyn.app")], check=True)  # ditto keeps what an app needs
    (stage / "Applications").symlink_to("/Applications")
    output = DIST / "Kexvyn.dmg"
    output.unlink(missing_ok=True)
    subprocess.run(["hdiutil", "create", "-volname", "Kexvyn", "-srcfolder", str(stage), "-format", "UDZO",
                    "-ov", str(output)], check=True)
    return output


def check_versions():
    """What check_versions.py says about the programs inside Kexvyn. It runs on its own, so whatever happens to it,
    the build goes on."""
    try:
        said = subprocess.run([sys.executable, str(ROOT / "packaging" / "check_versions.py")], capture_output=True,
                              text=True, errors="replace", timeout=120)
        text = said.stdout if said.returncode == 0 else f"  Could not be checked (it stopped with code {said.returncode}).\n"
    except (OSError, subprocess.TimeoutExpired) as error:
        text = f"  Could not be checked ({error}).\n"
    print("The programs inside Kexvyn:\n" + text, flush=True)
    return text


if __name__ == "__main__":
    versions = check_versions()
    small, now = False, None
    if WINDOWS:
        for old in DIST.glob("Kexvyn-Update-base*.zip*"):  # of an earlier build, so it can't be attached by mistake
            old.unlink()
        now = small_update.parts(tool("ffmpeg"), exiftool(), rife())
        small = small_update.is_wanted(now, small_update.first_full())  # stops here when a full version is needed
    # first: this version must not harm the Gallery and Notes folders people already have
    subprocess.run([sys.executable, str(ROOT / "packaging" / "check_user_data.py")], check=True)
    exif = build()
    if MAC:
        check(APP / "Contents" / "MacOS" / "Kexvyn", exif, home=APP)
    else:
        check(DIST / "Kexvyn" / ("Kexvyn.exe" if WINDOWS else "Kexvyn"), exif)
    if WINDOWS:
        update = None
        if small:
            update = small_update.make()
            print("The small update, in the first full version it is for:", flush=True)
            check(small_update.kept() / "Kexvyn" / "Kexvyn.exe", exif, update=update)
        else:
            small_update.keep(now, DIST / "Kexvyn")
        installer(update)
    elif LINUX:
        packed = appimage()
        check(packed, exif, home=False)  # the finished file too, as someone would open it
        release_files(packed)
    elif MAC:
        packed = dmg()
        mount = ROOT / "build" / "dmg-mounted"
        subprocess.run(["hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", str(mount), str(packed)], check=True)
        try:  # the app inside the finished .dmg too, as someone would open it
            check(mount / "Kexvyn.app" / "Contents" / "MacOS" / "Kexvyn", exif, home=False)
        finally:
            subprocess.run(["hdiutil", "detach", str(mount)], check=False)
        release_files(packed)
    if "OUTDATED" in versions:  # again, where it is seen
        print("Note: something inside Kexvyn is outdated.\n" + versions)
