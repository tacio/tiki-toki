"""`tt doctor`: is everything Tiki-Toki relies on in place?"""

from __future__ import annotations

import ctypes.util
import shutil
import subprocess
from collections.abc import Iterator
from typing import Any

from . import clock
from .config import Paths
from .stream import Stream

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


def checks(paths: Paths, stream: Stream, daemon: dict[str, Any] | None) -> Iterator[Check]:
    """`daemon` is the daemon's own status, or None when it is not reachable."""
    now = clock.now()
    profile = stream.profile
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

    settings = stream.settings
    yield (
        True,
        "settings",
        f"{paths.config_file} · away after {profile.duration(settings.away_after)}, "
        f"grace {profile.duration(settings.grace)}",
    )
    started = stream.started()
    yield (
        started,
        "record",
        f"{paths.database}" + ("" if started else " (stream not started yet)"),
    )

    if daemon is not None:
        where = "away" if daemon.get("away") else "here"
        yield True, "daemon", f"running (pid {daemon.get('pid')}), you are {where}"
    else:
        yield False, "daemon", f"not reachable at {paths.socket}"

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

    unit = paths.config_file.parent.parent / "systemd" / "user" / "tiki-toki.service"
    active = _run(["systemctl", "--user", "is-active", "tiki-toki.service"])
    yield (
        unit.exists(),
        "service",
        f"{unit} ({active or 'inactive'})" if unit.exists() else "not installed",
    )
    bindings = _run(["dconf", "dump", "/org/mate/desktop/keybindings/"]) or ""
    hotkey = "tt prompt" in bindings or "tt' prompt" in bindings
    yield hotkey, "hotkey", "bound in MATE" if hotkey else "no MATE keybinding runs `tt prompt`"
    old = [name for name in ("interrupt", "panel") if f"tt {name}'" in bindings]
    yield (
        not old,
        "old hotkeys",
        "none (the palette has them all)" if not old
        else f"tt {' and tt '.join(old)} still bound; re-run scripts/install.sh --apply",
    )
    from .ops import locker

    command = locker()
    yield (
        command is not None,
        "away",
        f"{' '.join(command)} locks the session" if command else "no screen locker found",
    )
