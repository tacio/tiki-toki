"""Lock, session switch and suspend, from logind and the screensavers, over D-Bus.

The same signals bring-back-personal watches, through Gio on the main loop
instead of a dbus-monitor subprocess. light-locker switches to the greeter's
VT, so the session's `Active` property matters as much as `LockedHint`.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from typing import Any

from gi.repository import Gio, GLib

LOGGER = logging.getLogger(__name__)
LOGIN1 = "org.freedesktop.login1"

OnLock = Callable[[bool, str], None]
OnSleep = Callable[[bool], None]


class Logind:
    def __init__(self, on_lock: OnLock, on_sleep: OnSleep) -> None:
        self.on_lock = on_lock
        self.on_sleep = on_sleep
        self.system: Gio.DBusConnection | None = None
        self.session_path: str | None = None
        self.subscriptions: list[tuple[Gio.DBusConnection, int]] = []

    def start(self) -> bool:
        try:
            self.system = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
            user = self._call(
                "/org/freedesktop/login1", f"{LOGIN1}.Manager", "GetUser",
                GLib.Variant("(u)", (os.getuid(),)),
            )[0]
            _, self.session_path = self._get(user, f"{LOGIN1}.User", "Display")
        except GLib.Error as error:
            LOGGER.warning("logind is not available: %s", error.message)
            return False
        self._subscribe(self.system, f"{LOGIN1}.Manager", "PrepareForSleep",
                        "/org/freedesktop/login1", self._sleep)
        if self.session_path and self.session_path != "/":
            self._subscribe(self.system, "org.freedesktop.DBus.Properties", "PropertiesChanged",
                            self.session_path, self._session_changed, sender=LOGIN1)
            self._read_session()
        try:
            session_bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            for name in ("org.mate.ScreenSaver", "org.freedesktop.ScreenSaver"):
                self._subscribe(session_bus, name, "ActiveChanged", None,
                                self._screensaver, sender=None)
        except GLib.Error as error:
            LOGGER.info("no session bus for screensaver signals: %s", error.message)
        return True

    def stop(self) -> None:
        for connection, subscription in self.subscriptions:
            connection.signal_unsubscribe(subscription)
        self.subscriptions.clear()

    # -- D-Bus plumbing ---------------------------------------------------------------

    def _call(self, path: str, interface: str, method: str, args: GLib.Variant | None) -> Any:
        assert self.system is not None
        result = self.system.call_sync(
            LOGIN1, path, interface, method, args, None, Gio.DBusCallFlags.NONE, 2000, None
        )
        return result.unpack()

    def _get(self, path: str, interface: str, name: str) -> Any:
        return self._call(
            path, "org.freedesktop.DBus.Properties", "Get",
            GLib.Variant("(ss)", (interface, name)),
        )[0]

    def _subscribe(
        self,
        connection: Gio.DBusConnection,
        interface: str,
        member: str,
        path: str | None,
        handler: Callable[[GLib.Variant], None],
        sender: str | None = LOGIN1,
    ) -> None:
        def relay(_c: Any, _s: Any, _p: Any, _i: Any, _m: Any, params: GLib.Variant) -> None:
            try:
                handler(params)
            except Exception:
                LOGGER.exception("handling %s.%s failed", interface, member)

        subscription = connection.signal_subscribe(
            sender, interface, member, path, None, Gio.DBusSignalFlags.NONE, relay
        )
        self.subscriptions.append((connection, subscription))

    # -- handlers ----------------------------------------------------------------------

    def _sleep(self, params: GLib.Variant) -> None:
        (sleeping,) = params.unpack()
        self.on_sleep(bool(sleeping))

    def _read_session(self) -> None:
        assert self.session_path is not None
        try:
            locked = self._get(self.session_path, f"{LOGIN1}.Session", "LockedHint")
            active = self._get(self.session_path, f"{LOGIN1}.Session", "Active")
        except GLib.Error as error:
            LOGGER.warning("cannot read the session state: %s", error.message)
            return
        self.on_lock(bool(locked), "lock")
        self.on_lock(not bool(active), "inactive")

    def _session_changed(self, params: GLib.Variant) -> None:
        interface, changed, invalidated = params.unpack()
        if interface != f"{LOGIN1}.Session":
            return
        if "LockedHint" in changed:
            self.on_lock(bool(changed["LockedHint"]), "lock")
        if "Active" in changed:
            self.on_lock(not bool(changed["Active"]), "inactive")
        if "Active" in invalidated or "LockedHint" in invalidated:
            self._read_session()

    def _screensaver(self, params: GLib.Variant) -> None:
        (active,) = params.unpack()
        self.on_lock(bool(active), "screensaver")
