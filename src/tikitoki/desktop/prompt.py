"""The one-line prompt: say what you are doing, or where a slice really ended.

Enter cuts now (or, with `@REF`, cuts in the past and stays open for what you
do now); Shift+Enter labels the current slice; Ctrl+Enter labels the previous
one. Typing `@` lists this slice's switch points; Tab or the arrows pick one.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("GdkX11", "3.0")
from gi.repository import Gdk, GdkX11, GLib, Gtk  # noqa: E402

from .. import clock, entry, evidence, report  # noqa: E402
from ..daykeep import DaykeepError  # noqa: E402
from ..store import StoreError  # noqa: E402
from ..stream import Stream, StreamError  # noqa: E402

LOGGER = logging.getLogger(__name__)
HINTS = {
    "now": "Enter: start this now  ·  @.45 text: it ended at .45  ·  "
    "Shift+Enter: label this  ·  Ctrl+Enter: label previous  ·  Esc",
    "label": "Enter: label the current slice  ·  @REF text: label the slice at REF  ·  Esc",
    "label-prev": "Enter: label the previous slice  ·  Esc",
}
TITLES = {"now": "What now?", "label": "What is this?", "label-prev": "What was that?"}
CSS = b"""
.tt-prompt { padding: 14px 16px; }
.tt-status { opacity: 0.75; }
.tt-hint { opacity: 0.6; font-size: smaller; }
.tt-error { color: #c01c28; }
.tt-entry { font-size: larger; min-width: 520px; }
"""


class Prompt:
    def __init__(
        self,
        stream: Stream,
        mode: str = "now",
        prefill: str = "",
        on_change: Callable[[], None] = lambda: None,
        on_close: Callable[[], None] = lambda: None,
    ) -> None:
        self.stream = stream
        self.mode = mode
        self.on_change = on_change
        self.on_close = on_close
        self.suggestions: list[tuple[str, str]] = []  # (shown, inserted)
        self.picked = False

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
        self.window.connect("key-press-event", self._key)
        self.window.connect("destroy", lambda _w: self.on_close())

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.get_style_context().add_class("tt-prompt")
        self.title = Gtk.Label(xalign=0)
        self.status = Gtk.Label(xalign=0)
        self.status.get_style_context().add_class("tt-status")
        self.entry = Gtk.Entry()
        self.entry.get_style_context().add_class("tt-entry")
        self.entry.connect("changed", lambda _e: self._suggest())
        self.list = Gtk.ListBox()
        self.list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.list.set_activate_on_single_click(True)
        self.list.connect("row-activated", lambda _l, row: self._complete(row.get_index()))
        self.hint = Gtk.Label(xalign=0)
        self.hint.set_line_wrap(True)
        self.hint.get_style_context().add_class("tt-hint")
        for widget in (self.title, self.status, self.entry, self.list, self.hint):
            box.pack_start(widget, False, False, 0)
        self.window.add(box)
        self._refresh_header()
        self.entry.set_text(prefill)
        self._suggest()

    # -- showing ------------------------------------------------------------------------

    def show(self, mode: str | None = None, prefill: str | None = None) -> None:
        if mode is not None:
            self.mode = mode
        if prefill is not None:
            self.entry.set_text(prefill)
        self._refresh_header()
        self._suggest()
        self.window.show_all()
        self._suggest()  # hides the empty list again after show_all
        self.entry.grab_focus()
        self.entry.set_position(-1)
        gdk_window = self.window.get_window()
        stamp = Gtk.get_current_event_time()
        if gdk_window is not None and isinstance(gdk_window, GdkX11.X11Window):
            stamp = GdkX11.x11_get_server_time(gdk_window)
        self.window.present_with_time(stamp)

    def close(self) -> None:
        self.window.destroy()

    def _refresh_header(self) -> None:
        self.title.set_markup(f"<b>{TITLES.get(self.mode, 'Tiki-Toki')}</b>")
        try:
            text = report.status(self.stream, clock.now())
        except StreamError:
            text = "the stream starts with what you type"
        self.status.set_text(text)
        self._hint(HINTS.get(self.mode, ""))

    def _hint(self, text: str, error: bool = False) -> None:
        self.hint.set_text(text)
        context = self.hint.get_style_context()
        (context.add_class if error else context.remove_class)("tt-error")

    # -- suggestions -----------------------------------------------------------------------

    def _suggest(self) -> None:
        text = self.entry.get_text()
        self.suggestions = self._switch_points(text) if text.startswith("@") else self._names(text)
        for row in self.list.get_children():
            self.list.remove(row)
        for shown, _ in self.suggestions:
            label = Gtk.Label(label=shown, xalign=0)
            label.set_margin_start(4)
            self.list.add(label)
        self.picked = False
        if self.suggestions:
            self.list.show_all()
        else:
            self.list.hide()

    def _names(self, text: str) -> list[tuple[str, str]]:
        needle = text.strip().lower()
        names = self.stream.store.recent_names(30)
        matching = [name for name in names if needle in name.lower() and name != text.strip()]
        return [(name, name) for name in matching[:6]]

    def _switch_points(self, text: str) -> list[tuple[str, str]]:
        if " " in text:
            return []
        try:
            part = self.stream.current()
        except StreamError:
            return []
        now = clock.now()
        spans = self.stream.store.spans(part.start, now)
        stamp = self.stream.profile.stamp
        typed = text[1:]
        result = []
        for run in evidence.switch_points(spans, part.start, now):
            ref = stamp(run.start)
            if typed and typed not in ref:
                continue
            shown = f"@{ref}  {evidence.describe(run.app, run.title, 56)}"
            result.append((shown, f"@{ref} "))
        return result

    def _move(self, step: int) -> None:
        if not self.suggestions:
            return
        row = self.list.get_selected_row()
        index = 0 if row is None and step > 0 else (row.get_index() + step if row else -1)
        index %= len(self.suggestions)
        self.list.select_row(self.list.get_row_at_index(index))
        self.picked = True

    def _complete(self, index: int | None = None) -> None:
        if not self.suggestions:
            return
        if index is None:
            row = self.list.get_selected_row()
            index = row.get_index() if row is not None else 0
        inserted = self.suggestions[index][1]
        self.entry.set_text(inserted)
        self.entry.grab_focus()
        self.entry.set_position(-1)

    # -- keys -------------------------------------------------------------------------------

    def _key(self, _window: Any, event: Any) -> bool:
        key = event.keyval
        if key == Gdk.KEY_Escape:
            self.close()
            return True
        if key in (Gdk.KEY_Down, Gdk.KEY_Up):
            self._move(1 if key == Gdk.KEY_Down else -1)
            return True
        if key in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
            self._complete()
            return True
        if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            if self.picked:
                was_ref = self.entry.get_text().startswith("@")
                self._complete()
                if was_ref:
                    return True  # an @ moment picked: now type what it was
            state = event.state
            mode = self.mode
            if state & Gdk.ModifierType.CONTROL_MASK:
                mode = "label-prev"
            elif state & Gdk.ModifierType.SHIFT_MASK:
                mode = "label"
            self._submit(mode)
            return True
        return False

    def _submit(self, mode: str) -> None:
        text = self.entry.get_text()
        try:
            outcome = entry.apply(self.stream, text, mode, clock.now())
        except (StreamError, StoreError, DaykeepError) as error:
            self._hint(str(error), error=True)
            return
        self.on_change()
        if outcome.keep_open:
            self.mode = "now"
            self.entry.set_text("")
            self._refresh_header()
            self._hint(f"{outcome.message}. What are you doing now? (Esc if nothing new)")
            return
        LOGGER.info("prompt: %s", outcome.message)
        self.close()


def run_standalone(stream: Stream, mode: str, prefill: str) -> None:
    """Show the prompt without the daemon (used when it is not running)."""
    GLib.set_prgname("tiki-toki")
    prompt = Prompt(stream, mode, prefill, on_close=Gtk.main_quit)
    prompt.show()
    Gtk.main()
