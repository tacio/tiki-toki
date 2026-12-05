"""Which window has focus, kept as spans of window evidence (event-driven via Wnck)."""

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
        on_settled: Callable[[str], None] = lambda app: None,
    ) -> None:
        self.store = store
        self.now = now
        self.settings = settings
        self.on_settled = on_settled
        self.settling: int | None = None  # GLib source waiting to call on_settled
        self.paused = False
        self.span: int | None = None
        self.span_start = 0
        self.identity: tuple[str, str | None] | None = None
        self.window: Any = None
        self.name_handler: int | None = None
        self.screen = Wnck.Screen.get_default()

    def start(self) -> bool:
        if self.screen is None:
            LOGGER.warning("no Wnck screen; window evidence is off")
            return False
        self.screen.force_update()
        self.screen.connect("active-window-changed", self._active_changed)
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

    def _identify(self) -> tuple[str, str | None] | None:
        window = self.window
        if window is None:
            return None
        if window.get_pid() == os.getpid():
            # Our own palette: you are still on what you were doing.
            return self.identity
        group, instance = window.get_class_group_name(), window.get_class_instance_name()
        app = group or instance or "?"
        title = window.get_name() if self.settings.keeps_title(group, instance) else None
        return app, title

    def observe(self) -> None:
        now = self.now()
        identity = None if self.paused else self._identify()
        if identity == self.identity:
            return
        if (
            identity is not None
            and (self.identity is None or identity[0] != self.identity[0])
            and self._workplace()
        ):
            self._settle(identity[0])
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
        """Whether the focused window is somewhere you work (not the desktop or a panel)."""
        if self.window is None:
            return False
        kind = self.window.get_window_type()
        return kind not in (Wnck.WindowType.DESKTOP, Wnck.WindowType.DOCK)

    def _settle(self, app: str) -> None:
        """Call on_settled(app) if focus is still on `app` after SETTLE seconds."""
        if self.settling is not None:
            GLib.source_remove(self.settling)

        def settled() -> bool:
            self.settling = None
            if not self.paused and self.identity is not None and self.identity[0] == app:
                self.on_settled(app)
            return GLib.SOURCE_REMOVE

        self.settling = GLib.timeout_add_seconds(SETTLE, settled)

    def _close(self, now: int) -> None:
        if self.span is not None:
            self.store.extend_span(self.span, now)
        self.span = None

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
