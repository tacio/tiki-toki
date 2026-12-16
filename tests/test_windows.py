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

    def get_transient(self) -> Any:
        return self.parent

    parent: FakeWindow | None = None


def watching(store: Store, settings: Settings, day_start: int) -> tuple[
    WindowWatcher, list[tuple[str, int | None, int]], Any
]:
    """A watcher whose settling is recorded as (app, window, delay), and a way to
    focus a window at a moment of the day."""
    clock = [day_start]
    watcher = WindowWatcher(store, lambda: clock[0], settings)
    settled: list[tuple[str, int | None, int]] = []
    watcher._settle = (  # type: ignore[method-assign]
        lambda app, window, delay=3: settled.append((app, window, delay))
    )

    def focus(window: FakeWindow | None, at: int) -> None:
        clock[0] = day_start + at
        watcher.window = window
        watcher.observe()

    return watcher, settled, focus


def test_nothing_in_focus_between_our_windows_keeps_you_where_you_were(
    store: Store, settings: Settings, day_start: int
) -> None:
    """Answering No closes the question; for a moment no window has focus before
    the palette opens. Coming back to the same browser must not ask about it again."""
    watcher, settled, focus = watching(store, settings, day_start)
    brave = FakeWindow("Brave-browser", 42)
    focus(brave, 0)
    assert settled == [("Brave-browser", 42, 3)]
    focus(None, 10)  # the question closes
    focus(FakeWindow("Tiki-Toki", 7, pid=os.getpid()), 10)  # the palette
    focus(brave, 25)  # the palette closes on the new slice
    assert settled == [("Brave-browser", 42, 3)]
    assert watcher.focused() == ("Brave-browser", 42)
    # One span covers it all, so the new slice is known to have begun in Brave.
    watcher.extend()
    spans = store.spans(day_start + 20, day_start + 21)
    assert [(s.app, s.window) for s in spans] == [("Brave-browser", 42)]


def test_a_window_just_opened_is_reported_at_once(
    store: Store, settings: Settings, day_start: int
) -> None:
    watcher, settled, focus = watching(store, settings, day_start)
    old = FakeWindow("Mate-terminal", 1)
    focus(old, 0)
    new = FakeWindow("Mate-terminal", 2)
    watcher._window_opened(None, new)
    assert watcher.opened_at(2) == day_start
    focus(new, 5)
    assert settled[-1] == ("Mate-terminal", 2, 0)  # no waiting to see you settle
    focus(old, 10)
    focus(new, 15)
    assert settled[-1] == ("Mate-terminal", 2, 3)  # seen before: settle as usual
    assert watcher.previous == 1
    watcher._window_closed(None, new)
    assert watcher.opened_at(2) is None


def test_a_dialog_is_the_window_it_belongs_to(
    store: Store, settings: Settings, day_start: int
) -> None:
    watcher, settled, focus = watching(store, settings, day_start)
    editor = FakeWindow("Gedit", 5)
    focus(editor, 0)
    save = FakeWindow("Gedit", 6)
    save.parent = editor
    watcher._window_opened(None, save)  # not a new window
    assert watcher.opened_at(6) is None
    focus(save, 5)
    assert settled == [("Gedit", 5, 3)]  # nothing new to ask about
    assert watcher.focused() == ("Gedit", 5)
