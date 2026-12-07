"""The plan list: what you mean to do, in order. Free of GTK so it can be tested.

A plan never starts by itself and nothing here cuts the stream: switching to a
planned task is always yours to say (the palette's Plan → Enter, or Now). The
list only keeps the order, marks what is done (only when you tick it), and shows
which plan you are on.

Done entries stay in view (struck) until your day turns over.
"""

from __future__ import annotations

from . import juggle, tags
from .daykeep import Profile
from .entry import split_box
from .store import Plan, Store
from .stream import StreamError, clean


class PlanList:
    def __init__(self, store: Store, profile: Profile) -> None:
        self.store = store
        self.profile = profile

    def shown(self, now: int) -> list[Plan]:
        """Open plans, then those done today, each in your order."""
        plans = self.store.plans(done_since=self.profile.boundary(self.profile.day(now)))
        return [p for p in plans if p.done_at is None] + [p for p in plans if p.done_at]

    def open(self) -> list[Plan]:
        return self.store.plans()

    def pick(self, number: int) -> Plan:
        """The open plan numbered `number` (from 1) in `tt plan`."""
        plans = self.open()
        if not 1 <= number <= len(plans):
            raise StreamError(f"there is no open plan {number} (there are {len(plans)})")
        return plans[number - 1]

    def add(self, line: str) -> Plan:
        text, box = split_box(line, self.profile)
        text = clean(text) or ""
        if not text:
            raise StreamError("say what you plan to do")
        if box is not None and box.add:
            raise StreamError("a plan's timebox is ~LEN, not ~+LEN")
        return self.store.add_plan(text, box.seconds if box else None)

    def done(self, plan: Plan, now: int, done: bool = True) -> Plan:
        return self.store.update_plan(plan.id, done_at=now if done else None)

    def remove(self, plan: Plan) -> Plan:
        return self.store.update_plan(plan.id, deleted=True)

    def move(self, plan: Plan, index: int) -> None:
        """Move an open plan to `index` (from 0) among the open ones."""
        order = [p.id for p in self.open() if p.id != plan.id]
        index = max(0, min(index, len(order)))
        order.insert(index, plan.id)
        self.store.reorder_plans(order)

    @staticmethod
    def matching(plans: list[Plan], intent: str | None) -> Plan | None:
        """The open plan you are on: the one whose text is your intention (in a
        juggle, the first open plan that is one of its intentions). Tags do not count."""
        wanted = {tags.key(name) for name in (intent, *juggle.parts(intent)) if name}
        for plan in plans:
            if plan.done_at is None and tags.key(plan.text) in wanted:
                return plan
        return None

    def describe(self, plan: Plan, with_tags: bool = True) -> str:
        box = f" ~{self.profile.duration(plan.planned)}" if plan.planned else ""
        text = plan.text if with_tags else tags.bare(plan.text) or "·"
        return f"{text}{box}"
