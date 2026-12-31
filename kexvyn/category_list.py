"""Three levels of categories, for a page of cards (Projects, Storyboard, Prompts and Audio).

A place is (category, subcategory, sub-subcategory), with "" from some level on for "not in one". The names are kept as
dictionaries inside each other: {category: {subcategory: {sub-subcategory: {}}}}.

The top part keeps them on the disk: each item knows its own place, and categories.json in the
items' folder keeps the names, so a category without items is remembered too.

CategoryList is the page's side: the tree on the left with its counts, the buttons under it, the search looking in
every category, and dragging a card onto a category. A page uses it by naming it before QObject:

    class PromptsPage(CategoryList, QObject):
        NOUN, TITLE, CARDS = "prompt", "Prompts", "promptsList"

calling set_up_categories() when it is made, and having
    category_root()      the items' folder
    ask_where()          True when there is a folder, asking for one first
    save_now()           save what was typed
    listed()             every item; each has place, folder, name(), matches(words) and save()
    shown_item()         the one shown, or None
    show_menu(menu)      open a right-click menu, for a page with move_menu() in one
    reread_items()       read the items and the categories from the disk again
    fill()               show the cards again, and the tree with fill_categories()
    say(text)            the line that says what happened
    name_of(item)        what it is called
    deleted              what Undo can put back: a list the page and new_category() add to. The page's undo_delete() lets
                         undo_category() try first
"""
import json
from collections import namedtuple
from pathlib import Path

from PySide6.QtCore import QEvent, QItemSelectionModel, Qt, QTimer
from PySide6.QtWidgets import QInputDialog, QMessageBox, QTreeWidgetItem

from . import dividers, menus, notes, subcategory_window
from .gallery import NO_CATEGORY, free_path, same
from .drag_label import CardDrag
from .widgets import TreeHold, over

CATEGORIES_FILE = "categories.json"
NO_SUBCATEGORY = "No subcategory"
NO_SUBSUBCATEGORY = "No sub-subcategory"
NONE = NO_CATEGORY, NO_SUBCATEGORY, NO_SUBSUBCATEGORY  # what "" is called on each level
KINDS = "category", "subcategory", "sub-subcategory"
PLACE_ROLE = Qt.ItemDataRole.UserRole  # in the tree: the place, see CategoryList.view
Made = namedtuple("Made", "root name places")  # in the page's list for Undo: a name that new_category() made, and where
CARD_DRAG = "application/x-qabstractitemmodeldatalist"  # what Qt calls a dragged list item


# ----- on the disk. An item without a category has "" there.
def known(names, name):
    """This name in the spelling it has in names, or "" when it isn't there."""
    return next((other for other in names if same(other, name)), "")


def inside(names, *above):
    """The names inside this category, or inside this subcategory of it. Without any, the categories themselves."""
    for name in above:
        names = names.get(known(names, name), {})
    return names


def full(*names):
    """These names as a place, with "" for the levels below."""
    return (*names, "", "", "")[:3]


def in_place(item, place):
    """True when the item is in this category, or anywhere inside it."""
    depth = sum(map(bool, place))
    return all(same(own, wanted) for own, wanted in zip(item.place[:depth], place))


def categories(root, found):
    """The names, all A to Z: those in categories.json and those the items (found) have. Never writes."""
    data = notes.read(Path(root) / CATEGORIES_FILE) or {}
    names = {}

    def add(*place):
        level = names
        for name in place:
            name = name.strip() if isinstance(name, str) else ""
            if not name:
                return
            level = level.setdefault(known(level, name) or name, {})

    def pairs(value):
        """(name, what it has) of a dictionary in the file. Nothing when it is something else."""
        return value.items() if isinstance(value, dict) else ()

    def listed(value):
        return value if isinstance(value, list) else ()
    for name in listed(data.get("categories")):
        add(name)
    for name, subs in pairs(data.get("subcategories")):
        for sub in listed(subs):
            add(name, sub)
    for item in found:
        add(*item.place)
    for name, subs in pairs(data.get("subsubcategories")):
        for sub, thirds in pairs(subs):
            # only in a subcategory that is there: an older Kexvyn may have renamed or deleted it
            for third in listed(thirds) if known(inside(names, name), sub) else ():
                add(name, sub, third)
    return in_order(names)


def in_order(names):
    return {name: in_order(names[name]) for name in sorted(names, key=str.casefold)}


def save_categories(root, names):
    """Written to a new file first and then swapped in. A damaged list is kept, never written over."""
    target = Path(root) / CATEGORIES_FILE
    data = notes.read(target)
    temporary = target.with_name(CATEGORIES_FILE + ".new")
    new = {name: value for name, value in (data or {}).items() if name != "subsubcategories"}
    new |= {"categories": list(names), "subcategories": {name: list(subs) for name, subs in names.items() if subs}}
    thirds = {name: {sub: list(deeper) for sub, deeper in subs.items() if deeper} for name, subs in names.items()}
    if any(thirds.values()):  # only written when there are some
        new["subsubcategories"] = {name: subs for name, subs in thirds.items() if subs}
    temporary.write_text(json.dumps(new, ensure_ascii=False, indent=1), encoding="utf-8")
    if data is None and target.exists():
        target.replace(free_path(root, "categories-damaged.json"))
    temporary.replace(target)


def check_free(name, taken):
    if known(taken, name):
        raise ValueError(f"“{name}” already exists.")


def add_category(root, found, name, *above):
    """A new category, or a new one inside this category, or inside this subcategory of it."""
    add_in_places(root, found, name, [above])


def add_in_places(root, found, name, places):
    """The same new name in each of these places, all on one level, such as [("Anna",), ("Eva",)]. A place that has the name
    already is left as it is; when all have it, it is an error. Gives back the places that got it."""
    names = categories(root, found)
    check_free(name, [NONE[len(places[0])]])
    free = [above for above in places if not known(inside(names, *above), name)]
    if not free:
        raise ValueError(f"“{name}” already exists.")
    for above in free:
        inside(names, *above)[name] = {}
    save_categories(root, names)
    return free


def take_back(root, found, name, places):
    """Undo add_in_places(): the name goes away again, but not where something is in it by now. Gives back the places
    that are gone, and how many are kept."""
    names, gone, kept = categories(root, found), [], 0
    for above in places:
        level = inside(names, *above)
        own = known(level, name)
        if own and (level[own] or any(in_place(item, full(*above, own)) for item in found)):
            kept += 1
        elif own:
            del level[own]
            gone.append(full(*above, own))
    if gone:
        save_categories(root, names)
    return gone, kept


def rename_category(root, found, place, new):
    """Rename the category, subcategory or sub-subcategory at this place, in the list and in its items; what is inside it
    goes along. With new as "", it is deleted and its items stay, one level up: those of a category without any."""
    names = categories(root, found)
    *above, old = filter(None, place)
    depth, level = len(above), inside(names, *above)
    content = level.pop(known(level, old))
    check_free(new, [NONE[depth], *level])
    if new:
        level[new] = content
    for item in found:  # first, so the old name is still listed if the disk stops us halfway
        if in_place(item, place):
            item.place = (*item.place[:depth], new, *item.place[depth + 1:]) if new else full(*item.place[:depth])
            item.save()
    save_categories(root, names)


# ----- on the page
class CategoryList:
    def set_up_categories(self, tree, new_button, sub_button, rename_button, delete_button):
        self.categories = {}  # the names, see categories() above
        # What is shown: None for All, or a place, with all that is inside it. ("", "", "") is Uncategorized
        self.view = None
        self.words = ""  # what is searched for
        self.view_before = None  # the one to go back to when the search ends
        self.tree = tree
        self.set_up_dividers()
        self.card_drag = CardDrag(getattr(self.ui, self.CARDS), self.dragged_name)  # a card onto a category
        self.category_buttons = new_button, sub_button, rename_button, delete_button
        self.tree_hold = TreeHold(tree, lambda row: self.mark_category(row if self.takes_card(row) else None))
        tree.viewport().setAcceptDrops(True)
        tree.viewport().installEventFilter(self)  # the page's eventFilter() hands it on to card_over_tree()
        tree.currentItemChanged.connect(lambda *_: self.pick_category())
        new_button.clicked.connect(lambda: self.new_category())
        sub_button.clicked.connect(lambda: self.view and self.view[0] and self.new_category(*filter(None, self.view[:2])))
        rename_button.clicked.connect(self.rename_category)
        delete_button.clicked.connect(self.delete_category)

    def set_up_dividers(self):
        """The named dividers between subcategories, among the cards."""
        self.dividers = dividers.Dividers(self)  # app.py puts the one of all pages here
        cards = getattr(self.ui, self.CARDS)
        cards.setItemDelegate(dividers.DividerDelegate(cards, lambda: self.dividers.look))

    def divided(self, items):
        """The items to show in groups, see Dividers.groups()."""
        return self.dividers.groups(items, self.view, lambda item: item.place)

    def categories_locked(self):
        """True while nothing may be changed in the items' folder."""
        return False

    def counted(self, _item):
        """Whether the tree counts this item. A page that filters its cards in another way too says so here."""
        return True

    def in_view(self, item):
        return self.view is None or in_place(item, self.view) and bool(self.view[0]) == bool(item.place[0])

    def there_now(self, place):
        """This place as it is spelled now. From the first name on that is gone by now, it becomes ""."""
        found, level = [], self.categories
        for name in place:
            found.append(known(level, name) if name else "")
            level = level.get(found[-1], {})
        return tuple(found)

    def fill_categories(self):
        """The tree, with how many items each line has."""
        tree = self.tree
        found = [item for item in self.listed() if item.matches(self.words) and self.counted(item)]
        if self.view and self.view[0]:  # it may be renamed or gone
            self.view = self.there_now(self.view)
            if not self.view[0]:
                self.view = None
        tops = [tree.topLevelItem(row) for row in range(tree.topLevelItemCount())]
        lines = tops + [top.child(row) for top in tops for row in range(top.childCount())]
        folded = [self.place_of(line) for line in lines if line.childCount() and not line.isExpanded()]
        tree.blockSignals(True)
        tree.clear()

        def line(parent, name, place, count):
            row = QTreeWidgetItem(parent, [f"{name} ({count})"])
            row.setData(0, PLACE_ROLE, place)
            row.setToolTip(0, row.text(0))  # a long name is cut, and its number with it
            if place == self.view:
                tree.setCurrentItem(row)
            return row

        def add_lines(parent, names, above, items):
            """A line for each of the names, with the lines inside it below it."""
            for name, deeper in names.items():
                place, depth = full(*above, name), len(above)
                own = [item for item in items if same(item.place[depth], name)]
                row = line(parent, name, place, len(own))
                add_lines(row, deeper, (*above, name), own)
                shown_inside = self.view and self.view != place and self.view[:depth + 1] == (*above, name)
                row.setExpanded(place not in folded or bool(shown_inside))
        line(tree, "All", None, len(found))
        line(tree, NO_CATEGORY, full(), sum(not item.place[0] for item in found))
        add_lines(tree, self.categories, (), found)
        tree.blockSignals(False)
        self.enable_category_buttons()

    def enable_category_buttons(self):
        free = not self.categories_locked()
        new_button, *others = self.category_buttons
        new_button.setEnabled(free)
        for button in others:
            button.setEnabled(free and bool(self.view and self.view[0]))
        if self.view and self.view[2]:
            others[0].setEnabled(False)  # three levels at most

    @staticmethod
    def place_of(row):
        """The place of a line in the tree, None for All."""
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

    def new_category(self, *above):
        """A new category, or a new one inside this category, or inside this subcategory of it. The other categories can get
        the same one. Returns its name, or "" when none was made."""
        title = f"New {KINDS[len(above)]}" + (f" in {above[-1]}" if above else "")
        name, more = "", []
        if self.ask_where():
            others = subcategory_window.other_places(self.categories, *above) if above else []
            name, more = subcategory_window.ask(self.ui, title, above, others) if others else (self.ask_name(title), [])
        got = []  # the places that didn't have it yet
        if not name or not self.change_categories(
                lambda root, found: got.extend(add_in_places(root, found, name, [above, *more]))):
            name = ""
        self.fill()
        if name:
            self.deleted.append(Made(str(self.category_root()), name, got))
            self.offer_undo(subcategory_window.made(name, len(more) + 1))
        if name and above and not more and (hint := self.dividers.hint()):
            self.message.show(hint, dividers.HINT_SECONDS)
        return name

    def offer_undo(self, text):
        """This message, with the Undo button. Projects has another way."""
        self.say(text, undo=True)

    def undo_category(self):
        """Take the category made last away again, when that was the last thing done that Undo knows. True when it was."""
        if not self.deleted or not isinstance(self.deleted[-1], Made):
            return False
        made, result = self.deleted.pop(), []
        if made.root != str(self.category_root()):
            self.say("That category was made in another folder")
        elif self.change_categories(lambda root, found: result.extend(take_back(root, found, made.name, made.places))):
            gone, kept = result

            def still(view):
                """This view, or the one above it when it is gone."""
                above = tuple(filter(None, view or ()))[:-1]
                return view if view not in gone else full(*above) if above else None
            self.view, self.view_before = still(self.view), still(self.view_before)
            self.fill()
            self.offer_undo(subcategory_window.taken_back(made.name, gone, kept))  # for the one before it
        return True

    def rename_category(self):
        place = self.view or full()
        if not place[0]:
            return
        *above, old = filter(None, place)
        name = self.ask_name(f"Rename {KINDS[len(above)]}", old)
        if name and name != old:
            if self.change_categories(rename_category, place, name):
                self.view = self.view_before = full(*above, name)
            self.fill()

    def delete_category(self):
        place = self.view or full()
        if not place[0]:
            return
        *above, old = filter(None, place)
        kind, content = KINDS[len(above)], inside(self.categories, *above, old)
        rest = f"in “{above[-1]}”" if above else "without a category"
        if content:
            deeper = "subcategories" if not above else "sub-subcategories"
            rest += f". Its {deeper} are deleted too ({len(content)})"
        if QMessageBox.question(self.ui, f"Delete {kind}", f"Delete the {kind} “{old}”?\n\n"
                                f"Its {self.NOUN}s are kept, {rest}.") == QMessageBox.StandardButton.Yes:
            if self.change_categories(rename_category, place, ""):
                self.view = self.view_before = full(*above) if above else None
            self.fill()

    def move_item(self, place, follow=False):
        """Put the shown item in this place. follow: show that one when it leaves the one shown, so
        the item stays open."""
        item, cards = self.shown_item(), getattr(self.ui, self.CARDS)
        number = dividers.number_of_current(cards)
        self.save_now()
        before, item.place = item.place, place
        try:
            item.save()
        except OSError as exc:
            item.place = before
            QMessageBox.warning(self.ui, self.TITLE, f"The {self.NOUN} could not be saved:\n{item.folder}\n\n{exc}")
        else:
            where = " › ".join(name[:30] for name in place if name) or NO_CATEGORY
            self.say(f"Moved “{self.name_of(item)[:30]}” to {where}")
            if follow and not self.in_view(item):
                self.view = place
        self.fill()
        if self.shown_item() is not item:  # it left this category: the next one is selected, to go on with
            dividers.select(cards, number)

    def move_menu(self, menu):
        """Move to category, as a menu inside this right-click menu: every place, in the order of the tree."""
        def lines(names, *above):
            for name, deeper in names.items():
                yield full(*above, name)
                yield from lines(deeper, *above, name)
        item = self.shown_item()
        menus.fill_places(menu.addMenu("Move to category"), [full(), *lines(self.categories)], self.there_now(item.place),
                          self.move_item, self.move_to_new)

    def move_to_new(self):
        """New category… in that menu. The name of one that is there already is fine too: the item moves to it."""
        name = self.ask_name("New category")
        there = known(self.categories, name)
        if name and (there or self.change_categories(add_category, name)):
            self.fill()  # with the new category
            self.move_item(full(there or name))

    def takes_card(self, row):
        """Whether the shown item can move to this line of the tree: not to All, or where it is already."""
        item, place = self.shown_item(), self.place_of(row) if row else None
        return (item is not None and place is not None and not self.categories_locked()
                and not all(same(own, other) for own, other in zip(item.place, place)))

    def dragged_name(self):
        """What the label at the mouse says while the selected card is dragged."""
        item = self.shown_item()
        name = getattr(item, "name", "")
        return name() if callable(name) else name  # a project has its name as a text

    def card_over_tree(self, event):
        """A card dragged over the categories: the one under the mouse is marked, and takes it when it is let go."""
        kind = event.type()
        if kind == QEvent.Type.DragLeave:
            self.tree_hold.end()
            self.mark_category(None)
            return False
        # the type first: other events still come while the window is being closed, when there are no cards left
        if (kind not in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop)
                or not event.mimeData().hasFormat(CARD_DRAG)):
            return False
        if self.shown_item() is None:
            return False
        point = event.position().toPoint()
        row = self.tree.itemAt(point)
        useful, place = self.takes_card(row), self.place_of(row) if row else None
        if kind == QEvent.Type.Drop:
            self.tree_hold.end()
            self.mark_category(None)
        else:
            self.tree_hold.hold(point)  # marks it too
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
