"""Plain-text views of the stream, shared by the CLI, the tray and the palette."""

from __future__ import annotations

from collections.abc import Callable

from . import evidence, juggle, tags
from .store import Check, Store
from .stream import Piece, Slice, Stream, summarize

WHAT_WIDTH = 34
WHERE = {"away": "away", "interrupted": "intr"}


def what(part: Slice) -> str:
    """`write report`, `browsing ← meant write report`, or `·` for nothing said."""
    if part.label and part.intent and part.label != part.intent:
        return f"{part.label} ← meant {part.intent}"
    return part.name or "·"


def short_name(part: Slice, focus: str | None = None) -> str:
    """The slice's name without tags, for narrow places; in a juggle with a focused
    intention, `that one (+N)`."""
    count = len(part.intents)
    if focus and count > 1 and not part.label:
        return f"{tags.bare(focus) or '·'} (+{count - 1})"
    return tags.bare(part.name) or "·"


def status(stream: Stream, now: int, hm: bool = False) -> str:
    part = stream.current()
    profile = stream.profile
    length = profile.hm(part.length(now)) if hm else profile.duration(part.length(now))
    flags = []
    if part.presence == "away":
        flags.append(f"away ({part.mark.source})")
    elif part.presence == "interrupted":
        flags.append("interrupted")
    elif part.intent and not part.label:
        flags.append("intended")
    left = part.left(now) if part.presence == "here" else None
    if left is not None:
        flags.append(f"{fmt_box(stream, part.planned or 0, left, hm)}")
    tail = f"  [{', '.join(flags)}]" if flags else ""
    return f"since {profile.stamp(part.start)}  {length}  {what(part)}{tail}"


def fmt_box(stream: Stream, planned: int, left: int, hm: bool = False) -> str:
    fmt = stream.profile.hm if hm else stream.profile.duration
    if left < 0:
        return f"box {fmt(planned)}, over by {fmt(-left)}"
    return f"box {fmt(planned)}, {fmt(left)} left"


def tray_label(stream: Stream, now: int, focus: str | None = None) -> str:
    """`write report .0123/.0200`, `write report .0015 left` once the box is nearly
    up (`box_warn`), `write report +.0012` once it is over; in a juggle, the focused
    window's intention (`focus`) and how many others: `review PR (+1) .0123/.0200`."""
    part = stream.current()
    length = stream.profile.duration(part.length(now))
    if part.presence == "away":
        return f"away {length}"
    if part.presence == "interrupted":
        return f"interrupted {length}"
    name = short_name(part, focus)
    if len(name) > 24:
        name = name[:23] + "…"
    left = part.left(now)
    if left is not None:
        if left < 0:
            return f"{name} +{stream.profile.duration(-left)}"
        if nearly_up(stream, left):
            return f"{name} {stream.profile.duration(left)} left"
        return f"{name} {length}/{stream.profile.duration(part.planned or 0)}"
    return f"{name} {length}"


def nearly_up(stream: Stream, left: int) -> bool:
    """Whether a box with `left` seconds to go is in its last stretch (`box_warn`)."""
    warn = stream.settings.box_warn
    return warn is not None and 0 <= left <= warn


def shares(stream: Stream, piece: Piece) -> list[tuple[str | None, int]]:
    """A juggle's time per intention from the windows you bound, then (None, shared);
    empty for any other slice."""
    part = piece.slice
    if part.presence != "here" or len(part.intents) < 2:
        return []
    return juggle.split(stream.store, stream.settings, part.intent, piece.start, piece.end)


def _shares(stream: Stream, piece: Piece, fmt: Callable[[int], str]) -> str:
    return " · ".join(
        f"{name or 'shared'} {fmt(seconds)}"
        for name, seconds in shares(stream, piece) if seconds or name is None
    )


def _apps(store: Store, piece: Piece) -> str:
    totals = evidence.app_totals(store.spans(piece.start, piece.end), piece.start, piece.end)
    if not totals:
        return ""
    return ", ".join(
        f"{app} {round(100 * seconds / piece.length)}%" for app, seconds in totals[:2]
    )


def day_header(stream: Stream, number: int) -> str:
    profile = stream.profile
    return f"day {number:05d} · begins {profile.civil(profile.boundary(number))}"


def day_line(stream: Stream, piece: Piece, now: int, *, hm: bool = False,
             apps: bool = True) -> str:
    """One slice of a day: start, length/box, where, what, and what the windows showed."""
    profile = stream.profile
    fmt: Callable[[int], str] = profile.hm if hm else profile.duration
    part = piece.slice
    where = WHERE.get(part.presence, "    ")
    if part.presence == "away":
        detail = part.mark.source
    elif len(part.intents) > 1 and part.presence == "here":
        detail = _shares(stream, piece, fmt)  # a juggle: how it split between its intentions
    else:
        detail = _apps(stream.store, piece) if apps else ""
    running = " …" if part.end is None and piece.end == now else ""
    boxed = part.planned is not None and part.presence == "here"
    planned = f"/{fmt(part.planned or 0)}" if boxed else ""
    return (
        f"{profile.fraction(piece.start)}  {fmt(piece.length):>7}{planned:<8}  {where}  "
        f"{what(part):<{WHAT_WIDTH}}  {detail}{running}".rstrip()
    )


def day_totals(stream: Stream, number: int, pieces: list[Piece], *,
               hm: bool = False) -> list[str]:
    profile = stream.profile
    fmt: Callable[[int], str] = profile.hm if hm else profile.duration
    total = summarize(pieces, lambda piece: shares(stream, piece))
    count = total.interruptions
    lines = [
        f"here {fmt(total.here)} · interrupted {fmt(total.interrupted)}"
        f" ({count} time{'s' if count != 1 else ''}) · away {fmt(total.away)}",
        f"  intended {fmt(total.intended)} · labelled after {fmt(total.labelled_after)}"
        f" · unaccounted {fmt(total.unaccounted)} · relabelled {fmt(total.relabelled)}",
    ]
    checks = stream.store.checks(profile.boundary(number), profile.boundary(number + 1))
    if checks:
        lines.append(f"  {focus_line(checks)}")
    for name, seconds in total.names.items():
        lines.append(f"  {fmt(seconds):>7}  {name}")
    return lines


def day(stream: Stream, number: int, now: int, *, hm: bool = False, apps: bool = True) -> str:
    pieces = stream.day(number, now)
    lines = [day_header(stream, number)]
    if not pieces:
        lines.append("  (nothing recorded)")
        return "\n".join(lines)
    lines.extend("  " + day_line(stream, piece, now, hm=hm, apps=apps) for piece in pieces)
    lines.append("")
    lines.extend(day_totals(stream, number, pieces, hm=hm))
    return "\n".join(lines)


def focus_line(checks: list[Check]) -> str:
    counts = {answer: sum(c.answer == answer for c in checks) for answer in ("yes", "no", "none")}
    return (
        f"focus checks: {len(checks)} asked · {counts['yes']} part of it · "
        f"{counts['no']} not · {counts['none']} unanswered"
    )


def evidence_view(stream: Stream, part: Slice, now: int) -> str:
    profile = stream.profile
    end = part.stop(now)
    spans = stream.store.spans(part.start, end)
    lines = [
        f"{profile.stamp(part.start)} → {profile.stamp(end) if part.end else 'now'}"
        f"  {profile.duration(end - part.start)}  {what(part)}"
    ]
    titles = evidence.title_totals(spans, part.start, end)
    if not titles:
        lines.append("  no window evidence")
        return "\n".join(lines)
    lines.append("focus:")
    for app, title, seconds in titles[:12]:
        lines.append(f"  {profile.duration(seconds):>7}  {evidence.describe(app, title, 70)}")
    checks = stream.store.checks_of(part.mark.id)
    if checks:
        lines.append(focus_line(checks) + ":")
        said = {"yes": "part of it", "no": "not part of it", "none": "unanswered"}
        for check in checks:
            answer = said[check.answer]
            if len(part.intents) > 1 and check.window is not None and check.answer == "yes":
                answer = f"for “{check.intent}”"  # a juggle's window, bound
            lines.append(f"  @{profile.stamp(check.at)}  {check.app}: {answer}")
    points = evidence.switch_points(spans, part.start, end)
    if points:
        lines.append("switch points (newest first):")
        for run in points:
            lines.append(
                f"  @{profile.stamp(run.start)}  {evidence.describe(run.app, run.title, 60)}"
            )
    return "\n".join(lines)
