"""Tests of the window that compares two pictures (kexvyn/compare.py)."""
import tempfile
import unittest
from pathlib import Path

import test_app  # noqa: F401  draws off-screen
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMainWindow

from kexvyn import compare

ONE = "a castle, golden hour", "blurry", [["Model", "dream"], ["LoRA", "a"], ["LoRA", "b"], ["Seed", "1"]]
TWO = "a castle,  stormy night", "blurry", [["Model", "dream"], ["LoRA", "a"], ["Seed", "2"], ["Steps", "<20>"]]


class CompareTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.dir, self.reads = Path(temp.name), []
        self.main = QMainWindow()

    def picture(self, name, colour, wide, high, texts=ONE):
        image = QImage(wide, high, QImage.Format.Format_RGB32)
        image.fill(QColor(colour))
        self.assertTrue(image.save(str(self.dir / name)))
        return compare.Picture(str(self.dir / name), name, lambda: self.reads.append(name) or texts)

    def open(self, *pictures):
        window = compare.CompareWindow(self.main, pictures or (self.picture("red.png", "#ff0000", 400, 400),
                                                              self.picture("blue.png", "#0000ff", 800, 800, TWO)))
        self.addCleanup(window.close)
        window.resize(1000, 700)
        window.show()
        QApplication.processEvents()
        return window, window.area

    def colour(self, area, x, y):
        shot = area.grab().toImage()
        ratio = shot.width() / area.width()
        return shot.pixelColor(int(x * ratio), int(y * ratio)).name()

    def test_differences(self):
        differ, same = compare.differences(ONE, TWO)
        self.assertEqual(differ, [("Positive", "a castle, golden hour", "a castle,  stormy night"), ("LoRA", "a\nb", "a"),
                                  ("Seed", "1", "2"), ("Steps", "", "<20>")])
        self.assertEqual(same, ["Negative", "Model"])
        self.assertEqual(compare.differences(ONE, ONE)[0], [])
        left, right = compare.marked("a castle, golden hour", "a <castle>, golden night")
        self.assertIn("&lt;castle&gt;", right)  # not taken for HTML
        self.assertNotIn(">golden<", left + right)  # the same in both: not coloured
        self.assertIn(">hour<", left)

    def test_side_by_side_and_slider(self):
        window, area = self.open()
        half, middle = area.width() / 2, area.height() / 2
        self.assertEqual([self.colour(area, half * part, middle) for part in (0.5, 1.5)], ["#ff0000", "#0000ff"])
        self.assertIn("800 × 800", window.labels[1].text())
        window.slider_button.click()
        self.assertFalse(window.side_button.isChecked())
        self.assertEqual([self.colour(area, half + away, middle + 60) for away in (-40, 40)], ["#ff0000", "#0000ff"])
        # the line comes to the mouse, and follows it
        QTest.mousePress(area, Qt.MouseButton.LeftButton, pos=QPoint(int(half + 100), int(middle)))
        self.assertEqual(self.colour(area, half + 60, middle + 60), "#ff0000")
        QTest.mouseMove(area, QPoint(int(half - 100), int(middle)))
        QTest.mouseRelease(area, Qt.MouseButton.LeftButton, pos=QPoint(int(half - 100), int(middle)))
        self.assertEqual(self.colour(area, half - 60, middle + 60), "#0000ff")

    def test_they_zoom_and_move_together(self):
        window, area = self.open()
        first, second = area.panes()

        def spot(number, away):
            """Which part of the picture is this far from the middle of its half."""
            rect, at = area.picture_rect(number), area.panes()[number].center() + away
            return round((at.x() - rect.x()) / rect.width(), 6), round((at.y() - rect.y()) / rect.height(), 6)
        away = QPointF(50, -80)
        before = spot(1, away)
        area.zoom_by(4, second.center() + away)
        self.assertEqual(spot(1, away), before)  # what is under the mouse stays there
        self.assertEqual(spot(0, away), before)  # in the other picture too, though it has fewer pixels
        area.move_by(QPointF(-30, 20))
        self.assertNotEqual(spot(0, away), before)
        self.assertEqual(spot(0, away), spot(1, away))
        area.move_by(QPointF(99999, 99999))  # not past the edge
        self.assertAlmostEqual(area.picture_rect(0).left(), first.left(), 3)
        QTest.keyClick(window, Qt.Key.Key_1)
        self.assertEqual(window.zoom_label.text(), "100%")
        QTest.keyClick(window, Qt.Key.Key_0)
        self.assertEqual((area.zoom, area.middle), (1.0, QPointF(0.5, 0.5)))
        for _ in range(60):
            QTest.keyClick(window, Qt.Key.Key_Plus)
        self.assertEqual(window.zoom_label.text(), "1600%")

    def test_the_differences_are_read_when_asked_for(self):
        window, _area = self.open()
        self.assertEqual((self.reads, window.text.isHidden()), ([], True))
        window.differences_button.click()
        shown = window.text.toPlainText()
        for text in ("golden hour", "stormy night", "Seed", "<20>", "none", "The same in both: Negative, Model"):
            self.assertIn(text, shown)
        window.differences_button.click()
        window.differences_button.click()
        self.assertEqual(self.reads, ["red.png", "blue.png"])  # once each
        same, _ = self.open(self.picture("a.png", "#111111", 50, 50), self.picture("b.png", "#222222", 50, 50))
        same.differences_button.click()
        self.assertIn("are the same", same.text.toPlainText())
        nothing = "", "", []
        empty, _ = self.open(self.picture("a.png", "#111111", 50, 50, nothing), self.picture("b.png", "#222222", 50, 50, nothing))
        empty.differences_button.click()
        self.assertIn("No prompt or settings", empty.text.toPlainText())

    def test_a_file_that_is_gone(self):
        gone = compare.Picture(str(self.dir / "gone.png"), "gone.png", lambda: ("", "", []))
        for pictures in ((gone, self.picture("red.png", "#ff0000", 40, 400)), (gone, gone)):
            window, area = self.open(*pictures)
            for button in (window.slider_button, window.side_button):
                button.click()
                for key in (Qt.Key.Key_1, Qt.Key.Key_Plus, Qt.Key.Key_Minus, Qt.Key.Key_0):
                    QTest.keyClick(window, key)
                area.zoom_by(2, QPointF(10, 10))
                area.move_by(QPointF(5, 5))
                area.grab()
        (self.dir / "red.png").unlink()  # the window doesn't hold the file open

    def test_escape(self):
        window, _area = self.open()
        closed = []
        window.closed.connect(lambda: closed.append(1))
        QTest.keyClick(window, Qt.Key.Key_F)
        self.assertTrue(window.isFullScreen())
        QTest.keyClick(window, Qt.Key.Key_Escape)
        self.assertEqual((window.isFullScreen(), closed), (False, []))
        QTest.keyClick(window, Qt.Key.Key_Escape)
        self.assertEqual(closed, [1])


if __name__ == "__main__":
    unittest.main()
