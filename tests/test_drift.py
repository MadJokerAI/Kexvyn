"""The dashed Drift box: it must hold everything Drift covers, and stay inside the video."""
import unittest

from kexvyn.video import Layer, Motion


class DriftAreaTest(unittest.TestCase):
    def layer(self, position):
        return Layer(1920, 1080, 200, 100, Motion(position=position, move="Drift"), 20)

    def test_the_box_holds_the_whole_circle(self):
        for position in ("c", "tl", "br"):
            with self.subTest(position=position):
                layer = self.layer(position)
                ax, ay, aw, ah = layer.drift_area()
                _x, _y, w, h = layer.box()
                track = layer.tracks(30)[0]
                for step in range(60):  # one round takes 6 seconds
                    x, y, _visible = track.at(step / 10)
                    self.assertTrue(ax - 1 <= x and x + w <= ax + aw + 1, (position, step, x))
                    self.assertTrue(ay - 1 <= y and y + h <= ay + ah + 1, (position, step, y))

    def test_the_box_stays_inside_the_video(self):
        for position in ("tl", "br"):
            with self.subTest(position=position):
                x, y, w, h = self.layer(position).drift_area()
                self.assertTrue(x >= 0 and y >= 0 and x + w <= 1920 and y + h <= 1080)

    def test_in_the_middle_it_reaches_both_ways(self):
        layer = self.layer("c")
        x, y, w, h = layer.box()
        dx, dy = layer.drift_reach()
        self.assertEqual(layer.drift_area(), (x - dx, y - dy, w + 2 * dx, h + 2 * dy))


if __name__ == "__main__":
    unittest.main()
