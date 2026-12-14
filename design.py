"""Open the layout in Qt Widgets Designer:  py design.py

Development only. Nothing here is used by the app itself.
"""
import sys
from pathlib import Path

from PySide6.scripts.pyside_tool import designer

if __name__ == "__main__":
    ui = Path(__file__).resolve().parent / "kexvyn" / "ui" / "main_window.ui"
    sys.argv = [sys.argv[0], str(ui)]
    designer()
