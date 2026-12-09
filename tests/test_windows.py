from __future__ import annotations

import os
from typing import Any

import pytest

from tikitoki.config import Settings
from tikitoki.store import Store

gi = pytest.importorskip("gi")
try:
    gi.require_version("Wnck", "3.0")
    from gi.repository import Wnck
except (ValueError, ImportError):
    pytest.skip("no Wnck", allow_module_level=True)

from tikitoki.desktop.windows import WindowWatcher  # noqa: E402


class FakeWindow:
    def __init__(self, app: str, xid: int, pid: int = 1) -> None:
        self.app, self.xid, self.pid = app, xid, pid

    def get_pid(self) -> int:
        return self.pid

    def get_class_group_name(self) -> str:
        return self.app

    def get_class_instance_name(self) -> str:
        return self.app.lower()

    def get_name(self) -> str:
        return f"{self.app} window"

    def get_xid(self) -> int:
        return self.xid

    def get_window_type(self) -> Any:
        return Wnck.WindowType.NORMAL


def test_nothing_in_focus_between_our_windows_keeps_you_where_you_were(
    store: Store, settings: Settings, day_start: int
) -> None:
    """Answering No closes the question; for a moment no window has focus before
    the palette opens. Coming back to the same browser must not ask about it again."""
    clock = [day_start]
    watcher = WindowWatcher(store, lambda: clock[0], settings)
    settled: list[tuple[str, int | None, bool]] = []
    watcher._settle = lambda app, window, new: settled.append((app, window, new))  # type: ignore[method-assign]

    def focus(window: FakeWindow | None, at: int) -> None:
        clock[0] = day_start + at
        watcher.window = window
        watcher.observe()

    brave = FakeWindow("Brave-browser", 42)
    focus(brave, 0)
    assert settled == [("Brave-browser", 42, True)]
    focus(None, 10)  # the question closes
    focus(FakeWindow("Tiki-Toki", 7, pid=os.getpid()), 10)  # the palette
    focus(brave, 25)  # the palette closes on the new slice
    assert settled == [("Brave-browser", 42, True)]
    assert watcher.focused() == ("Brave-browser", 42)
    # One span covers it all, so the new slice is known to have begun in Brave.
    watcher.extend()
    spans = store.spans(day_start + 20, day_start + 21)
    assert [(s.app, s.window) for s in spans] == [("Brave-browser", 42)]
