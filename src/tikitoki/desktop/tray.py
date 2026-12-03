"""The panel icon: the current slice and how long it has run, plus a menu.

Linux Mint's panel shows XApp status icons with their label; elsewhere an
Ayatana indicator is used.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import gi
from gi.repository import Gtk

LOGGER = logging.getLogger(__name__)
ICON = "alarm-symbolic"


@dataclass
class TrayActions:
    prompt: Callable[[str, str], None]  # mode, prefill
    start: Callable[[str], None]  # cut now with this intention
    interrupt: Callable[[], None]  # start an interruption, or end it and resume
    interrupted: Callable[[], bool]
    today: Callable[[], None]
    toggle_nudges: Callable[[bool], None]
    intents: Callable[[], list[str]]
    status: Callable[[], str]
    nudges: Callable[[], bool]


class Tray:
    def __init__(self, actions: TrayActions) -> None:
        self.actions = actions
        self.backend: str | None = None
        self.icon: Any = None
        self.header: Gtk.MenuItem | None = None
        self.menu = Gtk.Menu()

    def start(self) -> bool:
        try:
            gi.require_version("XApp", "1.0")
            from gi.repository import XApp

            self.icon = XApp.StatusIcon()
            self.icon.set_name("tiki-toki")
            self.icon.set_icon_name(ICON)
            self.icon.set_primary_menu(self.menu)
            self.icon.set_secondary_menu(self.menu)
            self.backend = "xapp"
        except (ImportError, ValueError):
            try:
                gi.require_version("AyatanaAppIndicator3", "0.1")
                from gi.repository import AyatanaAppIndicator3 as Indicator

                self.icon = Indicator.Indicator.new(
                    "tiki-toki", ICON, Indicator.IndicatorCategory.APPLICATION_STATUS
                )
                self.icon.set_status(Indicator.IndicatorStatus.ACTIVE)
                self.icon.set_menu(self.menu)
                self.backend = "ayatana"
            except (ImportError, ValueError):
                LOGGER.warning("no tray library (XApp or Ayatana); the panel icon is off")
                return False
        self.rebuild()
        return True

    def update(self, label: str, tooltip: str) -> None:
        if self.icon is None:
            return
        if self.backend == "xapp":
            self.icon.set_label(label)
            self.icon.set_tooltip_text(tooltip)
        else:
            self.icon.set_label(label, "")
            self.icon.set_title(tooltip)
        if self.header is not None:
            self.header.set_label(tooltip)

    def rebuild(self) -> None:
        for child in self.menu.get_children():
            self.menu.remove(child)
        self.header = Gtk.MenuItem(label=self.actions.status())
        self.header.set_sensitive(False)
        self.menu.append(self.header)
        self.menu.append(Gtk.SeparatorMenuItem())
        label = "Back from interruption" if self.actions.interrupted() else "Interrupted"
        interrupt = Gtk.MenuItem(label=label)
        interrupt.connect("activate", lambda _i: self.actions.interrupt())
        self.menu.append(interrupt)
        for text, mode, prefill in (
            ("Now…", "now", ""),
            ("Ended earlier…", "now", "@"),
            ("Label this…", "label", ""),
            ("Label previous…", "label-prev", ""),
        ):
            item = Gtk.MenuItem(label=text)
            item.connect("activate", lambda _i, m=mode, p=prefill: self.actions.prompt(m, p))
            self.menu.append(item)
        intents = self.actions.intents()
        if intents:
            self.menu.append(Gtk.SeparatorMenuItem())
            for intent in intents:
                item = Gtk.MenuItem(label=f"→ {intent}")
                item.connect("activate", lambda _i, text=intent: self.actions.start(text))
                self.menu.append(item)
        self.menu.append(Gtk.SeparatorMenuItem())
        today = Gtk.MenuItem(label="Today")
        today.connect("activate", lambda _i: self.actions.today())
        self.menu.append(today)
        pause = Gtk.CheckMenuItem(label="Pause nudges")
        pause.set_active(not self.actions.nudges())
        pause.connect("toggled", lambda item: self.actions.toggle_nudges(not item.get_active()))
        self.menu.append(pause)
        self.menu.show_all()


class TextWindow:
    """A read-only monospace window, for today's view."""

    def __init__(self, title: str) -> None:
        self.window = Gtk.Window(title=title)
        self.window.set_default_size(820, 520)
        self.window.connect("delete-event", lambda w, _e: w.hide() or True)
        self.window.connect(
            "key-press-event",
            lambda w, e: (w.hide() or True) if e.keyval == 0xFF1B else False,  # Escape
        )
        scroller = Gtk.ScrolledWindow()
        self.view = Gtk.TextView()
        self.view.set_editable(False)
        self.view.set_cursor_visible(False)
        self.view.set_monospace(True)
        self.view.set_left_margin(12)
        self.view.set_top_margin(10)
        scroller.add(self.view)
        self.window.add(scroller)

    def show(self, text: str) -> None:
        self.view.get_buffer().set_text(text)
        self.window.show_all()
        self.window.present()
