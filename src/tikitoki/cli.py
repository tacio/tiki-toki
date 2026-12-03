"""`tt`: keep, review and move your time stream from the terminal."""

from __future__ import annotations

import argparse
import contextlib
import io
import os
import sys
from collections.abc import Callable
from functools import cached_property
from pathlib import Path

from . import __version__, clock, entry, report
from .config import ConfigError, Paths, Settings
from .control import Client, ControlError
from .daykeep import DaykeepError, Profile
from .exchange import ExchangeError, atomic_write, export_daykeep, export_jsonl, import_jsonl
from .store import PRESENCES, Store, StoreError
from .stream import Piece, Stream, StreamError

PROG = "tt"


class UsageError(Exception):
    pass


class App:
    """Everything a command may need, opened only when first used."""

    def __init__(self, env: dict[str, str] | None = None) -> None:
        self.env = dict(os.environ if env is None else env)
        self.paths = Paths.from_env(self.env)

    @cached_property
    def profile(self) -> Profile:
        return Profile.load(self.env)

    @cached_property
    def settings(self) -> Settings:
        return Settings.load(self.profile, self.paths.config_file)

    @cached_property
    def store(self) -> Store:
        return Store(self.paths.database)

    @cached_property
    def stream(self) -> Stream:
        return Stream(self.store, self.profile, self.settings)

    def client(self) -> Client:
        return Client(self.paths.socket)

    def refresh_daemon(self) -> None:
        with contextlib.suppress(ControlError, ValueError):
            self.client().call("refresh", timeout=0.5)


# -- commands ----------------------------------------------------------------------------


def cmd_status(app: App, args: argparse.Namespace) -> None:
    print(report.status(app.stream, clock.now(), hm=args.hm))


def cmd_now(app: App, args: argparse.Namespace) -> None:
    now = clock.now()
    app.stream.now(" ".join(args.intent) or None, now)
    app.refresh_daemon()
    print(report.status(app.stream, now))


def cmd_cut(app: App, args: argparse.Namespace) -> None:
    now = clock.now()
    at = app.profile.parse(args.ref, now)
    part = app.stream.cut(at, " ".join(args.text) or None, now)
    app.refresh_daemon()
    kind = "intention" if part.intent else "label" if part.label else "no label"
    print(f"cut at {app.profile.stamp(at)} ({kind}); now {report.status(app.stream, now)}")


def cmd_interrupt(app: App, args: argparse.Namespace) -> None:
    now = clock.now()
    before = app.stream.current() if app.stream.started() else None
    part = app.stream.interrupt(now)
    app.refresh_daemon()
    if part.presence == "interrupted":
        print(f"interrupted at {app.profile.stamp(now)}; `tt interrupt` again when it is over")
        return
    assert before is not None
    took = app.profile.duration(before.length(now))
    back = f"back to {part.intent}" if part.intent else "back"
    print(f"{back} at {app.profile.stamp(now)}, after an interruption of {took}")


def _ref_and_text(app: App, words: list[str], now: int) -> tuple[str | None, str]:
    """`tt label lunch` labels the current slice; `tt label -1 lunch` the one before.

    The first word is a slice reference only if more words follow it; quote a
    label that starts with something like a number ("2024 planning").
    """
    if len(words) >= 2:
        try:
            app.stream.resolve(words[0], now)
        except (StreamError, DaykeepError):
            return None, " ".join(words)
        return words[0], " ".join(words[1:])
    return None, " ".join(words)


def cmd_label(app: App, args: argparse.Namespace) -> None:
    now = clock.now()
    ref, text = _ref_and_text(app, args.words, now)
    part = app.stream.label(app.stream.resolve(ref, now), text or None)
    app.refresh_daemon()
    print(f"{app.profile.stamp(part.start)}  {report.what(part)}")


def cmd_merge(app: App, args: argparse.Namespace) -> None:
    now = clock.now()
    part = app.stream.resolve(args.ref, now)
    app.stream.merge(part)
    app.refresh_daemon()
    print(f"joined the slice from {app.profile.stamp(part.start)} to the one before it")


def cmd_move(app: App, args: argparse.Namespace) -> None:
    now = clock.now()
    part = app.stream.resolve(args.ref, now)
    moved = app.stream.move(part, app.profile.parse(args.at, now), now)
    app.refresh_daemon()
    stamp = app.profile.stamp
    print(f"the cut at {stamp(part.start)} is now at {stamp(moved.start)}")


def cmd_undo(app: App, args: argparse.Namespace) -> None:
    count = app.stream.undo()
    app.refresh_daemon()
    changes = f"{count} change{'s' if count != 1 else ''}"
    print(f"undone ({changes}); {report.status(app.stream, clock.now())}")


def cmd_day(app: App, args: argparse.Namespace) -> None:
    now = clock.now()
    number = app.profile.parse_day(args.day, now)
    print(report.day(app.stream, number, now, hm=args.hm, apps=not args.no_apps))


def cmd_evidence(app: App, args: argparse.Namespace) -> None:
    now = clock.now()
    print(report.evidence_view(app.stream, app.stream.resolve(args.ref, now), now))


def _range(app: App, args: argparse.Namespace, now: int) -> tuple[int | None, int | None]:
    start = app.profile.boundary(app.profile.parse_day(args.start, now)) if args.start else None
    end = app.profile.boundary(app.profile.parse_day(args.end, now) + 1) if args.end else None
    return start, end


def _keeps(args: argparse.Namespace) -> Callable[[Piece], bool]:
    def keep(piece: Piece) -> bool:
        part = piece.slice
        return (
            (args.label is None or part.label == args.label)
            and (args.intent is None or part.intent == args.intent)
            and (args.name is None or part.name == args.name)
            and (args.presence is None or part.presence == args.presence)
        )

    return keep


def cmd_export(app: App, args: argparse.Namespace) -> None:
    now = clock.now()
    start, end = _range(app, args, now)
    buffer = io.StringIO()
    if args.format == "jsonl":
        if any(value is not None for value in (args.label, args.intent, args.name, args.presence)):
            raise UsageError("filters apply to --format daykeep; jsonl exports whole marks")
        export_jsonl(app.store, app.profile, buffer, start=start, end=end, evidence=args.evidence)
    else:
        first = start
        if first is None:
            genesis = app.store.first_mark()
            if genesis is None:
                raise StreamError("the stream has not started yet")
            first = genesis.at
        export_daykeep(app.stream, buffer, first, end if end is not None else now, now,
                       _keeps(args))
    if args.output:
        atomic_write(Path(args.output), buffer.getvalue())
    else:
        sys.stdout.write(buffer.getvalue())


def cmd_import(app: App, args: argparse.Namespace) -> None:
    name = args.file
    if name == "-":
        lines = sys.stdin.read().splitlines()
    else:
        try:
            lines = Path(name).read_text(encoding="utf-8").splitlines()
        except OSError as error:
            raise UsageError(f"{name}: {error.strerror or error}") from error
    result = import_jsonl(app.store, lines, name=name, dry_run=args.dry_run)
    if not args.dry_run:
        app.refresh_daemon()
    verb = "would import" if args.dry_run else "imported"
    print(
        f"{verb}: {result.added} added, {result.updated} updated, {result.unchanged} unchanged, "
        f"{result.conflicts} conflicting, {result.windows} window spans"
    )


def cmd_forget(app: App, args: argparse.Namespace) -> None:
    now = clock.now()
    before = app.profile.boundary(app.profile.parse_day(args.before, now))
    removed = app.store.forget_spans(before)
    print(f"forgot window evidence before {app.profile.stamp(before)} ({removed} spans)")


def cmd_prompt(app: App, args: argparse.Namespace) -> None:
    try:
        app.client().call("prompt", {"mode": args.mode, "prefill": args.prefill or ""})
        return
    except ControlError:
        pass
    from .desktop.prompt import run_standalone

    run_standalone(app.stream, args.mode, args.prefill or "")


def cmd_daemon(app: App, args: argparse.Namespace) -> None:
    from .desktop.daemon import run

    run(app.paths, app.profile, app.settings)


def cmd_doctor(app: App, args: argparse.Namespace) -> None:
    from .doctor import checks

    failed = 0
    for ok, name, detail in checks(app):
        failed += not ok
        print(f"{'ok ' if ok else 'NO '} {name}: {detail}")
    if failed:
        raise SystemExit(1)


def cmd_config(app: App, args: argparse.Namespace) -> None:
    from .config import EXAMPLE

    print(f"# {app.paths.config_file}")
    print(EXAMPLE, end="")


# -- parser ---------------------------------------------------------------------------


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(
        prog=PROG,
        description="Keep the stream of your time, in daykeep's personal days.",
        epilog="REF is a moment: 14370.4512, .4512 (today), 70.45 (most recent day ending "
        "in 70), 10:48, -.0104 (that long ago). As a slice: 0 is the current one, -1 the "
        "one before.",
    )
    top.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = top.add_subparsers(dest="command", metavar="COMMAND")

    status = sub.add_parser("status", help="the slice you are in now")
    status.add_argument("--hm", action="store_true", help="hours and minutes")
    status.set_defaults(run=cmd_status)

    now = sub.add_parser("now", help="cut now; optionally say what you are about to do")
    now.add_argument("intent", nargs="*", help="your intention for the new slice")
    now.set_defaults(run=cmd_now)

    cut = sub.add_parser("cut", help="it ended earlier: cut at REF; TEXT describes REF → now")
    cut.add_argument("ref", metavar="REF")
    cut.add_argument("text", nargs="*")
    cut.set_defaults(run=cmd_cut)

    interrupt = sub.add_parser(
        "interrupt", help="start an interruption, or end it and resume (bind this to a hotkey)"
    )
    interrupt.set_defaults(run=cmd_interrupt)

    label = sub.add_parser("label", help="say what a slice was: [REF] TEXT")
    label.add_argument("words", nargs="+", metavar="[REF] TEXT")
    label.set_defaults(run=cmd_label)

    merge = sub.add_parser(
        "merge", help="remove the cut starting a slice, joining it to the one before"
    )
    merge.add_argument("ref", metavar="REF")
    merge.set_defaults(run=cmd_merge)

    move = sub.add_parser("move", help="move the cut starting a slice to AT")
    move.add_argument("ref", metavar="REF")
    move.add_argument("at", metavar="AT")
    move.set_defaults(run=cmd_move)

    undo = sub.add_parser("undo", help="revert your last change")
    undo.set_defaults(run=cmd_undo)

    day = sub.add_parser("day", help="one personal day: slices and totals")
    day.add_argument("day", nargs="?", help="14370, 70, or -1 for yesterday (default today)")
    day.add_argument("--hm", action="store_true", help="hours and minutes")
    day.add_argument("--no-apps", action="store_true", help="hide window evidence")
    day.set_defaults(run=cmd_day)

    ev = sub.add_parser("evidence", help="window focus during a slice, and its switch points")
    ev.add_argument("ref", nargs="?", metavar="REF")
    ev.set_defaults(run=cmd_evidence)

    export = sub.add_parser("export", help="write the record as JSONL or daykeep ranges")
    export.add_argument("--format", choices=("jsonl", "daykeep"), default="jsonl")
    export.add_argument("--from", dest="start", metavar="DAY")
    export.add_argument("--to", dest="end", metavar="DAY", help="inclusive")
    export.add_argument("--with-evidence", dest="evidence", action="store_true")
    export.add_argument("--label")
    export.add_argument("--intent")
    export.add_argument("--name", help="label, or intention when there is no label")
    export.add_argument("--presence", choices=PRESENCES)
    export.add_argument("-o", "--output", metavar="FILE")
    export.set_defaults(run=cmd_export)

    imp = sub.add_parser("import", help="merge a JSONL export into the record")
    imp.add_argument("file", metavar="FILE", help="- for standard input")
    imp.add_argument("--dry-run", action="store_true")
    imp.set_defaults(run=cmd_import)

    forget = sub.add_parser("forget", help="delete window evidence before a day")
    forget.add_argument("--before", required=True, metavar="DAY")
    forget.set_defaults(run=cmd_forget)

    prompt = sub.add_parser("prompt", help="open the one-line prompt (bind this to a hotkey)")
    prompt.add_argument("--mode", choices=entry.MODES, default="now")
    prompt.add_argument("--prefill", help="start the line with this text, e.g. @")
    prompt.set_defaults(run=cmd_prompt)

    daemon = sub.add_parser("daemon", help="run the background service")
    daemon.set_defaults(run=cmd_daemon)

    doctor = sub.add_parser("doctor", help="check that everything is in place")
    doctor.set_defaults(run=cmd_doctor)

    config = sub.add_parser("config", help="print an example config with the defaults")
    config.set_defaults(run=cmd_config)
    return top


def main(argv: list[str] | None = None, env: dict[str, str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.command is None:
        args = parser().parse_args(["status", *(argv or [])])
    app = App(env)
    try:
        args.run(app, args)
    except (UsageError, ConfigError) as error:
        print(f"{PROG}: {error}", file=sys.stderr)
        return 2
    except DaykeepError as error:
        print(f"{PROG}: {error}", file=sys.stderr)
        return 2 if "config" in str(error) or "DAYKEEP_" in str(error) else 1
    except (StreamError, StoreError, ExchangeError, ControlError) as error:
        print(f"{PROG}: {error}", file=sys.stderr)
        return 1
    except BrokenPipeError:
        return 0
    except OSError as error:
        print(f"{PROG}: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
