"""`tt`: keep, review and move your time stream from the terminal."""

from __future__ import annotations

import argparse
import contextlib
import os
import shlex
import subprocess
import sys
import time
from collections.abc import Callable
from functools import cached_property
from pathlib import Path
from typing import Any

from . import __version__, clock, ops, report
from .config import ConfigError, Paths, Settings
from .control import Client, ControlError
from .daykeep import DaykeepError, Profile
from .exchange import ExchangeError, atomic_write
from .ops import UsageError
from .plan import PlanList
from .store import Store, StoreError
from .stream import Stream, StreamError

PROG = "tt"
__all__ = ["App", "UsageError", "main", "parser"]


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
    print(ops.status(app.stream, clock.now(), hm=args.hm))


def cmd_now(app: App, args: argparse.Namespace) -> None:
    now = clock.now()
    ops.now(app.stream, " ".join(args.intent), now)
    app.refresh_daemon()
    print(report.status(app.stream, now))


def cmd_box(app: App, args: argparse.Namespace) -> None:
    message = ops.box(app.stream, args.length, clock.now())
    if args.length is not None:
        app.refresh_daemon()
    print(message)


def cmd_cut(app: App, args: argparse.Namespace) -> None:
    message = ops.cut(app.stream, args.ref, " ".join(args.text) or None, clock.now())
    app.refresh_daemon()
    print(message)


def cmd_interrupt(app: App, args: argparse.Namespace) -> None:
    message = ops.interrupt(app.stream, clock.now())
    app.refresh_daemon()
    print(message.replace("interrupt again", "`tt interrupt` again"))


def cmd_away(app: App, args: argparse.Namespace) -> None:
    def later(delay: float, callback: Callable[[], None]) -> None:
        time.sleep(delay)
        callback()

    print(ops.away(later, screens_off))


def screens_off() -> bool:
    from .desktop.xidle import screens_off as off

    return off()


def cmd_plan(app: App, args: argparse.Namespace) -> None:
    now = clock.now()
    plans = PlanList(app.store, app.profile)
    action = args.action
    if action == "add":
        plans.add(" ".join(args.text))
    elif action == "done":
        plans.done(plans.pick(args.number), now)
    elif action == "rm":
        plans.remove(plans.pick(args.number))
    elif action == "mv":
        plans.move(plans.pick(args.number), args.to - 1)
    if action is not None:
        app.refresh_daemon()
    print(ops.plan_view(app.stream, now))


def cmd_panel(app: App, args: argparse.Namespace) -> None:
    try:
        shown = app.client().call("panel", {})
    except ControlError as error:
        raise UsageError("the plan panel lives in the daemon, which is not running") from error
    print("plan panel " + ("open" if shown else "folded"))


def cmd_label(app: App, args: argparse.Namespace) -> None:
    now = clock.now()
    ref, text = ops.ref_and_text(app.stream, args.words, now)
    message = ops.label(app.stream, app.stream.resolve(ref, now), text)
    app.refresh_daemon()
    print(message)


def cmd_merge(app: App, args: argparse.Namespace) -> None:
    message = ops.merge(app.stream, app.stream.resolve(args.ref, clock.now()))
    app.refresh_daemon()
    print(message)


def cmd_move(app: App, args: argparse.Namespace) -> None:
    now = clock.now()
    message = ops.move(app.stream, app.stream.resolve(args.ref, now), args.at, now)
    app.refresh_daemon()
    print(message)


def cmd_undo(app: App, args: argparse.Namespace) -> None:
    if args.dry_run:
        print("would undo:")
        for line in ops.undo_preview(app.stream):
            print(f"  {line}")
        return
    message = ops.undo(app.stream, clock.now())
    app.refresh_daemon()
    print(message)


def cmd_day(app: App, args: argparse.Namespace) -> None:
    print(ops.day_view(app.stream, args.day, clock.now(), hm=args.hm, apps=not args.no_apps))


def cmd_evidence(app: App, args: argparse.Namespace) -> None:
    now = clock.now()
    print(ops.evidence_view(app.stream, app.stream.resolve(args.ref, now), now))


def cmd_export(app: App, args: argparse.Namespace) -> None:
    text = ops.export_text(app.stream, ops.export_options(args), clock.now())
    if args.output:
        atomic_write(Path(args.output), text)
    else:
        sys.stdout.write(text)


def cmd_import(app: App, args: argparse.Namespace) -> None:
    name = args.file
    lines = sys.stdin.read().splitlines() if name == "-" else ops.read_lines(name)
    message = ops.import_lines(app.store, lines, name, args.dry_run)
    if not args.dry_run:
        app.refresh_daemon()
    print(message)


def cmd_forget(app: App, args: argparse.Namespace) -> None:
    print(ops.forget(app.stream, ops.forget_boundary(app.stream, args.before, clock.now())))


def cmd_prompt(app: App, args: argparse.Namespace) -> None:
    try:
        app.client().call("prompt", {})
        return
    except ControlError:
        pass
    from .desktop.palette import run_standalone

    run_standalone(app.stream, app.paths)


def cmd_daemon(app: App, args: argparse.Namespace) -> None:
    from .desktop.daemon import run

    run(app.paths, app.profile, app.settings)


def daemon_status(app: App) -> dict[str, Any] | None:
    try:
        status = app.client().call("status", timeout=1)
    except ControlError:
        return None
    return status if isinstance(status, dict) else None


def cmd_doctor(app: App, args: argparse.Namespace) -> None:
    from .doctor import checks

    failed = 0
    for ok, name, detail in checks(app.paths, app.stream, daemon_status(app)):
        failed += not ok
        print(f"{'ok ' if ok else 'NO '} {name}: {detail}")
    if failed:
        raise SystemExit(1)


def cmd_config(app: App, args: argparse.Namespace) -> None:
    from .config import EXAMPLE

    if not args.edit:
        print(f"# {app.paths.config_file}")
        print(EXAMPLE, end="")
        return
    path = ops.ensure_config(app.paths)
    editor = app.env.get("VISUAL") or app.env.get("EDITOR")
    command = [*shlex.split(editor), str(path)] if editor else ["xdg-open", str(path)]
    try:
        subprocess.run(command, check=False)  # noqa: S603 - your own editor
    except OSError as error:
        raise UsageError(f"could not open {path}: {error}") from error
    print(f"{path}: `tt restart` applies your changes")


def cmd_ignore(app: App, args: argparse.Namespace) -> None:
    if args.app is None:
        if args.remove:
            raise UsageError("say which application to stop ignoring")
        print(ops.ignored(app.paths))
        return
    print(ops.ignore(app.paths, args.app, remove=args.remove))
    with contextlib.suppress(ControlError, ValueError):
        app.client().call("reload-ignored", timeout=1)


def cmd_restart(app: App, args: argparse.Namespace) -> None:
    ops.restart()
    print("restarting the service")


# -- parser ---------------------------------------------------------------------------


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(
        prog=PROG,
        description="Keep the stream of your time, in daykeep's personal days.",
        epilog="REF is a moment: 14370.4512, .4512 (today), 70.45 (most recent day ending "
        "in 70), 10:48, -.01 (that long ago). As a slice: 0 is the current one, -1 the "
        "one before.",
    )
    top.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = top.add_subparsers(dest="command", metavar="COMMAND")

    status = sub.add_parser("status", help="the slice you are in now")
    status.add_argument("--hm", action="store_true", help="hours and minutes")
    status.set_defaults(run=cmd_status)

    now = sub.add_parser(
        "now", help="cut now; optionally say what you are about to do",
        description="`tt now write report ~.04` declares an intention and its timebox; "
        "`tt now + review PR` juggles one more with what you are doing, "
        "`tt now - review PR` drops one, `tt now 'a & b'` declares several.",
    )
    now.add_argument(
        "intent", nargs="*", help="your intention for the new slice; end with ~LEN for its timebox"
    )
    now.set_defaults(run=cmd_now)

    box = sub.add_parser(
        "box", help="the current slice's timebox: show it, set LEN, add +LEN, or none"
    )
    box.add_argument("length", nargs="?", metavar="LEN|+LEN|none")
    box.set_defaults(run=cmd_box)

    plan = sub.add_parser("plan", help="your planned tasks: list, add, done, rm, mv")
    plan.set_defaults(run=cmd_plan, action=None)
    plan_sub = plan.add_subparsers(dest="action", metavar="ACTION")
    plan_add = plan_sub.add_parser("add", help="add TEXT [~LEN] at the end")
    plan_add.add_argument("text", nargs="+")
    for name, text in (("done", "mark plan N done"), ("rm", "remove plan N")):
        action = plan_sub.add_parser(name, help=text)
        action.add_argument("number", type=int, metavar="N")
    plan_mv = plan_sub.add_parser("mv", help="move plan N to place TO")
    plan_mv.add_argument("number", type=int, metavar="N")
    plan_mv.add_argument("to", type=int, metavar="TO")

    panel = sub.add_parser("panel", help="open or fold the plan panel")
    panel.set_defaults(run=cmd_panel)

    cut = sub.add_parser("cut", help="it ended earlier: cut at REF; TEXT describes REF → now")
    cut.add_argument("ref", metavar="REF")
    cut.add_argument("text", nargs="*")
    cut.set_defaults(run=cmd_cut)

    interrupt = sub.add_parser(
        "interrupt", help="start an interruption, or end it and resume"
    )
    interrupt.set_defaults(run=cmd_interrupt)

    away = sub.add_parser(
        "away", help="lock the session and turn the screens off; you are away until you unlock"
    )
    away.set_defaults(run=cmd_away)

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

    undo = sub.add_parser("undo", help="revert your last change to the slices")
    undo.add_argument("--dry-run", action="store_true", help="only show what it would revert")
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
    ops.add_export_arguments(export)
    export.add_argument("-o", "--output", metavar="FILE")
    export.set_defaults(run=cmd_export)

    imp = sub.add_parser("import", help="merge a JSONL export into the record")
    imp.add_argument("file", metavar="FILE", help="- for standard input")
    imp.add_argument("--dry-run", action="store_true")
    imp.set_defaults(run=cmd_import)

    forget = sub.add_parser("forget", help="delete window evidence before a day")
    forget.add_argument("--before", required=True, metavar="DAY")
    forget.set_defaults(run=cmd_forget)

    prompt = sub.add_parser("prompt", help="open the palette (bound to the right Win key)")
    prompt.set_defaults(run=cmd_prompt)

    daemon = sub.add_parser("daemon", help="run the background service")
    daemon.set_defaults(run=cmd_daemon)

    doctor = sub.add_parser("doctor", help="check that everything is in place")
    doctor.set_defaults(run=cmd_doctor)

    config = sub.add_parser("config", help="print an example config with the defaults")
    config.add_argument("--edit", action="store_true",
                        help="open your config in $VISUAL/$EDITOR (created if missing)")
    config.set_defaults(run=cmd_config)

    ignore = sub.add_parser(
        "ignore", help="windows of APP are no evidence of anything (alone: list them)",
        description="APP is a window class as `tt evidence` shows it, e.g. Blueman-manager. "
        "With the window in focus, the palette's More → X ignores it without typing.",
    )
    ignore.add_argument("app", nargs="?", metavar="APP")
    ignore.add_argument("-r", "--remove", action="store_true", help="count APP as evidence again")
    ignore.set_defaults(run=cmd_ignore)

    restart = sub.add_parser("restart", help="restart the service, e.g. after a config change")
    restart.set_defaults(run=cmd_restart)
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
