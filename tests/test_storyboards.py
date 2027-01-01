"""How storyboards are kept: written and read back, copies and linked images, and what is saved when a file is damaged."""
import json
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from kexvyn import audio_library, notes, prompts, storyboards

APP = QApplication.instance() or QApplication([])


class StoryboardsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.root = self.dir / "boards å"

    def picture(self, name="fox å.png", where="mine"):
        path = self.dir / where / name
        path.parent.mkdir(exist_ok=True)
        image = QImage(640, 360, QImage.Format.Format_RGB32)
        image.fill(QColor("#aa5500"))
        image.save(str(path))
        return path

    def board(self, copies=True):
        board = storyboards.new_storyboard(self.root, "Film", copies, ("Trips", "Summer", ""))
        board.scenes = [storyboards.Scene("Waves", "sea, sunset", "slow", 7.5), storyboards.Scene()]
        return board

    def again(self):
        (board,) = storyboards.load_all(self.root)
        return board

    def test_written_and_read_back(self):
        board = self.board()
        for path in (self.picture(), self.picture(), self.picture("owl.png")):
            board.add_picture(board.scenes[0], path)
        board.scenes[0].chosen = 2
        board.text = "notes"
        board.save()
        found = self.again()
        self.assertEqual(found, board)
        self.assertEqual(found.files, ["fox å.png", "fox å_2.png", "owl.png"])  # never overwritten
        self.assertEqual((found.seconds(), found.scenes[1].seconds), (12.5, 5.0))
        self.assertEqual(found.cover(), found.folder / ".thumbs" / "owl.png.jpg")  # the chosen one
        self.assertTrue(found.cover().is_file())
        self.assertEqual(found.size(), sum(path.stat().st_size for path in found.folder.glob("*.png")))
        for words, there in (("film", True), ("SUNSET waves", True), ("summer owl", True), ("rain", False)):
            self.assertEqual(found.matches(words), there, words)

    def test_clips(self):
        board = self.board()
        clips = [self.root.parent / name for name in ("one.mp4", "two.mp4")]
        for clip in clips:
            clip.write_bytes(b"not really a clip")  # no small picture then: the scene still has it
        scene = board.scenes[0]
        scene.clip = board.bring_in(clips[0])
        board.save()
        found = self.again()
        self.assertEqual((found, found.scenes[0].clip.file, found.scenes[1].clip), (board, "one.mp4", None))
        self.assertEqual((found.size(), found.matches("one.mp4")), (17, True))
        self.assertIsNotNone(found.cover())
        self.assertEqual(found.unlist([]), [])
        new, failed = found.copy_scene(found, found.scenes[0], 1)  # with a copy of its own
        self.assertEqual((new.clip.file, failed), ("one_2.mp4", []))
        twin = storyboards.duplicate(found, self.root, "Twin")
        self.assertTrue(twin.path("one.mp4").is_file() and twin.path("one_2.mp4").is_file())
        self.assertEqual(found.remove_scene(1)[1], ["one_2.mp4"])
        # linked, and then moved
        linked = storyboards.new_storyboard(self.root, "Linked", False)
        linked.scenes = [storyboards.Scene("a", clip=linked.bring_in(clips[1]))]
        where = str(clips[1].resolve())
        self.assertEqual((linked.scenes[0].clip.file, linked.files, linked.missing()), (where, [], []))
        moved = clips[1].rename(clips[1].with_name("moved.mp4"))
        self.assertEqual(linked.missing(), [where])
        linked.relink({where: moved})
        self.assertEqual(linked.missing(), [])
        # the storyboard's file is gone: the clip comes back as a clip, not as an image
        for path in twin.folder.glob("storyboard*"):
            path.unlink()
        lost = next(board for board in storyboards.load_all(self.root) if board.folder == twin.folder)
        self.assertEqual([(scene.clip.file, scene.pictures) for scene in lost.scenes], [("one.mp4", []), ("one_2.mp4", [])])

    def test_status(self):
        board = self.board()
        self.assertEqual([scene.status for scene in board.scenes], ["planned", "planned"])
        board.scenes[0].status = "done"
        board.save()
        found = self.again()
        self.assertEqual([scene.status for scene in found.scenes], ["done", "planned"])
        new, _failed = found.copy_scene(found, found.scenes[0], 1)
        self.assertEqual(new.status, "done")
        # a storyboard from before there was a status, and a value this version doesn't know
        file = found.folder / "storyboard.json"
        data = json.loads(file.read_text(encoding="utf-8"))
        del data["scenes"][0]["status"]
        data["scenes"][1]["status"] = ["odd"]
        file.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual([scene.status for scene in self.again().scenes], ["planned", "planned"])

    def test_linked_images_stay_where_they_are(self):
        board, mine = self.board(copies=False), self.picture()
        board.add_picture(board.scenes[0], mine)
        board.add_picture(board.scenes[0], self.picture(where="other"))  # the same name, from another folder
        board.save()
        found = self.again()
        self.assertEqual((found.copies, found.files, list(found.folder.glob("*.png"))), (False, [], []))
        self.assertEqual(found.file(found.scenes[0].picture()), mine.resolve())
        self.assertEqual(len({picture.thumb for picture in found.scenes[0].pictures}), 2)
        mine.unlink()  # moved away: its small picture still shows
        self.assertTrue(found.cover().is_file())
        self.assertGreater(found.size(), 0)

    def test_another_storyboards_own_copy_is_never_linked(self):
        """It goes when it is deleted there, so a storyboard with links gets a copy of it too."""
        board, links = self.board(), self.board(copies=False)
        board.add_picture(board.scenes[0], self.picture())
        links.add_picture(links.scenes[0], board.file(board.scenes[0].picture()))
        self.assertEqual((links.files, links.scenes[0].picture().file), (["fox å.png"], "fox å.png"))
        self.assertTrue(links.path("fox å.png").is_file())

    def test_a_damaged_file_loses_nothing(self):
        board = self.board()
        board.add_picture(board.scenes[0], self.picture())
        board.save()
        file = board.folder / "storyboard.json"
        file.write_text("{half", encoding="utf-8")
        found = self.again()  # from the backup
        self.assertEqual((found.recovered, found.name(), len(found.scenes)), (True, "Film", 2))
        found.save()
        self.assertTrue((board.folder / "storyboard-damaged.json").is_file())
        for path in board.folder.glob("storyboard*"):
            path.unlink()
        found = self.again()  # nothing but the copy: it gets a scene of its own
        self.assertEqual((found.name(), found.scenes[0].picture().file), ("Recovered storyboard", "fox å.png"))
        self.assertTrue(found.cover().is_file())

    def test_strange_values_are_put_right(self):
        folder = self.root / "0001"
        folder.mkdir(parents=True)
        (folder / "storyboard.json").write_text(json.dumps({
            "title": 5, "subcategory": "without a category", "scenes": [
                3, {"seconds": -2, "chosen": 9, "pictures": [{"file": "a.png"}, {"file": 3}, "b"]}, {"seconds": True}]}))
        board = self.again()
        self.assertEqual((board.name(), board.place, board.copies), ("5", ("", "", ""), True))
        self.assertEqual([(s.seconds, s.chosen, len(s.pictures)) for s in board.scenes], [(5.0, 0, 1), (5.0, 0, 0)])
        self.assertEqual(board.small(board.scenes[0].picture()), folder / "a.png")
        self.assertEqual(board.size(), 0)

    def test_the_pages_never_mix(self):
        self.board().save()
        for other in (notes, prompts, audio_library):  # a storyboard is nothing of theirs
            self.assertEqual(other.load_all(self.root), [])
        self.assertEqual(prompts.place_for(self.root), self.root / "Prompts")
        self.assertEqual(audio_library.place_for(self.root), self.root / "Audio")
        self.assertEqual(storyboards.place_for(self.root), self.root)
        notes.new_note(self.dir / "notes")
        self.assertEqual(storyboards.place_for(self.dir / "notes"), self.dir / "notes" / "Storyboards")
        self.assertEqual(storyboards.load_all(self.dir / "notes"), [])


if __name__ == "__main__":
    unittest.main()
