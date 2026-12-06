"""What each command does, shared by `tt` and the palette. Free of GTK.

Every operation returns the text to show and never talks to the daemon: the
palette runs inside the daemon, and `tt` refreshes it after a change.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import shlex
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import entry, juggle, report
from .config import EXAMPLE, Paths, listed
from .daykeep import DaykeepError
from .exchange import ImportReport, atomic_write, export_daykeep, export_jsonl, import_jsonl
from .plan import PlanList
from .store import PRESENCES, Mark, Plan, Store
from .stream import DEFAULT_BOX, Piece, Slice, Stream, StreamError, clean

SERVICE = "tiki-toki.service"
# Tried in order. The screensaver first: the service runs outside your login
# session, so `loginctl lock-session` there may succeed without anything locking.
LOCKERS = (
    ["mate-screensaver-command", "--lock"],
    ["xdg-screensaver", "lock"],
    ["loginctl", "lock-session"],
)
# Give the locker a moment: it may wake the screens as it comes up.
SCREENS_OFF_AFTER = 1.0


class UsageError(Exception):
    """You asked for something that cannot be done as asked."""


# -- the stream ------------------------------------------------------------------------


def status(stream: Stream, now: int, hm: bool = False) -> str:
    return report.status(stream, now, hm=hm)


def now(stream: Stream, text: str, at: int) -> Slice:
    """Cut now, with an optional intention and its timebox: `write report ~.04`.

    `+ name` adds an intention to what you are doing and `- name` drops one (a
    juggle); `a & b` declares several at once.
    """
    intent, box = entry.split_box(text, stream.profile)
    if box is not None and box.add:
        raise UsageError("~+ extends the current slice: use `tt box +LEN`")
    if box is not None and not clean(intent):
        raise UsageError("a timebox goes with an intention; `tt box LEN` sets this slice's")
    planned = DEFAULT_BOX if box is None else box.seconds
    changing = juggle.change(intent)
    if changing is not None:
        return stream.juggle(*changing, at, planned=planned)
    return stream.now(intent or None, at, planned=planned)


def box(stream: Stream, length: str | None, at: int) -> str:
    """Show the current slice's timebox, or set LEN, add +LEN, or none."""
    if length is None:
        return entry.describe_box(stream, stream.current(), at)
    _, typed = entry.split_box("~" + length.strip().removeprefix("~"), stream.profile)
    if typed is None:
        raise UsageError("write a timebox like .04, +.01 or none")
    part = entry.box_current(stream, typed, at)
    return entry.describe_box(stream, part, at)


def cut(stream: Stream, ref: str, text: str | None, at: int) -> str:
    moment = stream.profile.parse(ref.strip().removeprefix("@"), at)
    part = stream.cut(moment, clean(text), at)
    kind = "intention" if part.intent else "label" if part.label else "no label"
    return f"cut at {stream.profile.stamp(moment)} ({kind}); now {report.status(stream, at)}"


def split(stream: Stream, part: Slice, line: str, at: int) -> str:
    """Cut the slice `part` at a moment inside it: `@REF what came after`."""
    ref, text = entry.split_ref(line)
    if ref is None:
        raise UsageError("start with the moment it ended, like @.45")
    moment = stream.profile.parse(ref, at)
    if moment <= part.start or moment >= part.stop(at):
        stamp = stream.profile.stamp
        end = stamp(part.end) if part.end is not None else "now"
        raise UsageError(f"pick a moment inside this slice ({stamp(part.start)} → {end})")
    return cut(stream, ref, text, at)


def interrupt(stream: Stream, at: int) -> str:
    profile = stream.profile
    before = stream.current() if stream.started() else None
    part = stream.interrupt(at)
    if part.presence == "interrupted":
        return f"interrupted at {profile.stamp(at)}; interrupt again when it is over"
    assert before is not None
    took = profile.duration(before.length(at))
    back = f"back to {part.name}" if part.name else "back"
    return f"{back} at {profile.stamp(at)}, after an interruption of {took}"


def ref_and_text(stream: Stream, words: list[str], at: int) -> tuple[str | None, str]:
    """`tt label lunch` labels the current slice; `tt label -1 lunch` the one before.

    The first word is a slice reference only if more words follow it; quote a
    label that starts with something like a number ("2024 planning").
    """
    if len(words) >= 2:
        try:
            stream.resolve(words[0], at)
        except (StreamError, DaykeepError):
            return None, " ".join(words)
        return words[0], " ".join(words[1:])
    return None, " ".join(words)


def label(stream: Stream, part: Slice, text: str) -> str:
    if not clean(text):
        raise UsageError("type the label to give it")
    labelled = stream.label(part, text)
    return f"{stream.profile.stamp(labelled.start)}  {report.what(labelled)}"


def merge(stream: Stream, part: Slice) -> str:
    stream.merge(part)
    return f"joined the slice from {stream.profile.stamp(part.start)} to the one before it"


def move(stream: Stream, part: Slice, at_text: str, at: int) -> str:
    stamp = stream.profile.stamp
    moved = stream.move(part, stream.profile.parse(at_text.strip(), at), at)
    return f"the cut at {stamp(part.start)} is now at {stamp(moved.start)}"


# -- undo ----------------------------------------------------------------------------------


def _describe(stream: Stream, mark: Mark) -> str:
    name = mark.label or mark.intent
    kind = {"away": "away", "interrupted": "interruption"}.get(mark.presence, "")
    what = name or kind or "unlabelled"
    return f"{stream.profile.stamp(mark.at)} ({what})"


def undo_preview(stream: Stream) -> list[str]:
    """What `undo` would revert, one line per slice it touches."""
    lines = []
    for op, before, after in stream.store.peek_undo("you"):
        if op == "insert" and after is not None:
            lines.append(f"remove the cut at {_describe(stream, after)}")
        elif op == "delete" and before is not None:
            lines.append(f"bring back the cut at {_describe(stream, before)}")
        elif before is not None and after is not None:
            changes = []
            for field, shown in (("at", "start"), ("intent", "intention"), ("label", "label"),
                                 ("planned", "timebox"), ("presence", "presence")):
                old, new = getattr(before, field), getattr(after, field)
                if old == new:
                    continue
                if field == "at":
                    old, new = stream.profile.stamp(old), stream.profile.stamp(new)
                elif field == "planned":
                    old = stream.profile.duration(old) if old is not None else "none"
                    new = stream.profile.duration(new) if new is not None else "none"
                changes.append(f"{shown} back to {old or 'none'} (now {new or 'none'})")
            lines.append(f"slice at {_describe(stream, after)}: " + "; ".join(changes or ["—"]))
    if not lines:
        raise UsageError("nothing to undo")
    return lines


def undo(stream: Stream, at: int) -> str:
    count = stream.undo()
    changes = f"{count} change{'s' if count != 1 else ''}"
    return f"undone ({changes}); {report.status(stream, at)}"


# -- plans ----------------------------------------------------------------------------------


def plan_view(stream: Stream, at: int) -> str:
    plans = PlanList(stream.store, stream.profile)
    shown = plans.shown(at)
    if not shown:
        return "no plans; add one with `tt plan add TEXT [~LEN]`"
    current = stream.current().intent if stream.started() else None
    on = PlanList.matching(shown, current)
    lines = []
    number = 0
    for plan in shown:
        if plan.done_at is None:
            number += 1
            tag = f"{number:>3}"
        else:
            tag = "  ✓"
        here = "   ← now" if on is not None and plan.id == on.id else ""
        lines.append(f"{tag}  {plans.describe(plan)}{here}")
    return "\n".join(lines)


def start_plan(stream: Stream, plan: Plan, at: int) -> Slice:
    """Say you are doing this plan now. It is not marked done: that is a tick of yours."""
    return stream.now(plan.text, at)


# -- views and data ---------------------------------------------------------------------------


def day_view(stream: Stream, day: str | None, at: int, hm: bool = False,
             apps: bool = True) -> str:
    number = stream.profile.parse_day(day, at)
    return report.day(stream, number, at, hm=hm, apps=apps)


def evidence_view(stream: Stream, part: Slice, at: int) -> str:
    return report.evidence_view(stream, part, at)


@dataclass(frozen=True)
class ExportOptions:
    format: str = "jsonl"
    start: str | None = None  # first day
    end: str | None = None  # last day, inclusive
    evidence: bool = False
    label: str | None = None
    intent: str | None = None
    name: str | None = None
    presence: str | None = None

    @property
    def filtered(self) -> bool:
        return any(v is not None for v in (self.label, self.intent, self.name, self.presence))

    def keeps(self, piece: Piece) -> bool:
        part = piece.slice
        return (
            (self.label is None or part.label == self.label)
            and (self.intent is None or part.intent == self.intent)
            and (self.name is None or part.name == self.name)
            and (self.presence is None or part.presence == self.presence)
        )


def add_export_arguments(parser: argparse.ArgumentParser) -> None:
    """The export options, the same for `tt export` and the palette's Export."""
    parser.add_argument("--format", choices=("jsonl", "daykeep"), default="jsonl")
    parser.add_argument("--from", dest="start", metavar="DAY")
    parser.add_argument("--to", dest="end", metavar="DAY", help="inclusive")
    parser.add_argument("--with-evidence", dest="evidence", action="store_true")
    parser.add_argument("--label")
    parser.add_argument("--intent")
    parser.add_argument("--name", help="label, or intention when there is no label")
    parser.add_argument("--presence", choices=PRESENCES)


def export_options(args: argparse.Namespace) -> ExportOptions:
    return ExportOptions(
        format=args.format, start=args.start, end=args.end, evidence=args.evidence,
        label=args.label, intent=args.intent, name=args.name, presence=args.presence,
    )


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        raise UsageError(message)


def parse_export(line: str) -> ExportOptions:
    """Export options typed as for `tt export`: `--format daykeep --from -1`."""
    parser = _Parser(prog="export", add_help=False)
    add_export_arguments(parser)
    try:
        words = shlex.split(line)
    except ValueError as error:
        raise UsageError(str(error)) from error
    return export_options(parser.parse_args(words))


def export_text(stream: Stream, options: ExportOptions, at: int) -> str:
    profile = stream.profile
    start = profile.boundary(profile.parse_day(options.start, at)) if options.start else None
    end = profile.boundary(profile.parse_day(options.end, at) + 1) if options.end else None
    buffer = io.StringIO()
    if options.format == "jsonl":
        if options.filtered:
            raise UsageError("filters apply to --format daykeep; jsonl exports whole marks")
        export_jsonl(stream.store, profile, buffer, start=start, end=end,
                     evidence=options.evidence)
    else:
        first = start
        if first is None:
            genesis = stream.store.first_mark()
            if genesis is None:
                raise StreamError("the stream has not started yet")
            first = genesis.at
        export_daykeep(stream, buffer, first, end if end is not None else at, at,
                       options.keeps)
    return buffer.getvalue()


def read_lines(path: str) -> list[str]:
    try:
        return Path(path).read_text(encoding="utf-8").splitlines()
    except OSError as error:
        raise UsageError(f"{path}: {error.strerror or error}") from error


def import_summary(result: ImportReport, dry_run: bool) -> str:
    verb = "would import" if dry_run else "imported"
    return (
        f"{verb}: {result.added} added, {result.updated} updated, {result.unchanged} unchanged, "
        f"{result.conflicts} conflicting, {result.windows} window spans, "
        f"{result.plans} plans, {result.checks} focus checks"
    )


def import_lines(store: Store, lines: list[str], name: str, dry_run: bool) -> str:
    return import_summary(import_jsonl(store, lines, name=name, dry_run=dry_run), dry_run)


def forget_boundary(stream: Stream, day: str, at: int) -> int:
    return stream.profile.boundary(stream.profile.parse_day(day.strip(), at))


def forget(stream: Stream, before: int) -> str:
    removed = stream.store.forget_spans(before)
    return f"forgot window evidence before {stream.profile.stamp(before)} ({removed} spans)"


# -- setup ----------------------------------------------------------------------------------


def ensure_config(paths: Paths) -> Path:
    """The config file, written from the example with the defaults if it is missing."""
    if not paths.config_file.exists():
        atomic_write(paths.config_file, EXAMPLE)
    return paths.config_file


def ignored(paths: Paths) -> str:
    names = listed(paths.config_file, "ignored_apps")
    return "ignored: " + (", ".join(names) if names else "nothing")


def ignore(paths: Paths, app: str, *, remove: bool = False) -> str:
    """Add an application to `ignored_apps` in your config, or take it out."""
    name = app.strip()
    if not name or "," in name or "#" in name or "\n" in name:
        raise UsageError(f"not an application name: {app!r}")
    path = ensure_config(paths)
    names = listed(path, "ignored_apps")
    there = any(other.lower() == name.lower() for other in names)
    if remove:
        if not there:
            return f"{name} is not ignored"
        names = [other for other in names if other.lower() != name.lower()]
        message = f"{name} counts as evidence again"
    else:
        if there:
            return f"{name} is already ignored"
        names.append(name)
        message = f"ignoring {name}: its windows are no evidence of anything"
    _set_setting(path, "ignored_apps", ", ".join(names) or "none")
    return message


def _set_setting(path: Path, key: str, value: str) -> None:
    """Rewrite the line setting `key` (or add one), keeping the rest of the file."""
    lines = path.read_text(encoding="utf-8").splitlines()
    for index in reversed(range(len(lines))):
        line = lines[index].strip()
        name, separator, _ = line.partition("=")
        if separator and not line.startswith("#") and name.strip() == key:
            lines[index] = f"{key} = {value}"
            break
    else:
        lines.append(f"{key} = {value}")
    atomic_write(path, "\n".join(lines) + "\n")


def restart() -> None:
    """Restart the background service (it reads the config when it starts)."""
    if shutil.which("systemctl") is None:
        raise UsageError("systemctl not found; restart `tt daemon` yourself")
    # Detached: when the daemon itself asks, systemd stops it while this runs.
    subprocess.Popen(  # noqa: S603 - a fixed command
        ["systemctl", "--user", "restart", SERVICE],
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


Later = Callable[[float, Callable[[], None]], None]


def locker() -> list[str] | None:
    """The first locking command this machine has."""
    return next((command for command in LOCKERS if shutil.which(command[0])), None)


def lock() -> str:
    """Lock the session with the first locker that works; returns its name."""
    failures = []
    for command in LOCKERS:
        if shutil.which(command[0]) is None:
            continue
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=5,
                                    check=False)
        except (OSError, subprocess.SubprocessError) as error:
            failures.append(f"{command[0]}: {error}")
            continue
        if result.returncode == 0:
            return command[0]
        detail = result.stderr.strip() or result.stdout.strip() or f"exit {result.returncode}"
        failures.append(f"{command[0]}: {detail}")
    raise UsageError("could not lock the session (" + ("; ".join(failures) or "no locker found")
                     + ")")


def away(later: Later, screens_off: Callable[[], bool]) -> str:
    """Lock the session and turn the screens off. The lock itself cuts the stream as away
    (the daemon hears it from the screensaver and logind), so coming back works as after
    any lock."""
    lock()

    def off() -> None:
        with contextlib.suppress(Exception):
            screens_off()

    later(SCREENS_OFF_AFTER, off)
    return "locked; the screens go off"
