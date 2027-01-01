"""The Prompts page. Drawn off-screen, so the tests don't take focus. Message boxes are answered by the test, and the
real clipboard and Recycle Bin are never used."""
import json
import os
import shutil
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QDragLeaveEvent, QDropEvent, QImage, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QTreeWidgetItemIterator, QWidget

import quiet  # noqa: E402,F401  no sound, and the tests wait as the app does
from kexvyn import drag_label, add_window, category_list, gallery, menus, notes, prompts, prompts_page, subcategory_window, widgets

APP = QApplication.instance() or QApplication([])


class PromptsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.messages, self.questions, self.copied = [], [], []
        self.category = "", "", ""  # what + Prompt's window is answered with
        self.asked, self.over = [], "cancel"  # text is there already: the times asked, and the answer
        self.answer, self.where, self.places = QMessageBox.StandardButton.Yes, "choose", []
        self.root = self.dir / "Prompts å"
        bin_folder = self.dir / "bin"
        bin_folder.mkdir()

        def to_bin(path):
            target = bin_folder / f"$R{len(list(bin_folder.iterdir()))}"
            shutil.move(str(path), str(target))
            return str(target)

        def question(*args):
            self.questions.append(args[2])
            return self.answer

        def where_dialog(_page, place):
            self.places.append(place)
            return self.where
        clipboard = type("Clipboard", (), {"setText": lambda _self, text: self.copied.append(text)})()
        box = prompts_page.QMessageBox
        for target, name, fake in (
                (box, "information", lambda *a: self.messages.append(a[2])),
                (box, "warning", lambda *a: self.messages.append(a[2])),
                (box, "question", question),
                (prompts_page.PromptsPage, "overwrite_dialog", lambda _page: self.asked.append(1) or self.over),
                (gallery, "to_system_trash", to_bin), (gallery, "system_trash_usable", lambda _path: True),
                (widgets.QGuiApplication, "clipboard", lambda: clipboard),
                (prompts_page.PromptsPage, "where_dialog", where_dialog),
                (prompts_page.PromptsPage, "ask_category", lambda _page, _paths: self.category),
                (prompts_page.QFileDialog, "getExistingDirectory", lambda *a: str(self.root))):
            self.enterContext(patch.object(target, name, fake))
        self.parent = QWidget()
        self.addCleanup(self.parent.deleteLater)
        self.page = prompts_page.PromptsPage(self.parent)
        self.addCleanup(self.page.save_timer.stop)  # or a failed test would save during the next one
        self.ui = self.page.ui

    def picture(self, name="idea å.png", color="#ff0000"):
        image = QImage(200, 320, QImage.Format.Format_RGB32)
        image.fill(QColor(color))
        image.save(str(self.dir / name))
        return self.dir / name

    def cards(self):
        view = self.ui.promptsList
        return [view.item(row).text() for row in range(view.count())]

    def fill(self, title="", positive="", negative=""):
        self.ui.promptTitleEdit.setText(title)
        self.ui.promptTitleEdit.textEdited.emit(title)  # setText isn't typing, so say it was
        self.ui.promptPositiveEdit.setPlainText(positive)
        self.ui.promptNegativeEdit.setPlainText(negative)

    def click(self, button):
        self.assertTrue(button.isEnabled(), button.objectName())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)

    def comfy_picture(self, name="made.png", seed=7):
        """A picture with ComfyUI's data in it, as ComfyUI saves one."""
        graph = {"1": {"class_type": "UNETLoader", "inputs": {"unet_name": "flux.safetensors"}},
                 "2": {"class_type": "CLIPTextEncode", "inputs": {"text": "a red fox"}},
                 "3": {"class_type": "KSampler", "inputs": {"seed": seed, "steps": 20, "cfg": 3.5, "sampler_name": "euler",
                                                            "scheduler": "simple", "positive": ["2", 0]}}}
        image = QImage(64, 64, QImage.Format.Format_RGB32)
        image.fill(QColor("#00ff00"))
        image.setText("prompt", json.dumps(graph))
        image.save(str(self.dir / name))
        return self.dir / name

    def table(self):
        return dict(self.page.table_rows())

    def test_settings_are_typed_saved_and_found(self):
        self.page.new()
        self.assertTrue(self.ui.promptSettingsTable.isHidden())  # folded away
        self.click(self.ui.promptSettingsButton)
        self.assertFalse(self.ui.promptSettingsTable.isHidden())
        self.assertFalse(self.ui.promptSettingsCopy.isEnabled() or self.ui.removePromptSettingButton.isEnabled())
        for name, value in (("Model", "flux"), ("Seed", "123")):
            self.click(self.ui.addPromptSettingButton)
            row = self.ui.promptSettingsTable.rowCount() - 1
            self.ui.promptSettingsTable.item(row, 0).setText(name)
            self.ui.promptSettingsTable.item(row, 1).setText(value)
        self.click(self.ui.addPromptSettingButton)  # a row left empty isn't saved
        self.page.save_now()
        folder = self.page.prompt.folder
        self.assertEqual(prompts.load(folder).settings, [["Model", "flux"], ["Seed", "123"]])
        self.assertEqual(self.ui.promptSettingsButton.text(), "Settings (2)")
        self.click(self.ui.promptSettingsCopy)
        self.assertEqual(self.copied, ["Model: flux\nSeed: 123"])
        self.assertTrue(prompts.load(folder).matches("flux 123"))
        self.ui.promptSettingsTable.setCurrentCell(0, 0)
        self.click(self.ui.removePromptSettingButton)
        self.page.save_now()
        self.assertEqual(prompts.load(folder).settings, [["Seed", "123"]])
        self.assertTrue(self.page.save()["prompts_settings_open"])
        self.page.new()  # another prompt has its own, here none
        self.assertEqual(self.table(), {})

    def test_an_old_prompt_is_not_given_settings(self):
        self.page.new()
        data = json.loads((self.page.prompt.folder / "prompt.json").read_text(encoding="utf-8"))
        self.assertNotIn("settings", data)

    def test_the_settings_come_from_the_file(self):
        self.page.shown()
        self.page.new_from_files([str(self.comfy_picture())])
        prompt = self.page.prompt
        self.assertEqual(prompt.text, "a red fox")
        self.assertEqual((self.table()["Model"], self.table()["Seed"]), ("flux.safetensors", "7"))
        # settings that are there are asked about; Add below keeps them and adds what is missing
        prompt.settings = [["Seed", "1"], ["Mine", "kept"]]
        self.over = "add"
        self.ui.promptFilesList.setCurrentRow(0)
        self.page.use_its_prompts()
        self.assertEqual((self.table()["Seed"], self.table()["Mine"], self.table()["Model"]), ("1", "kept", "flux.safetensors"))
        self.over = "cancel"
        before = list(prompt.settings)
        self.page.use_its_prompts()
        self.assertEqual(prompt.settings, before)
        self.over = "overwrite"
        self.page.use_its_prompts()
        self.assertEqual((self.table()["Seed"], "Mine" in self.table()), ("7", False))
        self.assertEqual(prompts.load(prompt.folder).settings, prompt.settings)

    DRAWN = {"last_node_id": 3, "nodes": [{"id": 2, "type": "CLIPTextEncode", "widgets_values": ["a red fox"]}]}

    def workflow_picture(self, name="flow.png", text="a red fox", drawn=True):
        """A picture with both of ComfyUI's kinds of data, one with a NaN in it, as some nodes leave."""
        ran = {"2": {"class_type": "CLIPTextEncode", "inputs": {"text": text}, "is_changed": [float("nan")]},
               "3": {"class_type": "KSampler", "inputs": {"seed": 7, "steps": 20, "positive": ["2", 0]}}}
        image = QImage(64, 64, QImage.Format.Format_RGB32)
        image.fill(QColor("#00ff00"))
        image.setText("prompt", json.dumps(ran))
        if drawn:
            image.setText("workflow", json.dumps(self.DRAWN))
        image.save(str(self.dir / name))
        return str(self.dir / name)

    def pick_workflow(self, wanted):
        """The Workflow button's menu, answered with this line."""
        def pick(menu):
            next(action for action in menu.actions() if action.text() == wanted).trigger()
        with patch.object(self.page, "show_menu", pick):
            self.click(self.ui.promptWorkflowButton)

    def card_menu(self, title, *choose):
        """Right-click the card with this title. Gives the menu's rows; choose: a row to click, or a menu and then its row."""
        rows, view = [], self.ui.promptsList

        def answer(menu):
            rows.extend("-" if action.isSeparator() else action.text().split("\t")[0] for action in menu.actions())
            for text in choose:
                action = next(a for a in menu.actions() if a.text().split("\t")[0].strip() == text)
                self.assertTrue(action.isEnabled(), text)
                menu = action.menu() or action.trigger()
        card = next(view.item(row) for row in range(view.count()) if view.item(row).text().startswith(title))
        with patch.object(self.page, "show_menu", answer):
            view.customContextMenuRequested.emit(view.visualItemRect(card).center())
        return rows

    def test_right_click_menu_on_a_prompt(self):
        self.page.new_from_files([self.workflow_picture()])
        self.fill("Fox", "a red fox", "blurry")
        fox = self.page.prompt.folder
        self.page.new()
        self.fill("Empty")
        # it is selected first, and what it doesn't have is left out
        always = ["Add files…", "Move to category", "-", "Delete prompt"]
        rows = self.card_menu("Fox", "Copy negative prompt")
        self.assertEqual(self.page.prompt.folder, fox)
        self.assertEqual(rows, ["Copy positive prompt", "Copy negative prompt", "Copy settings", "-", *always])
        self.assertEqual(self.copied, ["blurry"])
        self.assertEqual([row for row in self.card_menu("Empty") if row != "-"], [row for row in always if row != "-"])
        self.card_menu("Fox", "Copy settings")  # also while the settings are folded away
        self.assertIn("Seed: 7", self.copied[-1])
        # Send to ComfyUI: only when that is on in Settings, and with a workflow
        sent = []
        self.page.sendWanted.connect(sent.append)
        self.page.show_comfy(True)
        self.addCleanup(self.page.show_comfy, False)
        self.assertNotIn("Send to ComfyUI", self.card_menu("Empty"))
        self.card_menu("Fox", "Send to ComfyUI")
        self.assertEqual([prompt.folder for prompt in sent], [fox])
        # Move to category: a new one, then back. What was typed is kept
        with patch.object(category_list.QInputDialog, "getText", lambda *a, **k: ("Animals", True)):
            self.card_menu("Fox", "Move to category", "New category…")
        saved = prompts.load(fox)
        self.assertEqual((saved.place, saved.text, list(self.page.categories)), (("Animals", "", ""), "a red fox", ["Animals"]))
        self.card_menu("Fox", "Move to category", "Uncategorized")
        self.assertEqual(prompts.load(fox).place, ("", "", ""))
        self.card_menu("Empty", "Move to category", "Animals")
        self.assertEqual(self.page.prompt.place, ("Animals", "", ""))
        # Delete asks first
        self.answer = QMessageBox.StandardButton.No
        self.card_menu("Fox", "Delete prompt")
        self.assertEqual(len(self.questions), 1)
        self.assertTrue(fox.is_dir())

    def test_the_workflow_is_kept_with_the_prompt(self):
        self.page.new_from_files([self.workflow_picture()])
        prompt = self.page.prompt
        self.assertTrue(self.ui.promptWorkflowButton.isEnabled())
        kept = prompts.load(prompt.folder).workflow()
        self.assertEqual(kept["workflow"], self.DRAWN)
        # each in a file of its own that ComfyUI can open as it is: with the nodes at the top, not inside something
        drawn, ran = (json.loads((prompt.folder / name).read_text(encoding="utf-8"))
                      for name in ("workflow.json", "workflow_api.json"))
        self.assertEqual((drawn, ran), (self.DRAWN, kept["prompt"]))
        self.assertTrue(all(node["class_type"] for node in ran.values()))
        self.assertEqual((kept["prompt"]["3"]["inputs"]["seed"], kept["prompt"]["2"]["is_changed"]), (7, [None]))
        # its picture is removed and its text edited: the workflow stays
        self.ui.promptFilesList.setCurrentRow(0)
        self.page.remove_file()
        self.fill("Fox", "a blue fox")
        self.page.save_now()
        self.page.reload()
        self.assertEqual((self.page.prompt.files, self.page.prompt.text), ([], "a blue fox"))
        self.assertEqual(self.page.prompt.workflow(), kept)
        # as a file for ComfyUI: as it was drawn
        target, asked = self.dir / "out.json", []
        self.fill("Fox: red/blue?", "a blue fox")
        with patch.object(prompts_page.QFileDialog, "getSaveFileName", lambda *a: asked.append(a[2]) or (str(target), "")):
            self.pick_workflow("Save as file…")
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), self.DRAWN)
        self.assertEqual(Path(asked[0]).name, "Fox  red blue.json")
        # deleted and put back with its prompt
        self.click(self.ui.promptDeleteButton)
        self.click(self.ui.promptUndoButton)
        self.assertEqual(self.page.prompt.workflow(), kept)
        self.answer = QMessageBox.StandardButton.No
        self.pick_workflow("Remove…")
        self.assertEqual(len(self.page.prompt.workflow_files()), 2)
        self.answer = QMessageBox.StandardButton.Yes
        self.pick_workflow("Remove…")
        self.assertFalse(self.ui.promptWorkflowButton.isEnabled())
        self.assertEqual(self.page.prompt.workflow_files(), [])
        self.assertEqual((self.page.prompt.text, self.messages), ("a blue fox", []))

    def test_the_workflow_of_a_prompt_made_before(self):
        self.answer = QMessageBox.StandardButton.No
        self.page.add_files([self.workflow_picture(drawn=False), self.workflow_picture("other.png", "a hill")])
        self.assertFalse(self.ui.promptWorkflowButton.isEnabled())  # nothing is taken by itself
        with patch.object(menus, "copy_text") as copied:
            self.choose(1, "Copy path")
        copied.assert_called_once_with(f'"{self.page.file_path()}"')
        self.choose(0, "Use its prompts")
        kept = self.page.prompt.workflow()
        self.assertEqual(list(kept), ["prompt"])
        target = self.dir / "ran.json"  # nothing drawn: ComfyUI opens the one that ran too
        with patch.object(prompts_page.QFileDialog, "getSaveFileName", lambda *_: (str(target), "")):
            self.pick_workflow("Save as file…")
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), kept["prompt"])
        asked = len(self.questions)
        self.choose(0, "Use its prompts")  # the same: not asked
        self.assertEqual(len(self.questions), asked)
        self.over = "overwrite"
        self.choose(1, "Use its prompts")  # another: asked about, and No keeps the one there
        self.assertIn("already has a ComfyUI workflow", self.questions[-1])
        self.assertEqual((self.texts()[0], self.page.prompt.workflow()), ("a hill", kept))
        self.answer = QMessageBox.StandardButton.Yes
        self.choose(1, "Use its prompts")
        self.assertEqual(self.page.prompt.workflow()["prompt"]["2"]["inputs"]["text"], "a hill")
        # one without the drawn half: that half of the one before goes too, or they wouldn't belong together
        self.choose(0, "Use its prompts")
        self.assertEqual(self.page.prompt.workflow(), kept)
        # a damaged one is said to be so, and kept when another takes its place
        path = self.page.prompt.path("workflow_api.json")
        path.write_text("{half", encoding="utf-8")
        self.pick_workflow("Save as file…")
        self.assertIn("damaged", self.messages.pop())
        self.choose(0, "Use its prompts")
        self.assertEqual(path.with_name("damaged_workflow_api.json").read_text(encoding="utf-8"), "{half")
        self.assertEqual(self.page.prompt.workflow(), kept)
        self.page.new_from_files([str(self.picture())])  # a file with none
        self.assertFalse(self.ui.promptWorkflowButton.isEnabled())

    def test_the_categories_can_be_made_wider(self):
        def shown(page):
            self.parent.resize(1100, 600)
            self.parent.show()
            page.ui.resize(1100, 600)
            page.ui.show()
            QTest.qWait(20)
            self.addCleanup(page.ui.close)
            return page.ui.promptsSplitter, page.ui.promptCategoriesCard
        splitter, categories = shown(self.page)
        # as narrow as its tick boxes allow, until it is dragged. Their texts are wider on a Mac
        self.assertLessEqual(categories.width(), max(240, categories.minimumSizeHint().width()))
        splitter.moveSplitter(300, 1)
        self.assertEqual(categories.width(), 300)
        self.page.ui.resize(1400, 600)
        QTest.qWait(20)
        self.assertEqual(categories.width(), 300)  # a wider window leaves it
        self.page.ui.resize(1100, 600)
        splitter.moveSplitter(900, 1)  # the cards and the editing side keep their room
        self.assertGreaterEqual(self.ui.promptsCard.width(), 300)
        self.assertGreaterEqual(self.ui.promptEditCard.width(), 420)
        splitter.moveSplitter(300, 1)
        saved = self.page.save()
        other = prompts_page.PromptsPage(self.parent)
        self.page.ui.hide()
        other.restore(saved)
        self.assertEqual(other.save()["prompts_split"], saved["prompts_split"])  # kept when the page isn't opened
        self.assertEqual(shown(other)[1].width(), 300)

    def test_the_folder_is_asked_for_with_the_first_prompt(self):
        self.assertEqual(self.places, [])
        self.where = "later"
        self.page.shown()  # opening the page asks, and Later leaves it for the next time
        self.assertEqual((len(self.places), self.page.chosen), (1, ""))
        self.assertFalse(self.ui.promptsEmptyLabel.isHidden())
        self.assertFalse(self.ui.promptPositiveEdit.isEnabled() or self.ui.promptDeleteButton.isEnabled())
        self.click(self.ui.newPromptButton)
        self.assertEqual((self.places[0].name, self.page.chosen, self.page.prompt), ("Kexvyn Prompts", "", None))
        self.where = "choose"
        self.page.shown()
        self.assertEqual((self.page.chosen, self.cards()), (str(self.root), []))
        self.page.shown()
        self.click(self.ui.newPromptButton)
        self.click(self.ui.newPromptButton)
        self.assertEqual((len(self.places), len(self.cards())), (3, 2))  # not asked again
        # remembered, and a changed folder moves nothing
        self.assertEqual(self.page.save()["prompts_folder"], str(self.root))
        again = prompts_page.PromptsPage(self.parent)
        again.restore(self.page.save())
        again.shown()
        self.assertEqual(again.ui.promptsList.count(), 2)
        old, self.root = self.root, self.dir / "other"
        self.root.mkdir()
        self.page.choose_folder()  # from Settings, under Folders
        self.assertEqual((self.page.chosen, self.cards(), len(prompts.load_all(old))), (str(self.root), [], 2))

    def test_prompts_never_mix_with_other_folders(self):
        root = self.dir / "gallery"
        root.mkdir()
        (root / "gallery.json").write_text("{}", encoding="utf-8")
        self.assertEqual(prompts.place_for(root), root / "Prompts")
        note_root, prompt_root = self.dir / "notes", self.dir / "prompts"
        note, prompt = notes.new_note(note_root), prompts.new_prompt(prompt_root)
        self.assertEqual(prompts.place_for(note_root), note_root / "Prompts")
        self.assertEqual(prompts.place_for(prompt_root), prompt_root)
        # should they be read as each other all the same, nothing is "recovered" and written into them
        note.add_file(self.picture())
        prompt.add_file(self.picture())
        self.assertEqual((prompts.load_all(note_root), notes.load_all(prompt_root)), ([], []))
        self.assertEqual(gallery.kept_in(prompt.path("idea å.png")), "a prompt")  # the Feed can't delete it
        self.assertEqual(gallery.kept_in(note.path("idea å.png")), "a note")

    def test_a_prompt_is_saved_as_you_type(self):
        self.click(self.ui.newPromptButton)
        self.assertFalse(self.ui.promptPositiveCopy.isEnabled() or self.ui.promptNegativeCopy.isEnabled())
        self.fill("Harbour", "a harbour at dusk, å", "blurry")
        self.assertEqual(self.cards(), ["Harbour"])
        saved = self.page.prompt.folder / "prompt.json"
        self.assertEqual(json.loads(saved.read_text("utf-8"))["positive"], "")  # after the pause
        self.assertTrue(self.page.save_timer.isActive())
        self.click(self.ui.newPromptButton)  # leaving it saves at once
        data = json.loads(saved.read_text("utf-8"))
        self.assertEqual((data["title"], data["positive"], data["negative"]), ("Harbour", "a harbour at dusk, å", "blurry"))
        self.assertEqual(saved.read_text("utf-8"), (saved.parent / "prompt.json.bak").read_text("utf-8"))
        self.fill("", "a cat\n on a wall")
        self.assertEqual(self.ui.promptsList.currentItem().toolTip().split("\n")[0], "a cat on a wall")  # no title yet
        self.page.save_timer.setInterval(10)
        self.page.typed()
        end = time.monotonic() + 10
        while self.page.save_timer.isActive() and time.monotonic() < end:  # a busy computer can be late
            QTest.qWait(10)
        self.assertEqual(prompts.load(self.page.prompt.folder).text, "a cat\n on a wall")
        # each is shown with its own texts, and Copy takes the whole text
        self.ui.promptsList.setCurrentRow(1)
        self.assertEqual((self.ui.promptTitleEdit.text(), self.ui.promptNegativeEdit.toPlainText()), ("Harbour", "blurry"))
        self.click(self.ui.promptPositiveCopy)
        self.click(self.ui.promptNegativeCopy)
        self.assertEqual(self.copied, ["a harbour at dusk, å", "blurry"])
        self.assertFalse(self.page.save_timer.isActive())  # looking at it isn't typing
        # its category is kept through a change
        prompt = self.page.prompt
        prompt.category = "Places"
        self.fill("Harbour 2", "b", "c")
        self.page.save_now()
        self.assertEqual(prompts.load(prompt.folder).category, "Places")

    def test_made_at_the_same_moment(self):
        """The clock can stand still between two prompts; the newer one still goes first."""
        with patch("time.time", lambda: 1000.0):
            made = [prompts.new_prompt(self.root).folder for _ in range(3)]
        self.assertEqual([prompt.folder for prompt in prompts.load_all(self.root)], made[::-1])

    def test_files_are_copied_into_the_prompt(self):
        first, second, text = self.picture(), self.picture("b.png", "#00ff00"), self.dir / "words.txt"
        text.write_text("x", encoding="utf-8")
        self.page.add_files([str(text)])  # nothing that can be used: no prompt is made, and it is said
        self.assertEqual((self.page.prompt, self.places), (None, []))
        self.assertIn("1 file skipped", self.messages.pop())
        self.page.add_files([str(first), str(second)])  # dropped with no prompt: a new one
        prompt = self.page.prompt
        self.assertEqual(prompt.files, ["idea å.png", "b.png"])
        first.unlink()  # the prompt has its own copy
        self.assertTrue(prompt.path("idea å.png").is_file() and prompt.thumb("idea å.png").is_file())
        self.assertFalse(self.ui.promptsList.item(0).icon().isNull())
        self.assertEqual(self.ui.promptFilesList.currentRow(), 1)
        # typing that isn't saved yet survives adding a file
        self.fill("T", "typed")
        with patch.object(prompts_page.QFileDialog, "getOpenFileNames", lambda *a: ([str(second)], "")):
            self.click(self.ui.addPromptFileButton)
        self.assertEqual((self.page.prompt.text, self.page.prompt.files), ("typed", ["idea å.png", "b.png", "b_2.png"]))
        # Remove: asks, and only the copy goes
        self.answer = QMessageBox.StandardButton.No
        self.click(self.ui.removePromptFileButton)
        self.assertEqual(len(self.page.prompt.files), 3)
        self.assertIn("The prompt itself stays", self.questions[-1])
        self.answer = QMessageBox.StandardButton.Yes
        self.click(self.ui.removePromptFileButton)
        self.assertEqual(prompts.load(prompt.folder).files, ["idea å.png", "b.png"])
        self.assertFalse((prompt.folder / "b_2.png").exists())
        self.assertTrue(second.is_file())
        # the viewer gets the prompt's files; an edited copy is added to the prompt
        opened = []
        self.page.open_in_viewer = lambda *a: opened.append(a) or True
        self.ui.promptFilesList.setCurrentRow(1)
        self.click(self.ui.openPromptFileButton)
        paths, start, kept = opened[0]
        self.assertEqual(([Path(path).name for path in paths], start), (["idea å.png", "b.png"], 1))
        cards = self.ui.promptsList  # a double-click on the prompt's card: from its first file
        cards.itemDoubleClicked.emit(cards.currentItem())
        self.assertEqual((len(opened), opened[1][1], self.ui.promptFilesList.currentRow()), (2, 0, 0))
        self.ui.promptFilesList.setCurrentRow(1)
        kept.follow(paths[0])
        self.assertEqual(self.ui.promptFilesList.currentRow(), 0)
        edited = kept.folder_for(paths[0]) / "b_edit.png"
        shutil.copy(second, edited)
        kept.saved(paths[0], edited)
        self.assertEqual(self.page.prompt.files[-1], "b_edit.png")
        self.assertEqual(self.messages, [])

    def with_prompts(self, name, positive, negative):
        """A picture with prompts in it, as ComfyUI saves them."""
        graph = {"1": {"class_type": "CLIPTextEncode", "inputs": {"text": positive}},
                 "2": {"class_type": "CLIPTextEncode", "inputs": {"text": negative}},
                 "3": {"class_type": "KSampler", "inputs": {"seed": 5, "positive": ["1", 0], "negative": ["2", 0]}}}
        image = QImage(40, 40, QImage.Format.Format_RGB32)
        image.fill(QColor("#00ff00"))
        image.setText("prompt", json.dumps(graph))
        image.save(str(self.dir / name))
        return str(self.dir / name)

    def choose(self, row, text):
        """Right-click a file of the prompt and pick that line of the menu."""
        view, offered = self.ui.promptFilesList, []

        def pick(menu):
            offered.extend(action.text() for action in menu.actions() if action.text())
            next(action for action in menu.actions() if action.text() == text).trigger()
        with patch.object(self.page, "show_menu", pick):
            self.page.file_menu(view.visualItemRect(view.item(row)).center())
        self.assertEqual(offered, ["Use its prompts", "Show its prompts", "View", "Show in folder", "Copy path", "Remove…"])

    def texts(self):
        return self.ui.promptPositiveEdit.toPlainText(), self.ui.promptNegativeEdit.toPlainText()

    def test_the_files_prompts_are_offered_for_an_empty_prompt(self):
        no = QMessageBox.StandardButton.No
        self.click(self.ui.newPromptButton)
        self.page.add_files([str(self.picture()), self.with_prompts("a.png", "a green field, å", "people"),
                             self.with_prompts("b.png", "a hill", "")])
        self.assertEqual(self.questions, ["Use the prompts and settings stored in this file?\n\na.png"])  # one, for the first with any
        self.assertEqual(self.texts(), ("a green field, å", "people"))
        self.assertEqual(prompts.load(self.page.prompt.folder).negative, "people")
        self.ui.promptPositiveEdit.undo()
        self.assertEqual(self.texts()[0], "")  # Ctrl+Z takes it back
        self.page.add_files([self.with_prompts("c.png", "a lake", "")])  # not its first file: not asked
        self.assertEqual(len(self.questions), 1)
        self.click(self.ui.newPromptButton)
        self.answer = no
        self.page.add_files([self.with_prompts("d.png", "a road", "")])
        self.assertEqual((len(self.questions), self.texts()), (2, ("", "")))
        for text in (("written", ""), ("", "written")):  # something written already: not asked
            self.click(self.ui.newPromptButton)
            self.fill("", *text)
            self.page.add_files([self.with_prompts("e.png", "a road", "cars")])
            self.assertEqual((len(self.questions), self.texts()), (2, text))
        self.click(self.ui.newPromptButton)
        self.page.add_files([str(self.picture())])  # a file without prompts: nothing to ask
        self.assertEqual((len(self.questions), self.messages), (2, []))

    def test_use_the_prompts_of_a_file(self):
        self.answer = QMessageBox.StandardButton.No  # not filled in by itself when they are added
        self.page.add_files([self.with_prompts("a.png", "a green field, å", "people"),
                             self.with_prompts("b.png", "a hill", ""), str(self.picture())])
        self.choose(0, "Use its prompts")  # empty boxes: filled in without a question, and saved
        self.assertEqual((self.texts(), self.asked), (("a green field, å", "people"), []))
        self.assertEqual(prompts.load(self.page.prompt.folder).negative, "people")
        self.choose(0, "Use its prompts")  # the same again: nothing to do
        self.assertEqual((self.texts(), self.asked), (("a green field, å", "people"), []))
        self.choose(1, "Use its prompts")  # asked, and cancelled
        self.assertEqual((self.texts(), len(self.asked)), (("a green field, å", "people"), 1))
        self.over = "add"  # below; a file without a negative prompt leaves that box as it is
        self.choose(1, "Use its prompts")
        self.assertEqual(self.texts(), ("a green field, å\n\na hill", "people"))
        self.ui.promptPositiveEdit.undo()  # Ctrl+Z
        self.assertEqual(self.texts(), ("a green field, å", "people"))
        self.over = "overwrite"
        self.choose(1, "Use its prompts")
        self.assertEqual(self.texts(), ("a hill", "people"))
        self.fill("T", "", "mine")
        self.over = "add"
        self.choose(0, "Use its prompts")  # an empty box gets just the text
        self.assertEqual(self.texts(), ("a green field, å", "mine\n\npeople"))
        self.assertEqual(self.messages, [])
        self.choose(2, "Use its prompts")
        self.assertIn("No prompts were found in idea å.png", self.messages.pop())
        self.assertEqual(self.texts(), ("a green field, å", "mine\n\npeople"))
        with patch.object(self.page, "show_menu") as menu:
            self.page.file_menu(QPoint(5000, 5))  # beside the files: no menu
        self.assertFalse(menu.called)

    def test_the_window_with_a_files_prompts_stays(self):
        self.answer = QMessageBox.StandardButton.No  # not filled in when the files are added
        self.page.add_files([self.with_prompts("a.png", "a green field", "people"),
                             self.with_prompts("b.png", "a hill", ""), str(self.picture())])
        self.choose(0, "Show its prompts")
        window = self.page.window
        self.assertTrue(window.isVisible() and window.isWindow())
        self.assertEqual(window.windowModality(), Qt.WindowModality.NonModal)  # the page can be used meanwhile
        self.assertIs(window.parentWidget(), self.ui.window())  # so it stays above Kexvyn
        self.assertIn("a.png", window.windowTitle())
        self.assertEqual(self.texts(), ("", ""))  # only shown
        self.assertEqual((window.positive.toPlainText(), window.negative.toPlainText()), ("a green field", "people"))
        self.assertTrue(window.positive.isReadOnly())
        self.assertTrue(window.positive.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse)
        self.click(window.copy_negative)
        self.assertEqual(self.copied, ["people"])
        # it stays with Escape, another prompt and another page; a file without prompts leaves it as it is
        QTest.keyClick(window, Qt.Key.Key_Escape)
        self.choose(2, "Show its prompts")
        self.assertIn("No prompts were found", self.messages.pop())
        self.click(self.ui.newPromptButton)
        self.page.shown()
        self.assertTrue(window.isVisible())
        self.assertEqual(window.positive.toPlainText(), "a green field")
        self.ui.promptsList.setCurrentRow(1)
        self.choose(1, "Show its prompts")  # another file: the same window
        self.assertIs(self.page.window, window)
        self.assertEqual((window.positive.toPlainText(), window.copy_negative.isEnabled()), ("a hill", False))
        window.close()
        self.choose(0, "Show its prompts")  # and it opens again
        self.assertTrue(window.isVisible())
        self.page.shut_down()  # closed with Kexvyn
        self.assertFalse(window.isVisible())

    def test_delete_and_undo(self):
        for widget in (self.parent, self.ui):  # on screen, so the message over the cards gets its place
            widget.resize(1200, 700)
            widget.show()
        self.addCleanup(self.parent.close)
        for title in ("One", "Two"):
            self.click(self.ui.newPromptButton)
            self.fill(title, f"text of {title}")
        self.page.add_files([str(self.picture())])
        self.answer = QMessageBox.StandardButton.No
        self.click(self.ui.promptDeleteButton)
        self.assertEqual(len(self.cards()), 2)
        self.assertTrue(self.ui.promptUndoButton.isHidden())
        self.assertIn("with its 1 file,", self.questions[-1])
        self.answer = QMessageBox.StandardButton.Yes
        self.fill("Two", "typed just before")
        folder = self.page.prompt.folder
        self.click(self.ui.promptDeleteButton)
        self.assertEqual((self.cards(), folder.exists()), (["One"], False))
        self.page.undo_seconds = lambda: 20  # Settings
        self.assertFalse(self.ui.promptUndoButton.isHidden() or self.ui.promptsMessage.isHidden())
        self.assertIn("Moved “Two” to the", self.ui.promptsStatusLabel.text())
        self.click(self.ui.promptDeleteButton)
        self.assertEqual((self.cards(), self.ui.promptPositiveEdit.toPlainText()), ([], ""))
        self.assertEqual(self.page.message.seconds, 20)
        self.click(self.ui.promptUndoButton)
        self.click(self.ui.promptUndoButton)
        self.assertEqual(sorted(self.cards()), ["One", "Two"])
        self.assertEqual((self.page.prompt.text, self.page.prompt.files), ("typed just before", ["idea å.png"]))
        self.assertTrue(self.ui.promptUndoButton.isHidden())
        # no Recycle Bin on the drive: said before, and then it is gone for good
        with patch.object(gallery, "system_trash_usable", lambda _path: False):
            self.click(self.ui.promptDeleteButton)
        self.assertIn("for good", self.questions[-1])
        self.assertEqual((len(self.cards()), self.page.deleted, self.messages), (1, [], []))

    def test_a_damaged_prompt_file_loses_nothing(self):
        self.click(self.ui.newPromptButton)
        self.fill("Keep me", "words", "no words")
        self.page.add_files([str(self.picture())])
        folder = self.page.prompt.folder
        (folder / "prompt.json").write_text("{broken", encoding="utf-8")
        self.page.shown()
        self.assertIn("Recovered 1", self.ui.promptsStatusLabel.text())
        prompt = self.page.prompt
        self.assertEqual((prompt.title, prompt.text, prompt.negative, prompt.files), ("Keep me", "words", "no words", ["idea å.png"]))
        self.assertEqual((folder / "prompt-damaged.json").read_text("utf-8"), "{broken")  # kept
        for name in ("prompt.json", "prompt.json.bak"):
            (folder / name).unlink()
        self.page.shown()
        self.assertEqual((self.page.prompt.title, self.page.prompt.files), ("Recovered prompt", ["idea å.png"]))

    def test_new_prompts_from_files(self):
        """+ Prompt on the Feed, in the viewer and in the Gallery."""
        first = self.with_prompts("a.png", "a green field, å", "people")
        green, button = [], object()  # the buttons that turned green
        self.enterContext(patch.object(prompts_page, "flash_saved", green.append))
        self.where = "later"
        self.page.new_from_files([first])
        self.assertEqual((len(self.places), self.root.exists()), (1, False))  # no folder: nothing is made
        self.where = "choose"
        self.page.new_from_files([first], button)
        self.assertEqual(green, [button])
        prompt = self.page.prompt
        self.assertEqual((prompt.text, prompt.negative, prompt.files), ("a green field, å", "people", ["a.png"]))
        self.assertEqual(prompts.load(prompt.folder).negative, "people")
        self.assertTrue(Path(first).is_file())  # copied, not moved
        # several: the same texts go together, files without any get their own; typing and the search don't get in the way
        self.fill("Mine", "typed just before")
        self.page.search_bar.open()
        self.ui.promptsFindEdit.setText("typed")
        files = [self.with_prompts("b.png", "a hill", ""), self.with_prompts("c.png", "a hill", ""),
                 str(self.picture("d.png")), str(self.picture("e.png"))]
        self.page.new_from_files([*files, str(self.dir / "gone.png")])
        self.assertEqual(sorted((prompt.text, prompt.files) for prompt in prompts.load_all(self.root)),
                         [("", ["d.png"]), ("", ["e.png"]), ("a hill", ["b.png", "c.png"]), ("typed just before", ["a.png"])])
        self.assertEqual((len(self.cards()), self.page.prompt.files), (4, ["e.png"]))
        self.page.new_from_files([str(self.dir / "gone.png")])
        self.assertEqual((len(self.cards()), self.messages), (4, []))
        with patch.object(prompts.Prompt, "add_file", side_effect=OSError("disk full")):
            green.clear()
            self.page.new_from_files([first], button)
        self.assertIn("a.png: disk full", self.messages.pop())
        with patch.object(self.page, "ask_category", lambda _paths: None):  # Cancel
            self.page.new_from_files([first], button)
        self.assertEqual(green, [])
        self.assertIsNone(QApplication.overrideCursor())

    def test_the_category_of_new_prompts(self):
        """+ Prompt asks for the category in a window, and suggests the last one."""
        self.page.set_root(self.root)
        first = self.with_prompts("a.png", "a field", "")
        self.category = None  # Cancel
        self.page.new_from_files([first])
        self.assertEqual(prompts.load_all(self.root), [])
        self.category = "Places", "Sea", ""
        self.page.new_from_files([first, self.with_prompts("b.png", "a hill", "")])
        self.assertEqual({(p.category, p.subcategory) for p in prompts.load_all(self.root)}, {("Places", "Sea")})
        self.assertEqual(self.categories(), ["All (2)", "Uncategorized (0)", "Places (2)", "- Sea (2)"])
        saved = self.page.save()
        self.page.last_place = "", "", ""
        self.page.restore(saved)
        self.assertEqual(self.page.last_place, ("Places", "Sea", ""))
        self.page.restore({"prompt_category": "Places"})  # settings from before there were subcategories
        self.assertEqual(self.page.last_place, ("Places", "", ""))
        self.assertEqual(self.page.there_now(("places", "gone", "x")), ("Places", "", ""))
        # the window itself
        seen = []

        def ask(act, suggested=("Places", "Sea", "")):
            window = add_window.CategoryWindow([first], self.parent, 
                                               {"Pets": {}, "Places": {"Harbour": {"Boats": {}}, "Sea": {}}}, suggested)
            seen[:] = [window.choice.currentText(), window.choice.count(), window.sub_choice.currentText(),
                       window.sub_choice.count(), window.sub_choice.isEnabled()]

            def fake_exec():
                window.show()
                act(window)
                return window.result()
            with patch.object(window, "exec", fake_exec):
                return window.ask()

        def type_name(text):
            def act(window):
                window.choice.lineEdit().selectAll()
                QTest.keyClicks(window.choice.lineEdit(), text)
                QTest.keyClick(window.choice.lineEdit(), Qt.Key.Key_Return)
            return act
        self.assertEqual((ask(lambda window: window.save_button.click()), seen), (("Places", "Sea", ""), ["Places", 3, "Sea", 3, True]))
        self.assertEqual((ask(lambda window: window.save_button.click(), ("", "", "")), seen),
                         (("", "", ""), ["Uncategorized", 3, "No subcategory", 1, False]))
        self.assertIsNone(ask(lambda window: window.cancel_button.click()))
        self.assertEqual(ask(type_name("Night sky")), ("Night sky", "", ""))  # a new one
        self.assertEqual(ask(type_name("pets")), ("Pets", "", ""))  # one there is, in its own spelling

        def both(category, sub, third=""):
            def act(window):
                window.choice.setCurrentText(category)
                window.sub_choice.setCurrentText(sub)
                self.assertEqual(window.third_choice.isEnabled(), sub != "no subcategory")
                window.third_choice.setCurrentText(third)
                window.save_button.click()
            return act
        self.assertEqual(ask(both("places", "harbour", "boats")), ("Places", "Harbour", "Boats"))
        self.assertEqual(ask(both("Pets", "Dogs", "Small")), ("Pets", "Dogs", "Small"))  # a new one in a category there is
        self.assertEqual(ask(both("Pets", "no subcategory", "lost")), ("Pets", "", ""))

    # ----- categories and search
    def categories(self):
        """The lines of the tree; those of the subcategories start with "- "."""
        return ["- " * (line.parent() is not None) + line.text(0) for line in self.lines()]

    def lines(self):
        found, at = [], QTreeWidgetItemIterator(self.ui.promptCategoriesTree)
        while at.value():
            found.append(at.value())
            at += 1
        return found

    def pick(self, row):
        self.ui.promptCategoriesTree.setCurrentItem(self.lines()[row])
        QTest.qWait(1)  # the cards follow just after the click

    @contextmanager
    def name(self, name, *more):
        """What is typed when a category's name is asked for. more: the other places ticked, in the window for a new subcategory."""
        with patch.object(self.page, "ask_name", lambda *_: name), \
                patch.object(subcategory_window, "ask", lambda *_: (name, list(more))):
            yield

    def three(self):
        """Harbour and Wall in Places, Cat in none; the cards show the newest first."""
        with self.name("Places"):
            self.click(self.ui.newPromptCategoryButton)
        for title, category in (("Harbour", "Places"), ("Wall", "Places"), ("Cat", "")):
            prompt = prompts.new_prompt(self.page.chosen)
            prompt.title, prompt.category, prompt.negative = title, category, f"no {title}"
            prompt.save()
        for number, prompt in enumerate(sorted(prompts.load_all(self.root), key=lambda prompt: prompt.folder.name)):
            prompt.changed = 1000.0 + number
            prompt.save()
        self.page.prompt = None
        self.page.reload()

    def test_categories(self):
        self.assertEqual(self.categories(), ["All (0)", "Uncategorized (0)"])
        self.three()
        self.assertEqual(self.categories(), ["All (3)", "Uncategorized (1)", "Places (2)"])
        self.assertFalse(self.ui.renamePromptCategoryButton.isEnabled() or self.ui.deletePromptCategoryButton.isEnabled())
        for name in ("places", "uncategorized"):  # taken
            with self.name(name):
                self.click(self.ui.newPromptCategoryButton)
            self.assertIn("already exists", self.messages.pop())
        with self.name("Åland"):
            self.click(self.ui.newPromptCategoryButton)
        self.pick(1)
        self.assertEqual(self.cards(), ["Cat"])
        self.pick(3)
        self.assertEqual(self.categories()[3], "Åland (0)")  # an empty one is remembered
        self.assertEqual((self.cards(), self.ui.promptsEmptyLabel.text()), ([], "No prompts in this category"))
        self.assertFalse(self.ui.promptMoveButton.isEnabled())
        self.click(self.ui.newPromptButton)  # made here, so it goes here
        self.assertEqual((self.page.prompt.category, self.categories()[3]), ("Åland", "Åland (1)"))
        # renamed: its prompts follow, with typing that isn't saved yet, and their dates stay
        self.pick(2)
        self.assertEqual(self.cards(), ["Wall", "Harbour"])
        self.fill("Wall 2", "typed")
        with self.name("åland"):
            self.click(self.ui.renamePromptCategoryButton)
        self.assertIn("already exists", self.messages.pop())
        with self.name("places"):  # only the case
            self.click(self.ui.renamePromptCategoryButton)
        self.assertEqual((self.categories()[2], self.page.view, self.page.prompt.title), ("places (2)", ("places", "", ""), "Wall 2"))
        self.assertEqual(prompts.load(self.root / "0001").changed, 1000.0)
        # deleted: asks, and the prompts stay
        self.answer = QMessageBox.StandardButton.No
        self.click(self.ui.deletePromptCategoryButton)
        self.assertEqual(len(self.categories()), 4)
        self.answer = QMessageBox.StandardButton.Yes
        self.click(self.ui.deletePromptCategoryButton)
        self.assertEqual(self.categories(), ["All (4)", "Uncategorized (3)", "Åland (1)"])
        self.assertEqual(prompts.load(self.root / "0001").category, "")
        self.assertEqual(self.messages, [])

    def test_a_lost_or_damaged_category_list(self):
        self.three()
        listed = self.root / "categories.json"
        for text in ("{broken", '{"categories": 5}', None):
            listed.unlink()
            if text:
                listed.write_text(text, encoding="utf-8")
            self.page.shown()
            self.assertEqual(self.categories()[2:], ["Places (2)"])  # the prompts know it
            self.assertEqual(listed.read_text("utf-8") if text else listed.exists(), text or False)  # only looked at
            if text == "{broken":
                with self.name("New"):
                    self.click(self.ui.newPromptCategoryButton)
                self.assertEqual((self.root / "categories-damaged.json").read_text("utf-8"), text)
                self.assertEqual(json.loads(listed.read_text("utf-8")), {"categories": ["Places", "New"], "subcategories": {}})

    def move(self, place):
        """Click the move button and pick this place, or None for Cancel. Returns the place the window started with."""
        started = []

        def ask(_page, _prompt, now):
            started.append(now)
            return place
        with patch.object(prompts_page.PromptsPage, "ask_move", ask):
            self.click(self.ui.promptMoveButton)
        return started[0]

    def test_pick_the_category_of_a_prompt(self):
        self.three()
        button = self.ui.promptMoveButton
        self.assertEqual((self.page.prompt.title, button.toolTip()), ("Cat", "Category: Uncategorized. Click to move this prompt"))
        self.assertEqual(self.move(("Places", "", "")), ("", "", ""))
        self.assertEqual((prompts.load(self.page.prompt.folder).category, button.toolTip()),
                         ("Places", "Category: Places. Click to move this prompt"))
        self.pick(2)
        self.page.boxes[1].setPlainText("typed just now")
        self.assertEqual(self.move(("Pets", "Big", "Tigers")), ("Places", "", ""))  # new ones on every level
        self.assertEqual((self.page.prompt.title, self.page.view, self.cards()), ("Cat", ("Pets", "Big", "Tigers"), ["Cat"]))
        kept = prompts.load(self.page.prompt.folder)
        self.assertEqual((kept.place, kept.text), (("Pets", "Big", "Tigers"), "typed just now"))
        self.assertEqual(self.move(None), ("Pets", "Big", "Tigers"))  # cancelled
        self.assertEqual(self.page.prompt.place, ("Pets", "Big", "Tigers"))
        self.move(("", "", ""))
        self.assertEqual((self.page.prompt.category, self.page.view), ("", ("", "", "")))
        self.assertEqual(self.messages, [])

    def test_the_window_to_move_a_prompt(self):
        """With a picture of the prompt, or only the question when it has no files."""
        self.three()
        seen = []

        def fake_exec(window):
            window.show()
            seen.append((window.windowTitle(), window.picture.isVisible(), window.choice.currentText()))
            window.choice.setCurrentText("Places")
            window.save_button.click()
            return window.result()
        with patch.object(add_window.CategoryWindow, "exec", fake_exec):
            self.click(self.ui.promptMoveButton)
            self.assertEqual(self.page.prompt.category, "Places")
            self.page.prompt.add_file(self.picture())
            self.click(self.ui.promptMoveButton)
        self.assertEqual(seen, [("Move prompt", False, "Uncategorized"), ("Move prompt", True, "Places")])

    def drag(self, row, kind=QEvent.Type.Drop):
        """The selected card is let go on that line of the categories. True when the line takes it."""
        view, data = self.ui.promptCategoriesTree, QMimeData()
        data.setData(prompts_page.CARD_DRAG, b"x")
        event = QDropEvent(QPointF(view.visualItemRect(self.lines()[row]).center()), Qt.DropAction.CopyAction, data,
                           Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, kind)
        self.assertTrue(self.page.eventFilter(view.viewport(), event))
        QTest.qWait(1)
        return event.isAccepted()

    def test_drag_a_prompt_to_a_category(self):
        self.three()
        cards, started = self.ui.promptsList, []
        place = cards.visualItemRect(cards.item(0)).center()
        with patch.object(drag_label.QDrag, "exec", lambda drag, *_: started.append(drag.mimeData().hasFormat(prompts_page.CARD_DRAG))):
            QTest.mousePress(cards.viewport(), Qt.MouseButton.LeftButton, pos=place)
            for far in (2, 60):
                where = QPointF(place) + QPointF(far, 0)
                QApplication.sendEvent(cards.viewport(), QMouseEvent(
                    QEvent.Type.MouseMove, where, QPointF(cards.viewport().mapToGlobal(where)), Qt.MouseButton.NoButton,
                    Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
            QTest.mouseRelease(cards.viewport(), Qt.MouseButton.LeftButton, pos=place)
        self.assertEqual(started, [True])  # moving the mouse over a card drags it
        self.assertFalse(self.drag(0) or self.drag(1))  # All isn't a category, and it is in no category already
        self.assertTrue(self.drag(2, QEvent.Type.DragMove))  # only held over it: marked
        view = self.ui.promptCategoriesTree
        self.assertEqual((self.lines()[2].isSelected(), self.page.view), (True, None))  # and the cards stay
        QApplication.sendEvent(view.viewport(), QDragLeaveEvent())
        self.assertTrue(self.lines()[0].isSelected())
        self.assertEqual(self.page.prompt.category, "")
        self.assertTrue(self.drag(2))
        self.assertTrue(self.lines()[0].isSelected())
        self.assertEqual((self.categories()[2], prompts.load(self.page.prompt.folder).category), ("Places (3)", "Places"))
        self.pick(2)
        self.ui.promptsList.setCurrentRow(1)
        self.drag(1)  # out of the category shown: the next card is selected
        self.assertEqual((self.cards(), self.page.prompt.title), (["Cat", "Harbour"], "Harbour"))
        files = QMimeData()  # files from Windows aren't for the categories: the window takes them
        event = QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, files, Qt.MouseButton.LeftButton,
                           Qt.KeyboardModifier.NoModifier)
        self.assertFalse(self.page.eventFilter(view.viewport(), event))

    # ----- subcategories
    def with_subs(self):
        """As three(), with Sea and Town in Places, and Harbour in Sea."""
        self.three()
        self.pick(2)
        for name in ("Town", "Sea"):
            with self.name(name):
                self.click(self.ui.newPromptSubcategoryButton)
        harbour = prompts.load(self.root / "0001")
        harbour.subcategory = "Sea"
        harbour.save()
        self.page.reload()

    def placed(self):
        return {prompt.title: (prompt.category, prompt.subcategory) for prompt in prompts.load_all(self.root)}

    def test_subcategories(self):
        self.assertFalse(self.ui.newPromptSubcategoryButton.isEnabled())  # All is chosen
        self.with_subs()
        self.assertEqual(self.categories(),
                         ["All (3)", "Uncategorized (1)", "Places (2)", "- Sea (1)", "- Town (0)"])
        self.assertEqual(self.cards(), ["Wall", "Harbour"])  # a category shows those in its subcategories too
        self.pick(3)
        self.assertEqual((self.cards(), self.page.view), (["Harbour"], ("Places", "Sea", "")))
        self.click(self.ui.newPromptButton)  # made here, so it goes here
        self.assertEqual((self.page.prompt.category, self.page.prompt.subcategory), ("Places", "Sea"))
        for taken in ("town", "no subcategory"):
            with self.name(taken):
                self.click(self.ui.renamePromptCategoryButton)
            self.assertIn("already exists", self.messages.pop())
        with self.name("Coast"):
            self.click(self.ui.renamePromptCategoryButton)
        self.assertEqual((self.placed()["Harbour"], self.page.view), (("Places", "Coast"), ("Places", "Coast", "")))
        # the same name in another category is another subcategory
        with self.name("Pets"):
            self.click(self.ui.newPromptCategoryButton)
        self.pick(2)
        self.assertEqual(self.categories()[2], "Pets (0)")
        with self.name("Coast"):
            self.click(self.ui.newPromptSubcategoryButton)
        self.assertEqual(self.categories()[2:],
                         ["Pets (0)", "- Coast (0)", "Places (3)", "- Coast (2)", "- Town (0)"])
        # folded stays folded, also when the tree is made again
        self.lines()[4].setExpanded(False)
        self.page.reload()
        self.assertEqual([line.isExpanded() for line in self.lines() if line.childCount()], [True, False])
        # a renamed category keeps its subcategories
        self.pick(4)
        with self.name("Spots"):
            self.click(self.ui.renamePromptCategoryButton)
        self.assertEqual(self.placed()["Harbour"], ("Spots", "Coast"))
        # a deleted subcategory's prompts stay in the category, a deleted category's without any
        self.pick(5)
        self.assertEqual(self.page.view, ("Spots", "Coast", ""))
        self.click(self.ui.deletePromptCategoryButton)
        self.assertIn("kept, in “Spots”", self.questions[-1])
        self.assertEqual((self.placed()["Harbour"], self.page.view), (("Spots", ""), ("Spots", "", "")))
        self.click(self.ui.deletePromptCategoryButton)
        self.assertIn("without a category. Its subcategories are deleted too (1)", self.questions[-1])
        self.assertEqual(set(self.placed().values()), {("", "")})
        self.assertEqual(self.categories(), ["All (4)", "Uncategorized (4)", "Pets (0)", "- Coast (0)"])
        self.assertEqual(self.messages, [])

    def test_move_a_prompt_to_a_subcategory(self):
        self.with_subs()
        self.pick(1)
        self.assertEqual(self.page.prompt.title, "Cat")
        self.assertTrue(self.drag(3))  # onto Sea
        self.assertEqual(self.placed()["Cat"], ("Places", "Sea"))
        self.pick(3)
        self.assertEqual((self.page.prompt.title, self.ui.promptMoveButton.toolTip()),
                         ("Cat", "Category: Places › Sea. Click to move this prompt"))
        self.assertFalse(self.drag(3))  # it is there already
        self.move(("Places", "Sea", ""))  # picked again: nothing changes
        self.assertEqual(self.placed()["Cat"], ("Places", "Sea"))
        self.move(("Places", "Town", ""))
        self.assertEqual((self.placed()["Cat"], self.page.view, self.page.prompt.title),
                         (("Places", "Town"), ("Places", "Town", ""), "Cat"))  # goes along
        self.pick(2)
        self.move(("Places", "Hills", ""))  # a new one
        self.assertEqual((self.placed()["Cat"], self.page.view), (("Places", "Hills"), ("Places", "", "")))
        self.assertTrue(self.drag(2))  # onto the category itself: out of the subcategory
        self.assertEqual(self.placed()["Cat"], ("Places", ""))
        self.move(("Places", "Sea", ""))
        self.page.search_bar.open()
        self.ui.promptsFindEdit.setText("sea")
        self.assertEqual(self.cards(), ["Cat", "Harbour"])
        self.page.search_bar.close()
        self.move(("", "", ""))
        self.assertEqual(self.placed()["Cat"], ("", ""))
        self.assertEqual(self.messages, [])

    def test_the_same_subcategory_in_several_categories(self):
        self.with_subs()
        with self.name("Pets"):
            self.click(self.ui.newPromptCategoryButton)
        self.assertEqual(self.categories()[2:], ["Pets (0)", "Places (2)", "- Sea (1)", "- Town (0)"])
        self.pick(2)
        with self.name("Sea", ("Places",)):  # Places has it already, and keeps what is in it
            self.click(self.ui.newPromptSubcategoryButton)
        with self.name("Night", ("Places",)):
            self.pick(2)
            self.click(self.ui.newPromptSubcategoryButton)
        self.assertEqual(self.categories()[2:], ["Pets (0)", "- Night (0)", "- Sea (0)",
                                                 "Places (2)", "- Night (0)", "- Sea (1)", "- Town (0)"])
        self.assertIn("“Night” is now in 2 places", self.ui.promptsStatusLabel.text())
        self.assertEqual((self.placed()["Harbour"], self.messages), (("Places", "Sea"), []))
        # undo, one at a time: Night in both, then Sea in Pets only, as Places had it before
        self.assertFalse(self.ui.promptUndoButton.isHidden())
        self.pick(3)
        self.assertEqual(self.page.view, ("Pets", "Night", ""))
        self.click(self.ui.promptUndoButton)
        self.assertEqual(self.page.view, ("Pets", "", ""))  # it was shown: now the one above it
        self.assertEqual(self.categories()[2:], ["Pets (0)", "- Sea (0)", "Places (2)", "- Sea (1)", "- Town (0)"])
        self.assertIn("Took “Night” away again", self.ui.promptsStatusLabel.text())
        self.click(self.ui.promptUndoButton)
        self.assertEqual(self.categories()[2:], ["Pets (0)", "Places (2)", "- Sea (1)", "- Town (0)"])

    def test_undo_keeps_a_subcategory_in_use(self):
        self.with_subs()  # Places, Town and Sea were made here, and Harbour is in Sea
        self.page.undo_delete()
        self.assertIn("“Sea” is kept in 1 place", self.ui.promptsStatusLabel.text())
        self.assertEqual(self.placed()["Harbour"], ("Places", "Sea"))
        self.page.undo_delete()  # Town
        self.page.undo_delete()  # Places
        self.assertEqual(self.categories()[2:], ["Places (2)", "- Sea (1)"])
        self.page.undo_delete()  # nothing left
        with self.name("Pets"):
            self.click(self.ui.newPromptCategoryButton)
        with patch.object(self.page, "category_root", lambda: self.root / "other"):
            self.page.undo_delete()  # made in another folder: left alone
        self.page.reload()
        self.assertIn("Pets (0)", self.categories())
        self.assertEqual(self.messages, [])

    def test_three_levels(self):
        self.with_subs()
        ui, tree = self.ui, self.ui.promptCategoriesTree
        self.pick(3)  # Sea
        with self.name("Waves"):
            self.click(ui.newPromptSubcategoryButton)
        self.assertEqual([line.text(0) for line in self.lines()[2:]], ["Places (2)", "Sea (1)", "Waves (0)", "Town (0)"])
        self.assertEqual(self.lines()[4].parent().text(0), "Sea (1)")
        self.pick(4)
        self.assertEqual((self.page.view, ui.newPromptSubcategoryButton.isEnabled()), (("Places", "Sea", "Waves"), False))
        self.click(ui.newPromptButton)  # made here, so it goes here
        self.assertEqual(prompts.load(self.page.prompt.folder).place, ("Places", "Sea", "Waves"))
        self.assertIn("Places › Sea › Waves", ui.promptMoveButton.toolTip())
        self.assertEqual(json.loads((self.root / "categories.json").read_text("utf-8"))["subsubcategories"],
                         {"Places": {"Sea": ["Waves"]}})
        self.pick(3)
        self.assertEqual(len(self.cards()), 2)  # a subcategory shows those inside it too
        # moved on the third level
        ui.promptsList.setCurrentRow(self.cards().index("Harbour"))
        self.move(("Places", "Sea", "Waves"))
        self.assertEqual(prompts.load(self.root / "0001").place, ("Places", "Sea", "Waves"))
        self.move(("Places", "Sea", "Beach"))
        self.assertEqual(prompts.load(self.root / "0001").place, ("Places", "Sea", "Beach"))
        # renaming the one above keeps it, and a fold is kept
        self.pick(3)
        with self.name("Ocean"):
            self.click(ui.renamePromptCategoryButton)
        self.assertEqual((prompts.load(self.root / "0001").place, self.page.view), (("Places", "Ocean", "Beach"), ("Places", "Ocean", "")))
        self.lines()[3].setExpanded(False)
        self.page.reload()
        self.assertFalse(self.lines()[3].isExpanded())
        # a card held over the folded one opens it, and it can be let go on a line inside
        self.pick(0)
        tree.setMinimumHeight(300)  # as in the real window; in a very low one it would scroll instead
        QTest.qWait(20)
        ui.promptsList.setCurrentRow(self.cards().index("Cat"))
        self.assertTrue(self.drag(3, QEvent.Type.DragMove))
        end = time.time() + 5
        while not self.lines()[3].isExpanded() and time.time() < end:
            QTest.qWait(20)
        self.assertTrue(self.lines()[3].isExpanded())
        self.assertEqual(self.lines()[4].text(0), "Beach (1)")
        self.assertTrue(self.drag(4))
        self.assertFalse(self.page.tree_hold.timer.isActive())
        self.assertEqual(self.page.prompt.place, ("Places", "Ocean", "Beach"))
        self.assertFalse(self.drag(4))  # it is there already
        self.assertTrue(self.drag(3))  # one level up
        self.assertEqual(self.page.prompt.place, ("Places", "Ocean", ""))
        # deleted: one level up
        self.pick(4)
        self.click(ui.deletePromptCategoryButton)
        self.assertIn("Delete the sub-subcategory “Beach”", self.questions[-1])
        self.assertIn("kept, in “Ocean”", self.questions[-1])
        self.assertEqual((prompts.load(self.root / "0001").place, self.page.view), (("Places", "Ocean", ""), ("Places", "Ocean", "")))
        self.click(ui.deletePromptCategoryButton)
        self.assertIn("Its sub-subcategories are deleted too (1)", self.questions[-1])
        self.assertNotIn("subsubcategories", json.loads((self.root / "categories.json").read_text("utf-8")))
        self.assertEqual({prompt.place for prompt in prompts.load_all(self.root)}, {("Places", "", "")})
        self.assertEqual(self.messages, [])
        # + Prompt makes the names that are new
        self.category = "Pets", "Dogs", "Small"
        self.page.new_from_files([self.with_prompts("a.png", "a dog", "")])
        self.assertEqual(self.page.prompt.place, self.category)
        saved = self.page.save()
        self.page.last_place = "", "", ""
        self.page.restore(saved)
        self.assertEqual(self.page.last_place, self.category)
        # an older Kexvyn renamed the subcategory: the old name doesn't come back
        listed = self.root / "categories.json"
        data = json.loads(listed.read_text("utf-8")) | {"subcategories": {"Pets": ["Hounds"]}}
        listed.write_text(json.dumps(data), encoding="utf-8")
        self.page.prompt.place = "Pets", "Hounds", ""
        self.page.prompt.save()
        self.page.reload()
        self.assertEqual(self.page.categories["Pets"], {"Hounds": {}})
        for strange in ("x", ["x"], {"Pets": 5}, {"Pets": {"Hounds": 5}}, {"Pets": {"Hounds": [7]}}):
            listed.write_text(json.dumps(data | {"subsubcategories": strange}), encoding="utf-8")
            self.page.reload()
            self.assertEqual(self.page.categories["Pets"], {"Hounds": {}})

    def test_prompts_from_before_there_were_subcategories(self):
        """They are shown as they were, and only looking writes nothing."""
        folder = self.root / "0001"
        folder.mkdir(parents=True)
        (folder / "prompt.json").write_text(json.dumps({"title": "Old", "positive": "a", "negative": "b",
                                                        "category": "Places", "files": []}), encoding="utf-8")
        (self.root / "categories.json").write_text('{"categories": ["Empty", "Places"]}', encoding="utf-8")
        before = {path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()}
        self.page.set_root(self.root)
        self.page.shown()
        self.assertEqual(self.categories(), ["All (1)", "Uncategorized (0)", "Empty (0)", "Places (1)"])
        self.assertEqual({path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()}, before)
        for strange in ({"Places": 5}, {"Places": [7, "Sea", "sea"]}, ["x"], None):
            (self.root / "categories.json").write_text(
                json.dumps({"categories": ["Places"], "subcategories": strange}), encoding="utf-8")
            self.page.shown()
            self.assertEqual(self.categories()[2], "Places (1)")
            self.assertEqual(self.categories()[3:], ["- Sea (0)"] if isinstance(strange, dict) and strange["Places"] != 5 else [])

    def test_show_images_videos_or_all_files(self):
        self.page.shown()
        for title, files in (("None", []), ("Picture", ["a.png"]), ("Clip", ["b.mp4"]), ("Both", ["c.png", "d.mp4"])):
            prompt = prompts.new_prompt(self.root)
            prompt.title, prompt.files = title, files
            prompt.save()
        self.page.reload()
        images, videos, every = self.ui.promptImagesCheck, self.ui.promptVideosCheck, self.ui.promptAllFilesCheck
        ticks = lambda: (images.isChecked(), videos.isChecked(), every.isChecked())
        self.assertEqual((ticks(), len(self.cards())), ((False, False, True), 4))
        images.click()
        self.assertEqual((ticks(), set(self.cards())), ((True, False, False), {"Picture", "Both"}))
        self.assertEqual(self.ui.promptCategoriesTree.topLevelItem(0).text(0), "All (2)")
        videos.click()
        self.assertEqual((ticks(), set(self.cards())), ((True, True, False), {"Picture", "Clip", "Both"}))
        images.click()
        self.assertEqual(set(self.cards()), {"Clip", "Both"})
        again = prompts_page.PromptsPage(self.parent)  # remembered
        again.restore(self.page.save())
        self.assertEqual((again.ui.promptVideosCheck.isChecked(), again.ui.promptAllFilesCheck.isChecked()), (True, False))
        videos.click()  # none left: All files again
        self.assertEqual((ticks(), len(self.cards())), ((False, False, True), 4))
        every.click()  # it can't be unticked by itself
        self.assertEqual(ticks(), (False, False, True))
        images.click()
        self.page.new()  # a new prompt has no files, and must be seen
        self.assertEqual((ticks(), len(self.cards())), ((False, False, True), 5))

    def test_sort_sizes_and_spacing(self):
        self.page.shown()
        for at, (title, size) in enumerate((("b", 300), ("C", 100), ("a", 200))):
            prompt = prompts.new_prompt(self.root)
            (prompt.folder / "x.png").write_bytes(b"0" * size)
            prompt.title, prompt.files = title, ["x.png"]
            prompt.save()
            data = json.loads((prompt.folder / "prompt.json").read_text(encoding="utf-8"))
            (prompt.folder / "prompt.json").write_text(json.dumps(data | {"changed": 1000 + at}), encoding="utf-8")
        self.page.reload()
        combo = self.ui.promptsSortCombo
        for key, order in (("newest", "aCb"), ("oldest", "bCa"), ("name", "abC"), ("name_back", "Cba"), ("largest", "baC"),
                           ("smallest", "Cab")):
            combo.setCurrentIndex(combo.findData(key))
            combo.activated.emit(combo.currentIndex())
            self.assertEqual("".join(self.cards()), order, key)
        self.assertEqual(self.page.row.count_text, "3 prompts")
        view = self.ui.promptsList
        self.assertTrue(self.ui.promptsMediumButton.isChecked())
        self.click(self.ui.promptsLargeButton)
        self.assertEqual((view.iconSize().height(), self.ui.promptsSizeSlider.value()), (240, 240))
        self.assertEqual([button.isChecked() for button in self.page.row.buttons], [False, False, True])
        self.ui.promptsSpacingSlider.setValue(20)
        self.assertEqual(view.spacing(), 20)
        again = prompts_page.PromptsPage(self.parent)  # remembered, but the order starts at Newest
        again.restore(self.page.save())
        self.assertEqual((again.ui.promptsSizeSlider.value(), again.ui.promptsList.spacing(),
                          again.ui.promptsSortCombo.currentData()), (240, 20, "newest"))
        again.restore({"prompts_size": 9999, "prompts_spacing": "x"})  # a damaged settings file
        self.assertEqual((again.ui.promptsSizeSlider.value(), again.ui.promptsList.spacing()), (300, 20))

    def test_search(self):
        self.three()
        search = self.ui.promptsFindEdit
        self.page.search_bar.open()
        self.pick(2)
        search.setText("NO cat")  # the negative prompt too, in every category
        self.assertEqual((self.cards(), self.categories()), (["Cat"], ["All (1)", "Uncategorized (1)", "Places (0)"]))
        search.clear()  # what was found stays open
        self.assertEqual((self.page.prompt.title, self.page.view), ("Cat", None))
        self.pick(2)
        search.setText("places wall")
        search.clear()
        self.assertEqual((self.page.prompt.title, self.page.view), ("Wall", ("Places", "", "")))  # back where it was
        search.setText("nothing like it")
        self.assertEqual((self.cards(), self.ui.promptsEmptyLabel.text()), ([], "No prompts found"))
        search.setText("wall")
        self.fill("Other", "x", "y")  # no longer found, but still being written
        self.page.add_files([str(self.picture())])
        self.assertEqual((self.page.prompt.title, self.page.prompt.files), ("Other", ["idea å.png"]))
        self.click(self.ui.newPromptButton)
        self.assertEqual((self.ui.promptsFindBar.isHidden(), self.page.prompt.category), (True, "Places"))
        self.click(self.ui.promptDeleteButton)
        self.pick(1)
        self.click(self.ui.promptUndoButton)  # put back in another category than the one shown: All
        self.assertEqual((self.page.view, self.page.prompt.category), (None, "Places"))

    def test_search_this_prompt_and_on_to_the_next(self):
        self.three()
        ui, page = self.ui, self.page
        page.search_bar.open()
        self.assertTrue(ui.promptsFindAllButton.isChecked())
        self.pick(0)
        self.fill(page.prompt.title, "sun and sea", "no sun")
        title, cards = page.prompt.title, self.cards()
        # This prompt: the list stays, and the matches in the open one are stepped through
        self.click(ui.promptsFindThisButton)
        ui.promptsFindEdit.setText("sun")
        self.assertEqual((self.cards(), ui.promptsFindCount.text()), (cards, "Match 1 of 2"))
        self.click(ui.promptsFindNextButton)
        self.assertEqual((page.prompt.title, ui.promptsFindCount.text()), (title, "Match 2 of 2"))
        ui.promptsFindEdit.setText(title)  # only in the title
        self.assertEqual(ui.promptsFindCount.text(), "Found outside the prompts")
        # All categories: after the last match, Next goes on to the next prompt
        self.click(ui.promptsFindAllButton)
        ui.promptsFindEdit.setText("a")
        self.assertGreater(len(self.cards()), 1)
        first = page.prompt.folder
        for _ in range(len(page.finder.matches) or 1):
            self.click(ui.promptsFindNextButton)
        self.assertNotEqual(page.prompt.folder, first)


if __name__ == "__main__":
    unittest.main()
