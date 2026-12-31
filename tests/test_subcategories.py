"""The same new subcategory in several categories at once: the window, the files, and the pages that use it."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from kexvyn import category_list, subcategory_window
from kexvyn.gallery import NO_CATEGORY, Gallery
from kexvyn.subcategory_window import NOT_TICKED, TICKED, SubcategoryWindow, other_places

app = QApplication.instance() or QApplication([])
NAMES = {"Anna": ["Beach", "City"], "Eva": ["Beach"], "Mia": [], NO_CATEGORY: []}


class SubcategoriesTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)

    def window(self, *above):
        window = SubcategoryWindow(None, "New", above, other_places(NAMES, *above))
        self.addCleanup(window.deleteLater)
        window.show()
        return window

    def test_which_places_are_offered(self):
        self.assertEqual(other_places(NAMES, "anna"), [("Eva",), ("Mia",)])
        self.assertEqual(other_places(NAMES, "Anna", "Beach"), [("Anna", "City"), ("Eva", "Beach")])
        self.assertEqual(other_places({"Anna": [], NO_CATEGORY: []}, "Anna"), [])

    def test_choosing_categories(self):
        window = self.window("Anna")
        self.assertFalse(window.make_button.isEnabled())  # no name yet
        QTest.keyClicks(window.name, " Night ")
        self.assertEqual(window.answer(), ("Night", []))
        eva, mia = window.rows
        tree = window.tree
        box = tree.visualItemRect(eva)
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=box.center())  # on its name
        self.assertEqual(window.answer(), ("Night", [("Eva",)]))
        window.all_button.click()
        self.assertEqual((window.answer()[1], window.all_button.text()), ([("Eva",), ("Mia",)], "Tick none"))
        window.all_button.click()
        self.assertEqual((window.answer()[1], window.all_button.text()), ([], "Tick all"))
        QTest.keyClick(window.name, Qt.Key.Key_Return)
        self.assertEqual(window.result(), SubcategoryWindow.DialogCode.Accepted)

    def test_a_ticked_category_ticks_its_subcategories(self):
        window = self.window("Eva", "Beach")
        anna = window.tree.topLevelItem(0)
        self.assertEqual((anna.text(0), window.tree.topLevelItemCount()), ("Anna", 1))
        window.remember_state(anna)
        window.tick_row(anna)
        self.assertEqual(window.answer()[1], [("Anna", "Beach"), ("Anna", "City")])
        window.rows[0].setCheckState(0, NOT_TICKED)
        self.assertNotIn(anna.checkState(0), (TICKED, NOT_TICKED))
        self.assertEqual(window.answer()[1], [("Anna", "City")])

    def test_cancel(self):
        with patch.object(SubcategoryWindow, "exec", return_value=SubcategoryWindow.DialogCode.Rejected):
            self.assertEqual(subcategory_window.ask(None, "New", ("Anna",), [("Eva",)]), ("", []))

    def test_in_the_files_of_a_page(self):
        for name in ("Anna", "Eva", "Mia"):
            category_list.add_category(self.dir, [], name)
        category_list.add_category(self.dir, [], "Beach", "Eva")
        category_list.add_category(self.dir, [], "Kept", "Eva", "Beach")
        self.assertEqual(category_list.add_in_places(self.dir, [], "beach", [("Anna",), ("Eva",)]), [("Anna",)])
        category_list.add_in_places(self.dir, [], "Night", [("Anna", "beach"), ("Eva", "Beach")])
        self.assertEqual(category_list.categories(self.dir, []),
                         {"Anna": {"beach": {"Night": {}}}, "Eva": {"Beach": {"Kept": {}, "Night": {}}}, "Mia": {}})
        before = (self.dir / category_list.CATEGORIES_FILE).read_bytes()
        for name in ("BEACH", category_list.NO_SUBCATEGORY):  # both have it; and not a name of a new one
            with self.assertRaises(ValueError):
                category_list.add_in_places(self.dir, [], name, [("Anna",), ("Eva",)])
        self.assertEqual((self.dir / category_list.CATEGORIES_FILE).read_bytes(), before)

    def test_in_the_gallery(self):
        gallery = Gallery(self.dir)
        for name in ("Anna", "Eva"):
            gallery.add_category(name)
        gallery.add_category("Beach", "Eva")
        gallery.add_in_places("Beach", [("Anna",), ("Eva",)])
        gallery.add_in_places("Night", [("Anna", "Beach"), ("Eva", "Beach")])
        data = gallery.load()
        self.assertEqual(data["subcategories"], {"Anna": ["Beach"], "Eva": ["Beach"], NO_CATEGORY: []})
        self.assertEqual(data["subsubcategories"], {"Anna": {"Beach": ["Night"]}, "Eva": {"Beach": ["Night"]}})
        with self.assertRaises(ValueError):
            gallery.add_in_places("beach", [("Anna",), ("Eva",)])
        # undo: not where something is in it, and nothing else changes
        self.assertEqual(gallery.take_back("Beach", [("Anna",), ("Eva",)]), ([], 2))
        self.assertEqual(gallery.take_back("Night", [("Anna", "Beach"), ("Eva", "Beach")]),
                         ([("Anna", "Beach", "Night"), ("Eva", "Beach", "Night")], 0))
        picture = self.dir / "a.png"
        QImage(8, 8, QImage.Format.Format_RGB32).save(str(picture))
        gallery.add(picture, "Eva", "Beach")
        self.assertEqual(gallery.take_back("Beach", [("Anna",), ("Eva",)]), ([("Anna", "Beach", "")], 1))
        self.assertEqual(gallery.take_back("Beach", [("Anna",)]), ([], 0))  # gone already
        self.assertEqual(gallery.load()["subcategories"], {"Anna": [], "Eva": ["Beach"], NO_CATEGORY: []})
        self.assertEqual(gallery.take_back("Anna", [()]), ([("Anna", "", "")], 0))
        self.assertEqual(sorted(gallery.load()["categories"]), ["Eva", NO_CATEGORY])


if __name__ == "__main__":
    unittest.main()
