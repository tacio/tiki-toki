"""The plan panel: your planned tasks down one side of a monitor, always in view.

It shows the slice you are in and its timebox, and the plan list in your order,
with the plan you are on highlighted. It is for glancing: you add and start
plans in the palette (Right Win or Ctrl+Alt+Z, P). It never starts anything. Click the
header (or More → Fold plan panel) to fold it into a thin strip that shows only
the time left.

Keys in the list: Space toggles done, Delete removes, Alt+Up/Down moves.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

from .. import clock, report  # noqa: E402
from ..actions import HOTKEY_LABEL  # noqa: E402
from ..plan import PlanList  # noqa: E402
from ..store import Plan  # noqa: E402
from ..stream import Stream, StreamError  # noqa: E402
from . import placement, strut  # noqa: E402

LOGGER = logging.getLogger(__name__)
WIDTH = 250
FOLDED = 30
CSS = b"""
.tt-panel { padding: 8px 8px 6px 8px; }
.tt-panel-title { font-weight: bold; }
.tt-panel-now { opacity: 0.85; }
.tt-panel-over { color: #c01c28; }
.tt-panel-soon { color: #c64600; font-weight: bold; }
.tt-panel-hint { opacity: 0.55; font-size: smaller; }
.tt-panel-on { font-weight: bold; }
.tt-panel-done { opacity: 0.5; }
"""


class Panel:
    def __init__(
        self,
        stream: Stream,
        where: Callable[[], placement.Spot],
        on_change: Callable[[], None] = lambda: None,
    ) -> None:
        self.stream = stream
        self.store = stream.store
        self.profile = stream.profile
        self.plans = PlanList(stream.store, stream.profile)
        self.where = where
        self.side = where().side
        self.on_change = on_change
        self.folded = self.store.get_meta("panel_folded") == "yes"
        self.shown: list[Plan] = []
        self.seen: tuple[Any, ...] | None = None
        # In a juggle, the intention of the focused window (the daemon keeps it).
        self.focus: str | None = None
        self.edge: strut.Edge | None = None
        self.geometry: tuple[int, int, int, int] = (0, 0, WIDTH, 600)  # x, y, w, h of monitor

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        screen = Gdk.Screen.get_default()
        if screen is not None:
            Gtk.StyleContext.add_provider_for_screen(
                screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

        self.window = Gtk.Window(title="Tiki-Toki plan")
        self.window.set_decorated(False)
        self.window.set_type_hint(Gdk.WindowTypeHint.DOCK)
        self.window.set_skip_taskbar_hint(True)
        self.window.set_skip_pager_hint(True)
        self.window.set_keep_above(True)
        self.window.stick()
        self.window.connect("realize", lambda _w: self._reserve())
        self.window.connect("delete-event", lambda *_: True)  # it folds, it does not close

        self.stack = Gtk.Stack()
        self.stack.set_hhomogeneous(False)  # folded, it is only as wide as the strip
        self.stack.add_named(self._build_open(), "open")
        self.stack.add_named(self._build_folded(), "folded")
        self.window.add(self.stack)

    # -- building -------------------------------------------------------------------

    def _build_open(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.get_style_context().add_class("tt-panel")

        header = Gtk.EventBox()
        header.connect("button-press-event", lambda *_: self.toggle())
        row = Gtk.Box(spacing=6)
        title = Gtk.Label(label="Plan", xalign=0)
        title.get_style_context().add_class("tt-panel-title")
        fold = Gtk.Label(label="›" if self.side == "right" else "‹")
        row.pack_start(title, True, True, 0)
        row.pack_end(fold, False, False, 0)
        header.add(row)
        header.set_tooltip_text("Fold the panel")

        self.now_label = Gtk.Label(xalign=0)
        self.now_label.set_line_wrap(True)
        self.now_label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.now_label.get_style_context().add_class("tt-panel-now")

        self.list = Gtk.ListBox()
        self.list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.list.connect("key-press-event", self._list_key)
        self.list.set_placeholder(self._placeholder())
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.add(self.list)

        self.hint = Gtk.Label(xalign=0)
        self.hint.set_line_wrap(True)
        self.hint.get_style_context().add_class("tt-panel-hint")
        self._hint()

        box.pack_start(header, False, False, 0)
        box.pack_start(self.now_label, False, False, 0)
        box.pack_start(Gtk.Separator(), False, False, 2)
        box.pack_start(scroller, True, True, 0)
        box.pack_start(self.hint, False, False, 0)
        return box

    @staticmethod
    def _placeholder() -> Gtk.Widget:
        label = Gtk.Label(label=f"Nothing planned.\nAdd plans: {HOTKEY_LABEL}, P, A.")
        label.set_justify(Gtk.Justification.CENTER)
        label.set_line_wrap(True)
        label.get_style_context().add_class("tt-panel-hint")
        label.show()
        return label

    def _build_folded(self) -> Gtk.Widget:
        strip = Gtk.EventBox()
        strip.connect("button-press-event", lambda *_: self.toggle())
        strip.set_tooltip_text("Open the plan panel")
        self.folded_label = Gtk.Label()
        self.folded_label.set_angle(90 if self.side == "right" else 270)
        self.folded_label.set_valign(Gtk.Align.START)
        self.folded_label.set_margin_top(10)
        strip.add(self.folded_label)
        return strip

    # -- placing ----------------------------------------------------------------------

    def start(self) -> None:
        self._place()
        self.update(clock.now(), rebuild=True)
        self.window.show_all()
        self.stack.set_visible_child_name("folded" if self.folded else "open")

    def _place(self) -> None:
        spot = self.where()
        geometry, area = spot.monitor.get_geometry(), spot.monitor.get_workarea()
        width = FOLDED if self.folded else WIDTH
        x = geometry.x + geometry.width - width if self.side == "right" else geometry.x
        self.geometry = (x, area.y, width, area.height)
        # Windows keep clear of it only at an edge of the whole screen.
        self.edge = (
            strut.Edge(self.side, width, area.y, area.y + area.height - 1)
            if spot.outer
            else None
        )
        self.window.set_size_request(width, area.height)
        self.window.resize(width, area.height)
        self.window.move(x, area.y)
        self._reserve()

    def _reserve(self) -> None:
        gdk_window = self.window.get_window()
        if gdk_window is None or not hasattr(gdk_window, "get_xid"):
            return
        strut.reserve(gdk_window.get_xid(), self.edge)

    @property
    def width(self) -> int:
        return FOLDED if self.folded else WIDTH

    def toggle(self) -> bool:
        """Fold or open; returns whether it is open now."""
        self.folded = not self.folded
        self.store.set_meta("panel_folded", "yes" if self.folded else "no")
        self.stack.set_visible_child_name("folded" if self.folded else "open")
        self._place()
        self.update(clock.now())
        if not self.folded:
            self.window.present()
        return not self.folded

    # -- showing ----------------------------------------------------------------------

    def update(self, now: int, rebuild: bool = False) -> None:
        try:
            part = self.stream.current()
        except StreamError:
            self.now_label.set_text("the stream has not started")
            self.folded_label.set_text("·")
            return
        duration = self.profile.duration
        name = report.short_name(part, self.focus) if part.name else (
            "away" if part.presence == "away" else "·"
        )
        if part.presence == "interrupted":
            name = "interrupted"
        left = part.left(now) if part.presence == "here" else None
        context = self.now_label.get_style_context()
        if left is None:
            line, short = f"{name}  {duration(part.length(now))}", duration(part.length(now))
        elif left >= 0:
            line, short = f"{name}  {duration(left)} left", duration(left)
        else:
            line, short = f"{name}  over by {duration(-left)}", f"+{duration(-left)}"
        (context.add_class if left is not None and left < 0 else context.remove_class)(
            "tt-panel-over"
        )
        soon = left is not None and report.nearly_up(self.stream, left)
        (context.add_class if soon else context.remove_class)("tt-panel-soon")
        self.now_label.set_text(line)
        self.folded_label.set_text(short)
        shown = self.plans.shown(now)
        # In a juggle the plan you are on is the one of the focused window, if any.
        on = self.focus or part.intent
        seen = (tuple((p.id, p.updated_at) for p in shown), on)
        if rebuild or seen != self.seen:
            self.seen = seen
            self._fill(shown, on)

    def _fill(self, shown: list[Plan], intent: str | None) -> None:
        selected = self.list.get_selected_row()
        keep = self.shown[selected.get_index()].id if selected is not None and self.shown else None
        for row in self.list.get_children():
            self.list.remove(row)
        self.shown = shown
        on = PlanList.matching(shown, intent)
        for plan in shown:
            row = Gtk.Box(spacing=6)
            check = Gtk.CheckButton()
            check.set_active(plan.done_at is not None)
            check.connect("toggled", lambda button, p=plan: self._done(p, button.get_active()))
            # Tags take room the strip has not got.
            words = self.plans.describe(plan, with_tags=False)
            text = Gtk.Label(label=words, xalign=0)
            text.set_line_wrap(True)
            text.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
            if plan.done_at is not None:
                text.set_markup(f"<s>{GLib.markup_escape_text(words)}</s>")
                text.get_style_context().add_class("tt-panel-done")
            if on is not None and plan.id == on.id:
                text.get_style_context().add_class("tt-panel-on")
                text.set_text(f"▸ {words}")
            row.pack_start(check, False, False, 0)
            row.pack_start(text, True, True, 0)
            self.list.add(row)
        self.list.show_all()
        if keep is not None:
            for index, plan in enumerate(shown):
                if plan.id == keep:
                    self.list.select_row(self.list.get_row_at_index(index))

    def _hint(self) -> None:
        self.hint.set_text(
            f"Add, start and switch: {HOTKEY_LABEL}.\nSpace done · Del removes · Alt+↑↓ moves"
        )

    # -- changing ---------------------------------------------------------------------

    def _changed(self) -> None:
        self._hint()
        self.update(clock.now(), rebuild=True)
        self.on_change()

    def _done(self, plan: Plan, done: bool) -> None:
        if (plan.done_at is not None) == done:
            return
        self.plans.done(plan, clock.now(), done)

        def later() -> bool:
            self._changed()
            return GLib.SOURCE_REMOVE

        GLib.idle_add(later)  # not while the button is still toggling

    def _list_key(self, _list: Any, event: Any) -> bool:
        row = self.list.get_selected_row()
        if row is None or not self.shown:
            return False
        plan = self.shown[row.get_index()]
        key = event.keyval
        if key == Gdk.KEY_Delete:
            self.plans.remove(plan)
            self._changed()
            return True
        if key == Gdk.KEY_space:
            self._done(plan, plan.done_at is None)
            return True
        if event.state & Gdk.ModifierType.MOD1_MASK and key in (Gdk.KEY_Up, Gdk.KEY_Down):
            if plan.done_at is not None:
                return True
            index = [p.id for p in self.plans.open()].index(plan.id)
            self.plans.move(plan, index + (-1 if key == Gdk.KEY_Up else 1))
            self._changed()
            return True
        return False
