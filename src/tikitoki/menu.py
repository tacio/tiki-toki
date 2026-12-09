"""The palette's behaviour: screens, keys and what each action does. Free of GTK.

The window (desktop/palette.py) only draws `Menu.view()` and passes keys,
clicks and typed text back. Screens stack: Esc goes back one, and closes the
palette from Home. Actions on Home and More close the palette when they
succeed; actions on a list (Plan, Day) return to it. An error keeps the palette
open and shows what went wrong.

Nothing here marks a plan done or moves on by itself: Start now declares the
plan as what you do now, and only Space ticks it.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Protocol

from . import actions, juggle, ops, report, suggest
from .config import ConfigError, Paths
from .daykeep import DaykeepError
from .exchange import ExchangeError, atomic_write
from .plan import PlanList
from .store import Plan, StoreError
from .stream import Piece, Slice, Stream, StreamError

LOGGER = logging.getLogger(__name__)
ERRORS = (
    ops.UsageError, StreamError, StoreError, DaykeepError, ExchangeError, ConfigError, OSError,
)


class Reply(Enum):
    HANDLED = "handled"
    PASS = "pass"  # let the text entry have the key
    CLOSE = "close"


class Host(Protocol):
    """What only the running service can do."""

    def asking(self) -> bool: ...
    def set_asking(self, on: bool) -> None: ...
    def panel_open(self) -> bool: ...
    def toggle_panel(self) -> bool: ...
    def changed(self) -> None: ...
    def status(self) -> dict[str, Any]: ...
    def focused_app(self) -> str | None: ...
    def reload_ignored(self) -> None: ...
    def back_at(self) -> int | None: ...


@dataclass
class Desk:
    """What only the desktop can do; the tests pass fakes."""

    later: Callable[[float, Callable[[], None]], None]
    open_path: Callable[[Path], None]
    screens_off: Callable[[], bool]


@dataclass(frozen=True)
class Row:
    key: str  # shown key, or ""
    text: str
    enabled: bool = True
    style: str = ""  # "done", "on", "mono", "current-mono"


@dataclass(frozen=True)
class FileRequest:
    save: bool
    title: str
    name: str  # suggested file name when saving
    chosen: Callable[[str | None], None]


@dataclass(frozen=True)
class View:
    title: str
    state: list[str]
    hint: str
    entry: str | None  # None: no text entry on this screen; else what to type
    text: str  # what the entry should hold
    rows: list[Row]
    selected: int | None
    block: str | None  # read-only text
    feedback: str
    error: bool
    footer: str


# -- screens -----------------------------------------------------------------------------


@dataclass
class Frame:
    title: str
    selected: int = 0

    def rows(self, menu: Menu) -> list[Row]:
        return []

    def block(self, menu: Menu) -> str | None:
        return None

    def press(self, menu: Menu, key: str) -> Reply | None:
        """A key this screen knows, or None."""
        return None

    def activate(self, menu: Menu, index: int) -> Reply:
        return Reply.HANDLED

    def footer(self, menu: Menu) -> str:
        return "Esc back"


@dataclass
class ActionMenu(Frame):
    screen: str = "home"

    def rows(self, menu: Menu) -> list[Row]:
        result = []
        for action in actions.on(self.screen):
            enabled = not action.service or menu.host is not None
            text = menu.label(action) + ("" if enabled else "  (needs the service)")
            result.append(Row(actions.shown_key(action.key), text, enabled))
        return result

    def press(self, menu: Menu, key: str) -> Reply | None:
        for index, action in enumerate(actions.on(self.screen)):
            if action.key == key:
                self.selected = index
                return menu.run(action.id)
        return None

    def activate(self, menu: Menu, index: int) -> Reply:
        return menu.run(actions.on(self.screen)[index].id)

    def footer(self, menu: Menu) -> str:
        back = "Esc closes" if self is menu.stack[0] else "Esc back"
        return f"a key, or ↑↓ and Enter  ·  {back}"


@dataclass
class TextFrame(Frame):
    grammar: str = ""
    submit: Callable[[str], Reply] = lambda _text: Reply.HANDLED
    offers: Callable[[str], list[suggest.Suggestion]] = lambda _text: []
    text: str = ""
    picked: bool = False

    def suggestions(self) -> list[suggest.Suggestion]:
        return self.offers(self.text)

    def rows(self, menu: Menu) -> list[Row]:
        return [Row("", shown) for shown, _ in self.suggestions()]

    def fill(self, index: int) -> bool:
        """Put suggestion `index` in the line; True if it was an @moment (type on)."""
        offered = self.suggestions()
        if not offered:
            return False
        inserted = offered[min(index, len(offered) - 1)][1]
        self.text = inserted
        self.picked = False
        self.selected = 0
        return inserted.startswith("@")

    def activate(self, menu: Menu, index: int) -> Reply:
        self.fill(index)
        return Reply.HANDLED

    def footer(self, menu: Menu) -> str:
        return "Enter  ·  Tab or ↑↓ picks a suggestion  ·  Esc back"


@dataclass
class ConfirmFrame(Frame):
    question: str = ""
    confirm: Callable[[], Reply] = lambda: Reply.HANDLED

    def block(self, menu: Menu) -> str | None:
        return self.question

    def press(self, menu: Menu, key: str) -> Reply | None:
        if key == "return":
            return menu.attempt(self.confirm)
        return None

    def footer(self, menu: Menu) -> str:
        return "Enter: yes  ·  Esc: no"


@dataclass
class TextView(Frame):
    content: str = ""

    def block(self, menu: Menu) -> str | None:
        return self.content


@dataclass
class PlanFrame(Frame):
    plans: list[Plan] = field(default_factory=list)
    removing: str | None = None  # the plan Delete was pressed on once

    def rows(self, menu: Menu) -> list[Row]:
        listed = PlanList(menu.stream.store, menu.stream.profile)
        self.plans = listed.shown(menu.now())
        part = menu.current()
        intent = part.intent if part is not None else None
        on = PlanList.matching(self.plans, intent)
        result = []
        number = 0
        for plan in self.plans:
            if plan.done_at is None:
                number += 1
                key, style = str(number) if number <= 9 else "", ""
            else:
                key, style = "✓", "done"
            if on is not None and plan.id == on.id:
                style = "on"
            result.append(Row(key, listed.describe(plan), style=style))
        if self.plans:
            self.selected = min(self.selected, len(self.plans) - 1)
        return result

    def block(self, menu: Menu) -> str | None:
        return None if self.plans else "Nothing planned. A adds a plan."

    def chosen(self, menu: Menu) -> Plan:
        self.rows(menu)
        if not self.plans:
            raise ops.UsageError("nothing planned; A adds a plan")
        return self.plans[self.selected]

    def press(self, menu: Menu, key: str) -> Reply | None:
        action = next((a for a in actions.on("plan") if a.key == key), None)
        if action is None:
            return None
        if action.id != "plan-remove":
            self.removing = None
        return menu.run(action.id)

    def activate(self, menu: Menu, index: int) -> Reply:
        self.selected = index
        return menu.run("plan-start")

    def footer(self, menu: Menu) -> str:
        keys = "  ·  ".join(
            f"{actions.shown_key(a.key)} {a.label.lower()}" for a in actions.on("plan")
            if a.id != "plan-down"
        )
        return keys.replace("Alt+↑ move up", "Alt+↑↓ move") + "  ·  Esc back"


@dataclass
class DayFrame(Frame):
    number: int = 0
    hm: bool = False
    pieces: list[Piece] = field(default_factory=list)
    fresh: bool = True  # select the slice you are in when first shown

    def rows(self, menu: Menu) -> list[Row]:
        now = menu.now()
        self.pieces = menu.stream.day(self.number, now)
        result = []
        for piece in self.pieces:
            line = report.day_line(menu.stream, piece, now, hm=self.hm)
            current = piece.slice.end is None
            result.append(Row("", line, style="current-mono" if current else "mono"))
        if self.fresh and self.pieces:
            self.selected = len(self.pieces) - 1
            self.fresh = False
        if self.pieces:
            self.selected = min(self.selected, len(self.pieces) - 1)
        return result

    def block(self, menu: Menu) -> str | None:
        if not self.pieces:
            return "(nothing recorded)"
        return "\n".join(report.day_totals(menu.stream, self.number, self.pieces, hm=self.hm))

    def chosen(self, menu: Menu) -> Slice:
        self.rows(menu)
        if not self.pieces:
            raise ops.UsageError("nothing recorded on this day")
        return self.pieces[self.selected].slice

    def press(self, menu: Menu, key: str) -> Reply | None:
        action = next((a for a in actions.on("day") if a.key == key), None)
        return None if action is None else menu.run(action.id)

    def activate(self, menu: Menu, index: int) -> Reply:
        self.selected = index
        return Reply.HANDLED

    def footer(self, menu: Menu) -> str:
        keys = "  ·  ".join(
            f"{actions.shown_key(a.key)} {a.label.lower().rstrip('…')}"
            for a in actions.on("day") if a.id not in ("day-back", "day-next")
        )
        return f"↑↓ slice  ·  {keys}  ·  ←→ day  ·  Esc back"


# -- the menu ------------------------------------------------------------------------------


class Menu:
    def __init__(
        self,
        stream: Stream,
        paths: Paths,
        now: Callable[[], int],
        desk: Desk,
        host: Host | None = None,
        reason: tuple[str, str] | None = None,
    ) -> None:
        self.stream = stream
        self.paths = paths
        self.now = now
        self.desk = desk
        self.host = host
        self.reason = reason
        self.stack: list[Frame] = [ActionMenu("Tiki-Toki", screen="home")]
        self.feedback = ""
        self.error = False
        self.file: FileRequest | None = None  # a file dialog the window should open

    @property
    def frame(self) -> Frame:
        return self.stack[-1]

    def current(self) -> Slice | None:
        return self.stream.current() if self.stream.started() else None

    def changed(self) -> None:
        if self.host is not None:
            self.host.changed()

    def cut_at(self) -> int:
        """Where what you do now begins: now, or, back from an interruption you were
        idle in a while, your first input after it (the service saw it)."""
        back = self.host.back_at() if self.host is not None else None
        return back if back is not None else self.now()

    def tell(self, text: str, error: bool = False) -> None:
        self.feedback, self.error = text, error

    def push(self, frame: Frame) -> Reply:
        self.stack.append(frame)
        self.tell("")
        return Reply.HANDLED

    def back(self) -> Reply:
        self.stack.pop()
        self.tell("")
        return Reply.HANDLED if self.stack else Reply.CLOSE

    def back_to(self, kind: type[Frame], message: str) -> Reply:
        while len(self.stack) > 1 and not isinstance(self.frame, kind):
            self.stack.pop()
        self.tell(message)
        return Reply.HANDLED

    def attempt(self, work: Callable[[], Reply]) -> Reply:
        try:
            return work()
        except ERRORS as error:
            self.tell(str(error), error=True)
            return Reply.HANDLED

    # -- keys ------------------------------------------------------------------------------

    def press(self, key: str) -> Reply:
        frame = self.frame
        if key == "escape":
            return self.back()
        if isinstance(frame, TextFrame):
            return self._press_text(frame, key)
        rows = len(frame.rows(self))
        if key in ("tab", "down", "shift+tab", "up") and rows:
            step = 1 if key in ("tab", "down") else -1
            frame.selected = (frame.selected + step) % rows
            return Reply.HANDLED
        handled = frame.press(self, key)
        if handled is not None:
            return handled
        if key in ("return", "kp_enter") and rows:
            return frame.activate(self, frame.selected)
        if key.isdigit() and 1 <= int(key) <= rows:
            frame.selected = int(key) - 1
            return Reply.HANDLED
        if key in ("return", "kp_enter"):
            return self.back() if isinstance(frame, TextView) else Reply.HANDLED
        self.tell(f"No action for {actions.shown_key(key)} here", error=True)
        return Reply.HANDLED

    def _press_text(self, frame: TextFrame, key: str) -> Reply:
        offered = frame.suggestions()
        if key in ("tab", "down", "shift+tab", "up"):
            if offered:
                if key in ("tab", "shift+tab") and len(offered) == 1:
                    frame.fill(0)
                    return Reply.HANDLED
                step = 1 if key in ("tab", "down") else -1
                start = frame.selected if frame.picked else (-1 if step > 0 else 0)
                frame.selected = (start + step) % len(offered)
                frame.picked = True
            return Reply.HANDLED
        if key in ("return", "kp_enter"):
            if frame.picked and offered and frame.fill(frame.selected):
                return Reply.HANDLED  # an @moment picked: now type what came after
            return self.attempt(lambda: frame.submit(frame.text))
        return Reply.PASS

    def typed(self, text: str) -> None:
        """The text entry now holds `text`."""
        frame = self.frame
        if isinstance(frame, TextFrame) and frame.text != text:
            frame.text = text
            frame.picked = False
            frame.selected = 0

    def activate(self, index: int) -> Reply:
        frame = self.frame
        frame.selected = index
        return self.attempt(lambda: frame.activate(self, index))

    # -- what to draw ----------------------------------------------------------------------

    def state(self) -> list[str]:
        now = self.now()
        part = self.current()
        if part is None:
            return ["The stream has not started: N starts it."]
        lines = [report.status(self.stream, now)]
        on = PlanList.matching(PlanList(self.stream.store, self.stream.profile).open(),
                               part.intent)
        if on is not None:
            lines.append(f"on plan: {on.text}")
        if self.host is not None and not self.host.asking():
            lines.append("asking is paused")
        return lines

    def view(self) -> View:
        frame = self.frame
        home = len(self.stack) == 1
        title = self.reason[0] if home and self.reason else frame.title
        hint = self.reason[1] if home and self.reason else ""
        rows = frame.rows(self)
        if isinstance(frame, TextFrame):
            selected = frame.selected if frame.picked else None
            entry, text = frame.grammar, frame.text
        else:
            selected = frame.selected if rows else None
            entry, text = None, ""
        return View(
            title=title, state=self.state(), hint=hint, entry=entry, text=text, rows=rows,
            selected=selected, block=frame.block(self), feedback=self.feedback,
            error=self.error, footer=frame.footer(self),
        )

    def label(self, action: actions.Action) -> str:
        part = self.current()
        if action.id == "interrupt" and part is not None and part.presence == "interrupted":
            return "Back from interruption"
        if action.id == "panel" and self.host is not None and not self.host.panel_open():
            return "Open plan panel"
        if action.id == "asking" and self.host is not None and not self.host.asking():
            return "Resume asking"
        if action.id == "ignore" and self.host is not None:
            app = self.host.focused_app()
            if app is not None:
                return f"Ignore {app}… (not evidence of anything)"
        return action.label

    # -- the actions ---------------------------------------------------------------------------

    def run(self, action_id: str) -> Reply:
        action = actions.get(action_id)
        if action.service and self.host is None:
            self.tell("That needs the service: start it with M R", error=True)
            return Reply.HANDLED
        handler: Callable[[], Reply] = getattr(self, "do_" + action_id.replace("-", "_"))
        return self.attempt(handler)

    def _done(self, message: str) -> Reply:
        LOGGER.info("palette: %s", message)
        self.changed()
        return Reply.CLOSE

    # home

    def do_now(self) -> Reply:
        def submit(text: str) -> Reply:
            part = ops.now(self.stream, text, self.cut_at())
            return self._done(f"now: {part.intent or 'nothing said'}")

        doing = juggle.parts(self.stream.juggled(self.now())[0])
        return self.push(TextFrame(
            "What are you doing now?", grammar="what you are doing  ~LEN for its timebox  ·  "
            "+ name juggles one more, - name drops one  (empty: cut with nothing said)",
            submit=submit,
            offers=lambda text: suggest.names(self.stream.store, text, plans_first=True,
                                              doing=doing),
        ))

    def do_interrupt(self) -> Reply:
        return self._done(ops.interrupt(self.stream, self.cut_at()))

    def do_away(self) -> Reply:
        return self._done(ops.away(self.desk.later, self.desk.screens_off))

    def do_plan(self) -> Reply:
        return self.push(PlanFrame("Plan"))

    def do_more(self) -> Reply:
        return self.push(ActionMenu("More", screen="more"))

    # plan

    def _plan_frame(self) -> PlanFrame:
        frame = self.frame
        assert isinstance(frame, PlanFrame)
        return frame

    def do_plan_add(self) -> Reply:
        plans = PlanList(self.stream.store, self.stream.profile)

        def submit(text: str) -> Reply:
            plan = plans.add(text)
            self.changed()
            return self.back_to(PlanFrame, f"planned: {plans.describe(plan)}")

        return self.push(TextFrame("Plan", grammar="what you mean to do  ~LEN for its timebox",
                                   submit=submit))

    def do_plan_start(self) -> Reply:
        plan = self._plan_frame().chosen(self)
        if plan.done_at is not None:
            raise ops.UsageError("that plan is done; Space reopens it")
        part = ops.start_plan(self.stream, plan, self.cut_at())
        return self._done(f"now: {part.intent}")

    def do_plan_done(self) -> Reply:
        frame = self._plan_frame()
        plan = frame.chosen(self)
        plans = PlanList(self.stream.store, self.stream.profile)
        plans.done(plan, self.now(), plan.done_at is None)
        self.changed()
        self.tell(f"{'done' if plan.done_at is None else 'open again'}: {plan.text}")
        return Reply.HANDLED

    def do_plan_remove(self) -> Reply:
        frame = self._plan_frame()
        plan = frame.chosen(self)
        if frame.removing != plan.id:
            frame.removing = plan.id
            self.tell(f"Del again removes “{plan.text}” (it cannot be undone)")
            return Reply.HANDLED
        frame.removing = None
        PlanList(self.stream.store, self.stream.profile).remove(plan)
        self.changed()
        self.tell(f"removed: {plan.text}")
        return Reply.HANDLED

    def _plan_move(self, step: int) -> Reply:
        frame = self._plan_frame()
        plan = frame.chosen(self)
        if plan.done_at is not None:
            raise ops.UsageError("only open plans move")
        plans = PlanList(self.stream.store, self.stream.profile)
        order = [p.id for p in plans.open()]
        index = max(0, min(order.index(plan.id) + step, len(order) - 1))
        plans.move(plan, index)
        frame.selected = index
        self.changed()
        return Reply.HANDLED

    def do_plan_up(self) -> Reply:
        return self._plan_move(-1)

    def do_plan_down(self) -> Reply:
        return self._plan_move(1)

    # more

    def do_day(self) -> Reply:
        number = self.stream.profile.day(self.now())
        return self.push(DayFrame(self._day_title(number), number=number))

    def _day_title(self, number: int) -> str:
        return report.day_header(self.stream, number)

    def do_undo(self) -> Reply:
        lines = ops.undo_preview(self.stream)

        def confirm() -> Reply:
            return self._done(ops.undo(self.stream, self.now()))

        question = "Undo your last change to the slices?\n\n" + "\n".join(
            f"  {line}" for line in lines
        ) + "\n\n(Plans and window evidence are not part of undo.)"
        return self.push(ConfirmFrame("Undo", question=question, confirm=confirm))

    def do_export(self) -> Reply:
        def submit(line: str) -> Reply:
            options = ops.parse_export(line)
            text = ops.export_text(self.stream, options, self.now())
            day = self.stream.profile.day(self.now())
            suffix = "jsonl" if options.format == "jsonl" else "txt"

            def chosen(path: str | None) -> None:
                self.file = None
                if path is None:
                    return
                try:
                    atomic_write(Path(path), text)
                except OSError as error:
                    self.tell(f"{path}: {error}", error=True)
                    return
                self.tell(f"exported to {path}")

            self.file = FileRequest(True, "Export to", f"tiki-toki-{day}.{suffix}", chosen)
            return Reply.HANDLED

        return self.push(TextFrame(
            "Export", grammar="options as for tt export, e.g. --format daykeep --from -1 "
            "(empty: everything, as JSONL)", submit=submit,
        ))

    def do_import(self) -> Reply:
        def chosen(path: str | None) -> None:
            self.file = None
            if path is None:
                return

            def work() -> Reply:
                lines = ops.read_lines(path)
                summary = ops.import_lines(self.stream.store, lines, path, dry_run=True)

                def confirm() -> Reply:
                    return self._done(ops.import_lines(self.stream.store, lines, path, False))

                return self.push(ConfirmFrame(
                    "Import", question=f"Import {path}?\n\n{summary}", confirm=confirm,
                ))

            self.attempt(work)

        self.file = FileRequest(False, "Import a JSONL export", "", chosen)
        return Reply.HANDLED

    def do_forget(self) -> Reply:
        def submit(day: str) -> Reply:
            before = ops.forget_boundary(self.stream, day, self.now())
            stamp = self.stream.profile.stamp(before)

            def confirm() -> Reply:
                return self._done(ops.forget(self.stream, before))

            return self.push(ConfirmFrame(
                "Forget", question=f"Delete all window evidence before {stamp}?\n"
                "Your slices stay; this cannot be undone.", confirm=confirm,
            ))

        return self.push(TextFrame(
            "Forget window evidence before", grammar="a day: 14370, 70, or -30 for a month ago",
            submit=submit,
        ))

    def do_config(self) -> Reply:
        path = ops.ensure_config(self.paths)
        self.desk.open_path(path)
        return Reply.CLOSE

    def do_restart(self) -> Reply:
        ops.restart()
        return Reply.CLOSE

    def do_doctor(self) -> Reply:
        from .doctor import checks

        status = self.host.status() if self.host is not None else None
        lines = [
            f"{'ok ' if ok else 'NO '} {name}: {detail}"
            for ok, name, detail in checks(self.paths, self.stream, status)
        ]
        return self.push(TextView("Doctor", content="\n".join(lines)))

    def do_panel(self) -> Reply:
        assert self.host is not None
        self.host.toggle_panel()
        return Reply.CLOSE

    def do_asking(self) -> Reply:
        assert self.host is not None
        self.host.set_asking(not self.host.asking())
        return Reply.CLOSE

    def do_ignore(self) -> Reply:
        assert self.host is not None
        app = self.host.focused_app()
        if app is None:
            self.tell("No window was in focus to ignore", error=True)
            return Reply.HANDLED
        host = self.host

        def confirm() -> Reply:
            message = ops.ignore(self.paths, app)
            host.reload_ignored()
            return self._done(message)

        return self.push(ConfirmFrame(
            "Ignore", question=f"Ignore {app}?\n\nIts windows stop being evidence: they are "
            "not recorded, not a switch, and never asked about. Focus stays on the window "
            f"you came from.\n\nTo take it back: tt ignore --remove {app}",
            confirm=confirm,
        ))

    # day

    def _day_frame(self) -> DayFrame:
        frame = self.frame
        assert isinstance(frame, DayFrame)
        return frame

    def _back_to_day(self, message: str) -> Reply:
        self.changed()
        return self.back_to(DayFrame, message)

    def do_label(self) -> Reply:
        part = self._day_frame().chosen(self)
        stamp = self.stream.profile.stamp(part.start)

        def submit(text: str) -> Reply:
            return self._back_to_day(ops.label(self.stream, self._slice_at(part), text))

        return self.push(TextFrame(
            f"What was the slice at {stamp}?", grammar="its label", text=part.label or "",
            submit=submit,
            offers=lambda text: suggest.names(self.stream.store, text, plans_first=False),
        ))

    def _slice_at(self, part: Slice) -> Slice:
        """The slice as it is now (it may have changed since the day was drawn)."""
        return self.stream.containing(part.start, self.now())

    def do_box(self) -> Reply:
        part = self._day_frame().chosen(self)
        if part.end is not None:
            raise ops.UsageError("a timebox is for the slice you are in")

        def submit(text: str) -> Reply:
            return self._back_to_day(ops.box(self.stream, text or None, self.now()))

        return self.push(TextFrame(
            f"Timebox · {ops.box(self.stream, None, self.now())}",
            grammar="LEN to set it, +LEN for more time, none to drop it", submit=submit,
        ))

    def do_split(self) -> Reply:
        part = self._day_frame().chosen(self)
        stamp = self.stream.profile.stamp(part.start)

        def submit(line: str) -> Reply:
            return self._back_to_day(ops.split(self.stream, self._slice_at(part), line,
                                               self.now()))

        return self.push(TextFrame(
            f"Split the slice at {stamp}: where did it end?",
            grammar="@moment what came after (@ lists where the windows switched)", text="@",
            submit=submit,
            offers=lambda text: suggest.switch_points(self.stream, part, text, self.now()),
        ))

    def do_join(self) -> Reply:
        part = self._day_frame().chosen(self)
        stamp = self.stream.profile.stamp(part.start)

        def confirm() -> Reply:
            return self._back_to_day(ops.merge(self.stream, self._slice_at(part)))

        return self.push(ConfirmFrame(
            "Join", question=f"Join the slice from {stamp} ({report.what(part)}) to the one "
            "before it?", confirm=confirm,
        ))

    def do_move(self) -> Reply:
        part = self._day_frame().chosen(self)
        stamp = self.stream.profile.stamp(part.start)

        def submit(text: str) -> Reply:
            return self._back_to_day(ops.move(self.stream, self._slice_at(part), text,
                                              self.now()))

        return self.push(TextFrame(
            f"Move the start of the slice at {stamp} to", grammar="a moment: .4512, 10:48",
            text=stamp, submit=submit,
        ))

    def do_evidence(self) -> Reply:
        part = self._day_frame().chosen(self)
        return self.push(TextView("Evidence", content=ops.evidence_view(
            self.stream, part, self.now())))

    def _day_step(self, step: int) -> Reply:
        frame = self._day_frame()
        today = self.stream.profile.day(self.now())
        number = min(frame.number + step, today)
        if number != frame.number:
            frame.number, frame.fresh, frame.selected = number, True, 0
            frame.title = self._day_title(number)
        return Reply.HANDLED

    def do_day_back(self) -> Reply:
        return self._day_step(-1)

    def do_day_next(self) -> Reply:
        return self._day_step(1)

    def do_day_hm(self) -> Reply:
        frame = self._day_frame()
        frame.hm = not frame.hm
        return Reply.HANDLED
