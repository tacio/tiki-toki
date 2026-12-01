"""Which window has focus, kept as spans of window evidence (event-driven via Wnck)."""

from __future__ import annotations

import contextlib
import logging
import os
from collections.abc import Callable
from typing import Any

from gi.repository import Wnck

from ..config import Settings
from ..store import Store

LOGGER = logging.getLogger(__name__)

# A window focused for less than this is rewritten in place by whatever follows.
SLIVER = 2


class WindowWatcher:
    def __init__(self, store: Store, now: Callable[[], int], settings: Settings) -> None:
        self.store = store
        self.now = now
        self.settings = settings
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
            # Our own prompt or today's view: you are still on what you were doing.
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
