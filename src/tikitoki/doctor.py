"""`tt doctor`: is everything Tiki-Toki relies on in place?"""

from __future__ import annotations

import ctypes.util
import shutil
import subprocess
from collections.abc import Iterator
from typing import TYPE_CHECKING

from . import clock
from .control import ControlError

if TYPE_CHECKING:
    from .cli import App

Check = tuple[bool, str, str]


def _gi(namespace: str, version: str) -> bool:
    try:
        import gi

        gi.require_version(namespace, version)
        __import__(f"gi.repository.{namespace}")
    except (ImportError, ValueError):
        return False
    return True


def _run(command: list[str]) -> str | None:
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def checks(app: App) -> Iterator[Check]:
    now = clock.now()
    profile = app.profile
    yield (
        True,
        "daykeep profile",
        f"epoch {profile.civil(profile.epoch)}, day {profile.day_length} s, "
        f"today is {profile.day(now)}",
    )
    if shutil.which("daykeep"):
        theirs = _run(["daykeep", "--now"])
        ours = profile.stamp(clock.now())
        agree = theirs is not None and abs(float(theirs) - float(ours)) <= 0.0002
        yield agree, "daykeep agrees", f"daykeep --now {theirs}, tiki-toki {ours}"
    else:
        yield True, "daykeep binary", "not installed (only needed for `daykeep -f` sums)"

    settings = app.settings
    yield (
        True,
        "settings",
        f"{app.paths.config_file} · away after {profile.duration(settings.away_after)}, "
        f"grace {profile.duration(settings.grace)}",
    )
    started = app.stream.started()
    yield (
        started,
        "record",
        f"{app.paths.database}" + ("" if started else " (stream not started yet)"),
    )

    try:
        status = app.client().call("status", timeout=1)
        where = "away" if status.get("away") else "here"
        yield True, "daemon", f"running (pid {status.get('pid')}), you are {where}"
    except ControlError:
        yield False, "daemon", f"not reachable at {app.paths.socket}"

    gtk = _gi("Gtk", "3.0")
    yield gtk, "GTK 3", "python3-gi with Gtk 3.0" if gtk else "install python3-gi gir1.2-gtk-3.0"
    xapp, ayatana = _gi("XApp", "1.0"), _gi("AyatanaAppIndicator3", "0.1")
    yield (
        xapp or ayatana,
        "tray",
        "XApp status icon" if xapp else "Ayatana indicator" if ayatana else "no tray library",
    )
    wnck = _gi("Wnck", "3.0")
    yield wnck, "window evidence", "Wnck 3.0" if wnck else "install gir1.2-wnck-3.0"
    notify = _gi("Notify", "0.7")
    yield notify, "notifications", "libnotify" if notify else "install gir1.2-notify-0.7"
    xss = ctypes.util.find_library("Xss")
    yield bool(xss), "idle time", xss or "install libxss1"

    unit = app.paths.config_file.parent.parent / "systemd" / "user" / "tiki-toki.service"
    active = _run(["systemctl", "--user", "is-active", "tiki-toki.service"])
    yield (
        unit.exists(),
        "service",
        f"{unit} ({active or 'inactive'})" if unit.exists() else "not installed",
    )
    bindings = _run(["dconf", "dump", "/org/mate/desktop/keybindings/"]) or ""
    hotkey = "tt prompt" in bindings or "tt' prompt" in bindings
    yield hotkey, "hotkey", "bound in MATE" if hotkey else "no MATE keybinding runs `tt prompt`"
