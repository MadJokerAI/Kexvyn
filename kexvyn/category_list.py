"""Categories with subcategories, for a page of cards (Prompts and Projects).

The top part keeps them on the disk: each item knows its own category and subcategory, and categories.json in the
items' folder keeps the names, so a category without items is remembered too.

CategoryList is the page's side: the tree on the left with its counts, the buttons under it, the search looking in
every category, and dragging a card onto a category. A page uses it by naming it before QObject:

    class PromptsPage(CategoryList, QObject):
        NOUN, TITLE, CARDS = "prompt", "Prompts", "promptsList"

calling set_up_categories() when it is made, and having
    category_root()      the items' folder
    ask_where()          True when there is a folder, asking for one first
    save_now()           save what was typed
    listed()             every item; each has category, subcategory, folder, name(), matches(words) and save()
    shown_item()         the one shown, or None
    reread_items()       read the items and the categories from the disk again
    fill()               show the cards again, and the tree with fill_categories()
    say(text)            the line that says what happened
    name_of(item)        what it is called
"""
import json
from pathlib import Path

from PySide6.QtCore import QEvent, QItemSelectionModel, Qt, QTimer
from PySide6.QtWidgets import QInputDialog, QMessageBox, QTreeWidgetItem

from . import notes
from .gallery import NO_CATEGORY, free_path, same
from .widgets import over

CATEGORIES_FILE = "categories.json"
NO_SUBCATEGORY = "No subcategory"
PLACE_ROLE = Qt.ItemDataRole.UserRole  # in the tree: (category, subcategory), see CategoryList.view
CARD_DRAG = "application/x-qabstractitemmodeldatalist"  # what Qt calls a dragged list item


# ----- on the disk. An item without a category has "" there.
def known(names, name):
    """This name in the spelling it has in names, or "" when it isn't there."""
    return next((other for other in names if same(other, name)), "")


def categories(root, found):
    """{category: [its subcategories]}, all A to Z: those in categories.json and those the items (found) have.
    Never writes."""
    data = notes.read(Path(root) / CATEGORIES_FILE) or {}
    listed, inside = data.get("categories"), data.get("subcategories")
    names = {}

    def add(category, sub=""):
        category, sub = (text.strip() if isinstance(text, str) else "" for text in (category, sub))
        if category:
            subs = names.setdefault(known(names, category) or category, [])
            if sub and not known(subs, sub):
                subs.append(sub)
    for name in listed if isinstance(listed, list) else ():
        add(name)
    for name, subs in inside.items() if isinstance(inside, dict) else ():
        for sub in subs if isinstance(subs, list) else ():
            add(name, sub)
    for item in found:
        add(item.category, item.subcategory)
    return {name: sorted(names[name], key=str.casefold) for name in sorted(names, key=str.casefold)}


def save_categories(root, names):
    """Written to a new file first and then swapped in. A damaged list is kept, never written over."""
    target = Path(root) / CATEGORIES_FILE
    data = notes.read(target)
    temporary = target.with_name(CATEGORIES_FILE + ".new")
    new = {"categories": list(names), "subcategories": {name: subs for name, subs in names.items() if subs}}
    temporary.write_text(json.dumps((data or {}) | new, ensure_ascii=False, indent=1), encoding="utf-8")
    if data is None and target.exists():
        target.replace(free_path(root, "categories-damaged.json"))
    temporary.replace(target)


def check_free(name, taken):
    if known(taken, name):
        raise ValueError(f"“{name}” already exists.")


def add_category(root, found, name, parent=""):
    """A new category, or with a parent a new subcategory in it."""
    names = categories(root, found)
    check_free(name, [NO_SUBCATEGORY, *names[parent]] if parent else [NO_CATEGORY, *names])
    if parent:
        names[parent].append(name)
    else:
        names[name] = []
    save_categories(root, names)


def rename_category(root, found, category, sub, new):
    """Rename a category, or with sub that subcategory of it, in the list and in its items. With new as "", it is
    deleted and its items stay: those of a subcategory in the category, those of a category without any."""
    names = categories(root, found)
    if sub:
        names[category] = [name for name in names[category] if not same(name, sub)]
        check_free(new, [NO_SUBCATEGORY, *names[category]])
        names[category] += [new] if new else []
    else:
        subs = names.pop(category)
        check_free(new, [NO_CATEGORY, *names])
        if new:
            names[new] = subs
    for item in found:  # first, so the old name is still listed if the disk stops us halfway
        if same(item.category, category) and (not sub or same(item.subcategory, sub)):
            if sub:
                item.subcategory = new
            else:
                item.category, item.subcategory = new, item.subcategory if new else ""
            item.save()
    save_categories(root, names)


# ----- on the page
class CategoryList:
    def set_up_categories(self, tree, new_button, sub_button, rename_button, delete_button):
        self.categories = {}  # {category: [its subcategories]}, A to Z
        # What is shown: None for All, or (category, subcategory). ("", "") is Uncategorized; (category, "") is all in it
        self.view = None
        self.words = ""  # what is searched for
        self.view_before = None  # the one to go back to when the search ends
        self.tree = tree
        self.category_buttons = new_button, sub_button, rename_button, delete_button
        tree.viewport().setAcceptDrops(True)
        tree.viewport().installEventFilter(self)  # the page's eventFilter() hands it on to card_over_tree()
        tree.currentItemChanged.connect(lambda *_: self.pick_category())
        new_button.clicked.connect(lambda: self.new_category())
        sub_button.clicked.connect(lambda: self.view and self.view[0] and self.new_category(self.view[0]))
        rename_button.clicked.connect(self.rename_category)
        delete_button.clicked.connect(self.delete_category)

    def categories_locked(self):
        """True while nothing may be changed in the items' folder."""
        return False

    def counted(self, _item):
        """Whether the tree counts this item. A page that filters its cards in another way too says so here."""
        return True

    def in_view(self, item):
        if self.view is None:
            return True
        category, sub = self.view
        return same(item.category, category) and (not sub or same(item.subcategory, sub))

    def there_now(self, place):
        """This (category, subcategory) as it is spelled now. One that is gone by now becomes ""."""
        category = known(self.categories, place[0])
        return category, known(self.categories.get(category, []), place[1])

    def fill_categories(self):
        """The tree, with how many items each line has."""
        tree = self.tree
        found = [item for item in self.listed() if item.matches(self.words) and self.counted(item)]
        if self.view and self.view[0]:  # it may be renamed or gone
            self.view = self.there_now(self.view)
            if not self.view[0]:
                self.view = None
        tops = [tree.topLevelItem(row) for row in range(tree.topLevelItemCount())]
        folded = [self.place_of(top)[0] for top in tops if top.childCount() and not top.isExpanded()]
        tree.blockSignals(True)
        tree.clear()

        def line(parent, name, place, count):
            row = QTreeWidgetItem(parent, [f"{name} ({count})"])
            row.setData(0, PLACE_ROLE, place)
            row.setToolTip(0, row.text(0))  # a long name is cut, and its number with it
            if place == self.view:
                tree.setCurrentItem(row)
            return row
        line(tree, "All", None, len(found))
        for category in ("", *self.categories):
            inside = [item for item in found if same(item.category, category)]
            top = line(tree, category or NO_CATEGORY, (category, ""), len(inside))
            for sub in self.categories.get(category, []):
                line(top, sub, (category, sub), sum(same(item.subcategory, sub) for item in inside))
            top.setExpanded(category not in folded or bool(self.view and self.view[1] and self.view[0] == category))
        tree.blockSignals(False)
        self.enable_category_buttons()

    def enable_category_buttons(self):
        free = not self.categories_locked()
        new_button, *others = self.category_buttons
        new_button.setEnabled(free)
        for button in others:
            button.setEnabled(free and bool(self.view and self.view[0]))

    @staticmethod
    def place_of(row):
        """The (category, subcategory) of a line in the tree, None for All."""
        place = row.data(0, PLACE_ROLE)
        return place and tuple(place)

    def pick_category(self):
        row = self.tree.currentItem()
        if row is not None:
            self.view = self.view_before = self.place_of(row)
            # not while the tree is still handling the click: fill() makes its lines again
            QTimer.singleShot(0, self.tree, self.fill)

    def search(self, text):
        """Only the items with these words. A search looks in every category; afterwards the one before is back."""
        words = text.strip()
        if words and not self.words:
            self.view_before, self.view = self.view, None
        elif self.words and not words:
            self.view = self.view_before
            if self.shown_item() and not self.in_view(self.shown_item()):
                self.view = None  # the one that was found stays open
        self.words = words
        self.fill()

    def ask_name(self, title, text=""):
        name, accepted = QInputDialog.getText(self.ui, title, "Name", text=text)
        return name.strip() if accepted else ""

    def change_categories(self, change, *args):
        """Run one of the changes above and read everything again. False, and said why, when it fails."""
        self.save_now()
        try:
            Path(self.category_root()).mkdir(parents=True, exist_ok=True)  # chosen, but nothing saved in it yet
            change(self.category_root(), self.listed(), *args)
            return True
        except (OSError, ValueError) as exc:
            QMessageBox.warning(over(self.ui), self.TITLE, str(exc))
            return False
        finally:
            self.reread_items()  # also after a failure: show what is on the disk

    def new_category(self, parent=""):
        """A new category, or with a parent a new subcategory in it. Returns its name, or "" when none was made."""
        name = self.ask_name(f"New subcategory in {parent}" if parent else "New category") if self.ask_where() else ""
        if not name or not self.change_categories(add_category, name, parent):
            name = ""
        self.fill()
        return name

    def rename_category(self):
        category, sub = self.view or ("", "")
        old = sub or category
        name = self.ask_name("Rename subcategory" if sub else "Rename category", old) if old else ""
        if name and name != old:
            if self.change_categories(rename_category, category, sub, name):
                self.view = self.view_before = (category, name) if sub else (name, "")
            self.fill()

    def delete_category(self):
        category, sub = self.view or ("", "")
        if not category:
            return
        kind, rest = ("subcategory", f"in “{category}”") if sub else ("category", "without a category")
        if not sub and self.categories[category]:
            rest += f". Its subcategories are deleted too ({len(self.categories[category])})"
        if QMessageBox.question(self.ui, f"Delete {kind}", f"Delete the {kind} “{sub or category}”?\n\n"
                                f"Its {self.NOUN}s are kept, {rest}.") == QMessageBox.StandardButton.Yes:
            if self.change_categories(rename_category, category, sub, ""):
                self.view = self.view_before = (category, "") if sub else None
            self.fill()

    def move_item(self, place, follow=False):
        """Put the shown item in this (category, subcategory). follow: show that one when it leaves the one shown, so
        the item stays open."""
        item, cards = self.shown_item(), getattr(self.ui, self.CARDS)
        row = cards.currentRow()
        self.save_now()
        before = item.category, item.subcategory
        item.category, item.subcategory = place
        try:
            item.save()
        except OSError as exc:
            item.category, item.subcategory = before
            QMessageBox.warning(self.ui, self.TITLE, f"The {self.NOUN} could not be saved:\n{item.folder}\n\n{exc}")
        else:
            where = " › ".join(name[:30] for name in place if name) or NO_CATEGORY
            self.say(f"Moved “{self.name_of(item)[:30]}” to {where}")
            if follow and not self.in_view(item):
                self.view = place
        self.fill()
        if self.shown_item() is not item:  # it left this category: the next one is selected, to go on with
            cards.setCurrentRow(min(row, cards.count() - 1))

    def card_over_tree(self, event):
        """A card dragged over the categories: the one under the mouse is marked, and takes it when it is let go."""
        kind = event.type()
        if kind == QEvent.Type.DragLeave:
            self.mark_category(None)
            return False
        # the type first: other events still come while the window is being closed, when there are no cards left
        if (kind not in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop)
                or not event.mimeData().hasFormat(CARD_DRAG)):
            return False
        item = self.shown_item()
        if item is None:
            return False
        row = self.tree.itemAt(event.position().toPoint())
        place = self.place_of(row) if row else None  # All isn't a category
        useful = (place is not None and not self.categories_locked()
                  and not (same(place[0], item.category) and same(place[1], item.subcategory)))
        self.mark_category(row if useful and kind != QEvent.Type.Drop else None)
        event.setDropAction(Qt.DropAction.CopyAction)  # or the list of cards would remove the card itself
        event.setAccepted(useful or kind == QEvent.Type.DragEnter)  # refused on entering, the rest wouldn't come
        if useful and kind == QEvent.Type.Drop:
            QTimer.singleShot(0, self.tree, lambda: self.move_item(place))  # when the dragging is over
        return True

    def mark_category(self, row):
        """Colour this category as the selected one, or with None the one really shown. The cards don't change: they
        follow the tree's current line, not its colour."""
        tree = self.tree
        tree.selectionModel().select(tree.indexFromItem(row or tree.currentItem()),
                                     QItemSelectionModel.SelectionFlag.ClearAndSelect)
