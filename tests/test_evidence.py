from __future__ import annotations

from tikitoki import evidence
from tikitoki.store import Span


def spans(*rows: tuple[int, int, str, str | None]) -> list[Span]:
    return [Span(i, start, end, app, title) for i, (start, end, app, title) in enumerate(rows)]


EDITOR = ("code", "report.md")
BROWSER = ("firefox", "Reddit")
GLANCE = ("telegram", "Chat")


def test_runs_join_touching_spans_and_clip() -> None:
    joined = evidence.runs(
        spans((0, 100, *EDITOR), (101, 200, *EDITOR), (200, 260, *BROWSER)), 50, 230
    )
    assert [(r.start, r.end, r.app) for r in joined] == [(50, 200, "code"), (200, 230, "firefox")]


def test_totals() -> None:
    record = spans((0, 100, *EDITOR), (100, 160, *BROWSER), (160, 200, "code", "notes.md"))
    assert evidence.app_totals(record, 0, 200) == [("code", 140), ("firefox", 60)]
    assert evidence.title_totals(record, 0, 200)[0] == ("code", "report.md", 100)


def test_switch_points_skip_glances_and_returns() -> None:
    record = spans(
        (0, 300, *EDITOR),
        (300, 305, *GLANCE),  # a glance
        (305, 900, *EDITOR),  # back to the same work: not a switch
        (900, 1500, *BROWSER),  # drifted
        (1500, 1510, *GLANCE),
        (1510, 2000, "mate-terminal", None),
    )
    points = evidence.switch_points(record, 0, 2000)
    assert [(p.start, p.app) for p in points] == [(1510, "mate-terminal"), (900, "firefox")]


def test_no_switch_at_the_slice_start() -> None:
    record = spans((0, 500, *EDITOR), (500, 1000, *BROWSER))
    assert evidence.switch_points(record, 500, 1000) == []


def test_describe() -> None:
    assert evidence.describe("firefox", "Reddit") == "firefox — Reddit"
    assert evidence.describe("mate-terminal", None) == "mate-terminal"
    assert evidence.describe("x", "y" * 100, width=10) == "x — yyyyy…"
