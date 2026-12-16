"""The focus question: is the window you are on part of what you intended?

It opens in the middle of the screen like the palette, and takes focus so you
answer it there and then: Y (yes), N (no: then say what you are doing now),
C (close: the window goes and you are back where you were), or Esc to leave it
unanswered. In a juggle it asks which intention the window is for instead:
1, 2, … (one per intention), N for neither, C to close it, or Esc. It opens only
in a pause in your typing, and its keys stay dimmed and do nothing until you
have stopped typing for a moment (`quiet`), so a word you were typing cannot
answer it. Unanswered, it goes away by itself after a while.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkX11", "3.0")
from gi.repository import Gdk, GdkX11, GLib, Gtk  # noqa: E402

from ..quiet import KeyGuard  # noqa: E402

TIMEOUT = 20  # seconds before an unanswered question goes away
CSS = b"""
.tt-ask { padding: 14px 16px; }
.tt-ask-hint { opacity: 0.6; font-size: smaller; }
.tt-ask-question { font-size: larger; }
.tt-ask-waiting { opacity: 0.35; }
"""


# What a button or key answers: (answer, the intention it names in a juggle).
Answer = tuple[str, str | None]


class Asker:
    def __init__(self) -> None:
        self.timer: int | None = None
        self.answer: Callable[[str, str | None], None] | None = None
        self.keys: dict[int, Answer] = {}
        self.guard = KeyGuard()
        self.quiet_timer: int | None = None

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
        self.buttons = Gtk.Box(spacing=6)
        self.hint = Gtk.Label(xalign=0)
        self.hint.get_style_context().add_class("tt-ask-hint")
        for widget in (self.title, self.question, self.buttons, self.hint):
            box.pack_start(widget, False, False, 0)
        self.window.add(box)

    @property
    def showing(self) -> bool:
        """Whether a question is waiting for its answer."""
        return self.answer is not None

    def ask(self, app: str, intent: str, answer: Callable[[str], None]) -> None:
        """Ask about `app`'s window; `answer` gets yes, no, close, or none (no answer
        in time, or Esc)."""
        self._show(
            app, f"Is this part of “{intent}”?",
            [(Gdk.KEY_y, "Yes, it is", ("yes", None)), (Gdk.KEY_n, "No…", ("no", None)),
             (Gdk.KEY_c, "Close it", ("close", None))],
            "Y: yes  ·  N: no, then say what you are doing now  ·  "
            "C: close it, back to what you were on  ·  Esc",
            lambda said, _name: answer(said),
        )

    def ask_which(
        self, app: str, choices: tuple[str, ...], answer: Callable[[str, str | None], None]
    ) -> None:
        """In a juggle: which of `choices` is this window for? `answer` gets
        (yes, the intention), (no, None) for neither, (close, None), or (none, None)."""
        options: list[tuple[int, str, Answer]] = [
            (Gdk.KEY_1 + index, f"{index + 1}  {name}", ("yes", name))
            for index, name in enumerate(choices[:9])
        ]
        options.append((Gdk.KEY_n, "Neither…", ("no", None)))
        options.append((Gdk.KEY_c, "Close it", ("close", None)))
        last = min(len(choices), 9)
        self._show(
            app, "Which of these is this window for?", options,
            f"1–{last}: that one, for as long as you juggle it  ·  "
            "N: neither, then say what you are doing now  ·  C: close it  ·  Esc",
            answer,
        )

    def _show(
        self,
        app: str,
        question: str,
        options: list[tuple[int, str, Answer]],
        hint: str,
        answer: Callable[[str, str | None], None],
    ) -> None:
        """A new question replaces one still waiting, which counts as not answered."""
        if self.answer is not None:
            self._answered("none")
        self.answer = answer
        self.keys = {key: said for key, _label, said in options}
        self.title.set_markup(f"<b>{GLib.markup_escape_text(app)}</b>")
        self.question.set_text(question)
        self.hint.set_text(hint)
        for child in self.buttons.get_children():
            self.buttons.remove(child)
        # A row of buttons, or a column once there are more than fit beside each other.
        many = len(options) > 3
        self.buttons.set_orientation(
            Gtk.Orientation.VERTICAL if many else Gtk.Orientation.HORIZONTAL
        )
        for _key, label, said in options if many else reversed(options):
            button = Gtk.Button(label=label)
            button.set_can_focus(False)  # Enter or Space must not answer by accident
            if many:
                child = button.get_child()
                if isinstance(child, Gtk.Label):
                    child.set_xalign(0)
            button.connect("clicked", lambda _b, said=said: self._answered(*said))
            (self.buttons.pack_start if many else self.buttons.pack_end)(
                button, False, False, 0
            )
        self.window.show_all()
        self.guard.start()
        self._wait_for_quiet()
        gdk_window = self.window.get_window()
        stamp = Gtk.get_current_event_time()
        if gdk_window is not None and isinstance(gdk_window, GdkX11.X11Window):
            stamp = GdkX11.x11_get_server_time(gdk_window)
        self.window.present_with_time(stamp)
        self.timer = GLib.timeout_add_seconds(TIMEOUT, self._expired)

    def _key(self, _window: Any, event: Any) -> bool:
        if not self.guard.press():
            self._wait_for_quiet()
            return True  # still what you were typing elsewhere
        key = Gdk.keyval_to_lower(event.keyval)
        if Gdk.KEY_KP_1 <= key <= Gdk.KEY_KP_9:
            key = Gdk.KEY_1 + key - Gdk.KEY_KP_1
        if key in self.keys:
            self._answered(*self.keys[key])
        elif key == Gdk.KEY_Escape:
            self._answered("none")
        return True  # nothing typed here goes anywhere else

    def _wait_for_quiet(self) -> None:
        """Dim the answers until keys count, then show them as usual."""
        for widget in (self.buttons, self.hint):
            widget.get_style_context().add_class("tt-ask-waiting")
        if self.quiet_timer is not None:
            GLib.source_remove(self.quiet_timer)
        self.quiet_timer = GLib.timeout_add(int(self.guard.left() * 1000) + 20, self._quiet)

    def _quiet(self) -> bool:
        self.quiet_timer = None
        if not self.guard.ready():
            self._wait_for_quiet()
            return GLib.SOURCE_REMOVE
        for widget in (self.buttons, self.hint):
            widget.get_style_context().remove_class("tt-ask-waiting")
        return GLib.SOURCE_REMOVE

    def _closed(self, *_: Any) -> bool:
        self._answered("none")
        return True  # hidden, kept for the next question

    def _expired(self) -> bool:
        self.timer = None
        self._answered("none")
        return GLib.SOURCE_REMOVE

    def _answered(self, answer: str, name: str | None = None) -> None:
        if self.timer is not None:
            GLib.source_remove(self.timer)
            self.timer = None
        if self.quiet_timer is not None:
            GLib.source_remove(self.quiet_timer)
            self.quiet_timer = None
        callback, self.answer = self.answer, None
        self.window.hide()
        if callback is not None:
            callback(answer, name)
