from __future__ import annotations

from tikitoki import suggest
from tikitoki.store import Store
from tikitoki.stream import Stream


def test_plans_come_first_then_recent_names(stream: Stream, store: Store, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    stream.now("email", day_start + 100)
    stream.now("write report", day_start + 200)
    store.add_plan("review PR", None)
    assert suggest.names(store, "", plans_first=True) == [
        ("▸ review PR", "review PR"), ("write report", "write report"), ("email", "email"),
    ]
    assert suggest.names(store, "RE", plans_first=False) == [("write report", "write report")]
    assert suggest.names(store, "email", plans_first=False) == []  # already typed


def test_switch_points_only_after_an_at_sign(stream: Stream, store: Store, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    part = stream.now("write report", day_start + 100)
    first = store.open_span(day_start + 100, "Code", "report.md")
    store.extend_span(first, day_start + 400)
    second = store.open_span(day_start + 400, "Firefox", None)
    store.extend_span(second, day_start + 900)
    now = day_start + 1000
    offered = suggest.switch_points(stream, part, "@", now)
    assert offered and offered[0][1].startswith("@") and offered[0][1].endswith(" ")
    assert "Firefox" in offered[0][0]
    assert suggest.switch_points(stream, part, "write", now) == []
    assert suggest.switch_points(stream, part, "@x y", now) == []
