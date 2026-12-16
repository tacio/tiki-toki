"""Focus checks: is the window you are on part of what you intended?

Free of GTK so it can be tested. The daemon asks; this decides whether to.
The question is about a window (its X id), not an application: you may keep
one terminal or browser window per task. Each window is asked about once per
intention: a yes holds for that window and that intention, in this slice and
any later one that intends the same (after an interruption, say). A no or no
answer holds nothing, so going back to that window asks again.

A window opened during the slice is asked about as soon as it has focus; one
that was already open (perhaps left over from what you did before, even the
one you are on when the slice begins) the first time you settle on it. Asking
less over time starts simple: a window opened during the slice, of an
application you said yes to `learn_after` times for the same intention, is not
asked about. Windows that were already open are always asked. Every question
and answer is kept (`checks`), so a smarter rule can learn from the same
record later.

In a juggle (several intentions at once) the question is which of them a
window is for, asked once per window: the answer binds it, and switching
between bound windows asks nothing (see `juggle`).
"""

from __future__ import annotations

from dataclasses import dataclass

from . import juggle
from .config import Settings
from .store import Store
from .stream import Slice


@dataclass(frozen=True)
class Question:
    app: str
    intent: str
    mark_id: str
    choices: tuple[str, ...] = ()  # in a juggle: the intentions to choose from
    window: int | None = None


class Checker:
    def __init__(self, store: Store, settings: Settings) -> None:
        self.store = store
        self.settings = settings

    def question(
        self, part: Slice, app: str, window: int | None = None, opened: int | None = None
    ) -> Question | None:
        """What to ask about `app`'s `window` in this slice, or None to leave you alone.
        `opened` is when the window was opened, if that was seen."""
        if not self.settings.focus_checks or part.presence != "here" or not part.intent:
            return None
        if self.settings.trusts(app):
            return None
        names = part.intents
        if juggle.said(self.store, names, app, window) is not None:
            return None  # you already said which intention this window is for
        if window is None and any(
            c.app == app and c.answer == "yes" for c in self.store.checks_of(part.mark.id)
        ):
            return None  # no window to tell apart: a yes holds for the application
        born = opened is not None and opened >= part.start
        if born and juggle.learned(self.store, self.settings, names, app) is not None:
            return None
        choices = names if len(names) > 1 else ()
        return Question(app, part.intent, part.mark.id, choices, window)

    def focus(self, part: Slice, app: str, window: int | None) -> str | None:
        """The intention of a juggle that the focused window is bound to, if any."""
        if part.presence != "here" or len(part.intents) < 2:
            return None
        return juggle.bound(self.store, self.settings, part.intents, app, window)
