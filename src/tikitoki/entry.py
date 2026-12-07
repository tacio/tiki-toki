"""The small grammars typed into `tt` and the palette. Free of GTK so it can be tested.

- A trailing `~LEN` sets an intention's timebox: `write report ~.04`, or `~none`
  for no box; `~+LEN` adds to the current slice's box (`tt box +LEN`).
- `#word` anywhere tags it (see `tags`): `write report #work ~.04`.
- `@REF text` names a moment and what came after it (splitting a slice).
"""

from __future__ import annotations

from dataclasses import dataclass

from .daykeep import DaykeepError, Profile
from .stream import Slice, Stream, StreamError
from .tags import is_tag


def split_ref(text: str) -> tuple[str | None, str]:
    stripped = text.strip()
    if not stripped.startswith("@"):
        return None, stripped
    ref, _, rest = stripped[1:].partition(" ")
    if not ref:
        raise StreamError("write a moment after @, like @.45, @10:48 or @-.0104")
    return ref, rest.strip()


@dataclass(frozen=True)
class Box:
    """A timebox typed as `~LEN` (set), `~+LEN` (add) or `~none` (no box)."""

    seconds: int | None
    add: bool = False


def split_box(text: str, profile: Profile) -> tuple[str, Box | None]:
    """Take a trailing `~LEN` off the text (tags may follow it: `~.04 #work`)."""
    words = text.split()
    last = next((i for i in range(len(words) - 1, -1, -1) if not is_tag(words[i])), None)
    if last is None or not words[last].startswith("~"):
        return text.strip(), None
    value = words[last][1:]
    rest = " ".join(words[:last] + words[last + 1:])
    if value.lower() == "none":
        return rest, Box(None)
    add = value.startswith("+")
    try:
        seconds = profile.parse_duration(value[1:] if add else value)
    except DaykeepError as error:
        raise StreamError(f"write a timebox like ~.04, ~+.01 or ~none ({error})") from error
    if seconds <= 0:
        raise StreamError("a timebox must be longer than nothing")
    return rest, Box(seconds, add)


def box_current(stream: Stream, box: Box, now: int) -> Slice:
    """Set, extend or remove the current slice's timebox without cutting."""
    part = stream.current()
    seconds = box.seconds
    if box.add and seconds is not None:
        seconds += part.planned if part.planned is not None else part.length(now)
    return stream.set_box(part, seconds)


def describe_box(stream: Stream, part: Slice, now: int) -> str:
    left = part.left(now)
    if left is None:
        return "no timebox"
    duration = stream.profile.duration
    if left < 0:
        return f"timebox {duration(part.planned or 0)}, over by {duration(-left)}"
    return f"timebox {duration(part.planned or 0)}, {duration(left)} left"
