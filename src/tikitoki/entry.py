"""What one line typed into the prompt does. Free of GTK so it can be tested.

- `write report` (now): cut now, declaring the intention.
- `@REF browsing` (now): it ended earlier: cut at REF; the text describes REF → now.
- Label modes put the text on the current slice, the previous one, or the
  slice containing REF when the line starts with `@REF`.
"""

from __future__ import annotations

from dataclasses import dataclass

from .stream import Slice, Stream, StreamError, clean

MODES = ("now", "label", "label-prev")


@dataclass(frozen=True)
class Outcome:
    slice: Slice
    message: str
    keep_open: bool  # after a cut in the past, you usually say what you do now


def split_ref(text: str) -> tuple[str | None, str]:
    stripped = text.strip()
    if not stripped.startswith("@"):
        return None, stripped
    ref, _, rest = stripped[1:].partition(" ")
    if not ref:
        raise StreamError("write a moment after @, like @.45, @10:48 or @-.0104")
    return ref, rest.strip()


def apply(stream: Stream, text: str, mode: str, now: int) -> Outcome:
    if mode not in MODES:
        raise StreamError(f"unknown mode {mode!r}")
    profile = stream.profile
    ref, rest = split_ref(text)
    if mode == "now":
        if ref is not None:
            at = profile.parse(ref, now)
            part = stream.cut(at, rest or None, now)
            what = part.intent or part.label or "unlabelled"
            return Outcome(part, f"cut at {profile.stamp(at)}: {what}", True)
        part = stream.now(rest or None, now)
        return Outcome(part, f"now: {part.intent or 'unlabelled'}", False)
    if ref is not None:
        target = stream.containing(profile.parse(ref, now), now)
    elif mode == "label":
        target = stream.current()
    else:
        target = stream.back(1)
    if not clean(rest):
        raise StreamError("type the label to give it")
    part = stream.label(target, rest)
    return Outcome(part, f"{profile.stamp(part.start)} labelled: {part.label}", False)
