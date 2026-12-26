"""ComfyUI's addresses: the list in Settings (ComfyUI), and the dropdown with the online sign on the Prompts page.

An address is {"name": "This PC", "address": "http://127.0.0.1:8188/"}. While the Prompts page is shown, Kexvyn asks the
chosen one every few seconds for /system_stats, a page every ComfyUI has. Nothing about the user or the files is sent.
The questions are asked by Qt in the background, so an address that doesn't answer never holds the window up.
"""
import json

from PySide6.QtCore import QEvent, QObject, QTimer, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkProxy, QNetworkReply, QNetworkRequest

from . import icons, theme, websites

DEFAULT = [{"name": "This PC", "address": "http://127.0.0.1:8188/"}]  # where ComfyUI is unless something else is chosen
EVERY = 10  # seconds between the questions
PATIENCE = 4  # seconds to wait for an answer
CHANGE = "Addresses…"  # the last line of the dropdown
GREEN, GREY = "#4ade80", "#8b93a3"
NO_ANSWER = ("No answer. Is ComfyUI running? On another computer it must be started with --listen, "
             "and that computer's firewall must let it through.")


def fix_address(typed):
    """ComfyUI's address as it is kept: http:// is added when it was left out, and what comes after ? or # is dropped.
    "" when it isn't an address."""
    typed = typed.strip()
    fixed = websites.fix_address(typed if "://" in typed else f"http://{typed}") if typed else ""
    return fixed.split("#")[0].split("?")[0].rstrip("/") + "/" if fixed else ""


def tidy(saved):
    """The addresses from the settings file, without anything unusable. Not in the file yet: this computer's."""
    return websites.tidy(saved, fix_address) if isinstance(saved, list) else [dict(server) for server in DEFAULT]


def ask_server(manager, address, done):
    """Ask whether ComfyUI is at this address. done(online, what to say about it, sure) is called with the answer;
    not sure: it was only too slow, as ComfyUI can be while it works."""
    request = QNetworkRequest(QUrl(address + "system_stats"))
    request.setTransferTimeout(int(PATIENCE * 1000))
    reply = manager.get(request)

    def finished():
        reply.deleteLater()
        error, kinds = reply.error(), QNetworkReply.NetworkError
        if error == kinds.NoError:
            try:
                system = json.loads(bytes(reply.readAll().data()))["system"]
                version = str(system.get("comfyui_version") or "")
            except (ValueError, KeyError, TypeError, AttributeError):
                done(False, "Something answers there, but it isn't ComfyUI.", True)
            else:
                done(True, f"Online: ComfyUI {version}".rstrip(), True)
        elif error in (kinds.OperationCanceledError, kinds.TimeoutError):  # too slow, also when its answer had begun
            done(False, NO_ANSWER, False)
        elif reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute):
            done(False, "Something answers there, but it isn't ComfyUI, or it asks for a password.", True)
        else:
            done(False, NO_ANSWER, True)
    reply.finished.connect(finished)
    return reply


def new_manager(parent):
    manager = QNetworkAccessManager(parent)
    manager.setProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))  # on this computer or the home network
    return manager


class ServerPicker(QObject):
    """The dropdown with the names, and the button beside it that shows whether the chosen ComfyUI is online."""
    changed = Signal()  # another one was chosen
    known = Signal()  # whether it is online was found out, or isn't known any more
    addressesWanted = Signal()  # the last line was picked: open Settings

    def __init__(self, combo, button):
        super().__init__(combo)
        self.combo, self.button = combo, button
        self.servers, self.chosen = [], None  # chosen: one of the servers, None when there are none
        self.online, self.said = None, ""  # online None: not known yet
        self.misses = 0  # answers in a row that were too slow
        self.reply = None  # the question that is on its way
        self.manager = new_manager(self)
        self.timer = QTimer(self, interval=EVERY * 1000)
        self.timer.timeout.connect(self.check)
        combo.activated.connect(self.picked)
        combo.installEventFilter(self)  # shown and hidden with the page
        button.clicked.connect(self.check_now)

    def show(self, servers, chosen=None):
        """Fill the dropdown. chosen: the one to select. When it was changed in Settings it is known by what is left of
        it, its address or its name; else the first is taken."""
        self.servers = list(servers)
        chosen = chosen if isinstance(chosen, dict) else {}
        before = self.chosen
        self.chosen = next((server for match in (lambda s: s == chosen, lambda s: s["address"] == chosen.get("address"),
                                                 lambda s: s["name"] == chosen.get("name"), lambda _s: True)
                            for server in self.servers if match(server)), None)
        self.combo.clear()
        self.combo.addItems([server["name"] for server in self.servers] + [CHANGE])
        self.select()
        if self.chosen != before:
            self.check_now()

    def select(self):
        self.combo.setCurrentIndex(self.servers.index(self.chosen) if self.chosen else -1)
        self.combo.setToolTip("The ComfyUI to use" + (f"\n{self.chosen['address']}" if self.chosen else ""))

    def picked(self, row):
        if row >= len(self.servers):
            self.select()  # that line isn't a ComfyUI
            self.addressesWanted.emit()
        elif self.servers[row] != self.chosen:
            self.chosen = self.servers[row]
            self.select()
            self.check_now()
            self.changed.emit()

    def eventFilter(self, _watched, event):
        if event.type() == QEvent.Type.Show:
            self.check()
            self.timer.start()
        elif event.type() == QEvent.Type.Hide:
            self.timer.stop()
        return False

    def check_now(self):
        """Another ComfyUI was chosen, or the button was clicked: what was known no longer counts."""
        self.stop()
        self.online, self.said, self.misses = None, "", 0
        self.check()
        self.show_state()

    def check(self):
        if self.chosen is None or self.reply is not None or not self.combo.isVisible():
            return
        self.reply = ask_server(self.manager, self.chosen["address"], self.answered)

    def answered(self, online, said, sure):
        self.reply = None
        self.misses = 0 if online else self.misses + 1
        if self.online and not sure and self.misses < 2:
            return  # busy, perhaps: asked once more before it is called offline
        self.online, self.said = online, said
        self.show_state()

    def show_state(self):
        """The monitor: green when it is online, else grey and crossed out. Also after a change of theme."""
        self.button.setEnabled(self.chosen is not None)
        self.button.setIcon(icons.icon("monitor" if self.online else "monitor-off",
                                       theme.color(GREEN if self.online else GREY).name(), 18))
        if self.chosen is None:
            self.button.setToolTip("No ComfyUI address yet. Add one with the dropdown beside this")
        else:
            self.button.setToolTip(f"{self.chosen['name']}: {self.said or 'asking…'}\n{self.chosen['address']}\n"
                                   "Click to ask again now")
        self.known.emit()

    def stop(self, *_):
        """Forget the question that is on its way."""
        reply, self.reply = self.reply, None
        if reply is not None:
            reply.finished.disconnect()
            reply.abort()
            reply.deleteLater()


class ServerList(websites.SiteList):
    """The list in Settings, as the one with websites, and a Test button that asks the selected one."""
    PREFIX = "comfy"

    def __init__(self, dialog):
        self.asked = 0  # counts the tests, so only the answer to the last one is shown
        super().__init__(dialog)
        self.manager = new_manager(self)
        dialog.comfyTestButton.clicked.connect(self.test)

    def ask(self, server=None):
        return websites.ask(self.dialog, server, fix_address, {
            "window": "ComfyUI address", "name": "Name, as the Prompts page shows it", "address": "Address",
            "example": "127.0.0.1:8188", "problem": "This isn't an address."})

    def show_buttons(self, *_):
        super().show_buttons()
        self.dialog.comfyTestButton.setEnabled(self.list.currentRow() >= 0)
        self.asked += 1
        self.dialog.comfyTestLabel.setText("")  # it was about another one

    def test(self):
        server = self.sites()[self.list.currentRow()]
        self.asked += 1
        number, label = self.asked, self.dialog.comfyTestLabel
        label.setText(f"{server['name']}: asking…")

        def answered(_online, said, _sure):
            if number == self.asked:
                label.setText(f"{server['name']}: {said}")
        ask_server(self.manager, server["address"], answered)
