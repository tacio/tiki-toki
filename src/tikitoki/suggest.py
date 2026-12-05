"""What the palette offers as you type. Free of GTK so it can be tested.

A suggestion is (shown, inserted). Picking one only fills the line: saying it
with Enter is still yours to do.
"""

from __future__ import annotations

from . import evidence
from .store import Store
from .stream import Slice, Stream

LIMIT = 8

Suggestion = tuple[str, str]


def names(store: Store, text: str, plans_first: bool) -> list[Suggestion]:
    """Your open plans first (when asked for), then recent intentions and labels."""
    needle = text.strip().lower()
    planned = [plan.text for plan in store.plans()] if plans_first else []
    recent = [name for name in store.recent_names(30) if name not in planned]
    shown = [(f"▸ {name}", name) for name in planned] + [(name, name) for name in recent]
    matching = [item for item in shown if needle in item[1].lower() and item[1] != text.strip()]
    return matching[:LIMIT]


def switch_points(stream: Stream, part: Slice, text: str, now: int) -> list[Suggestion]:
    """Where the focused window changed during `part`, as `@REF` to start the line with."""
    if not text.startswith("@") or " " in text:
        return []
    end = part.stop(now)
    spans = stream.store.spans(part.start, end)
    stamp = stream.profile.stamp
    typed = text[1:]
    result = []
    for run in evidence.switch_points(spans, part.start, end):
        ref = stamp(run.start)
        if typed and typed not in ref:
            continue
        result.append((f"@{ref}  {evidence.describe(run.app, run.title, 56)}", f"@{ref} "))
    return result[:LIMIT * 2]
