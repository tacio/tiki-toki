"""Juggles: one slice that holds several intentions at once. Free of GTK.

When you multi-task (one thing compiles while you work on another), a slice
intends several things: `write report & review PR`. ` & ` between intentions
is what makes a juggle, both in what you type and in the record, so every view
and export shows it as you would say it. In Now, `+ review PR` adds one to what
you are doing and `- review PR` drops one; each is one cut, and the timebox
carries on.

Switching between the windows of a juggle cuts nothing. When you settle on a
window during a juggle you are asked which of its intentions it is for, once:
that answer binds the window (by its X id and application) for as long as the
intention is juggled. An application you confirmed often enough for exactly
one of the intentions (`learn_after`) is bound without asking.

Time is split between the intentions from the focus of windows bound this way,
by you; time in windows bound to none of them, or with no window evidence, is
shared. Nothing here labels or cuts anything.
"""

from __future__ import annotations

from collections.abc import Iterable

from . import tags
from .config import Settings
from .store import Store

SEPARATOR = tags.SEPARATOR
EVER = 2**62  # a `before` that takes every answer given so far


def parts(intent: str | None) -> tuple[str, ...]:
    """The intentions in `intent`, in order, each once (ignoring case and tags)."""
    if not intent:
        return ()
    found: list[str] = []
    seen: set[str] = set()
    # Only a spaced ` & ` separates: `Q&A prep` is one intention.
    for piece in f" {' '.join(intent.split())} ".split(SEPARATOR):
        name = piece.strip()
        if name and tags.key(name) not in seen:
            seen.add(tags.key(name))
            found.append(name)
    return tuple(found)


def join(names: Iterable[str]) -> str | None:
    return SEPARATOR.join(names) or None


def normal(intent: str | None) -> str | None:
    """`intent` as the record keeps it: a juggle's parts once each, ` & ` between them."""
    return join(parts(intent))


def find(names: Iterable[str], name: str | None) -> str | None:
    """The one of `names` that is `name`, ignoring case and tags."""
    if not name:
        return None
    wanted = tags.key(name)
    return next((candidate for candidate in names if tags.key(candidate) == wanted), None)


def change(text: str) -> tuple[str, str] | None:
    """`+ name` or `- name` typed in Now: (sign, names), else None."""
    stripped = text.strip()
    if stripped[:1] in ("+", "-"):
        return stripped[0], stripped[1:].strip()
    return None


def bound(
    store: Store, settings: Settings, names: tuple[str, ...], app: str, window: int | None,
    before: int = EVER,
) -> str | None:
    """Which of `names` this window is for, or None if it is not bound to any.

    Your latest answer about the window (given before `before`) decides; failing
    that, an application learned for exactly one of the intentions.
    """
    hit = said(store, names, app, window, before)
    if hit is not None:
        return hit
    return learned(store, settings, names, app, before)


def said(
    store: Store, names: tuple[str, ...], app: str, window: int | None, before: int = EVER
) -> str | None:
    """Which of `names` you last said this window was for (before `before`), if any."""
    if window is not None:
        for intent in store.bindings(window, app, before):
            hit = find(names, intent)
            if hit is not None:
                return hit
    return None


def learned(
    store: Store, settings: Settings, names: tuple[str, ...], app: str, before: int = EVER
) -> str | None:
    """The one of `names` this application was confirmed for often enough, if just one."""
    if settings.learn_after:
        learned = [
            name for name in names
            if store.confirmations(name, app, before) >= settings.learn_after
        ]
        if len(learned) == 1:
            return learned[0]
    return None


def split(
    store: Store, settings: Settings, intent: str | None, start: int, end: int
) -> list[tuple[str | None, int]]:
    """Seconds of [start, end) per intention of a juggle, then (None, shared)."""
    names = parts(intent)
    totals = dict.fromkeys(names, 0)
    known: dict[tuple[str, int | None], str | None] = {}
    for span in store.spans(start, end):
        first, last = max(span.start, start), min(span.end, end)
        if last <= first:
            continue
        key = (span.app, span.window)
        if key not in known:
            known[key] = bound(store, settings, names, span.app, span.window, end)
        name = known[key]
        if name is not None:
            totals[name] += last - first
    shared = max(end - start - sum(totals.values()), 0)
    return [*totals.items(), (None, shared)]
