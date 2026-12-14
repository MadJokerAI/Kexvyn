"""Build the program, test it, and make the installer:  py packaging/build.py"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from kexvyn import __version__  # noqa: E402

DIST = ROOT / "dist"
WINDOWS = sys.platform == "win32"


def tool(name):
    found = shutil.which(name)
    if not found:
        sys.exit(f"{name} was not found. Install FFmpeg first.")
    return Path(found).resolve()


def build():
    ffmpeg, ffprobe = tool("ffmpeg"), tool("ffprobe")
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN",
                    "--distpath", str(DIST), "--workpath", str(ROOT / "build"), str(ROOT / "packaging" / "Kexvyn.spec")],
                   check=True, env=os.environ | {"KEXVYN_FFMPEG": str(ffmpeg), "KEXVYN_FFPROBE": str(ffprobe)})
    for licence in (ffmpeg.parent.parent / "LICENSE", ffmpeg.parent / "LICENSE"):
        if licence.is_file():
            shutil.copy(licence, DIST / "Kexvyn" / "FFmpeg-LICENSE.txt")
            break
    else:
        print("Note: FFmpeg's licence file was not found. Add it before sharing the program.")


def check(program):
    """Run the program's self-test without Python or FFmpeg on PATH, as on someone else's computer."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        report = Path(temp) / "report.txt"
        clean = {key: value for key, value in os.environ.items() if not key.upper().startswith(("PYTHON", "QT_"))}
        clean["PATH"] = r"C:\Windows\System32;C:\Windows" if WINDOWS else "/usr/bin:/bin"
        if WINDOWS:
            clean["LOCALAPPDATA"] = temp  # where winget's FFmpeg would be found
        code = subprocess.run([str(program), "--self-test", str(report)], env=clean, timeout=300, cwd=temp).returncode
        text = report.read_text(encoding="utf-8") if report.is_file() else "It did not start."
    print(text)
    if code != 0 or str(program.parent).casefold() not in text.casefold():
        sys.exit("The packaged program failed its self-test.")


def installer():
    folders = [os.environ.get("LOCALAPPDATA", "") + r"\Programs", os.environ.get("ProgramFiles(x86)", ""),
               os.environ.get("ProgramFiles", "")]
    compilers = [Path(folder) / f"Inno Setup {n}" / "ISCC.exe" for n in (6, 7) for folder in folders]
    compiler = next((path for path in compilers if path.is_file()), None)
    if not compiler:
        print("Inno Setup was not found, so there is no installer. The program itself is in dist/Kexvyn.")
        return
    subprocess.run([str(compiler), "/Qp", f"/DAppVersion={__version__}", str(ROOT / "packaging" / "installer.iss")], check=True)
    print(DIST / "Kexvyn-Setup.exe")


if __name__ == "__main__":
    build()
    check(DIST / "Kexvyn" / ("Kexvyn.exe" if WINDOWS else "Kexvyn"))
    if WINDOWS:
        installer()
