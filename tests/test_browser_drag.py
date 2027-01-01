"""A picture dragged from a browser onto the Metadata page."""
import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QImage
from PySide6.QtWidgets import QApplication

import quiet  # noqa: F401  no sound, and no questions to the real ComfyUI
from kexvyn import app as kexvyn_app, browser_drag
from test_comfy_server import wait_for

APP = QApplication.instance() or QApplication([])
ADDRESS = "https://example.com/pictures/5VKG"


def dragged(name=None, content=b"", address=ADDRESS):
    """What Chrome gives for a picture: seen in a real drag on 2027-01-01."""
    data = QMimeData()
    data.setUrls([QUrl(address)])
    data.setText(address)
    if name is not None:
        data.setData(browser_drag.NAMES, struct.pack("<I", 1) + bytes(72) + name.encode("utf-16-le").ljust(520, b"\0"))
        data.setData(browser_drag.CONTENT, content)
    return data


class BrowserDragTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        picture = QImage(40, 40, QImage.Format.Format_RGB32)
        picture.fill(0x336699)
        picture.setText("prompt", json.dumps({"1": {"class_type": "CLIPTextEncode", "inputs": {"text": "a red fox"}}}))
        picture.save(str(self.dir / "fox.png"))
        self.content = (self.dir / "fox.png").read_bytes()

    def test_the_file(self):
        for name, saved in (("fox å.png", "fox å.png"), ("no ending", "no ending.png"), ("", "picture.png"),
                            ("..\\..\\C:/evil?.png", "_.._C__evil_.png"), ("x" * 250 + ".png", "x" * 100 + ".png")):
            with self.subTest(name):
                path = Path(browser_drag.save(dragged(name, self.content), self.dir))
                self.assertEqual((path.name, path.read_bytes()), (saved, self.content))
                self.assertEqual(path.parent.parent, self.dir)  # never anywhere else
        for data in (dragged(), dragged("fox.png"), dragged("page.html", b"<html>")):
            self.assertIsNone(browser_drag.save(data, self.dir))

    def test_on_the_metadata_page(self):
        window = kexvyn_app.MainWindow(self.dir / "state.json")
        self.addCleanup(window.ui.close)
        self.addCleanup(window.shut_down)
        window.ui.show()

        def drop(data):
            rest = Qt.DropAction.CopyAction, data, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
            enter = QDragEnterEvent(QPoint(50, 50), *rest)
            enter.ignore()
            QApplication.sendEvent(window.ui, enter)
            if enter.isAccepted():
                QApplication.sendEvent(window.ui, QDropEvent(QPointF(50, 50), *rest))
            return enter.isAccepted()
        window.go_to_page("video")
        self.assertFalse(drop(dragged("fox.png", self.content)))  # only the Metadata page takes it
        window.go_to_page("metadata")
        self.assertTrue(drop(dragged("fox.png", self.content)))
        wait_for(lambda: window.ui.positiveView.toPlainText() == "a red fox")
        self.assertEqual(window.ui.promptFileLabel.text(), "fox.png")
        self.assertTrue(Path(window.prompt_path).is_relative_to(window.temp.name))  # gone when Kexvyn closes
        # only an address: said, and what was shown stays
        with patch.object(kexvyn_app.QMessageBox, "information") as told:
            self.assertTrue(drop(dragged()))
            wait_for(lambda: told.called)
        self.assertIn("only gave its address", told.call_args.args[2])
        self.assertEqual(window.ui.positiveView.toPlainText(), "a red fox")
        text = QMimeData()
        text.setText("some words")
        self.assertFalse(drop(text))


if __name__ == "__main__":
    unittest.main()
