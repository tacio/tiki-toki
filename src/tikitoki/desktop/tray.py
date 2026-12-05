"""The panel icon: the current slice and how long it has run, plus a small menu.

Everything you do goes through the palette; the menu only opens it and pauses
asking. Linux Mint's panel shows XApp status icons with their label; elsewhere
an Ayatana indicator is used.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import gi
from gi.repository import Gtk

from ..actions import HOTKEY_LABEL

LOGGER = logging.getLogger(__name__)
ICON = "alarm-symbolic"


@dataclass
class TrayActions:
    open: Callable[[], None]  # the palette
    status: Callable[[], str]
    asking: Callable[[], bool]  # opens the palette when a slice is blank or its box is up
    set_asking: Callable[[bool], None]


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
        palette = Gtk.MenuItem(label=f"Open Tiki-Toki ({HOTKEY_LABEL})")
        palette.connect("activate", lambda _i: self.actions.open())
        self.menu.append(palette)
        quiet = Gtk.CheckMenuItem(label="Pause asking")
        quiet.set_active(not self.actions.asking())
        quiet.connect("toggled", lambda item: self.actions.set_asking(not item.get_active()))
        self.menu.append(quiet)
        self.menu.show_all()
