"""What the focused window shows about a slice: totals and switch points.

Window evidence is observed, never declared: it helps you remember and pick
where a slice really ended, and never labels anything by itself.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from .store import Span

# A focus shorter than this is a glance, not a switch.
MIN_RUN = 20


@dataclass(frozen=True)
class Run:
    start: int
    end: int
    app: str
    title: str | None

    @property
    def length(self) -> int:
        return self.end - self.start


def runs(spans: list[Span], start: int, end: int) -> list[Run]:
    """Spans clipped to [start, end), with touching same-window spans joined."""
    result: list[Run] = []
    for span in spans:
        first, last = max(span.start, start), min(span.end, end)
        if last <= first:
            continue
        if (
            result
            and result[-1].app == span.app
            and result[-1].title == span.title
            and first - result[-1].end <= 1
        ):
            result[-1] = Run(result[-1].start, last, span.app, span.title)
        else:
            result.append(Run(first, last, span.app, span.title))
    return result


def app_totals(spans: list[Span], start: int, end: int) -> list[tuple[str, int]]:
    totals: dict[str, int] = defaultdict(int)
    for run in runs(spans, start, end):
        totals[run.app] += run.length
    return sorted(totals.items(), key=lambda item: (-item[1], item[0]))


def title_totals(
    spans: list[Span], start: int, end: int
) -> list[tuple[str, str | None, int]]:
    totals: dict[tuple[str, str | None], int] = defaultdict(int)
    for run in runs(spans, start, end):
        totals[(run.app, run.title)] += run.length
    ordered = sorted(totals.items(), key=lambda item: (-item[1], item[0][0], item[0][1] or ""))
    return [(app, title, seconds) for (app, title), seconds in ordered]


def switch_points(
    spans: list[Span], start: int, end: int, *, limit: int = 8, min_run: int = MIN_RUN
) -> list[Run]:
    """Moments inside [start, end) when focus moved to something else, newest first.

    Glances shorter than `min_run` are ignored, so returning to the same window
    after a glance elsewhere is not a switch.
    """
    points: list[Run] = []
    settled: tuple[str, str | None] | None = None
    for run in runs(spans, start, end):
        if run.length < min_run:
            continue
        identity = (run.app, run.title)
        if settled is not None and identity != settled and run.start > start:
            points.append(run)
        settled = identity
    return list(reversed(points))[:limit]


def describe(app: str, title: str | None, width: int = 60) -> str:
    text = f"{app} — {title}" if title and title != app else app
    return text if len(text) <= width else text[: width - 1] + "…"
