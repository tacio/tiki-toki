"""The stream of time and the slices cut into it.

The stream never stops: it is an ordered list of marks, and each slice runs
from one mark to the next; the last one is still running. There are no gaps by
construction. A slice may carry an intention (declared when it starts, only
while it is younger than the grace period) and a label (what it actually was,
set at any time). Either may be missing.

An interruption (a call, the cat, someone at the door) is a slice of its own,
cut with one key and ended with the same key, which resumes what you were
doing: the slice after it says what the slice before it said. It needs no
label: how often and how long is the point. You can still label one later.

An intention may carry a timebox, how long you meant to give it (pomodoro
style; `~LEN`, else its plan's, else `settings.timebox`, none by default). When it is up you are
asked what now; the stream never moves on by itself. An interruption pauses
the box: the slice that resumes gets what was left of it.

A slice may intend several things at once, a juggle (see `juggle`):
`write report & review PR`. `+ name` and `- name` change what you juggle with
one cut, and the box carries on.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field

from . import juggle
from .config import Settings
from .daykeep import Profile
from .store import Mark, Store

SLICES_BACK = re.compile(r"^-(\d+)$")


class _Default:
    """`planned` left out: use the configured timebox."""


DEFAULT_BOX = _Default()


class StreamError(ValueError):
    pass


@dataclass(frozen=True)
class Slice:
    mark: Mark
    start: int
    end: int | None  # None while the slice is still running

    def stop(self, now: int) -> int:
        return self.end if self.end is not None else now

    def length(self, now: int) -> int:
        return self.stop(now) - self.start

    @property
    def intent(self) -> str | None:
        return self.mark.intent

    @property
    def intents(self) -> tuple[str, ...]:
        """The intentions of this slice: several in a juggle, one, or none."""
        return juggle.parts(self.mark.intent)

    @property
    def label(self) -> str | None:
        return self.mark.label

    @property
    def presence(self) -> str:
        return self.mark.presence

    @property
    def source(self) -> str:
        return self.mark.source

    @property
    def planned(self) -> int | None:
        return self.mark.planned

    def left(self, now: int) -> int | None:
        """Seconds left in the timebox (negative once it is over), or None without one."""
        if self.planned is None:
            return None
        return self.planned - self.length(now)

    @property
    def name(self) -> str | None:
        """What the slice was: its label if given, else its intention."""
        return self.mark.label or self.mark.intent


@dataclass(frozen=True)
class Piece:
    """The part of a slice that falls inside a view (usually one personal day)."""

    slice: Slice
    start: int
    end: int

    @property
    def length(self) -> int:
        return self.end - self.start


@dataclass
class Summary:
    here: int = 0
    away: int = 0
    interrupted: int = 0
    interruptions: int = 0  # how many interruptions fall (at least partly) in the view
    intended: int = 0  # here, with an intention
    labelled_after: int = 0  # here, labelled but never intended
    unaccounted: int = 0  # here, neither
    relabelled: int = 0  # intended, but labelled as something else
    away_labelled: int = 0
    names: dict[str, int] = field(default_factory=dict)


def clean(text: str | None) -> str | None:
    if text is None:
        return None
    collapsed = " ".join(text.split())
    return collapsed or None


def build(marks: list[Mark]) -> list[Slice]:
    return [
        Slice(mark, mark.at, marks[i + 1].at if i + 1 < len(marks) else None)
        for i, mark in enumerate(marks)
    ]


def summarize(
    pieces: list[Piece],
    divide: Callable[[Piece], list[tuple[str | None, int]]] = lambda piece: [],
) -> Summary:
    """Totals of the pieces. `divide` splits a juggle's time by name (None: shared,
    kept under the juggle's own name); a labelled slice counts under its label."""
    summary = Summary()
    names: dict[str, int] = defaultdict(int)
    for piece in pieces:
        part, length = piece.slice, piece.length
        divided = divide(piece) if part.name and not part.label else []
        for name, seconds in divided:
            if seconds:
                names[name or part.name or ""] += seconds
        if part.name and not divided:
            names[part.name] += length
        if part.presence == "away":
            summary.away += length
            if part.name:
                summary.away_labelled += length
            continue
        if part.presence == "interrupted":
            summary.interrupted += length
            summary.interruptions += 1
            continue
        summary.here += length
        if part.intent:
            summary.intended += length
            if part.label and part.label != part.intent:
                summary.relabelled += length
        elif part.label:
            summary.labelled_after += length
        else:
            summary.unaccounted += length
    summary.names = dict(sorted(names.items(), key=lambda item: (-item[1], item[0])))
    return summary


class Stream:
    def __init__(self, store: Store, profile: Profile, settings: Settings) -> None:
        self.store = store
        self.profile = profile
        self.settings = settings

    # -- reading -----------------------------------------------------------------

    def started(self) -> bool:
        return bool(self.store.last_marks(1))

    def ensure_genesis(self, now: int) -> None:
        if not self.started():
            with self.store.change("daemon"):
                self.store.insert_mark(Mark.new(now, "here", "genesis"))

    def current(self) -> Slice:
        marks = self.store.last_marks(1)
        if not marks:
            raise StreamError("the stream has not started yet; run `tt daemon` or `tt now`")
        return Slice(marks[0], marks[0].at, None)

    def back(self, count: int) -> Slice:
        """The slice `count` places before the current one (0 is the current one)."""
        marks = self.store.last_marks(count + 1)
        if len(marks) < count + 1:
            raise StreamError(f"there are not {count} slices before this one")
        return Slice(marks[0], marks[0].at, marks[1].at if count else None)

    def slices(self, start: int, end: int) -> list[Slice]:
        """Every slice that overlaps [start, end)."""
        return [
            part
            for part in build(self.store.live_marks(start, end))
            if part.start < end and (part.end is None or part.end > start)
        ]

    def containing(self, t: int, now: int) -> Slice:
        if t > now:
            raise StreamError(f"{self.profile.stamp(t)} has not happened yet")
        found = [part for part in self.slices(t, t + 1) if part.start <= t]
        if not found:
            raise StreamError(f"{self.profile.stamp(t)} is before the stream began")
        return found[-1]

    def resolve(self, ref: str | None, now: int) -> Slice:
        """`None`/`0` is the current slice, `-N` is N slices back, anything else a moment."""
        if ref is None or ref.strip() in ("", "0"):
            return self.current()
        if back := SLICES_BACK.match(ref.strip()):
            return self.back(int(back[1]))
        return self.containing(self.profile.parse(ref, now), now)

    def pieces(self, start: int, end: int, now: int) -> list[Piece]:
        end = min(end, now)
        result = []
        for part in self.slices(start, end):
            first, last = max(part.start, start), min(part.stop(now), end)
            if last > first:
                result.append(Piece(part, first, last))
        return result

    def day(self, day: int, now: int) -> list[Piece]:
        return self.pieces(self.profile.boundary(day), self.profile.boundary(day + 1), now)

    # -- your commands -------------------------------------------------------------

    def box(self, intent: str | None, planned: int | None | _Default) -> int | None:
        """The timebox for a new intention: as given, else the one its plan has, else
        the configured one."""
        if intent is None:
            return None
        if not isinstance(planned, _Default):
            return planned
        wanted = intent.casefold()
        for plan in self.store.plans():
            if plan.planned is not None and plan.text.casefold() == wanted:
                return plan.planned
        return self.settings.timebox

    def now(
        self,
        intent: str | None,
        now: int,
        actor: str = "you",
        planned: int | None | _Default = DEFAULT_BOX,
    ) -> Slice:
        """Cut the stream now and, optionally, declare what the new slice is for."""
        intent = juggle.normal(clean(intent))
        box = self.box(intent, planned)
        with self.store.change(actor):
            if not self.started():
                mark = self.store.insert_mark(
                    Mark.new(now, "here", actor, intent=intent, planned=box)
                )
                return Slice(mark, now, None)
            current = self.current()
            if current.start >= now:
                # A slice cannot last zero seconds: this second's slice is the one.
                if intent is None:
                    return current
                mark = self.store.update_mark(current.mark.id, intent=intent, planned=box)
                return Slice(mark, current.start, None)
            if (
                intent
                and current.presence == "here"
                and current.intent is None
                and current.label is None
                and now - current.start <= self.settings.grace
            ):
                # Saying what you are doing just after a cut (yours, or coming
                # back to the machine) amends that slice instead of leaving a sliver.
                mark = self.store.update_mark(current.mark.id, intent=intent, planned=box)
                return Slice(mark, current.start, None)
            mark = self.store.insert_mark(
                Mark.new(now, "here", actor, intent=intent, planned=box)
            )
            return Slice(mark, now, None)

    def juggled(self, now: int) -> tuple[str | None, int | None]:
        """What `+ name` and `- name` change: the intention you are on (the one an
        interruption would resume) and what is left of its box, if it has one."""
        if not self.started():
            return None, None
        current = self.current()
        if current.presence == "here":
            return current.intent, current.left(now)
        before = self._resumable_slice() if current.presence == "interrupted" else None
        if before is None or before.end is None:
            return None, None
        return before.intent, before.left(before.end)

    def juggle(
        self,
        sign: str,
        names: str,
        now: int,
        actor: str = "you",
        planned: int | None | _Default = DEFAULT_BOX,
    ) -> Slice:
        """Add (`+`) or drop (`-`) intentions from what you are doing, with one cut.

        The box carries on: the new slice gets what was left of it (a fresh box
        if it was over), unless `planned` says otherwise.
        """
        changing = juggle.parts(clean(names))
        if not changing:
            raise StreamError("say what to add (+ name) or drop (- name)")
        base, left = self.juggled(now)
        doing = list(juggle.parts(base))
        for name in changing:
            found = juggle.find(doing, name)
            if sign == "+":
                if found is not None:
                    raise StreamError(f"you are already on “{found}”")
                doing.append(name)
            elif sign == "-":
                if found is None:
                    among = ", ".join(f"“{n}”" for n in doing) or "nothing"
                    raise StreamError(f"“{name}” is not something you are on ({among})")
                doing.remove(found)
            else:
                raise StreamError(f"unknown change {sign!r}")
        if not doing:
            raise StreamError("that is all you are doing: say what you do now instead")
        if isinstance(planned, _Default) and base is not None:
            planned = left if left is None or left > 0 else self.settings.timebox
        return self.now(juggle.join(doing), now, actor, planned)

    def set_box(self, part: Slice, planned: int | None, actor: str = "you") -> Slice:
        """Give a slice a timebox, change it, or (None) take it away."""
        if planned is not None and part.presence != "here":
            raise StreamError("only a slice at the machine has a timebox")
        if planned is not None and planned <= 0:
            raise StreamError("a timebox must be longer than nothing")
        with self.store.change(actor):
            mark = self.store.update_mark(part.mark.id, planned=planned)
        return Slice(mark, part.start, part.end)

    def needs_intention(self, now: int) -> bool:
        """Whether the slice you are in should be asked what it is for: at the machine,
        nothing said about it, old enough to have settled but still within the grace."""
        if not self.started():
            return False
        part = self.current()
        if part.presence != "here" or part.intent or part.label:
            return False
        age = part.length(now)
        return self.settings.ask_blank_after <= age < self.settings.grace

    def cut(self, at: int, text: str | None, now: int, actor: str = "you") -> Slice:
        """Split the slice containing `at`; `text` describes the part from `at` on.

        It is an intention only if `at` is within the grace period of now;
        otherwise it is a label, since an intention cannot be declared for the past.
        """
        text = clean(text)
        with self.store.change(actor):
            target = self.containing(at, now)
            declared = text is not None and now - at <= self.settings.grace
            if target.start == at:
                if text is None:
                    return target
                if declared and target.intent is None and target.presence == "here":
                    mark = self.store.update_mark(
                        target.mark.id, intent=text, planned=self.box(text, DEFAULT_BOX)
                    )
                else:
                    mark = self.store.update_mark(target.mark.id, label=text)
                return Slice(mark, target.start, target.end)
            presence = target.presence
            intent = text if declared and presence == "here" else None
            label = None if intent else text
            mark = self.store.insert_mark(
                Mark.new(
                    at, presence, actor, intent=intent, label=label,
                    planned=self.box(intent, DEFAULT_BOX),
                )
            )
            return Slice(mark, at, target.end)

    def label(self, part: Slice, text: str | None, actor: str = "you") -> Slice:
        with self.store.change(actor):
            mark = self.store.update_mark(part.mark.id, label=clean(text))
        return Slice(mark, part.start, part.end)

    def reword(self, part: Slice, intent: str, now: int, actor: str = "you") -> Slice:
        """Change an intention's wording; add one only while the slice is young."""
        if part.intent is None and now - part.start > self.settings.grace:
            raise StreamError(
                "an intention is declared when a slice starts; label this one instead"
            )
        intent_text = juggle.normal(clean(intent))
        planned = part.planned
        if part.intent is None and planned is None:
            planned = self.box(intent_text, DEFAULT_BOX)
        with self.store.change(actor):
            mark = self.store.update_mark(part.mark.id, intent=intent_text, planned=planned)
        return Slice(mark, part.start, part.end)

    def merge(self, part: Slice, actor: str = "you") -> None:
        """Remove the cut that starts `part`, joining it to the slice before."""
        first = self.store.first_mark()
        if first is None or part.mark.id == first.id:
            raise StreamError("the first slice has nothing before it to join")
        with self.store.change(actor):
            self.store.delete_mark(part.mark.id)

    def move(self, part: Slice, at: int, now: int, actor: str = "you") -> Slice:
        """Move the cut that starts `part`, staying between its neighbours."""
        if at > now:
            raise StreamError(f"{self.profile.stamp(at)} has not happened yet")
        marks = self.store.live_marks(part.start - 1, part.start + 1)
        before = [mark for mark in marks if mark.at < part.start]
        if before and at <= before[-1].at:
            raise StreamError("a cut cannot move past the cut before it; use merge")
        if part.end is not None and at >= part.end:
            raise StreamError("a cut cannot move past the cut after it; use merge")
        with self.store.change(actor):
            mark = self.store.update_mark(part.mark.id, at=at)
        return Slice(mark, at, part.end)

    def interrupt(self, now: int, actor: str = "you") -> Slice:
        """Start an interruption now, or end the one you are in.

        Ending it cuts back to a slice that carries the intention and label of the
        slice you were in before (see `resumable`); typing a new intention also
        ends it.
        """
        with self.store.change(actor):
            if not self.started():
                mark = self.store.insert_mark(Mark.new(now, "interrupted", actor))
                return Slice(mark, now, None)
            current = self.current()
            if current.start >= now:
                raise StreamError("a slice began this very second; press it again")
            if current.presence == "interrupted":
                before = self._resumable_slice()
                intent = before.intent if before else None
                label = before.label if before else None
                planned = None
                if before is not None and before.planned is not None and before.end is not None:
                    # The interruption paused the box: what was left of it carries on.
                    planned = max(before.planned - before.length(before.end), 0)
                mark = self.store.insert_mark(
                    Mark.new(now, "here", actor, intent=intent, label=label, planned=planned)
                )
            else:
                mark = self.store.insert_mark(Mark.new(now, "interrupted", actor))
            return Slice(mark, now, None)

    def resumable(self, lookback: int = 8) -> Mark | None:
        """The slice before the current one, looking past interruptions, if you were here.

        None if that slice was away: after an absence, what you do next is for
        you to say.
        """
        before = self._resumable_slice(lookback)
        return before.mark if before else None

    def _resumable_slice(self, lookback: int = 8) -> Slice | None:
        marks = self.store.last_marks(lookback)
        for index in range(len(marks) - 2, -1, -1):
            mark = marks[index]
            if mark.presence == "interrupted":
                continue
            if mark.presence != "here":
                return None
            return Slice(mark, mark.at, marks[index + 1].at)
        return None

    def intent_to_resume(self) -> str | None:
        """What you were on before you left: the intention of `resumable`."""
        before = self.resumable()
        return before.intent if before else None

    def undo(self) -> int:
        return self.store.undo("you")

    # -- the daemon's cuts -------------------------------------------------------------

    def presence(self, at: int, presence: str, source: str, now: int) -> Mark | None:
        """Cut the stream where you arrived or left. Returns None if nothing changed."""
        if not self.started():
            with self.store.change("daemon"):
                return self.store.insert_mark(Mark.new(min(at, now), presence, source))
        current = self.current()
        if current.presence == presence:
            return None
        at = min(max(at, current.start + 1), now)
        if at <= current.start:
            return None
        with self.store.change("daemon"):
            return self.store.insert_mark(Mark.new(at, presence, source))
