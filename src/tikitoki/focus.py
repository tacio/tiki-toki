"""Focus checks: when you settle on an application, is it part of what you intended?

Free of GTK so it can be tested. The daemon asks; this decides whether to.
Asking less over time starts simple: once you have said yes to an application
`learn_after` times for the same intention, it is not asked about again for
that intention. Every question and answer is kept (`checks`), so a smarter
rule can learn from the same record later.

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

    def first_app(self, part: Slice) -> str | None:
        """The application in focus when the slice began: what you started it in."""
        spans = self.store.spans(part.start, part.start + 1)
        return spans[-1].app if spans else None

    def question(self, part: Slice, app: str, window: int | None = None) -> Question | None:
        """What to ask about `app` in this slice, or None to leave you alone."""
        if not self.settings.focus_checks or part.presence != "here" or not part.intent:
            return None
        if self.settings.trusts(app):
            return None
        if len(part.intents) > 1:
            return self._which(part, app, window)
        if app == self.first_app(part):
            return None
        if any(c.app == app and c.answer == "yes" for c in self.store.checks_of(part.mark.id)):
            return None  # you already said it belongs to this slice
        learned = self.settings.learn_after
        if learned and self.store.confirmations(part.intent, app) >= learned:
            return None
        return Question(app, part.intent, part.mark.id)

    def _which(self, part: Slice, app: str, window: int | None) -> Question | None:
        """In a juggle: which intention is this window for, unless it is already bound."""
        assert part.intent is not None
        if juggle.bound(self.store, self.settings, part.intents, app, window) is not None:
            return None
        return Question(app, part.intent, part.mark.id, part.intents, window)

    def focus(self, part: Slice, app: str, window: int | None) -> str | None:
        """The intention of a juggle that the focused window is bound to, if any."""
        if part.presence != "here" or len(part.intents) < 2:
            return None
        return juggle.bound(self.store, self.settings, part.intents, app, window)
