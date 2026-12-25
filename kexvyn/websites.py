"""The user's own websites in the Share menu: the list in Settings (Sharing) and the window that adds or changes one.

A website is {"name": "My forum", "address": "https://..."}. Kexvyn only opens it in the browser; nothing is uploaded.
"""
import re

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtWidgets import QAbstractItemView, QDialog, QListWidgetItem

from .widgets import load_ui

SITE_ROLE = Qt.ItemDataRole.UserRole  # in the list: the website


def fix_address(typed):
    """The web address as it is kept, with https:// added when it was left out. "" when it isn't a web address."""
    typed = typed.strip()
    if not typed or any(letter.isspace() for letter in typed):
        return ""
    if "://" not in typed:
        if re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*:(?!\d)", typed):
            return ""  # mailto:, javascript: and the like ("localhost:8188" has a number after its colon)
        typed = "https://" + typed
    url = QUrl(typed, QUrl.ParsingMode.StrictMode)
    return typed if url.isValid() and url.scheme() in ("http", "https") and url.host() else ""


def tidy(saved, fix=fix_address):
    """The websites from the settings file, leaving out anything unusable."""
    sites = []
    for site in saved if isinstance(saved, list) else []:
        if isinstance(site, dict) and isinstance(site.get("name"), str) and isinstance(site.get("address"), str):
            name, address = site["name"].strip(), fix(site["address"])
            if name and address:
                sites.append({"name": name, "address": address})
    return sites


def ask(parent, site=None, fix=fix_address, words=None):
    """The window for a new website, or to change one. Returns it, or None on Cancel. words: other texts, for something
    else than a website (comfy_server.py)."""
    dialog = load_ui("website.ui", parent)
    if words:
        dialog.setWindowTitle(words["window"])
        dialog.nameLabel.setText(words["name"])
        dialog.addressLabel.setText(words["address"])
        dialog.addressEdit.setPlaceholderText(words["example"])
    problem = words["problem"] if words else "This isn't a web address."
    if site:
        dialog.nameEdit.setText(site["name"])
        dialog.addressEdit.setText(site["address"])

    def check():
        address = dialog.addressEdit.text()
        good = bool(fix(address))
        dialog.problemLabel.setText("" if good or not address.strip() else problem)
        dialog.saveButton.setEnabled(good and bool(dialog.nameEdit.text().strip()))

    dialog.nameEdit.textChanged.connect(check)
    dialog.addressEdit.textChanged.connect(check)
    dialog.saveButton.clicked.connect(dialog.accept)
    dialog.cancelButton.clicked.connect(dialog.reject)
    check()
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return {"name": dialog.nameEdit.text().strip(), "address": fix(dialog.addressEdit.text())}
    finally:
        dialog.deleteLater()


class SiteList(QObject):
    """The list in Settings: add, change, remove and reorder."""
    changed = Signal(list)  # the websites, after any change
    PREFIX = "website"  # what the names of its list and buttons in Settings begin with; comfy_server.py has another

    def __init__(self, dialog):
        super().__init__(dialog)
        self.dialog = dialog
        self.list = self.part("List")
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.model().rowsMoved.connect(self.tell)
        self.list.currentRowChanged.connect(self.show_buttons)
        self.list.itemActivated.connect(lambda _item: self.change())
        self.part("AddButton").clicked.connect(self.add)
        self.part("ChangeButton").clicked.connect(self.change)
        self.part("RemoveButton").clicked.connect(self.remove)
        self.part("UpButton").clicked.connect(lambda: self.move(-1))
        self.part("DownButton").clicked.connect(lambda: self.move(1))

    def part(self, name):
        return getattr(self.dialog, self.PREFIX + name)

    def ask(self, site=None):
        return ask(self.dialog, site)

    def sites(self):
        return [self.list.item(row).data(SITE_ROLE) for row in range(self.list.count())]

    def show(self, sites, selected=0):
        self.list.blockSignals(True)
        self.list.clear()
        for site in sites:
            item = QListWidgetItem(site["name"])
            item.setData(SITE_ROLE, site)
            item.setToolTip(site["address"])
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsDropEnabled)  # dropped between rows, never onto one
            self.list.addItem(item)
        self.list.setCurrentRow(min(selected, len(sites) - 1))
        self.list.blockSignals(False)
        self.show_buttons()

    def show_buttons(self, *_):
        row = self.list.currentRow()
        self.part("ChangeButton").setEnabled(row >= 0)
        self.part("RemoveButton").setEnabled(row >= 0)
        self.part("UpButton").setEnabled(row > 0)
        self.part("DownButton").setEnabled(0 <= row < self.list.count() - 1)

    def tell(self, *_):
        self.show_buttons()
        self.changed.emit(self.sites())

    def update(self, sites, selected):
        self.show(sites, selected)
        self.tell()

    def add(self):
        site = self.ask()
        if site:
            self.update(self.sites() + [site], self.list.count())

    def change(self):
        row, sites = self.list.currentRow(), self.sites()
        site = self.ask(sites[row]) if row >= 0 else None
        if site:
            sites[row] = site
            self.update(sites, row)

    def remove(self):
        row, sites = self.list.currentRow(), self.sites()
        if row >= 0:
            del sites[row]
            self.update(sites, row)

    def move(self, step):
        row, sites = self.list.currentRow(), self.sites()
        sites.insert(row + step, sites.pop(row))
        self.update(sites, row + step)
