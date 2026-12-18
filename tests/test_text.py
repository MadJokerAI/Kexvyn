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


class WaveTest(unittest.TestCase):
    def wave(self, amount, caption="Hello wavy world"):
        return render(TextStyle(caption=caption, size_pct=5, box_pct=40, bend=amount, shape="wave"), 1920, 1080)

    def test_wave_makes_a_taller_box_the_same_width(self):
        straight = render(TextStyle(caption="Hello wavy world", size_pct=5, box_pct=40), 1920, 1080)
        for amount in (30, -30, 100, -100):
            with self.subTest(amount=amount):
                wavy = self.wave(amount)
                self.assertGreater(wavy.height(), straight.height())
                self.assertLessEqual(abs(wavy.width() - straight.width()), 6)  # waves go up and down, not wider
                self.assertTrue(drawn(wavy))

    def test_up_first_and_down_first_mirror_each_other(self):
        up, down = self.wave(60), self.wave(-60)
        self.assertEqual(up.size(), down.size())
        left = round(up.width() * 0.17)  # a quarter of the first wave: highest when it starts going up
        top_up = next(y for y in range(up.height()) if up.pixelColor(left, y).alpha())
        top_down = next(y for y in range(down.height()) if down.pixelColor(left, y).alpha())
        self.assertLess(top_up, top_down)

    def test_several_lines_and_no_text(self):
        for caption in ("One\nTwo\nThree", ""):
            with self.subTest(caption=caption):
                self.assertFalse(self.wave(50, caption).isNull())

    def test_zero_is_straight(self):
        self.assertEqual(self.wave(0).size(),
                         render(TextStyle(caption="Hello wavy world", size_pct=5, box_pct=40), 1920, 1080).size())


class DepthTest(unittest.TestCase):
    def solid(self, amount, caption="Hello deep world"):
        return render(TextStyle(caption=caption, size_pct=5, box_pct=40, bend=amount, shape="3d"), 1920, 1080)

    def test_depth_makes_the_box_bigger_by_the_depth(self):
        flat = render(TextStyle(caption="Hello deep world", size_pct=5, box_pct=40), 1920, 1080)
        deep = self.solid(100)
        depth = round(54 * 0.25)  # letters are 5% of 1080 = 54 px high
        self.assertEqual((deep.width(), deep.height()), (flat.width() + depth, flat.height() + depth))
        self.assertEqual(self.solid(-100).size(), deep.size())  # toward the left: the same size

    def test_sides_are_a_darker_text_colour(self):
        image = self.solid(100)
        colours = {image.pixelColor(x, y).name() for x in range(0, image.width(), 2) for y in range(0, image.height(), 2)}
        self.assertIn("#ffffff", colours)  # the front
        greys = [c for c in colours if c[1:3] == c[3:5] == c[5:7] and 0x40 <= int(c[1:3], 16) <= 0xa0]
        self.assertTrue(greys)  # the sides: white made darker

    def test_several_lines_and_zero(self):
        self.assertFalse(self.solid(50, "One\nTwo").isNull())
        self.assertEqual(self.solid(0).size(),
                         render(TextStyle(caption="Hello deep world", size_pct=5, box_pct=40), 1920, 1080).size())


if __name__ == "__main__":
    unittest.main()
