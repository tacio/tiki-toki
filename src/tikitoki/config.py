"""Tiki-Toki settings and paths.

The config file uses daykeep's `key = value` form. Durations are decimal days
read through your daykeep profile, so `.0035` follows your own day length.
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

DEFAULTS: dict[str, str] = {
    # Idle this long at the machine and the stream is cut as "away" at your last input.
    "away_after": ".0035",
    # An intention can be declared for a slice only while it is this young.
    "grace": ".0050",
    # After an absence at least this long, a notification offers to label it.
    "nudge_after": ".0069",
    "nudges": "yes",
    # Record window titles as evidence (no: record only the application).
    "window_titles": "yes",
    # Applications whose titles are never kept, even with window_titles = yes.
    # A browser's title is its active tab's page title.
    "untitled_apps": BROWSERS,
}

EXAMPLE = f"""\
# Tiki-Toki settings. Durations are decimal days of your daykeep day.
# Epoch and day length come from daykeep's own config, never from here.

# Idle at the machine this long and the slice is cut as away, at your last input.
away_after = .0035

# An intention can only be declared while its slice is younger than this.
grace = .0050

# After an absence at least this long, a notification offers to label it.
nudge_after = .0069
nudges = yes

# Keep window titles as evidence; `no` keeps only the application name.
window_titles = yes

# Applications kept by name only, never with their titles (browsers: tab titles).
# Comma-separated window classes, any case; `none` keeps every title.
untitled_apps = {BROWSERS}
"""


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
    grace: int
    nudge_after: int
    nudges: bool
    window_titles: bool
    untitled_apps: frozenset[str]

    @classmethod
    def load(cls, profile: Profile, path: Path | None) -> Settings:
        raw = dict(DEFAULTS)
        if path is not None:
            raw.update(_read(path))
        try:
            return cls(
                away_after=profile.parse_duration(raw["away_after"]),
                grace=profile.parse_duration(raw["grace"]),
                nudge_after=profile.parse_duration(raw["nudge_after"]),
                nudges=_flag(raw["nudges"]),
                window_titles=_flag(raw["window_titles"]),
                untitled_apps=_names(raw["untitled_apps"]),
            )
        except DaykeepError as error:
            raise ConfigError(f"{path}: {error}") from error

    def keeps_title(self, *classes: str | None) -> bool:
        """Whether a window with these class names may be recorded with its title."""
        if not self.window_titles:
            return False
        return not any(name and name.lower() in self.untitled_apps for name in classes)


def _names(value: str) -> frozenset[str]:
    if value.strip().lower() == "none":
        return frozenset()
    return frozenset(name.strip().lower() for name in value.split(",") if name.strip())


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
        if key not in DEFAULTS:
            raise ConfigError(f"{path}:{number}: unknown setting '{key}'")
        values[key] = value
    return values
