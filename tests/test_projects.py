"""How projects are kept on disk (kexvyn/projects.py). The buttons are tested in test_app.py."""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import test_app  # noqa: F401  draws windows off-screen, as all the tests do

from kexvyn import category_list, gallery, notes, projects


class ProjectsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.root = self.dir / "Projects å"
        p = patch.object(projects, "make_thumb", lambda *_: None)  # the clips here are no real videos
        p.start()
        self.addCleanup(p.stop)
        for folder in ("one", "two"):
            (self.dir / folder).mkdir()
        self.a = self.file("one/clip.mp4", b"first")
        self.b = self.file("two/clip.mp4", b"the second")  # the same name in another folder
        self.music = self.file("song.mp3", b"la la")
        self.logo = self.file("logo.png", b"K")
        self.own = {path: Path(path).stat().st_mtime_ns for path in (self.a, self.b, self.music, self.logo)}

    def file(self, name, data):
        path = self.dir / name
        path.write_bytes(data)
        os.utime(path, (1_600_000_000, 1_600_000_000))
        return str(path)

    def content(self):
        row = {"piece": 0, "start": None, "end": None, "ticked": True}
        return {"rows": [row | {"file": self.a, "end": 1.0}, row | {"file": self.a, "piece": 2, "start": 1.0},
                         row | {"file": self.b, "ticked": False}],
                "cuts": [[0, 1, "Cut", 1.0, 10], [1, 2, "Wipe", 0.5, 10]],
                "fills": [[self.b, "Black"]], "logo": self.logo, "music": self.music, "settings": {"opacity": 50}}

    def own_files_untouched(self):
        for path, changed in self.own.items():
            self.assertEqual(Path(path).stat().st_mtime_ns, changed)

    def test_remembering_where_files_are(self):
        folder = projects.save(self.root, "Trip", self.content(), copies=False)
        self.assertEqual(folder.name, "0001")
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["project.json", "project.json.bak"])
        project = projects.load(folder)
        self.assertEqual((project.name, project.copies, project.content), ("Trip", False, self.content()))
        self.assertEqual(projects.for_opening(project), (self.content(), []))
        self.own_files_untouched()

    def test_copies(self):
        done = []
        folder = projects.save(self.root, "Trip", self.content(), copies=True, on_progress=done.append)
        self.assertEqual(done[-1], 1.0)
        self.assertEqual(sorted(p.name for p in (folder / "files").iterdir()), ["clip.mp4", "clip_2.mp4", "logo.png", "song.mp3"])
        self.own_files_untouched()
        # the folder can be moved and the user's own files can go
        moved = self.dir / "elsewhere"
        shutil.move(folder, moved)
        for path in self.own:
            Path(path).unlink()
        project = projects.load(moved)
        content, missing = projects.for_opening(project)
        self.assertEqual(missing, [])
        self.assertEqual([Path(row["file"]).read_bytes() for row in content["rows"]], [b"first", b"first", b"the second"])
        self.assertEqual(Path(content["fills"][0][0]).read_bytes(), b"the second")
        # opened and saved again: its files are its own, nothing is copied twice
        projects.save(self.root, "Trip", content, True, project)
        self.assertEqual(len(list((moved / "files").iterdir())), 4)
        self.assertEqual(projects.load(moved).content, content)

    def test_saving_again_copies_only_what_is_new(self):
        content = self.content()
        folder = projects.save(self.root, "Trip", content | {"logo": ""}, copies=True)
        with patch.object(projects, "copy_file", side_effect=projects.copy_file) as copying:
            projects.save(self.root, "Trip", content, True, projects.load(folder))
            self.assertEqual([Path(call.args[0]).name for call in copying.call_args_list], ["logo.png"])
        # a clip that was changed since is copied again, beside the old copy
        Path(self.a).write_bytes(b"first, made brighter")
        projects.save(self.root, "Trip", content, True, projects.load(folder))
        self.assertEqual(Path(projects.load(folder).content["rows"][0]["file"]).read_bytes(), b"first, made brighter")
        self.assertEqual((folder / "files/clip.mp4").read_bytes(), b"first")
        self.assertEqual(len(projects.load_all(self.root)), 1)

    def test_a_save_that_fails_changes_nothing(self):
        stopped = {"stopped": lambda: True}
        with self.assertRaises(projects.Stopped):
            projects.save(self.root, "Trip", self.content(), True, **stopped)
        self.assertEqual(list(self.root.iterdir()), [])
        folder = projects.save(self.root, "Trip", self.content() | {"logo": ""}, True)
        before = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
        with self.assertRaises(projects.Stopped):
            projects.save(self.root, "Trip", self.content(), True, projects.load(folder), **stopped)
        Path(self.music).unlink()
        with self.assertRaisesRegex(OSError, "song.mp3"):
            projects.save(self.root, "New", self.content(), True)
        self.assertEqual({p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}, before)
        self.assertEqual([p.name for p in self.root.iterdir()], ["0001"])
        shutil.rmtree(folder)
        with self.assertRaisesRegex(OSError, "no longer there"):
            projects.save(self.root, "Trip", self.content(), False, projects.Project(folder, "Trip", 0, 0, False, {}))

    def test_missing_files(self):
        folder = projects.save(self.root, "Trip", self.content(), copies=False)
        saved = (folder / "project.json").read_bytes()
        Path(self.b).unlink()
        Path(self.logo).unlink()
        content, missing = projects.for_opening(projects.load(folder))
        self.assertEqual(missing, [self.b, self.logo])
        self.assertEqual([row["piece"] for row in content["rows"]], [0, 2])
        self.assertEqual(content["cuts"], [[0, 1, "Cut", 1.0, 10]])
        self.assertEqual((content["logo"], content["music"]), ("", self.music))
        Path(self.a).unlink()
        content, missing = projects.for_opening(projects.load(folder))
        self.assertEqual((content["rows"], content["cuts"]), ([], []))
        self.assertEqual((folder / "project.json").read_bytes(), saved)  # opening never writes

    def test_moved_files_are_found(self):
        folder = projects.save(self.root, "Trip", self.content(), copies=False)
        projects.write_notes(projects.load(folder), "by the sea")
        new = self.dir / "new"
        for name in ("one", "two"):  # two clips of the same name, told apart by their folders
            shutil.move(self.dir / name, new / name)
        (new / "deep/er").mkdir(parents=True)
        shutil.move(self.music, new / "deep/er/song.mp3")
        project = projects.load(folder)
        missing = projects.for_opening(project)[1]
        self.assertEqual(missing, [self.a, self.b, self.music])
        self.assertEqual(projects.find_moved(missing, self.dir / "one"), {})
        found = projects.find_moved(missing, new, [self.logo])
        self.assertEqual(found, {self.a: (new / "one/clip.mp4").as_posix(), self.b: (new / "two/clip.mp4").as_posix(),
                                 self.music: (new / "deep/er/song.mp3").as_posix()})
        self.assertEqual(projects.find_moved(missing, new / "one"), {})  # either of the two: never a guess
        projects.relink(project, {self.a: found[self.a]})  # the ones not found stay as they were
        after = projects.load(folder)
        self.assertEqual([row["file"] for row in after.content["rows"]], [found[self.a]] * 2 + [self.b])
        self.assertEqual((after.name, after.notes, after.changed), (project.name, "by the sea", project.changed))
        self.assertEqual(after.content["cuts"], project.content["cuts"])
        projects.relink(after, found)
        self.assertEqual(projects.for_opening(projects.load(folder))[1], [])
        self.assertEqual(projects.load(folder).content["fills"], [[found[self.b], "Black"]])

    def test_a_moved_file_is_never_a_guess(self):
        new = self.dir / "new"
        for name in ("x", "y"):
            (new / name).mkdir(parents=True)
            (new / name / "gone.mp4").write_bytes(b"?")
        gone = str(self.dir / "old/gone.mp4")
        self.assertEqual(projects.find_moved([gone], new), {})  # two files of that name
        self.assertEqual(projects.find_moved([gone], new / "x"), {gone: (new / "x/gone.mp4").as_posix()})
        self.assertEqual(projects.find_moved([gone], new / "x", [str(new / "x/gone.mp4")]), {})  # another clip of it
        with patch.object(projects, "LOOK_SECONDS", -1):  # a folder too large to look through
            self.assertEqual(projects.find_moved([gone], self.dir), {})

    def test_damaged_files(self):
        folder = projects.save(self.root, "Trip", self.content(), copies=False)
        good = (folder / "project.json").read_text("utf-8")
        (folder / "project.json").write_text("{half", encoding="utf-8")
        self.assertEqual(projects.load(folder).content, self.content())  # from the .bak
        # things that make no sense are left out
        odd = json.loads(good) | {"cuts": [[0, 9, "Cut", 1, 1], [-1, 0, "Cut", 1, 1], "x"], "fills": [[1, 2]], "logo": 5,
                                  "settings": [], "name": None}
        (folder / "project.json").write_text(json.dumps(odd), encoding="utf-8")
        project = projects.load(folder)
        self.assertEqual(project.name, "Untitled")
        self.assertEqual({key: project.content[key] for key in ("cuts", "fills", "logo", "settings")},
                         {"cuts": [], "fills": [], "logo": "", "settings": {}})
        (folder / "project.json").write_text(json.dumps(json.loads(good) | {"rows": [3] + json.loads(good)["rows"]}), encoding="utf-8")
        self.assertEqual((len(projects.load(folder).content["rows"]), projects.load(folder).content["cuts"]), (3, []))
        (self.root / "0007").mkdir()  # a folder that isn't a project
        self.assertEqual([p.folder.name for p in projects.load_all(self.root)], ["0001"])
        self.assertEqual(projects.load_all(self.dir / "nowhere"), [])

    def test_rename(self):
        folder = projects.save(self.root, "Trip", self.content(), copies=True)
        before = projects.load(folder)
        projects.rename(before, "Journey")
        after = projects.load(folder)
        self.assertEqual((after.name, after.content, after.changed), ("Journey", before.content, before.changed))
        self.assertEqual((folder / "project.json.bak").read_bytes(), (folder / "project.json").read_bytes())
        shutil.rmtree(folder)
        with self.assertRaisesRegex(OSError, "no longer there"):
            projects.rename(before, "Other")
        self.assertFalse(folder.exists())

    def test_notes(self):
        folder = projects.save(self.root, "Trip", self.content(), copies=False)
        self.assertEqual(projects.load(folder).notes, "")
        before = projects.load(folder)
        projects.write_notes(before, "Längre slut\nmusic")
        after = projects.load(folder)
        self.assertEqual((after.notes, after.content, after.changed), ("Längre slut\nmusic", before.content, before.changed))
        projects.save(self.root, "Trip", self.content(), False, before)  # read before the notes were written: they stay
        self.assertEqual(projects.load(folder).notes, after.notes)
        projects.rename(after, "Journey")
        self.assertEqual(projects.load(projects.duplicate(after, self.root, "x")).notes, after.notes)

    def test_categories(self):
        folder = projects.save(self.root, "Trip", self.content(), copies=False)
        old = (folder / "project.json").read_bytes()
        project = projects.load(folder)
        self.assertEqual((project.category, project.subcategory), ("", ""))
        self.assertNotIn(b"category", old)  # one without a category is written as before
        self.assertEqual(category_list.categories(self.root, [project]), {})
        self.assertEqual((folder / "project.json").read_bytes(), old)  # loading writes nothing
        category_list.add_category(self.root, [project], "Travel")
        project.place = "Travel", "Summer", "Beach"
        project.save()
        after = projects.load(folder)
        self.assertEqual((after.category, after.subcategory, after.content, after.changed),
                         ("Travel", "Summer", project.content, project.changed))
        projects.save(self.root, "Trip", self.content(), False, project)  # saved again on the Video page: it stays
        projects.write_notes(after, "note")
        projects.rename(after, "Journey")
        again = projects.load(projects.duplicate(after, self.root, "x"))
        self.assertEqual((again.place, projects.load(folder).place), (("Travel", "Summer", "Beach"),) * 2)
        self.assertTrue(after.matches("trav summer beach clip"))
        after.place = "Travel", "", ""
        after.save()
        self.assertNotIn(b"subcategory", (folder / "project.json").read_bytes())  # only what it has is written
        after.place = "Travel", "Summer", "Beach"
        after.save()
        self.assertFalse(after.matches("winter"))
        category_list.rename_category(self.root, projects.load_all(self.root), ("Travel", "", ""), "")
        self.assertEqual([p.category for p in projects.load_all(self.root)], ["", ""])

    def test_delete_for_good_is_all_or_nothing(self):
        project = projects.load(projects.save(self.root, "Trip", self.content(), copies=True))
        before = sorted(project.folder.rglob("*"))
        with patch.object(Path, "rename", side_effect=PermissionError("in use")), self.assertRaises(PermissionError):
            projects.delete_for_good(project)
        self.assertEqual(sorted(project.folder.rglob("*")), before)
        projects.delete_for_good(project)
        self.assertEqual(list(self.root.iterdir()), [])
        self.own_files_untouched()

    def test_duplicate(self):
        first = projects.load(projects.save(self.root, "Trip", self.content(), copies=True))
        self.assertEqual(projects.size_of_copies(first), projects.size_of(self.content()))
        done = []
        second = projects.load(projects.duplicate(first, self.root, "Trip copy", done.append))
        self.assertEqual((second.name, second.copies, done[-1]), ("Trip copy", True, 1.0))
        shutil.rmtree(first.folder)  # they share nothing
        self.assertEqual(projects.for_opening(second)[1], [])
        self.assertTrue(all(second.folder in Path(path).parents for path in projects.files_of(second.content)))
        with self.assertRaises(projects.Stopped):
            projects.duplicate(second, self.root, "x", stopped=lambda: True)
        self.assertEqual([p.name for p in self.root.iterdir()], [second.folder.name])
        # linked: nothing to copy, the same files
        linked = projects.load(projects.save(self.root, "Links", self.content(), copies=False))
        self.assertEqual(projects.size_of_copies(linked), 0)
        self.assertEqual(projects.load(projects.duplicate(linked, self.root, "L2")).content, self.content())
        self.assertEqual(projects.copy_name("Trip", ["Trip"]), "Trip copy")
        self.assertEqual(projects.copy_name("Trip", ["Trip copy", "Trip copy 2"]), "Trip copy 3")
        self.own_files_untouched()

    def test_in_a_gallery_they_have_a_folder_of_their_own(self):
        place = self.dir / "gallery"
        place.mkdir()
        (place / "gallery.json").write_text("{}", encoding="utf-8")
        self.assertEqual(notes.place_for(place, projects.PROJECTS_FOLDER), place / "Projects")
        folder = projects.save(place / "Projects", "Trip", self.content(), copies=True)
        self.assertEqual(gallery.kept_in(folder / "files/clip.mp4"), "a project")  # the Feed never deletes those


if __name__ == "__main__":
    unittest.main()
