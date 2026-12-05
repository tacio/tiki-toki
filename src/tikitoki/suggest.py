"""What the palette offers as you type. Free of GTK so it can be tested.

A suggestion is (shown, inserted). Picking one only fills the line: saying it
with Enter is still yours to do.
"""

from __future__ import annotations

from . import evidence, juggle
from .store import Store
from .stream import Slice, Stream

LIMIT = 8

Suggestion = tuple[str, str]


def names(
    store: Store, text: str, plans_first: bool, doing: tuple[str, ...] = ()
) -> list[Suggestion]:
    """Your open plans first (when asked for), then recent intentions and labels.

    After `+` (add to what you are `doing`), the same but single intentions you
    are not on yet; after `-` (drop one), what you are doing.
    """
    changing = juggle.change(text) if doing or text.strip()[:1] == "+" else None
    if changing is not None:
        sign, rest = changing
        if sign == "-":
            # Dropping the only thing you are on is not a juggle any more: say it instead.
            options = [(f"− {name}", f"- {name}") for name in doing] if len(doing) > 1 else []
        else:
            options = [
                (shown, f"+ {name}") for shown, name in names(store, "", plans_first)
                if len(juggle.parts(name)) == 1 and juggle.find(doing, name) is None
            ]
        needle = rest.lower()
        typed = f"{sign} {rest}"
        return [
            item for item in options if needle in item[1][2:].lower() and item[1] != typed
        ][:LIMIT]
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
