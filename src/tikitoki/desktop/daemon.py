"""`tt daemon`: the background service that keeps the stream on this desktop.

One GLib main loop, one thread. It cuts the stream when you leave and come
back, keeps window evidence, shows the panel icon, answers the control socket
(`tt prompt` from the hotkey opens the palette). It asks only about what comes
next: when a slice at the machine has no intention, and when a timebox is up,
by opening the palette with the reason; shortly before a timebox is up it
says so with a notification. It never asks about time away, and never cuts
for you; what you do next is for you to say.

Whatever opens by itself waits for a pause in your typing, and then ignores
keys until you have stopped for a moment (`quiet`), so a word you were typing
elsewhere cannot answer it.
"""

from __future__ import annotations

import fcntl
import logging
import os
import signal
import socket
import time
from collections.abc import Callable
from dataclasses import replace
from typing import IO, Any

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Wnck", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from .. import clock, control, quiet, report  # noqa: E402
from ..config import Paths, Settings  # noqa: E402
from ..daykeep import Profile  # noqa: E402
from ..focus import Checker, Question  # noqa: E402
from ..presence import Back, Presence, Returned  # noqa: E402
from ..store import Store  # noqa: E402
from ..stream import Stream, StreamError  # noqa: E402
from . import placement, sound  # noqa: E402
from .ask import Asker  # noqa: E402
from .logind import Logind  # noqa: E402
from .notify import Notifier  # noqa: E402
from .palette import Palette  # noqa: E402
from .panel import Panel  # noqa: E402
from .tray import Tray, TrayActions  # noqa: E402
from .windows import WindowWatcher  # noqa: E402
from .xidle import XIdle  # noqa: E402

LOGGER = logging.getLogger("tikitoki")
TICK = 2
HEARTBEAT = 30
REFRESH = 5
WAITING_POLL_MS = 250  # how often what waits to open checks for a pause in your typing


class Daemon:
    def __init__(self, paths: Paths, profile: Profile, settings: Settings) -> None:
        self.paths = paths
        self.profile = profile
        self.settings = settings
        self.store = Store(paths.database)
        self.stream = Stream(self.store, profile, settings)
        self.presence = Presence(self.stream, settings)
        self.asking_on = True
        self.asked_blank: set[str] = set()  # marks already asked what they are for
        self.timed_up: set[tuple[str, int]] = set()  # (mark, box) already told it is up
        self.warned: set[tuple[str, int]] = set()  # (mark, box) already told it is nearly up
        self.asked_back: Back | None = None  # the last return from an interruption asked about
        self.slice_seen: str | None = None  # the mark whose window was last asked about
        # (slice, window) of the last No: the next slice may be named from that window.
        self.left_for: tuple[str, int | None] | None = None
        self.back_shown: Back | None = None  # the one the open palette asks about
        # What waits for a pause in your typing to open: kind -> (since, open it).
        self.waiting: dict[str, tuple[float, Callable[[], None]]] = {}
        self.waiting_timer: int | None = None
        self.palette: Palette | None = None
        self.panel: Panel | None = None
        self.server: socket.socket | None = None
        self.lock: IO[str] | None = None

    # -- lifecycle ----------------------------------------------------------------------

    def run(self) -> None:
        self.lock = open(self.paths.lock_file, "w")  # noqa: SIM115 - held while running
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise control.ControlError("tiki-toki is already running") from error
        self.server = control.bind(self.paths.socket)
        alive = self.store.get_meta("last_alive")
        self.presence.start(clock.now(), int(alive) if alive else None)
        self._heartbeat()

        self.idle = XIdle()
        self.checker = Checker(self.store, self.settings)
        self.asker = Asker()
        self.windows = WindowWatcher(
            self.store, clock.now, self.settings, on_settled=self._settled
        )
        self.windows.start()
        self.notifier = Notifier()
        self.tray = Tray(
            TrayActions(
                open=self.show_palette,
                status=self._status_text,
                asking=self.asking,
                set_asking=self.set_asking,
            )
        )
        self.tray.start()
        if self.settings.panel:
            self.panel = Panel(self.stream, self._spot, on_change=self.changed)
            self.panel.start()
        # Started last: it reports the current lock state straight away.
        self.logind = Logind(self._locked, self._sleeping)
        self.logind.start()

        GLib.io_add_watch(self.server.fileno(), GLib.PRIORITY_DEFAULT, GLib.IOCondition.IN,
                          self._accept)
        GLib.timeout_add_seconds(TICK, self._guard(self._tick))
        GLib.timeout_add_seconds(HEARTBEAT, self._guard(self._heartbeat))
        GLib.timeout_add_seconds(REFRESH, self._guard(self.refresh))
        for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            GLib.unix_signal_add(GLib.PRIORITY_HIGH, number, self._quit)
        display = Gdk.Display.get_default()
        if display is not None:
            display.connect("closed", lambda *_: self._quit())
        self._tick()
        self.refresh()
        LOGGER.info("keeping the stream in %s", self.paths.database)
        try:
            Gtk.main()
        finally:
            self._shutdown()

    def _quit(self, *_: Any) -> bool:
        Gtk.main_quit()
        return GLib.SOURCE_REMOVE

    def _shutdown(self) -> None:
        now = clock.now()
        try:
            self.presence.stop(now)
            self.windows.stop()
            self.store.set_meta("last_alive", str(now))
        finally:
            self.logind.stop()
            if self.server is not None:
                self.server.close()
                self.paths.socket.unlink(missing_ok=True)
            self.store.close()
            LOGGER.info("stopped at %s", self.profile.stamp(now))

    @staticmethod
    def _guard(callback: Any) -> Any:
        def safe(*args: Any) -> bool:
            try:
                callback(*args)
            except Exception:
                LOGGER.exception("%s failed", getattr(callback, "__name__", callback))
            return GLib.SOURCE_CONTINUE

        return safe

    # -- observation ------------------------------------------------------------------------

    def _tick(self) -> bool:
        now = clock.now()
        returned = self.presence.tick(now, self.idle.seconds())
        self._after_presence(returned)
        self._ask(now)
        self._new_slice()
        return True

    def _new_slice(self) -> None:
        """A slice just began: is the window you are on part of it? It may be left
        over from what you did before. Not when you said No to this window and
        named the new slice from there: that is what it is for."""
        if not self.stream.started():
            return
        mark = self.stream.current().mark.id
        if mark == self.slice_seen:
            return
        before, self.slice_seen = self.slice_seen, mark
        focused = self.windows.focused()
        left_for, self.left_for = self.left_for, None
        if focused is not None and left_for == (before, focused[1]):
            return
        self.windows.recheck()

    def _ask(self, now: int) -> None:
        """Open the palette when a slice has no intention, or its timebox is up, or
        you seem back from an interruption; say so shortly before a box is up."""
        if not self.asking_on or self.presence.away or not self.stream.started():
            return
        part = self.stream.current()
        if part.presence == "interrupted":
            back = self.presence.back
            fresh = back is not None and back is not self.asked_back
            if fresh and self.presence.back_at() is not None:
                self.asked_back = back
                self._when_quiet("back", self._ask_back)
            return
        if part.presence != "here":
            return
        if (
            self.settings.ask_blank
            and part.mark.id not in self.asked_blank
            and self.stream.needs_intention(now)
        ):
            self.asked_blank.add(part.mark.id)
            self._when_quiet("blank", self._ask_blank)
            return
        left = part.left(now)
        if left is None or part.planned is None:
            return
        key = (part.mark.id, part.planned)
        name = part.name or "this slice"
        warn = self.settings.box_warn
        if left > 0:
            if warn and part.planned > warn and left <= warn and key not in self.warned:
                self.warned.add(key)
                self._sound(sound.SOON)
                self.notifier.tell(
                    f"Nearly up: {name}",
                    f"{self.profile.duration(left)} left of "
                    f"{self.profile.duration(part.planned)}.",
                    [("default", "Open the palette", lambda: self.show_palette())],
                )
            return
        if key in self.timed_up:
            return
        self.timed_up.add(key)
        took = self.profile.duration(part.length(now))
        self._sound(sound.UP)
        self.notifier.tell(
            f"Time's up: {name}",
            f"{took} of {self.profile.duration(part.planned)}. What now?",
            [("default", "What now…", lambda: self.show_palette())],
        )
        self._when_quiet("up", lambda: self._ask_up(key))

    def _ask_blank(self) -> None:
        now = clock.now()
        part = self.stream.current()
        if part.mark.id not in self.asked_blank or not self.stream.needs_intention(now):
            return  # declared meanwhile, or no longer young enough
        still = self.profile.duration(self.settings.grace - part.length(now))
        self.show_palette(
            reason=("What are you doing?",
                    f"This slice has no intention yet; you can still declare one for "
                    f"{still}. N: declare it  ·  Esc: leave it blank"),
        )

    def _ask_up(self, key: tuple[str, int]) -> None:
        now = clock.now()
        part = self.stream.current()
        left = part.left(now)
        if (part.mark.id, part.planned) != key or left is None or left > 0:
            return  # moved on, or given more time, while it waited
        name = part.name or "this slice"
        took = self.profile.duration(part.length(now))
        self.show_palette(
            reason=(f"Time's up: {name} ({took})",
                    "N: what you do now  ·  M D B: more time for this  ·  "
                    "Esc: carry on past the box"),
        )

    def _ask_back(self) -> None:
        back = self.presence.back
        at = self.presence.back_at()
        if back is None or at is None:
            return  # ended meanwhile, or you said you are still interrupted
        before = self.stream.resumable()
        name = (before.label or before.intent) if before is not None else None
        self.back_shown = back
        self.show_palette(
            reason=("Back from the interruption?",
                    f"Resuming at your first input, {self.profile.fraction(at)}.  "
                    f"I: back{f' to {name}' if name else ''}  ·  N: something else  ·  "
                    "Esc: still interrupted"),
        )

    def _sound(self, event: str) -> None:
        if self.settings.sound:
            sound.play(event)

    # -- opening by itself, between your keystrokes -----------------------------------------

    def _when_quiet(self, kind: str, show: Callable[[], None]) -> None:
        """Run `show` once you pause typing and nothing else of ours is open; a newer
        one of the same kind replaces one still waiting. `show` checks it still
        applies, since things may have moved on meanwhile."""
        self.waiting[kind] = (time.monotonic(), show)
        if self.waiting_timer is None:
            self.waiting_timer = GLib.timeout_add(WAITING_POLL_MS, self._open_waiting)

    def _open_waiting(self) -> bool:
        try:
            if self.presence.away or not self.asking_on:
                self.waiting.clear()  # what comes back gets asked afresh
            if not self.waiting:
                self.waiting_timer = None
                return GLib.SOURCE_REMOVE
            if self.palette is not None or self.asker.showing:
                return GLib.SOURCE_CONTINUE  # one thing at a time
            idle = self.idle.milliseconds()
            for kind, (since, show) in list(self.waiting.items()):
                if quiet.paused(idle, time.monotonic() - since):
                    del self.waiting[kind]
                    show()
                    break
        except Exception:
            LOGGER.exception("opening what waited failed")
        return GLib.SOURCE_CONTINUE

    def _heartbeat(self) -> bool:
        self.store.set_meta("last_alive", str(clock.now()))
        if hasattr(self, "windows"):
            self.windows.extend()
        return True

    def _locked(self, active: bool, reason: str) -> None:
        self._after_presence(self.presence.lock(clock.now(), active, reason))

    def _sleeping(self, sleeping: bool) -> None:
        now = clock.now()
        returned = self.presence.sleep(now, sleeping)
        if sleeping:
            self.windows.pause()
            self.store.set_meta("last_alive", str(now))
        self._after_presence(returned)

    def _settled(self, app: str, window: int | None) -> None:
        """You settled on a window (or one just opened has focus): ask whether it is
        part of this slice (in a juggle, which of its intentions it is for)."""
        if self.presence.away or not self.stream.started():
            return
        part = self.stream.current()
        juggling = len(part.intents) > 1
        if juggling:
            self.refresh()  # the panel and tray show the intention of this window
        if not self.asking_on:
            return
        if self.checker.question(part, app, window, self.windows.opened_at(window)) is not None:
            self._when_quiet("check", lambda: self._check(app, window))

    def _check(self, app: str, window: int | None) -> None:
        """Ask the focus question, if it is still the window you are on and still
        a question."""
        if self.windows.focused() != (app, window) or not self.stream.started():
            return
        question = self.checker.question(
            self.stream.current(), app, window, self.windows.opened_at(window)
        )
        if question is None:
            return
        if question.choices:
            self._ask_which(question)
            return
        check = self.store.add_check(
            clock.now(), question.mark_id, question.intent, app, window=window
        )

        def answered(answer: str) -> None:
            LOGGER.info("focus check: %s for %s: %s", app, question.intent, answer)
            if answer == "close":
                self.store.answer_check(check, "no")
                self._close(window)
                return
            self.store.answer_check(check, answer)
            if answer == "no":
                self.left_for = (question.mark_id, window)
                self.show_palette(
                    reason=(f"{app} is not part of “{question.intent}”",
                            "Esc: go back to it  ·  N: what you are doing now"),
                )

        self.asker.ask(app, question.intent, answered)

    def _ask_which(self, question: Question) -> None:
        """Which intention of the juggle is this window for? A yes binds it."""
        app = question.app
        check = self.store.add_check(
            clock.now(), question.mark_id, question.intent, app, window=question.window
        )

        def answered(answer: str, name: str | None) -> None:
            LOGGER.info("focus check: %s in %s: %s %s", app, question.intent, answer, name or "")
            if answer == "close":
                self.store.answer_check(check, "no")
                self._close(question.window)
                self.refresh()
                return
            self.store.answer_check(check, answer, name)
            if answer == "no":
                self.left_for = (question.mark_id, question.window)
                self.show_palette(
                    reason=(f"{app} is none of “{question.intent}”",
                            "Esc: go back to them  ·  N: what you are doing now "
                            "(+ name adds it)"),
                )
            self.refresh()

        self.asker.ask_which(app, question.choices, answered)

    def _close(self, window: int | None) -> None:
        """Close: the window you said is not part of it goes, and you are back on the
        one you came from (recorded as a No)."""
        if window is not None:
            self.windows.close(window, Gtk.get_current_event_time())

    def _after_presence(self, returned: Returned | None) -> None:
        if self.presence.away:
            self.windows.pause()
        else:
            self.windows.resume()
        if returned is not None:
            LOGGER.info(
                "back after %s away (%s)", self.profile.duration(returned.length), returned.source
            )
        self.refresh()

    # -- what you see ------------------------------------------------------------------------

    def _status_text(self) -> str:
        try:
            return report.status(self.stream, clock.now())
        except StreamError as error:
            return str(error)

    def _focus(self) -> str | None:
        """In a juggle, the intention the focused window is bound to."""
        focused = self.windows.focused() if hasattr(self, "windows") else None
        if focused is None or not self.stream.started():
            return None
        return self.checker.focus(self.stream.current(), *focused)

    def refresh(self, rebuild: bool = False) -> bool:
        now = clock.now()
        focus = None
        try:
            focus = self._focus()
            label = report.tray_label(self.stream, now, focus)
        except StreamError:
            label = "·"
        self.tray.update(label, self._status_text())
        if self.panel is not None:
            self.panel.focus = focus
            self.panel.update(now, rebuild)
        return True

    def _spot(self) -> placement.Spot:
        return placement.choose(self.settings.panel_monitor, self.settings.panel_side)

    def toggle_panel(self) -> bool:
        """Open or fold the plan panel (creating it if the config turned it off)."""
        if self.panel is None:
            self.panel = Panel(self.stream, self._spot, on_change=self.changed)
            self.panel.folded = True
            self.panel.start()
        return self.panel.toggle()

    def show_palette(self, reason: tuple[str, str] | None = None) -> None:
        """Open the palette on Home; `reason` says why it opened by itself."""
        if self.palette is None:
            self.palette = Palette(self.stream, self.paths, host=self, on_close=self._closed)
        self.palette.show(reason)

    def _closed(self) -> None:
        if self.back_shown is not None and self.presence.back is self.back_shown:
            self.presence.back = None  # Esc: you are still interrupted
        self.back_shown = None
        self.palette = None

    # -- what the palette asks of the service (menu.Host) ------------------------------------

    def changed(self) -> None:
        self._after_presence(None)
        self.refresh(rebuild=True)
        if self.stream.started() and len(self.stream.current().intents) > 1:
            self.windows.recheck()  # a juggle may have begun: is this window bound?
        self._new_slice()

    def asking(self) -> bool:
        return self.asking_on

    def set_asking(self, on: bool) -> None:
        self.asking_on = on
        self.refresh(rebuild=True)

    def panel_open(self) -> bool:
        return self.panel is not None and not self.panel.folded

    def status(self) -> dict[str, Any]:
        return {"pid": os.getpid(), "away": self.presence.away, "status": self._status_text()}

    def focused_app(self) -> str | None:
        focused = self.windows.focused() if hasattr(self, "windows") else None
        return focused[0] if focused is not None else None

    def back_at(self) -> int | None:
        return self.presence.back_at()

    def reload_ignored(self) -> None:
        """Apply `ignored_apps` from the config file now, without a restart."""
        fresh = Settings.load(self.profile, self.paths.config_file)
        self.settings = replace(self.settings, ignored_apps=fresh.ignored_apps)
        if hasattr(self, "windows"):
            self.windows.ignore_changed(self.settings)
        LOGGER.info("ignoring %s", ", ".join(sorted(fresh.ignored_apps)) or "nothing")

    # -- control socket ------------------------------------------------------------------------

    def _accept(self, _fd: int, _condition: Any) -> bool:
        assert self.server is not None
        try:
            connection, _ = self.server.accept()
        except BlockingIOError:
            return True
        connection.setblocking(True)
        control.serve_one(connection, self.dispatch)
        return True

    def dispatch(self, command: str, arguments: dict[str, Any]) -> Any:
        if command == "status":
            return self.status()
        if command == "refresh":
            self.refresh(rebuild=True)
            return True
        if command == "panel":
            return self.toggle_panel()
        if command == "reload-ignored":
            self.reload_ignored()
            return True
        if command == "prompt":
            def show() -> bool:
                self.show_palette()
                return GLib.SOURCE_REMOVE

            GLib.idle_add(show)
            return True
        raise ValueError(f"unknown command {command!r}")


def run(paths: Paths, profile: Profile, settings: Settings) -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    GLib.set_prgname("tiki-toki")
    GLib.set_application_name("Tiki-Toki")
    Daemon(paths, profile, settings).run()
