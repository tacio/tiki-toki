"""Which window has focus, kept as spans of window evidence (event-driven via Wnck).

A span records the application, the title (when kept) and the X window id, so
two windows of the same application (two terminals, two browser windows) are
told apart: focus checks ask about windows, not applications. A dialog counts as
the window it belongs to (a Save dialog is still the editor), so it is never
asked about. A window opened while the service runs is noted, and the first
time it has focus it is reported at once, without waiting to see you settle.
"""

from __future__ import annotations

import contextlib
import logging
import os
from collections.abc import Callable
from typing import Any

from gi.repository import GLib, Wnck

from ..config import Settings
from ..store import Store

LOGGER = logging.getLogger(__name__)

# A window focused for less than this is rewritten in place by whatever follows.
SLIVER = 2
# An application kept in focus this long is one you settled on, not one you passed.
SETTLE = 3


class WindowWatcher:
    def __init__(
        self,
        store: Store,
        now: Callable[[], int],
        settings: Settings,
        # Called with (app, window id) once you settled on a window, or at once
        # for a window just opened.
        on_settled: Callable[[str, int | None], None] = lambda app, window: None,
    ) -> None:
        self.store = store
        self.now = now
        self.settings = settings
        self.on_settled = on_settled
        self.settling: int | None = None  # GLib source waiting to call on_settled
        self.paused = False
        self.span: int | None = None
        self.span_start = 0
        self.identity: tuple[str, str | None, int | None] | None = None  # app, title, xid
        self.previous: int | None = None  # the window in focus before this one
        self.opened: dict[int, int] = {}  # xid -> when it was opened, if seen
        self.unseen: set[int] = set()  # opened, never in focus yet
        self.window: Any = None
        self.name_handler: int | None = None
        self.screen = Wnck.Screen.get_default()

    def start(self) -> bool:
        if self.screen is None:
            LOGGER.warning("no Wnck screen; window evidence is off")
            return False
        self.screen.force_update()
        self.screen.connect("active-window-changed", self._active_changed)
        self.screen.connect("window-opened", self._window_opened)
        self.screen.connect("window-closed", self._window_closed)
        self._follow(self.screen.get_active_window())
        return True

    def _follow(self, window: Any) -> None:
        if self.window is not None and self.name_handler is not None:
            with contextlib.suppress(TypeError):
                self.window.disconnect(self.name_handler)
        self.window, self.name_handler = window, None
        if window is not None:
            self.name_handler = window.connect("name-changed", lambda _w: self.observe())
        self.observe()

    def _active_changed(self, screen: Any, _previous: Any) -> None:
        self._follow(screen.get_active_window())

    def _window_opened(self, _screen: Any, window: Any) -> None:
        if window.get_transient() is None:  # a dialog is its window's, not a new one
            xid = window.get_xid()
            self.opened[xid] = self.now()
            self.unseen.add(xid)

    def _window_closed(self, _screen: Any, window: Any) -> None:
        xid = window.get_xid()
        self.opened.pop(xid, None)
        self.unseen.discard(xid)

    def opened_at(self, window: int | None) -> int | None:
        """When this window was opened, if the service saw it open."""
        return None if window is None else self.opened.get(window)

    @staticmethod
    def _top(window: Any) -> Any:
        """The window a dialog belongs to (following dialogs of dialogs), else itself."""
        for _ in range(8):
            parent = window.get_transient()
            if parent is None:
                break
            window = parent
        return window

    def _identify(self) -> tuple[str, str | None, int | None] | None:
        window = self.window
        if window is None:
            # Nothing has focus, as for a moment between our question closing and
            # the palette opening: no evidence of anything, so focus stays on the
            # window you came from (else coming back to it would ask about it again).
            return self.identity
        if window.get_pid() == os.getpid():
            # Our own palette: you are still on what you were doing.
            return self.identity
        group, instance = window.get_class_group_name(), window.get_class_instance_name()
        if self.settings.ignores(group, instance):
            # The menu, a volume or bluetooth applet: no evidence of anything,
            # so focus stays on the window you came from.
            return self.identity
        app = group or instance or "?"
        title = window.get_name() if self.settings.keeps_title(group, instance) else None
        return app, title, self._top(window).get_xid()

    def focused(self) -> tuple[str, int | None] | None:
        """The application and window id in focus, None while away or before any."""
        if self.paused or self.identity is None:
            return None
        return self.identity[0], self.identity[2]

    def observe(self) -> None:
        now = self.now()
        identity = None if self.paused else self._identify()
        if identity == self.identity:
            return
        if (
            identity is not None
            and (self.identity is None or identity[::2] != self.identity[::2])
            and self._workplace()
        ):
            xid = identity[2]
            fresh = xid is not None and xid in self.unseen
            self._settle(identity[0], xid, 0 if fresh else SETTLE)
        if identity is not None and identity[2] is not None:
            self.unseen.discard(identity[2])
        if (
            identity is not None
            and self.identity is not None
            and identity[2] != self.identity[2]
        ):
            self.previous = self.identity[2]
        with self.store.transaction():
            if self.span is not None and identity is not None and now - self.span_start < SLIVER:
                self.store.retitle_span(self.span, *identity)
                self.identity = identity
                return
            self._close(now)
            if identity is not None:
                self.span = self.store.open_span(now, *identity)
                self.span_start = now
            self.identity = identity

    def _workplace(self) -> bool:
        """Whether the focused window is somewhere you work: an ordinary window or a
        dialog of one (not the desktop, a panel, a menu or a splash screen)."""
        if self.window is None:
            return False
        return self._top(self.window).get_window_type() == Wnck.WindowType.NORMAL

    def _settle(self, app: str, window: int | None, delay: int = SETTLE) -> None:
        """Call on_settled if focus is still on this window after `delay` seconds."""
        if self.settling is not None:
            GLib.source_remove(self.settling)

        def settled() -> bool:
            self.settling = None
            if self.focused() == (app, window):
                self.on_settled(app, window)
            return GLib.SOURCE_REMOVE

        self.settling = GLib.timeout_add_seconds(delay, settled)

    def _close(self, now: int) -> None:
        if self.span is not None:
            self.store.extend_span(self.span, now)
        self.span = None

    def recheck(self) -> None:
        """Settle again on the window in focus (a slice just began: is it part of it?)."""
        focused = self.focused()
        if focused is not None and self._workplace():
            self._settle(*focused)

    def close(self, window: int, stamp: int) -> None:
        """Close `window` and go back to the one you were on before it, if still open."""
        target = Wnck.Window.get(window)
        back = Wnck.Window.get(self.previous) if self.previous not in (None, window) else None
        if target is not None:
            target.close(stamp)
        if back is not None:
            back.activate(stamp)

    def ignore_changed(self, settings: Settings) -> None:
        """The ignore list changed: stop keeping the window in focus if it is now on it."""
        self.settings = settings
        if self.identity is not None and settings.ignores(self.identity[0]):
            with self.store.transaction():
                self._close(self.now())
            self.identity = None
        self.observe()

    def extend(self) -> None:
        if self.span is not None:
            self.store.extend_span(self.span, self.now())

    def pause(self) -> None:
        """You left: stop attributing focus until you are back."""
        if not self.paused:
            self.paused = True
            self.observe()

    def resume(self) -> None:
        if self.paused:
            self.paused = False
            self.observe()

    def stop(self) -> None:
        with self.store.transaction():
            self._close(self.now())
        self.identity = None
