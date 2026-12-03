"""Plain-text views of the stream, shared by the CLI, the tray and the prompt."""

from __future__ import annotations

from collections.abc import Callable

from . import evidence
from .store import Store
from .stream import Piece, Slice, Stream, summarize

WHAT_WIDTH = 34
WHERE = {"away": "away", "interrupted": "intr"}


def what(part: Slice) -> str:
    """`write report`, `browsing ← meant write report`, or `·` for nothing said."""
    if part.label and part.intent and part.label != part.intent:
        return f"{part.label} ← meant {part.intent}"
    return part.name or "·"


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
    tail = f"  [{', '.join(flags)}]" if flags else ""
    return f"since {profile.stamp(part.start)}  {length}  {what(part)}{tail}"


def tray_label(stream: Stream, now: int) -> str:
    part = stream.current()
    length = stream.profile.duration(part.length(now))
    if part.presence == "away":
        return f"away {length}"
    if part.presence == "interrupted":
        return f"interrupted {length}"
    name = part.name or "·"
    if len(name) > 24:
        name = name[:23] + "…"
    return f"{name} {length}"


def _apps(store: Store, piece: Piece) -> str:
    totals = evidence.app_totals(store.spans(piece.start, piece.end), piece.start, piece.end)
    if not totals:
        return ""
    return ", ".join(
        f"{app} {round(100 * seconds / piece.length)}%" for app, seconds in totals[:2]
    )


def day(stream: Stream, number: int, now: int, *, hm: bool = False, apps: bool = True) -> str:
    profile = stream.profile
    pieces = stream.day(number, now)
    fmt: Callable[[int], str] = profile.hm if hm else profile.duration
    lines = [f"day {number:05d} · begins {profile.civil(profile.boundary(number))}"]
    if not pieces:
        lines.append("  (nothing recorded)")
        return "\n".join(lines)
    for piece in pieces:
        part = piece.slice
        where = WHERE.get(part.presence, "    ")
        detail = part.mark.source if part.presence == "away" else (
            _apps(stream.store, piece) if apps else ""
        )
        running = " …" if part.end is None and piece.end == now else ""
        lines.append(
            f"  {profile.fraction(piece.start)}  {fmt(piece.length):>7}  {where}  "
            f"{what(part):<{WHAT_WIDTH}}  {detail}{running}".rstrip()
        )
    total = summarize(pieces)
    lines.append("")
    count = total.interruptions
    lines.append(
        f"here {fmt(total.here)} · interrupted {fmt(total.interrupted)}"
        f" ({count} time{'s' if count != 1 else ''}) · away {fmt(total.away)}"
    )
    lines.append(
        f"  intended {fmt(total.intended)} · labelled after {fmt(total.labelled_after)}"
        f" · unaccounted {fmt(total.unaccounted)} · relabelled {fmt(total.relabelled)}"
    )
    for name, seconds in total.names.items():
        lines.append(f"  {fmt(seconds):>7}  {name}")
    return "\n".join(lines)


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
    points = evidence.switch_points(spans, part.start, end)
    if points:
        lines.append("switch points (newest first):")
        for run in points:
            lines.append(
                f"  @{profile.stamp(run.start)}  {evidence.describe(run.app, run.title, 60)}"
            )
    return "\n".join(lines)
