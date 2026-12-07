"""Tags: `#words` typed along with an intention, a label or a plan. Free of GTK.

`write report #work #client ~.04` intends `write report`, tagged `work` and
`client`. A tag is `#` at the start of a word followed by a letter, so
`fix bug #123` and `C#` are no tags. Tags stay in the text the record keeps,
each once, after the name: `write #work report` is kept as `write report #work`.
In a juggle each intention has its own: `write report #work & review PR #oss`.

What you are doing is the name without its tags: `- review PR` drops
`review PR #oss`, and the plan `review PR #oss` is the one you are on when you
intend `review PR`. Narrow places (the panel icon, the plan panel) leave them out.
"""

from __future__ import annotations

import re

SEPARATOR = " & "  # as in `juggle`, which imports this module
TAG = re.compile(r"#[^\W\d_](?:[\w.:/-]*\w)?")


def is_tag(word: str) -> bool:
    return TAG.fullmatch(word) is not None


def split(text: str | None) -> tuple[str, tuple[str, ...]]:
    """(the text without its tags, the tags without `#`, each once ignoring case)."""
    words, found, seen = [], [], set()
    for word in (text or "").split():
        if not is_tag(word):
            words.append(word)
            continue
        tag = word[1:]
        if tag.casefold() not in seen:
            seen.add(tag.casefold())
            found.append(tag)
    return " ".join(words), tuple(found)


def _pieces(text: str) -> list[str]:
    # Only a spaced ` & ` separates, as in a juggle: `Q&A prep` is one piece.
    return f" {' '.join(text.split())} ".split(SEPARATOR)


def normal(text: str | None) -> str | None:
    """`text` with each piece's tags once, after its name (pieces are a juggle's)."""
    if text is None:
        return None
    pieces = []
    for piece in _pieces(text):
        name, found = split(piece)
        pieces.append(" ".join([name, *(f"#{tag}" for tag in found)]).strip())
    return SEPARATOR.join(piece for piece in pieces if piece) or None


def bare(text: str | None) -> str | None:
    """`text` without any tags: what the panel icon and the plan panel show."""
    if text is None:
        return None
    pieces = [split(piece)[0] for piece in _pieces(text)]
    return SEPARATOR.join(piece for piece in pieces if piece) or None


def key(text: str | None) -> str:
    """What two names are compared by: without tags, ignoring case."""
    return (bare(text) or "").casefold()


def of(text: str | None) -> tuple[str, ...]:
    """Every tag in `text` (in all of a juggle's intentions), each once."""
    return split(text)[1]
