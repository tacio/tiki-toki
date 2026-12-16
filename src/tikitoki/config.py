"""Tiki-Toki settings and paths.

The config file uses daykeep's `key = value` form. Durations are decimal days
read through your daykeep profile, so `.005` follows your own day length.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .daykeep import DaykeepError, Profile

# Window classes (as Wnck reports them) of common browsers.
BROWSERS = "Brave-browser, firefox, Google-chrome, Chromium, Microsoft-edge, Vivaldi-stable, Opera"

# Window classes of the desktop's own controls on Linux Mint MATE: the menu, the
# panel, and the sound, bluetooth and network applets and their windows.
SYSTEM_APPS = (
    "MintMenu.py, Mate-panel, Mate-volume-control-status-icon, Mate-volume-control,"
    " Blueman-applet, Blueman-manager, Blueman-adapters, Blueman-services, Blueman-tray,"
    " Nm-applet, Nm-connection-editor"
)

DEFAULTS: dict[str, str] = {
    # Idle this long at the machine and the stream is cut as "away" at your last input.
    "away_after": ".005",
    # In an interruption, idle this long and then busy again: ask whether you are back.
    "back_after": ".001",
    # An intention can be declared for a slice only while it is this young.
    "grace": ".005",
    # Record window titles as evidence (no: record only the application).
    "window_titles": "yes",
    # Applications whose titles are never kept, even with window_titles = yes.
    # A browser's title is its active tab's page title.
    "untitled_apps": BROWSERS,
    # Applications that are not evidence of anything: focusing one is not a switch.
    "ignored_apps": SYSTEM_APPS,
    # How long an intention is meant to take unless you say (`text ~.04`); none = no box.
    "timebox": "none",
    # Warn this long before a timebox is up (a notification, the tray says what is left).
    "box_warn": ".002",
    # Play a sound with that warning and when the box is up.
    "sound": "yes",
    # Open the palette by itself when a slice at the machine has no intention this long.
    "ask_blank": "yes",
    "ask_blank_after": ".002",
    # Ask whether a window you open or switch to is part of what you intended.
    "focus_checks": "yes",
    # Stop asking about new windows of an application confirmed this often for an intention.
    "learn_after": "2",
    # Applications never asked about (comma-separated window classes; none for no exceptions).
    "trusted_apps": "none",
    # The plan panel: your planned tasks, down one side of a monitor.
    "panel": "yes",
    "panel_monitor": "primary",
    "panel_side": "auto",
}

EXAMPLE = f"""\
# Tiki-Toki settings. Durations are decimal days of your daykeep day.
# Epoch and day length come from daykeep's own config, never from here.

# Idle at the machine this long and the slice is cut as away, at your last input.
away_after = .005

# During an interruption, idle time does not cut. Idle this long and then at the
# keyboard again, and the palette asks whether you are back (resuming at your
# first input); none = never ask.
back_after = .001

# An intention can only be declared while its slice is younger than this.
grace = .005

# Keep window titles as evidence; `no` keeps only the application name.
window_titles = yes

# Applications kept by name only, never with their titles (browsers: tab titles).
# Comma-separated window classes, any case; `none` keeps every title.
untitled_apps = {BROWSERS}

# Applications that are not evidence of anything (the menu, the volume and
# bluetooth applets): focusing one leaves focus on the window you came from, so
# it is never recorded, never a switch, and never asked about.
# Comma-separated window classes, any case (`tt evidence` shows them); none = ignore nothing.
# The palette's More → X adds the window you were on, `tt ignore APP` any application.
ignored_apps = {SYSTEM_APPS}

# How long an intention is meant to take unless you say so (`write report ~.04`)
# or its plan does; none = no box unless you give one.
# When it is up you are asked what now; nothing moves on by itself.
timebox = none
# A notification this long before the box is up, and the tray shows what is
# left; none = no warning. sound plays one with it and when the box is up.
box_warn = .002
sound = yes

# Open the palette by itself when a slice at the machine has had no intention this
# long (keep it below grace, so you can still declare one).
ask_blank = yes
ask_blank_after = .002

# Ask whether a window you open or switch to is part of what you intended.
focus_checks = yes
# Stop asking about windows you open of an application once you said yes to it this
# many times for the same intention; 0 always asks. Windows already open always are.
learn_after = 2
# Applications never asked about (comma-separated window classes); none = no exceptions.
trusted_apps = none

# The plan panel: planned tasks down one side of a monitor. panel_monitor is
# primary or a connector name (eDP-1, HDMI-1-0); panel_side is left, right, or
# auto: the side at the edge of the whole screen, where windows keep clear of it.
panel = yes
panel_monitor = primary
panel_side = auto
"""


# Settings that no longer do anything; an old config that sets them still loads.
RETIRED = frozenset({"nudge_after", "nudges"})


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Paths:
    config_file: Path
    data_dir: Path
    socket: Path

    @property
    def database(self) -> Path:
        return self.data_dir / "tiki-toki.sqlite3"

    @property
    def lock_file(self) -> Path:
        return self.data_dir / "daemon.lock"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Paths:
        env = os.environ if env is None else env
        home = Path(env.get("HOME", str(Path.home())))
        config_home = _xdg(env, "XDG_CONFIG_HOME", home / ".config")
        override = env.get("TIKITOKI_DATA_DIR", "")
        if override:
            data_dir = Path(override).absolute()
            # A separate record gets its own daemon; socket paths must stay short.
            digest = hashlib.sha1(str(data_dir).encode()).hexdigest()[:8]
            name = f"tiki-toki-{digest}.sock"
        else:
            data_dir = _xdg(env, "XDG_DATA_HOME", home / ".local" / "share") / "tiki-toki"
            name = "tiki-toki.sock"
        runtime = env.get("XDG_RUNTIME_DIR", "")
        socket = (Path(runtime) if os.path.isabs(runtime) else data_dir) / name
        return cls(config_home / "tiki-toki" / "config", data_dir, socket)


def _xdg(env: Mapping[str, str], name: str, default: Path) -> Path:
    value = env.get(name, "")
    return Path(value) if value and os.path.isabs(value) else default


@dataclass(frozen=True)
class Settings:
    away_after: int
    back_after: int | None
    grace: int
    window_titles: bool
    untitled_apps: frozenset[str]
    ignored_apps: frozenset[str]
    timebox: int | None
    box_warn: int | None
    sound: bool
    ask_blank: bool
    ask_blank_after: int
    focus_checks: bool
    learn_after: int
    trusted_apps: frozenset[str]
    panel: bool
    panel_monitor: str
    panel_side: str

    @classmethod
    def load(cls, profile: Profile, path: Path | None) -> Settings:
        raw = dict(DEFAULTS)
        if path is not None:
            raw.update(_read(path))
        try:
            settings = cls(
                away_after=profile.parse_duration(raw["away_after"]),
                back_after=_optional_duration(profile, raw["back_after"]),
                grace=profile.parse_duration(raw["grace"]),
                window_titles=_flag(raw["window_titles"]),
                untitled_apps=_names(raw["untitled_apps"]),
                ignored_apps=_names(raw["ignored_apps"]),
                timebox=_optional_duration(profile, raw["timebox"]),
                box_warn=_optional_duration(profile, raw["box_warn"]),
                sound=_flag(raw["sound"]),
                ask_blank=_flag(raw["ask_blank"]),
                ask_blank_after=profile.parse_duration(raw["ask_blank_after"]),
                focus_checks=_flag(raw["focus_checks"]),
                learn_after=_count(raw["learn_after"]),
                trusted_apps=_names(raw["trusted_apps"]),
                panel=_flag(raw["panel"]),
                panel_monitor=raw["panel_monitor"].strip(),
                panel_side=_choice(raw["panel_side"], ("auto", "left", "right")),
            )
        except (DaykeepError, ConfigError) as error:
            raise ConfigError(f"{path}: {error}") from error
        if settings.ask_blank and settings.ask_blank_after >= settings.grace:
            raise ConfigError(f"{path}: ask_blank_after must be shorter than grace")
        return settings

    def trusts(self, app: str) -> bool:
        """Whether focus checks leave this application alone."""
        return app.lower() in self.trusted_apps

    def ignores(self, *classes: str | None) -> bool:
        """Whether a window with these class names is no evidence of anything."""
        return any(name and name.lower() in self.ignored_apps for name in classes)

    def keeps_title(self, *classes: str | None) -> bool:
        """Whether a window with these class names may be recorded with its title."""
        if not self.window_titles:
            return False
        return not any(name and name.lower() in self.untitled_apps for name in classes)


def listed(path: Path, key: str) -> list[str]:
    """The names a list setting holds in your config (its default if unset), as written."""
    value = _read(path).get(key, DEFAULTS[key])
    if value.strip().lower() == "none":
        return []
    return [name.strip() for name in value.split(",") if name.strip()]


def _names(value: str) -> frozenset[str]:
    if value.strip().lower() == "none":
        return frozenset()
    return frozenset(name.strip().lower() for name in value.split(",") if name.strip())


def _optional_duration(profile: Profile, value: str) -> int | None:
    if value.strip().lower() == "none":
        return None
    seconds = profile.parse_duration(value)
    return seconds or None


def _count(value: str) -> int:
    if not value.strip().isdigit():
        raise ConfigError(f"expected a whole number, not '{value}'")
    return int(value)


def _choice(value: str, choices: tuple[str, ...]) -> str:
    lowered = value.strip().lower()
    if lowered not in choices:
        raise ConfigError(f"expected {' or '.join(choices)}, not '{value}'")
    return lowered


def _flag(value: str) -> bool:
    lowered = value.lower()
    if lowered in ("yes", "true", "on", "1"):
        return True
    if lowered in ("no", "false", "off", "0"):
        return False
    raise ConfigError(f"expected yes or no, not '{value}'")


def _read(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return values
    for number, raw in enumerate(lines, start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not separator or not value:
            raise ConfigError(f"{path}:{number}: expected 'key = value'")
        if key in RETIRED:
            continue
        if key not in DEFAULTS:
            raise ConfigError(f"{path}:{number}: unknown setting '{key}'")
        values[key] = value
    return values
