"""`tt daemon`: the background service that keeps the stream on this desktop.

One GLib main loop, one thread. It cuts the stream when you leave and come
back, keeps window evidence, shows the panel icon, answers the control socket
(`tt prompt` from the hotkey), and offers a nudge after a long absence.
"""

from __future__ import annotations

import fcntl
import logging
import os
import signal
import socket
from typing import IO, Any

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Wnck", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from .. import clock, control, report  # noqa: E402
from ..config import Paths, Settings  # noqa: E402
from ..daykeep import Profile  # noqa: E402
from ..presence import Presence, Returned  # noqa: E402
from ..store import Store  # noqa: E402
from ..stream import Stream, StreamError  # noqa: E402
from .logind import Logind  # noqa: E402
from .notify import Nudger  # noqa: E402
from .prompt import Prompt  # noqa: E402
from .tray import TextWindow, Tray, TrayActions  # noqa: E402
from .windows import WindowWatcher  # noqa: E402
from .xidle import XIdle  # noqa: E402

LOGGER = logging.getLogger("tikitoki")
TICK = 2
HEARTBEAT = 30
REFRESH = 5


class Daemon:
    def __init__(self, paths: Paths, profile: Profile, settings: Settings) -> None:
        self.paths = paths
        self.profile = profile
        self.settings = settings
        self.store = Store(paths.database)
        self.stream = Stream(self.store, profile, settings)
        self.presence = Presence(self.stream, settings)
        self.nudges_on = settings.nudges
        self.prompt: Prompt | None = None
        self.today: TextWindow | None = None
        self.seen: tuple[str, int] | None = None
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
        self.windows = WindowWatcher(self.store, clock.now, self.settings)
        self.windows.start()
        self.nudger = Nudger()
        self.tray = Tray(
            TrayActions(
                prompt=self.show_prompt,
                start=self._start,
                interrupt=self._interrupt,
                interrupted=self._interrupted,
                today=self._show_today,
                toggle_nudges=self._toggle_nudges,
                intents=lambda: self.store.recent_intents(5),
                status=self._status_text,
                nudges=lambda: self.nudges_on,
            )
        )
        self.tray.start()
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
        returned = self.presence.tick(clock.now(), self.idle.seconds())
        self._after_presence(returned)
        return True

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

    def _after_presence(self, returned: Returned | None) -> None:
        if self.presence.away:
            self.windows.pause()
        else:
            self.windows.resume()
        if returned is not None:
            LOGGER.info(
                "back after %s away (%s)", self.profile.duration(returned.length), returned.source
            )
            if self.nudges_on and returned.length >= self.settings.nudge_after:
                self._nudge(returned)
        self.refresh()

    def _nudge(self, returned: Returned) -> None:
        resume = None
        if returned.previous_intent:
            intent = returned.previous_intent
            resume = (f"Resume “{intent}”", lambda: self._start(intent))
        self.nudger.returned(
            f"Away {self.profile.duration(returned.length)}",
            f"since {self.profile.stamp(returned.start)} ({returned.source}). What was it?",
            lambda: self.show_prompt("label-prev", ""),
            resume,
        )

    # -- what you see ------------------------------------------------------------------------

    def _status_text(self) -> str:
        try:
            return report.status(self.stream, clock.now())
        except StreamError as error:
            return str(error)

    def refresh(self, rebuild: bool = False) -> bool:
        now = clock.now()
        try:
            label = report.tray_label(self.stream, now)
        except StreamError:
            label = "·"
        self.tray.update(label, self._status_text())
        last = self.store.last_marks(1)
        seen = (last[0].id, last[0].updated_at) if last else None
        if rebuild or seen != self.seen:
            self.seen = seen
            self.tray.rebuild()
        return True

    def show_prompt(self, mode: str = "now", prefill: str = "") -> None:
        if self.prompt is None:
            self.prompt = Prompt(
                self.stream, mode, prefill, on_change=self._changed, on_close=self._closed
            )
        self.prompt.show(mode, prefill)

    def _closed(self) -> None:
        self.prompt = None

    def _changed(self) -> None:
        self._after_presence(None)

    def _start(self, intent: str) -> None:
        self.stream.now(intent, clock.now())
        self.refresh(rebuild=True)

    def _interrupt(self) -> None:
        try:
            self.stream.interrupt(clock.now())
        except StreamError as error:
            LOGGER.warning("%s", error)
        self.refresh(rebuild=True)

    def _interrupted(self) -> bool:
        try:
            return self.stream.current().presence == "interrupted"
        except StreamError:
            return False

    def _show_today(self) -> None:
        if self.today is None:
            self.today = TextWindow("Tiki-Toki · today")
        now = clock.now()
        self.today.show(report.day(self.stream, self.profile.day(now), now))

    def _toggle_nudges(self, on: bool) -> None:
        self.nudges_on = on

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
            return {
                "pid": os.getpid(),
                "away": self.presence.away,
                "status": self._status_text(),
            }
        if command == "refresh":
            self.refresh(rebuild=True)
            return True
        if command == "prompt":
            mode = str(arguments.get("mode", "now"))
            prefill = str(arguments.get("prefill", ""))
            def show() -> bool:
                self.show_prompt(mode, prefill)
                return GLib.SOURCE_REMOVE

            GLib.idle_add(show)
            return True
        raise ValueError(f"unknown command {command!r}")


def run(paths: Paths, profile: Profile, settings: Settings) -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    GLib.set_prgname("tiki-toki")
    GLib.set_application_name("Tiki-Toki")
    Daemon(paths, profile, settings).run()
