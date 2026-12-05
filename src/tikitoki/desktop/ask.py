"""The focus question: is the application you settled on part of what you intended?

It opens in the middle of the screen like the palette, and takes focus so you
answer it there and then: Y (yes), N (no: then say what you are doing now), or
Esc to leave it unanswered. Keys pressed in the first moment after it opens are
ignored, so a word you were typing cannot answer it. Unanswered, it goes away
by itself after a while.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkX11", "3.0")
from gi.repository import Gdk, GdkX11, GLib, Gtk  # noqa: E402

TIMEOUT = 20  # seconds before an unanswered question goes away
SETTLE_KEYS = 0.5  # seconds during which keys are ignored, so typing cannot answer it
CSS = b"""
.tt-ask { padding: 14px 16px; }
.tt-ask-hint { opacity: 0.6; font-size: smaller; }
.tt-ask-question { font-size: larger; }
"""


class Asker:
    def __init__(self) -> None:
        self.timer: int | None = None
        self.answer: Callable[[str], None] | None = None
        self.shown_at = 0.0

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        screen = Gdk.Screen.get_default()
        if screen is not None:
            Gtk.StyleContext.add_provider_for_screen(
                screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
        # The same kind of window as the palette: undecorated, above, centred.
        self.window = Gtk.Window(title="Tiki-Toki")
        self.window.set_decorated(False)
        self.window.set_keep_above(True)
        self.window.set_skip_taskbar_hint(True)
        self.window.set_skip_pager_hint(True)
        self.window.set_position(Gtk.WindowPosition.CENTER_ALWAYS)
        self.window.set_type_hint(Gdk.WindowTypeHint.DIALOG)
        self.window.connect("key-press-event", self._key)
        self.window.connect("delete-event", self._closed)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.get_style_context().add_class("tt-ask")
        self.title = Gtk.Label(xalign=0)
        self.question = Gtk.Label(xalign=0)
        self.question.set_line_wrap(True)
        self.question.set_max_width_chars(60)
        self.question.get_style_context().add_class("tt-ask-question")
        buttons = Gtk.Box(spacing=6)
        yes = Gtk.Button(label="Yes, it is")
        no = Gtk.Button(label="No…")
        for button in (yes, no):
            button.set_can_focus(False)  # Enter or Space must not answer by accident
        yes.connect("clicked", lambda _b: self._answered("yes"))
        no.connect("clicked", lambda _b: self._answered("no"))
        buttons.pack_end(no, False, False, 0)
        buttons.pack_end(yes, False, False, 0)
        hint = Gtk.Label(
            label="Y: yes  ·  N: no, then say what you are doing now  ·  Esc", xalign=0
        )
        hint.get_style_context().add_class("tt-ask-hint")
        for widget in (self.title, self.question, buttons, hint):
            box.pack_start(widget, False, False, 0)
        self.window.add(box)

    def ask(self, app: str, intent: str, answer: Callable[[str], None]) -> None:
        """Ask about `app`; `answer` gets yes, no, or none (no answer in time, or Esc).

        A new question replaces one still waiting, which counts as not answered.
        """
        if self.answer is not None:
            self._answered("none")
        self.answer = answer
        self.title.set_markup(f"<b>{GLib.markup_escape_text(app)}</b>")
        self.question.set_text(f"Is this part of “{intent}”?")
        self.window.show_all()
        self.shown_at = time.monotonic()
        gdk_window = self.window.get_window()
        stamp = Gtk.get_current_event_time()
        if gdk_window is not None and isinstance(gdk_window, GdkX11.X11Window):
            stamp = GdkX11.x11_get_server_time(gdk_window)
        self.window.present_with_time(stamp)
        self.timer = GLib.timeout_add_seconds(TIMEOUT, self._expired)

    def _key(self, _window: Any, event: Any) -> bool:
        if time.monotonic() - self.shown_at < SETTLE_KEYS:
            return True  # still the tail of what you were typing elsewhere
        key = Gdk.keyval_to_lower(event.keyval)
        if key == Gdk.KEY_y:
            self._answered("yes")
        elif key == Gdk.KEY_n:
            self._answered("no")
        elif key == Gdk.KEY_Escape:
            self._answered("none")
        return True  # nothing typed here goes anywhere else

    def _closed(self, *_: Any) -> bool:
        self._answered("none")
        return True  # hidden, kept for the next question

    def _expired(self) -> bool:
        self.timer = None
        self._answered("none")
        return GLib.SOURCE_REMOVE

    def _answered(self, answer: str) -> None:
        if self.timer is not None:
            GLib.source_remove(self.timer)
            self.timer = None
        callback, self.answer = self.answer, None
        self.window.hide()
        if callback is not None:
            callback(answer)
