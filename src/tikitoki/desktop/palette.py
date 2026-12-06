"""The palette: the right Win key opens it on Home, showing where you are and the
actions with their keys. It draws what `menu.Menu` says and hands it the keys;
what each key does lives there, free of GTK.

When it opens by itself (with a reason), its keys stay dimmed and do nothing
until you have stopped typing for a moment (`quiet`): a key you were typing
elsewhere cannot start an interruption or lock the screen.
"""

from __future__ import annotations

import logging
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkX11", "3.0")
from gi.repository import Gdk, GdkX11, Gio, GLib, Gtk, Pango  # noqa: E402

from .. import clock  # noqa: E402
from ..config import Paths  # noqa: E402
from ..menu import Desk, Host, Menu, Reply  # noqa: E402
from ..quiet import KeyGuard  # noqa: E402
from ..stream import Stream  # noqa: E402
from .xidle import screens_off  # noqa: E402

LOGGER = logging.getLogger(__name__)
WIDTH = 680
LIST_HEIGHT = 360
CSS = b"""
.tt-palette { padding: 14px 16px; }
.tt-state { opacity: 0.8; }
.tt-hint { opacity: 0.8; }
.tt-footer { opacity: 0.55; font-size: smaller; }
.tt-error { color: #c01c28; }
.tt-entry { font-size: larger; }
.tt-key { font-family: monospace; font-weight: bold; min-width: 4em; }
.tt-row-done { opacity: 0.5; }
.tt-row-on { font-weight: bold; }
.tt-row-current { font-weight: bold; }
.tt-row-off { opacity: 0.45; }
.tt-row-mono { font-family: monospace; }
.tt-waiting { opacity: 0.35; }
"""
NAMES = {
    "Return": "return", "KP_Enter": "return", "ISO_Left_Tab": "tab", "KP_Delete": "delete",
}


def key_name(event: Any) -> str | None:
    """The key as the menu names it: "n", "return", "alt+up"; None for a bare modifier."""
    if event.is_modifier:
        return None
    name = Gdk.keyval_name(Gdk.keyval_to_lower(event.keyval)) or ""
    name = NAMES.get(name, name).lower()
    state = event.state
    prefix = ""
    if state & Gdk.ModifierType.CONTROL_MASK:
        prefix += "ctrl+"
    if state & Gdk.ModifierType.MOD1_MASK:
        prefix += "alt+"
    if state & Gdk.ModifierType.SHIFT_MASK and name == "tab":
        prefix += "shift+"
    return prefix + name


def open_path(path: Path) -> None:
    try:
        Gio.AppInfo.launch_default_for_uri(path.as_uri(), None)
    except GLib.Error:
        subprocess.Popen(["xdg-open", str(path)], start_new_session=True)  # noqa: S603,S607


def later(delay: float, callback: Callable[[], None]) -> None:
    def run() -> bool:
        callback()
        return GLib.SOURCE_REMOVE

    GLib.timeout_add(int(delay * 1000), run)


DESK = Desk(later=later, open_path=open_path, screens_off=screens_off)


class Palette:
    def __init__(
        self,
        stream: Stream,
        paths: Paths,
        host: Host | None = None,
        on_close: Callable[[], None] = lambda: None,
    ) -> None:
        self.stream = stream
        self.paths = paths
        self.host = host
        self.on_close = on_close
        self.menu = Menu(stream, paths, clock.now, DESK, host)
        self.syncing = False
        self.guard = KeyGuard()
        self.quiet_timer: int | None = None

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        screen = Gdk.Screen.get_default()
        if screen is not None:
            Gtk.StyleContext.add_provider_for_screen(
                screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

        self.window = Gtk.Window(title="Tiki-Toki")
        self.window.set_decorated(False)
        self.window.set_keep_above(True)
        self.window.set_skip_taskbar_hint(True)
        self.window.set_skip_pager_hint(True)
        self.window.set_position(Gtk.WindowPosition.CENTER_ALWAYS)
        self.window.set_type_hint(Gdk.WindowTypeHint.DIALOG)
        self.window.set_default_size(WIDTH, -1)
        self.window.connect("key-press-event", self._key)
        self.window.connect("destroy", self._destroyed)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_size_request(WIDTH, -1)
        box.get_style_context().add_class("tt-palette")
        self.title = Gtk.Label(xalign=0)
        self.state = self._label("tt-state")
        self.hint = self._label("tt-hint")
        self.grammar = self._label("tt-footer")
        self.entry = Gtk.Entry()
        self.entry.get_style_context().add_class("tt-entry")
        self.entry.connect("changed", self._typed)
        self.list = Gtk.ListBox()
        self.list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.list.set_activate_on_single_click(True)
        self.list.set_can_focus(False)
        self.list.connect("row-activated", lambda _l, row: self._clicked(row.get_index()))
        self.scroller = Gtk.ScrolledWindow()
        self.scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroller.set_propagate_natural_height(True)
        self.scroller.set_max_content_height(LIST_HEIGHT)
        self.scroller.add(self.list)
        self.block = Gtk.TextView()
        self.block.set_editable(False)
        self.block.set_cursor_visible(False)
        self.block.set_can_focus(False)
        self.block.set_monospace(True)
        self.block.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.block_scroller = Gtk.ScrolledWindow()
        self.block_scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.block_scroller.set_propagate_natural_height(True)
        self.block_scroller.set_max_content_height(LIST_HEIGHT)
        self.block_scroller.add(self.block)
        self.feedback = self._label("tt-hint")
        self.footer = self._label("tt-footer")
        for widget in (self.title, self.state, self.hint, self.entry, self.grammar,
                       self.scroller, self.block_scroller, self.feedback, self.footer):
            box.pack_start(widget, False, False, 0)
        self.window.add(box)

    @staticmethod
    def _label(style: str) -> Gtk.Label:
        label = Gtk.Label(xalign=0)
        label.set_line_wrap(True)
        label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        label.get_style_context().add_class(style)
        return label

    # -- showing ------------------------------------------------------------------------

    def show(self, reason: tuple[str, str] | None = None) -> None:
        """Show Home; `reason` is a (title, hint) saying why it opened by itself."""
        self.menu = Menu(self.stream, self.paths, clock.now, DESK, self.host, reason)
        self.guard.start(guarded=reason is not None)
        self.window.show_all()
        self.draw()
        if reason is not None:
            self._wait_for_quiet()
        gdk_window = self.window.get_window()
        stamp = Gtk.get_current_event_time()
        if gdk_window is not None and isinstance(gdk_window, GdkX11.X11Window):
            stamp = GdkX11.x11_get_server_time(gdk_window)
        self.window.present_with_time(stamp)

    def close(self) -> None:
        self.window.destroy()

    def draw(self) -> None:
        view = self.menu.view()
        self.title.set_markup(f"<b>{GLib.markup_escape_text(view.title)}</b>")
        self._set(self.state, "\n".join(view.state))
        self._set(self.hint, view.hint)
        self._set(self.feedback, view.feedback)
        context = self.feedback.get_style_context()
        (context.add_class if view.error else context.remove_class)("tt-error")
        waiting = not self.guard.ready()
        self._set(self.footer, "keys wait until you stop typing…" if waiting else view.footer)
        for widget in (self.hint, self.scroller, self.entry):
            context = widget.get_style_context()
            (context.add_class if waiting else context.remove_class)("tt-waiting")

        if view.entry is None:
            self.entry.hide()
            self.grammar.hide()
            self.window.set_focus(None)
        else:
            self._set(self.grammar, view.entry)
            self.entry.show()
            if self.entry.get_text() != view.text:
                self.syncing = True
                self.entry.set_text(view.text)
                self.syncing = False
                self.entry.set_position(-1)
            if not self.entry.has_focus():
                self.entry.grab_focus_without_selecting()

        for row in self.list.get_children():
            self.list.remove(row)
        keyed = any(item.key for item in view.rows)
        for item in view.rows:
            line = Gtk.Box(spacing=10)
            if keyed:
                key = Gtk.Label(label=item.key, xalign=0)
                key.get_style_context().add_class("tt-key")
                line.pack_start(key, False, False, 0)
            text = Gtk.Label(label=item.text, xalign=0)
            text.set_ellipsize(Pango.EllipsizeMode.END)
            style = item.style if item.enabled else "off"
            for part in style.split("-") if style else ():
                text.get_style_context().add_class(f"tt-row-{part}")
            if style == "done":
                text.set_markup(f"<s>{GLib.markup_escape_text(item.text)}</s>")
            line.pack_start(text, True, True, 0)
            line.set_margin_start(4)
            line.set_margin_end(4)
            self.list.add(line)
        self.list.show_all()
        if view.rows:
            self.scroller.show()
            natural = self.list.get_preferred_height()[1]
            self.scroller.set_min_content_height(min(natural, LIST_HEIGHT))
            if view.selected is not None:
                row = self.list.get_row_at_index(view.selected)
                self.list.select_row(row)
                if row is not None:
                    GLib.idle_add(self._scroll_to, row)
        else:
            self.scroller.hide()

        if view.block:
            self.block.get_buffer().set_text(view.block)
            lines = view.block.count("\n") + 1
            height = self.block.create_pango_layout("Xg").get_pixel_size()[1]
            self.block_scroller.set_min_content_height(min(lines * height + 4, LIST_HEIGHT))
            self.block_scroller.show()
        else:
            self.block_scroller.hide()
        self.window.resize(WIDTH, 1)

        if self.menu.file is not None:
            request, self.menu.file = self.menu.file, None
            GLib.idle_add(self._choose_file, request)

    @staticmethod
    def _set(label: Gtk.Label, text: str) -> None:
        label.set_text(text)
        label.set_visible(bool(text))

    def _scroll_to(self, row: Gtk.ListBoxRow) -> bool:
        adjustment = self.scroller.get_vadjustment()
        allocation = row.get_allocation()
        if allocation.y < adjustment.get_value():
            adjustment.set_value(allocation.y)
        elif allocation.y + allocation.height > adjustment.get_value() + adjustment.get_page_size():
            adjustment.set_value(allocation.y + allocation.height - adjustment.get_page_size())
        return GLib.SOURCE_REMOVE

    def _choose_file(self, request: Any) -> bool:
        action = Gtk.FileChooserAction.SAVE if request.save else Gtk.FileChooserAction.OPEN
        dialog = Gtk.FileChooserNative.new(request.title, self.window, action, None, None)
        if request.save:
            dialog.set_do_overwrite_confirmation(True)
            dialog.set_current_name(request.name)
        response = dialog.run()
        path = dialog.get_filename() if response == Gtk.ResponseType.ACCEPT else None
        dialog.destroy()
        request.chosen(path)
        self._after(Reply.HANDLED)
        return GLib.SOURCE_REMOVE

    # -- input ---------------------------------------------------------------------------

    def _key(self, _window: Any, event: Any) -> bool:
        if not self.guard.press():
            self._wait_for_quiet()
            return True  # still what you were typing elsewhere
        name = key_name(event)
        if name is None:
            return False
        reply = self.menu.press(name)
        if reply is Reply.PASS:
            return False
        self._after(reply)
        return True

    def _wait_for_quiet(self) -> None:
        """Redraw once keys count, which shows them as usual again."""
        if self.quiet_timer is not None:
            GLib.source_remove(self.quiet_timer)
        self.quiet_timer = GLib.timeout_add(int(self.guard.left() * 1000) + 20, self._quiet)

    def _quiet(self) -> bool:
        self.quiet_timer = None
        if self.guard.ready():
            self.draw()
        else:
            self._wait_for_quiet()
        return GLib.SOURCE_REMOVE

    def _destroyed(self, _window: Any) -> None:
        if self.quiet_timer is not None:
            GLib.source_remove(self.quiet_timer)
            self.quiet_timer = None
        self.on_close()

    def _typed(self, _entry: Any) -> None:
        if self.syncing:
            return
        self.menu.typed(self.entry.get_text())
        self.draw()

    def _clicked(self, index: int) -> None:
        self._after(self.menu.activate(index))

    def _after(self, reply: Reply) -> None:
        if reply is Reply.CLOSE:
            self.close()
            return
        self.draw()


def run_standalone(stream: Stream, paths: Paths) -> None:
    """Show the palette without the service (used when it is not running)."""
    GLib.set_prgname("tiki-toki")
    palette = Palette(stream, paths, on_close=Gtk.main_quit)
    palette.show()
    Gtk.main()
