"""The row above the cards on the Projects, Storyboard and Prompts pages, as in the Gallery: Sort, how many there are, Small, Medium
and Large, and the sliders for the size and the spacing. The widgets are in the pages' own .ui files, with names that
start with the page's: projectsSortCombo, promptsSortCombo and so on.

The page draws its cards. It listens to
    ordered    another order was picked: fill the list again, through in_order()
    redraw     the pictures need another size: picture_size() says which
    changed    something worth remembering, see save() and restore()
"""
from PySide6.QtCore import QEvent, QObject, QSize, QTimer, Signal
from PySide6.QtWidgets import QStyledItemDelegate

from .gallery_page import FRAME_DEFAULT, SORTS
from .widgets import fit_row

SCROLL_ROOM = 50  # pixels beside a card for the scroll bar, the list's edges and the card's own


def in_order(items, key, name, size=None):
    """The items, which come with the newest first, in the order with this key from SORTS. name(item) is its name and
    size(item) the bytes of its files."""
    if key in ("name", "name_back"):
        return sorted(items, key=lambda item: name(item).casefold(), reverse=key == "name_back")
    if key in ("largest", "smallest"):
        return sorted(items, key=size, reverse=key == "largest")
    return items[::-1] if key == "oldest" else items


class CardRow(QObject):
    ordered, redraw, changed = Signal(), Signal(), Signal()

    def __init__(self, ui, page, cards, card, sizes, shape, others=()):
        """page: "projects", "storyboards" or "prompts". cards: the list, in this card. sizes: the pictures' heights with Small, Medium
        and Large. shape: how wide a picture is for its height. others: more buttons in the row."""
        super().__init__(ui)
        self.page, self.cards, self.card, self.shape, self.others = page, cards, card, shape, others
        self.frame = dict(FRAME_DEFAULT)  # the line around the pictures: app.py puts the Gallery's here
        self.count_text = ""  # how many cards, in full; a small window may show less of it
        self.row, self.combo, self.count, self.word, self.size, self.spacing = (
            getattr(ui, page + name) for name in
            ("SizeRow", "SortCombo", "CountLabel", "SpacingTitle", "SizeSlider", "SpacingSlider"))
        self.buttons = {getattr(ui, f"{page}{name}Button"): size for name, size in zip(("Small", "Medium", "Large"), sizes)}
        for key, text in SORTS:  # not remembered: Newest at every start, as in the Gallery
            self.combo.addItem(text, key)
        self.combo.setItemDelegate(QStyledItemDelegate(self.combo))
        self.combo.activated.connect(self.sort_chosen)
        for button, size in self.buttons.items():
            button.clicked.connect(lambda _=False, size=size: self.pick_size(size))
        self.timer = QTimer(self, singleShot=True, interval=60)  # drawn when the slider rests, not for every step
        self.timer.timeout.connect(self.draw)
        self.drawn = None  # the size the pictures have now
        self.size.valueChanged.connect(self.size_moved)
        self.spacing.valueChanged.connect(self.show_spacing)
        self.mark_size()
        self.show_spacing(self.spacing.value())
        card.installEventFilter(self)

    # ----- remembered between runs
    def save(self):
        return {f"{self.page}_size": self.size.value(), f"{self.page}_spacing": self.spacing.value()}

    def restore(self, data):
        for slider, name in ((self.size, "size"), (self.spacing, "spacing")):
            value = data.get(f"{self.page}_{name}")
            if type(value) is int:
                slider.setValue(max(slider.minimum(), min(slider.maximum(), value)))

    # ----- the order
    def in_order(self, items, name, size):
        """The items in the order picked, see in_order() above."""
        return in_order(items, self.combo.currentData(), name, size)

    def sort_chosen(self):
        self.ordered.emit()
        if self.cards.currentItem():
            self.cards.scrollToItem(self.cards.currentItem())

    # ----- the size and the spacing
    def picture_size(self):
        """How large a picture is drawn: as high as the slider says, or lower when the list is too narrow for it."""
        wide = round(self.size.value() * self.shape)
        room = max(80, self.cards.width() - SCROLL_ROOM - 2 * self.spacing.value())
        wide = min(wide, room) if self.cards.isVisible() else wide
        return QSize(wide, round(wide / self.shape))

    def pick_size(self, size):
        """Small, Medium or Large: that size at once, and the slider moves there."""
        self.size.setValue(size)
        self.mark_size()  # a click on the button in use would leave it unmarked
        self.draw()

    def mark_size(self):
        """The button for this size is blue; with the slider anywhere else, none is."""
        for button, size in self.buttons.items():
            button.setChecked(size == self.size.value())
        self.size.setToolTip(f"Thumbnail size: {self.size.value()} px")

    def size_moved(self):
        self.mark_size()
        self.timer.start()
        self.changed.emit()

    def draw(self, always=False):
        """Have the pictures drawn again when their size is another one than now. always: also when it isn't, for
        another line around them."""
        self.timer.stop()
        if always or self.picture_size() != self.drawn:
            self.redraw.emit()
            # The cards get their pictures one at a time. Something may have placed them halfway (a program that reads the
            # screen does), some still with the old size: so they are placed again now that all have the new one
            self.cards.scheduleDelayedItemsLayout()

    def started(self):
        """The page is drawing its cards: the size they get."""
        self.drawn = self.picture_size()
        self.cards.setIconSize(self.drawn)
        return self.drawn

    def show_spacing(self, value):
        self.cards.setSpacing(value)
        self.spacing.setToolTip(f"The space between the cards: {value} px")
        self.changed.emit()

    # ----- the row, fitted to the width there is
    def show_count(self, number, word):
        self.count_text = f"{number} {word}{'' if number == 1 else 's'}"
        self.fit()

    def fit(self):
        fit_row(self.card, self.row, (*self.others, self.combo, *self.buttons), self.count, self.count_text, self.word,
                (self.size, self.spacing))

    def eventFilter(self, _watched, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self.fit()
            if self.drawn is not None:
                self.timer.start()  # a card wider than the list gets smaller
        return False
