"""daykeep's rules for personal time, kept to the API a shared package would expose.

A moment is a day number plus a fraction of a day, counted from a fixed epoch
that carries its own UTC offset and never follows the machine's time zone or
daylight saving. Everything is integer seconds; display rounds half up to four
decimal places (one step is day_length / 10000 seconds, 8.64 s for 86400).

Settings resolve exactly as daykeep resolves them, each one independently: a
nonempty DAYKEEP_EPOCH / DAYKEEP_DAY_LENGTH, then $XDG_CONFIG_HOME/daykeep/config
(only when that path is absolute), then ~/.config/daykeep/config, then the
defaults 2000-01-01 00:00 UTC and 86400 seconds.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

DEFAULT_EPOCH = 946684800  # 2000-01-01 00:00 UTC
DEFAULT_DAY_LENGTH = 86400
MAX_DAY_LENGTH = 1_000_000_000
STEPS = 10000

_ISO = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})"
    r"(?:[ T](\d{2}):(\d{2})(?::(\d{2}))?)?"
    r"(?:\s*(?:(Z)|([+-])(\d{2}):?(\d{2})))?$"
)
_CLOCK = re.compile(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?$")
_STAMP = re.compile(r"^(\+?)(\d*)(?:\.(\d{0,9}))?$")
_DURATION = re.compile(r"^(\d*)(?:\.(\d{0,9}))?$")


class DaykeepError(ValueError):
    """A daykeep setting or value that cannot be read."""


def parse_iso(text: str, *, default_utc: bool) -> int:
    """Read YYYY-MM-DD[ HH:MM[:SS]][ ±HHMM|Z] as Unix seconds.

    Without an offset the date is UTC when default_utc (daykeep's rule for the
    epoch), otherwise local time (daykeep's rule for --convert input).
    """
    match = _ISO.match(text.strip())
    if not match:
        raise DaykeepError(f"invalid date '{text}'")
    year, month, day, hour, minute, second, zulu, sign, off_h, off_m = match.groups()
    try:
        naive = datetime(
            int(year), int(month), int(day), int(hour or 0), int(minute or 0), int(second or 0)
        )
    except ValueError as error:
        raise DaykeepError(f"invalid date '{text}'") from error
    if zulu:
        return int(naive.replace(tzinfo=UTC).timestamp())
    if sign:
        offset = timedelta(hours=int(off_h), minutes=int(off_m))
        if offset >= timedelta(hours=24):
            raise DaykeepError(f"invalid offset in '{text}'")
        zone = timezone(offset if sign == "+" else -offset)
        return int(naive.replace(tzinfo=zone).timestamp())
    if default_utc:
        return int(naive.replace(tzinfo=UTC).timestamp())
    return int(naive.timestamp())


def parse_day_length(text: str) -> int:
    value = text.strip()
    if not value.isdigit() or not 1 <= int(value) <= MAX_DAY_LENGTH:
        raise DaykeepError(f"day length must be 1..{MAX_DAY_LENGTH} seconds, not '{text}'")
    return int(value)


def config_path(env: Mapping[str, str]) -> Path:
    xdg = env.get("XDG_CONFIG_HOME", "")
    if xdg and os.path.isabs(xdg):
        return Path(xdg) / "daykeep" / "config"
    return Path(env.get("HOME", str(Path.home()))) / ".config" / "daykeep" / "config"


def read_config(path: Path) -> dict[str, tuple[str, str]]:
    """Return {key: (value, "file:line")}; the last occurrence of a key wins."""
    values: dict[str, tuple[str, str]] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return values
    except OSError as error:
        raise DaykeepError(f"{path}: {error.strerror or error}") from error
    for number, raw in enumerate(lines, start=1):
        line = raw.strip()
        where = f"{path}:{number}"
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not separator or not value:
            raise DaykeepError(f"{where}: expected 'key = value'")
        if key not in ("epoch", "day_length"):
            raise DaykeepError(f"{where}: unknown setting '{key}'")
        values[key] = (value, where)
    return values


@dataclass(frozen=True)
class Profile:
    """A personal clock: day 0 starts at `epoch`; each day lasts `day_length` seconds."""

    epoch: int = DEFAULT_EPOCH
    day_length: int = DEFAULT_DAY_LENGTH

    @classmethod
    def load(cls, env: Mapping[str, str] | None = None) -> Profile:
        env = os.environ if env is None else env
        file_values: dict[str, tuple[str, str]] | None = None

        def from_file(key: str) -> tuple[str, str] | None:
            nonlocal file_values
            if file_values is None:
                file_values = read_config(config_path(env))
            return file_values.get(key)

        epoch = DEFAULT_EPOCH
        if env.get("DAYKEEP_EPOCH"):
            epoch = _with_origin("DAYKEEP_EPOCH", env["DAYKEEP_EPOCH"], _epoch)
        elif found := from_file("epoch"):
            epoch = _with_origin(found[1], found[0], _epoch)

        day_length = DEFAULT_DAY_LENGTH
        if env.get("DAYKEEP_DAY_LENGTH"):
            day_length = _with_origin(
                "DAYKEEP_DAY_LENGTH", env["DAYKEEP_DAY_LENGTH"], parse_day_length
            )
        elif found := from_file("day_length"):
            day_length = _with_origin(found[1], found[0], parse_day_length)
        return cls(epoch, day_length)

    # -- moments -----------------------------------------------------------

    def day(self, t: int) -> int:
        """The personal day that contains Unix second t."""
        return (t - self.epoch) // self.day_length

    def boundary(self, day: int) -> int:
        """The Unix second at which `day` begins."""
        return self.epoch + day * self.day_length

    def ticks(self, t: int) -> int:
        """t as ten-thousandths of a day since the epoch, rounded half up."""
        return ((t - self.epoch) * STEPS + self.day_length // 2) // self.day_length

    def stamp(self, t: int) -> str:
        """`14370.5390`: five-digit day number, four fraction digits."""
        whole, fraction = divmod(self.ticks(t), STEPS)
        return f"{whole:05d}.{fraction:04d}"

    def fraction(self, t: int) -> str:
        """Just `.5390`, for lists that already say which day they show."""
        return "." + self.stamp(t).split(".")[1]

    # -- durations ---------------------------------------------------------

    def duration(self, seconds: int) -> str:
        """`.0625` under a day, `1.2500` from a day on."""
        sign = "-" if seconds < 0 else ""
        steps = (abs(seconds) * STEPS + self.day_length // 2) // self.day_length
        whole, fraction = divmod(steps, STEPS)
        return f"{sign}{whole if whole else ''}.{fraction:04d}"

    @staticmethod
    def hm(seconds: int) -> str:
        """`1h 30m`, civil hours and minutes rounded half up to the minute."""
        sign = "-" if seconds < 0 else ""
        minutes = (abs(seconds) + 30) // 60
        return f"{sign}{minutes // 60}h {minutes % 60}m"

    def parse_duration(self, text: str) -> int:
        """`.0035` or `1.5` (days) as whole seconds, rounded half up like daykeep."""
        match = _DURATION.match(text.strip())
        if not match or not (match.group(1) or match.group(2)):
            raise DaykeepError(f"invalid duration '{text}'")
        whole, fraction = match.group(1) or "0", match.group(2) or ""
        return int(whole) * self.day_length + self._fraction_seconds(fraction)

    def _fraction_seconds(self, digits: str) -> int:
        if not digits:
            return 0
        denominator: int = 10 ** len(digits)
        return (int(digits) * self.day_length + denominator // 2) // denominator

    # -- references --------------------------------------------------------

    def parse(self, ref: str, now: int) -> int:
        """Read a moment the way daykeep reads stamps, plus two conveniences.

        - `14370.4512` is literal; `.4512` is today; `69.5` is the most recent
          day, up to today, whose number ends in 69; `+69.5` the first from
          today on. Missing right digits are zeros.
        - `HH:MM[:SS]` is the most recent such local clock time, not after now.
        - `-.0104` is that long before now.
        - `YYYY-MM-DD[ HH:MM[:SS]][ ±HHMM]` is a civil date, local unless offset.
        """
        text = ref.strip()
        if text.startswith("-"):
            return now - self.parse_duration(text[1:])
        if clock := _CLOCK.match(text):
            return _recent_clock(now, int(clock[1]), int(clock[2]), int(clock[3] or 0), text)
        if _ISO.match(text):
            return parse_iso(text, default_utc=False)
        stamp = _STAMP.match(text)
        if not stamp or not (stamp.group(2) or stamp.group(3)):
            raise DaykeepError(f"invalid stamp '{ref}'")
        plus, digits, fraction = stamp.group(1), stamp.group(2), stamp.group(3) or ""
        day = self._complete_day(digits, bool(plus), self.day(now))
        return self.boundary(day) + self._fraction_seconds(fraction)

    def parse_day(self, text: str | None, now: int) -> int:
        """A day number: omitted is today, `-N` is N days ago, `70` completes like daykeep."""
        value = (text or "").strip()
        today = self.day(now)
        if not value:
            return today
        if value.startswith("-") and value[1:].isdigit():
            return today - int(value[1:])
        match = _STAMP.match(value)
        if not match or not match.group(2) or match.group(3) is not None:
            raise DaykeepError(f"invalid day '{text}'")
        return self._complete_day(match.group(2), bool(match.group(1)), today)

    @staticmethod
    def _complete_day(digits: str, forward: bool, today: int) -> int:
        if not digits:
            return today
        if len(digits) >= len(str(abs(today))):
            return int(digits)
        modulus: int = 10 ** len(digits)
        target = int(digits)
        if forward:
            return today + (target - today) % modulus
        return today - (today - target) % modulus

    # -- civil conversion (out of scope for the rules, handy for orientation) --

    @staticmethod
    def civil(t: int) -> str:
        return datetime.fromtimestamp(t).astimezone().strftime("%Y-%m-%d %H:%M %z")


def _epoch(text: str) -> int:
    return parse_iso(text, default_utc=True)


def _with_origin(origin: str, value: str, reader: Callable[[str], int]) -> int:
    try:
        return reader(value)
    except DaykeepError as error:
        raise DaykeepError(f"{origin}: {error}") from error


def _recent_clock(now: int, hour: int, minute: int, second: int, text: str) -> int:
    if hour > 23 or minute > 59 or second > 59:
        raise DaykeepError(f"invalid clock time '{text}'")
    local = datetime.fromtimestamp(now).astimezone()
    candidate = local.replace(hour=hour, minute=minute, second=second, microsecond=0)
    if int(candidate.timestamp()) > now:
        earlier = local - timedelta(days=1)
        candidate = earlier.replace(hour=hour, minute=minute, second=second, microsecond=0)
    return int(candidate.timestamp())
