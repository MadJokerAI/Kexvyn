"""The text box's shapes. Drawn off-screen, so the tests don't take focus."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from kexvyn.text import TextStyle, render

APP = QApplication.instance() or QApplication([])


def drawn(image):
    """True when the picture isn't empty: some pixel is not see-through."""
    return any(image.pixelColor(x, y).alpha() for x in range(0, image.width(), 4) for y in range(0, image.height(), 4))


class BendTest(unittest.TestCase):
    STYLE = TextStyle(caption="Hello curved world", size_pct=5, box_pct=40)

    def test_straight_is_unchanged(self):
        self.assertEqual(render(self.STYLE, 1920, 1080).size(), render(self.STYLE.__class__(
            caption="Hello curved world", size_pct=5, box_pct=40, bend=0), 1920, 1080).size())

    def test_bend_makes_a_taller_box(self):
        straight = render(self.STYLE, 1920, 1080)
        for bend in (30, -30, 100, -100):
            with self.subTest(bend=bend):
                bent = render(TextStyle(caption="Hello curved world", size_pct=5, box_pct=40, bend=bend), 1920, 1080)
                self.assertGreater(bent.height(), straight.height())
                self.assertTrue(drawn(bent))

    def test_arch_and_smile_are_the_same_size(self):
        arch = render(TextStyle(caption="Hello curved world", size_pct=5, box_pct=40, bend=60), 1920, 1080)
        smile = render(TextStyle(caption="Hello curved world", size_pct=5, box_pct=40, bend=-60), 1920, 1080)
        self.assertEqual(arch.size(), smile.size())

    def test_several_lines_and_no_text(self):
        for caption in ("One\nTwo\nThree", ""):
            with self.subTest(caption=caption):
                image = render(TextStyle(caption=caption, bend=50), 1080, 1920)
                self.assertFalse(image.isNull())


if __name__ == "__main__":
    unittest.main()
