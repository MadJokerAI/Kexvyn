"""The Gallery's list can be lost or damaged; nothing in the gallery folder may be lost with it.
These work on the gallery folder alone, so they are quick and open no window."""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage

from kexvyn.gallery import BACKUP, BEFORE_REBUILD, LIST, NO_CATEGORY, VERSIONS, Gallery


class RebuildTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="kexvyn-rebuild-"))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.root = self.dir / "Gallery"
        self.root.mkdir()
        self.gallery = Gallery(self.root)

    def picture(self, name, colour="#336699"):
        image = QImage(40, 40, QImage.Format.Format_RGB32)
        image.fill(QColor(colour))
        path = self.dir / name
        self.assertTrue(image.save(str(path)))
        return path

    def files(self):
        """Every file in the gallery folder, with its contents."""
        return {str(path.relative_to(self.root)): path.read_bytes() for path in self.root.rglob("*") if path.is_file()}

    def make_gallery(self):
        """Two items in categories, one with an edited version, and an empty category."""
        cat = self.gallery.add(self.picture("cat.png"), "Pets", "Cats")
        fox = self.gallery.add(self.picture("fox.png", "#aa5500"), "Wild")
        (self.root / cat / VERSIONS).mkdir()
        edited = self.root / cat / VERSIONS / "cat-bright.png"
        shutil.copyfile(self.picture("bright.png", "#99ccff"), edited)
        self.gallery.add_edit(cat, edited)
        self.gallery.add_category("Later")  # an empty one, which only the list knows about
        return cat, fox

    def items(self):
        return {item["id"]: item for item in self.gallery.load()["items"]}

    def test_each_save_keeps_a_copy_of_the_list(self):
        self.gallery.add(self.picture("a.png"))
        self.gallery.add(self.picture("b.png"))
        self.assertEqual((self.root / BACKUP).read_bytes(), (self.root / LIST).read_bytes())

    def test_a_deleted_list_comes_back_with_everything(self):
        cat, fox = self.make_gallery()
        before = self.gallery.load()
        (self.root / LIST).unlink()
        found = self.gallery.adopt()  # what opening the Gallery does
        self.assertEqual(sorted(found), [cat, fox])
        after = self.gallery.load()
        self.assertEqual(after["categories"], before["categories"])  # their order and the empty one too
        self.assertEqual(after["subcategories"], before["subcategories"])
        self.assertEqual(after["items"], before["items"])  # with the edited version

    def test_a_deleted_list_and_backup_still_come_back_from_the_item_folders(self):
        cat, fox = self.make_gallery()
        merged = self.gallery.add(self.picture("both.png"), "Wild", made_from=[{"file": "a.mp4", "path": "x"}])
        (self.root / LIST).unlink()
        (self.root / BACKUP).unlink()
        self.assertEqual(sorted(self.gallery.adopt()), [cat, fox, merged])
        items = self.items()
        self.assertEqual((items[cat]["category"], items[cat]["subcategory"]), ("Pets", "Cats"))
        self.assertEqual(items[fox]["category"], "Wild")
        self.assertTrue(items[merged]["merged"])
        self.assertEqual([edit["path"] for edit in items[cat]["edits"]], [f"{VERSIONS}/cat-bright.png"])

    def test_a_damaged_list_is_rebuilt_and_kept(self):
        cat, fox = self.make_gallery()
        before = self.gallery.load()
        (self.root / LIST).write_text("{ damaged", encoding="utf-8")
        with self.assertRaises(ValueError) as caught:
            self.gallery.load()
        self.assertIn("Rebuild", str(caught.exception))
        done = self.gallery.rebuild()
        self.assertEqual((done["items"], done["backup"]), (2, 2))
        self.assertEqual(self.gallery.load()["items"], before["items"])
        self.assertEqual((self.root / BEFORE_REBUILD).read_text(encoding="utf-8"), "{ damaged")
        # the damaged list never became the backup
        self.assertIsNotNone(self.gallery._read(BACKUP))

    def test_rebuild_finds_items_without_info_and_lost_versions(self):
        cat, fox = self.make_gallery()
        stray = self.root / "0009"
        stray.mkdir()
        shutil.copyfile(self.picture("owl.png", "#556677"), stray / "owl.png")
        broken = self.root / "0010"
        broken.mkdir()
        shutil.copyfile(self.picture("bat.png", "#111111"), broken / "bat.png")
        (broken / "info.json").write_text("not json", encoding="utf-8")
        shutil.copyfile(self.picture("fox2.png", "#ff8800"), self.root / fox / "fox-2.png")  # not in versions
        (self.root / fox / VERSIONS).mkdir()
        shutil.copyfile(self.picture("fox-dark.png", "#331100"), self.root / fox / VERSIONS / "fox-dark.png")
        self.assertEqual(self.gallery.adopt(), [])  # opening the Gallery never guesses
        done = self.gallery.rebuild()
        self.assertEqual((done["folders"], done["versions"]), (2, 1))
        items = self.items()
        self.assertEqual((items["0009"]["file"], items["0009"]["category"]), ("owl.png", NO_CATEGORY))
        self.assertEqual(self.gallery.info("0009")["file"], "owl.png")  # written, as it had none
        self.assertEqual((broken / "info.json").read_text(encoding="utf-8"), "not json")  # a damaged one is left
        self.assertEqual(items["0010"]["file"], "bat.png")
        self.assertEqual([edit["path"] for edit in items[fox]["edits"]], [f"{VERSIONS}/fox-dark.png"])
        self.assertEqual(len(items[cat]["edits"]), 1)  # nothing doubled

    def test_rebuild_never_removes_or_changes_a_file(self):
        self.make_gallery()
        (self.root / "0042").mkdir()
        (self.root / "0042" / "notes.txt").write_text("mine", encoding="utf-8")  # not an item: left alone
        (self.root / LIST).write_text("[]", encoding="utf-8")
        before = self.files()
        self.gallery.rebuild()
        self.gallery.rebuild()  # twice is the same as once, and keeps both old lists
        after = self.files()
        for name, content in before.items():
            if name not in (LIST, BACKUP):
                self.assertEqual(after.get(name), content, name)
        self.assertTrue((self.root / f"{BEFORE_REBUILD}-2").is_file())
        self.assertNotIn("0042", self.items())

    def test_a_list_from_an_older_version_without_a_backup(self):
        cat, fox = self.make_gallery()
        (self.root / BACKUP).unlink()
        listed = self.gallery.load()
        self.assertEqual(self.gallery.adopt(), [])  # nothing missing: nothing written
        self.assertFalse((self.root / BACKUP).exists())
        self.assertEqual(self.gallery.load(), listed)


if __name__ == "__main__":
    unittest.main()
