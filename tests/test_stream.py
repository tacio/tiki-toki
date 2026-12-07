from __future__ import annotations

import random
from dataclasses import replace

import pytest

from tikitoki import ops, report
from tikitoki.config import Settings
from tikitoki.daykeep import Profile
from tikitoki.store import Mark, Store, StoreError
from tikitoki.stream import Slice, Stream, StreamError, build, summarize


def tiles(stream: Stream, now: int) -> list[Slice]:
    """Assert the stream has no gaps or overlaps from its first mark to now."""
    first = stream.store.first_mark()
    assert first is not None
    parts = stream.slices(first.at, now + 1)
    assert parts[0].start == first.at
    for before, after in zip(parts, parts[1:], strict=False):
        assert before.end == after.start
        assert before.end is not None and before.end > before.start
    assert parts[-1].end is None
    return parts


def test_now_cuts_and_declares(stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    part = stream.now("write report", day_start + 3600)
    assert (part.start, part.intent, part.label) == (day_start + 3600, "write report", None)
    assert stream.current().intent == "write report"
    assert len(tiles(stream, day_start + 4000)) == 2


def test_saying_it_just_after_a_cut_amends_instead_of_a_sliver(
    stream: Stream, day_start: int
) -> None:
    stream.ensure_genesis(day_start)
    stream.now(None, day_start + 100)
    part = stream.now("  write   report ", day_start + 120)
    assert (part.start, part.intent) == (day_start + 100, "write report")
    # Once the slice has an intention, a new one is a real switch.
    switched = stream.now("email", day_start + 130)
    assert switched.start == day_start + 130
    # Too old to amend: a new cut instead.
    late = stream.now("reading", day_start + 130 + 1000)
    assert late.start == day_start + 1130


def test_same_second_never_makes_an_empty_slice(stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    stream.now("a", day_start + 1000)
    part = stream.now("b", day_start + 1000)
    assert (part.start, part.intent) == (day_start + 1000, "b")
    tiles(stream, day_start + 1060)


def test_grace_is_point_zero_zero_five(stream: Stream, profile: Profile, day_start: int) -> None:
    assert stream.settings.grace == profile.parse_duration(".0050") == 432
    stream.ensure_genesis(day_start)
    now = day_start + 10_000
    within = stream.cut(now - profile.parse_duration(".0049"), "started a bit ago", now)
    assert (within.intent, within.label) == ("started a bit ago", None)
    past = stream.cut(now - profile.parse_duration(".0051"), "was this", now)
    assert (past.intent, past.label) == (None, "was this")
    old = stream.containing(day_start + 10, now)
    with pytest.raises(StreamError, match="label this one instead"):
        stream.reword(old, "meant to", now)


def test_forgot_to_cut(stream: Stream, profile: Profile, day_start: int) -> None:
    """Declared at .40, drifted at .45, noticed at .52."""
    stream.ensure_genesis(day_start)
    stream.now("write report", day_start + 34560)  # .4000
    now = day_start + 44928  # .5200
    ops.split(stream, stream.current(), "@.45 browsing", now)
    report_slice = stream.back(1)
    assert (report_slice.intent, report_slice.end) == ("write report", day_start + 38880)
    drift = stream.current()
    assert (drift.start, drift.label, drift.intent) == (day_start + 38880, "browsing", None)
    ops.now(stream, "write report", now + 30)
    assert stream.current().intent == "write report"
    assert stream.current().start == now + 30
    tiles(stream, now + 60)


def test_label_and_split(stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    stream.now("work", day_start + 1000)
    ops.label(stream, stream.current(), "deep work")
    assert stream.current().label == "deep work"
    ops.label(stream, stream.back(1), "sleep")
    assert stream.back(1).label == "sleep"
    with pytest.raises(ops.UsageError, match="type the label"):
        ops.label(stream, stream.current(), "  ")
    with pytest.raises(StreamError):
        ops.split(stream, stream.current(), "@ nothing", day_start + 2000)
    with pytest.raises(ops.UsageError, match="start with the moment"):
        ops.split(stream, stream.current(), ".1 x", day_start + 2000)
    outside = stream.profile.stamp(day_start + 500)
    with pytest.raises(ops.UsageError, match="inside this slice"):
        ops.split(stream, stream.current(), f"@{outside} x", day_start + 2000)


def test_cut_refuses_future_and_before_the_stream(stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    with pytest.raises(StreamError, match="has not happened"):
        stream.cut(day_start + 500, None, day_start + 100)
    with pytest.raises(StreamError, match="before the stream began"):
        stream.cut(day_start - 10, None, day_start + 100)


def test_cut_on_an_existing_mark_labels_it(stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    stream.now("x", day_start + 1000)
    part = stream.cut(day_start + 1000, "really y", day_start + 5000)
    assert (part.intent, part.label) == ("x", "really y")


def test_cutting_an_away_slice_keeps_it_away(stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    stream.presence(day_start + 100, "away", "idle", day_start + 400)
    part = stream.cut(day_start + 200, "lunch", day_start + 400)
    assert (part.presence, part.label, part.intent) == ("away", "lunch", None)


def test_merge_move_and_their_limits(stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    stream.now("a", day_start + 1000)
    stream.now("b", day_start + 2000)
    now = day_start + 3000
    with pytest.raises(StreamError, match="nothing before it"):
        stream.merge(stream.containing(day_start, now))
    b = stream.current()
    with pytest.raises(StreamError, match="past the cut before"):
        stream.move(b, day_start + 1000, now)
    a = stream.back(1)
    with pytest.raises(StreamError, match="past the cut after"):
        stream.move(a, day_start + 2000, now)
    moved = stream.move(a, day_start + 1500, now)
    assert moved.start == day_start + 1500
    stream.merge(stream.current())
    assert stream.current().intent == "a"
    tiles(stream, now)


def test_undo_walks_back_your_changes_only(stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    stream.now("a", day_start + 1000)
    stream.label(stream.current(), "A")
    stream.presence(day_start + 2000, "away", "idle", day_start + 3000)  # the daemon's
    assert stream.undo() == 1
    assert stream.back(1).label is None
    assert stream.undo() == 1
    assert stream.current().presence == "away"
    assert stream.back(1).source == "genesis"
    with pytest.raises(StoreError, match="nothing to undo"):
        stream.undo()


def test_undo_refuses_when_the_slice_changed_since(
    stream: Stream, store: Store, day_start: int
) -> None:
    stream.ensure_genesis(day_start)
    part = stream.now("a", day_start + 100)
    with store.change("import"):
        store.update_mark(part.mark.id, label="changed elsewhere")
    with pytest.raises(StoreError, match="changed since"):
        stream.undo()
    assert stream.current().label == "changed elsewhere"


def test_random_edits_never_leave_a_gap(stream: Stream, day_start: int) -> None:
    rng = random.Random(14370)
    stream.ensure_genesis(day_start)
    now = day_start
    for _ in range(400):
        now += rng.randrange(1, 900)
        operation = rng.choice(["now", "now", "cut", "label", "merge", "move", "undo", "away"])
        try:
            if operation == "now":
                stream.now(rng.choice([None, "a", "b"]), now)
            elif operation == "cut":
                stream.cut(rng.randrange(day_start, now + 1), rng.choice([None, "x"]), now)
            elif operation == "label":
                stream.label(stream.containing(rng.randrange(day_start, now + 1), now), "y")
            elif operation == "merge":
                stream.merge(stream.containing(rng.randrange(day_start, now + 1), now))
            elif operation == "move":
                part = stream.containing(rng.randrange(day_start, now + 1), now)
                stream.move(part, rng.randrange(day_start - 100, now + 1), now)
            elif operation == "undo":
                stream.undo()
            else:
                stream.presence(now - rng.randrange(0, 600), rng.choice(["here", "away"]),
                                "idle", now)
        except (StreamError, StoreError):
            pass
        tiles(stream, now)


def test_day_view_clips_at_your_boundary(stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start - 3600)  # began 02:00, the day before's tail
    stream.now("sleep", day_start - 1800)
    stream.now("write", day_start + 7300)
    stream.cut(day_start + 9000, "browsing", day_start + 20000)
    now = day_start + 20000
    pieces = stream.day(14370, now)
    assert pieces[0].start == day_start  # sleep, clipped at 03:00
    assert sum(piece.length for piece in pieces) == 20000
    total = summarize(pieces)
    assert total.here == 20000
    assert total.intended == 7300 + 1700
    assert total.labelled_after == 11000
    assert total.unaccounted == 0
    assert list(total.names) == ["browsing", "sleep", "write"]
    assert [p.length for p in stream.day(14369, now)] == [1800, 1800]


def test_build_handles_one_mark() -> None:
    mark = Mark.new(10, "here", "genesis")
    assert build([mark]) == [Slice(mark, 10, None)]


def test_interrupt_toggles_and_resumes_what_you_were_doing(
    stream: Stream, day_start: int
) -> None:
    stream.ensure_genesis(day_start)
    stream.now("write report", day_start + 1000)
    pulled = stream.interrupt(day_start + 2000)
    assert (pulled.start, pulled.presence, pulled.intent) == (day_start + 2000, "interrupted", None)
    back = stream.interrupt(day_start + 2300)
    assert (back.start, back.presence, back.intent) == (day_start + 2300, "here", "write report")
    tiles(stream, day_start + 2400)
    assert stream.undo() == 1
    assert stream.current().presence == "interrupted"


def test_interruption_ended_by_a_new_intention(stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    stream.interrupt(day_start + 1000)
    part = stream.now("email", day_start + 1100)
    assert (part.start, part.presence, part.intent) == (day_start + 1100, "here", "email")
    # Nothing to resume: back from an interruption into an unlabelled slice.
    stream.interrupt(day_start + 2000)
    stream.interrupt(day_start + 2100)
    assert stream.current().intent == "email"


def test_resume_looks_past_interruptions_but_not_absences(
    stream: Stream, day_start: int
) -> None:
    stream.ensure_genesis(day_start)
    stream.now("write report", day_start + 1000)
    stream.interrupt(day_start + 2000)
    stream.presence(day_start + 2100, "away", "lock", day_start + 2100)
    assert stream.intent_to_resume() == "write report"
    stream.presence(day_start + 3000, "here", "back", day_start + 3000)
    assert stream.intent_to_resume() is None  # after an absence, say what you do next


def test_interrupt_needs_a_second_to_cut(stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    stream.now("write report", day_start + 1000)
    with pytest.raises(StreamError, match="this very second"):
        stream.interrupt(day_start + 1000)


def test_summary_counts_interruptions_apart(stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    stream.now("write report", day_start + 1000)
    stream.interrupt(day_start + 2000)
    stream.interrupt(day_start + 2300)
    stream.interrupt(day_start + 4000)
    stream.label(stream.current(), "cat")
    stream.interrupt(day_start + 4100)
    total = summarize(stream.pieces(day_start, day_start + 5000, day_start + 5000))
    assert (total.interrupted, total.interruptions) == (400, 2)
    assert total.here + total.interrupted + total.away == 5000
    assert total.names["cat"] == 100


def test_back_from_an_interruption_says_what_the_slice_before_said(
    stream: Stream, day_start: int
) -> None:
    stream.ensure_genesis(day_start)
    stream.now(None, day_start + 1000)
    stream.label(stream.current(), "linkedin")  # labelled after, never intended
    stream.interrupt(day_start + 2000)
    back = stream.interrupt(day_start + 2300)
    assert (back.intent, back.label) == (None, "linkedin")
    stream.now("write report", day_start + 3000)
    stream.label(stream.current(), "browsing")
    stream.interrupt(day_start + 4000)
    back = stream.interrupt(day_start + 4100)
    assert (back.intent, back.label) == ("write report", "browsing")


# -- timeboxes -------------------------------------------------------------------------


def test_an_intention_has_no_box_unless_you_say(stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    assert stream.settings.timebox is None
    part = stream.now("write report", day_start + 1000)
    assert part.planned is None and part.left(day_start + 1100) is None
    assert stream.now("email", day_start + 2000, planned=600).planned == 600
    assert stream.now(None, day_start + 4000).planned is None  # no intention, no box


def test_a_configured_box_is_the_default(
    store: Store, profile: Profile, settings: Settings, day_start: int
) -> None:
    stream = Stream(store, profile, replace(settings, timebox=profile.parse_duration(".02")))
    stream.ensure_genesis(day_start)
    part = stream.now("write report", day_start + 1000)
    assert part.planned == 1728 and part.left(day_start + 1100) == 1728 - 100
    assert stream.now("reading", day_start + 3000, planned=None).planned is None


def test_set_box_and_undo(stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    part = stream.now("write report", day_start + 1000)
    longer = stream.set_box(part, 3000)
    assert longer.planned == 3000 and longer.left(day_start + 5000) == -1000
    stream.undo()
    assert stream.current().planned == stream.settings.timebox
    with pytest.raises(StreamError, match="longer than nothing"):
        stream.set_box(part, 0)


def test_an_interruption_pauses_the_box(stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    stream.now("write report", day_start + 1000, planned=1500)
    stream.interrupt(day_start + 1600)  # 600 of 1500 used
    back = stream.interrupt(day_start + 2000)
    assert (back.intent, back.planned) == ("write report", 900)
    stream.interrupt(day_start + 2500)  # another 500
    again = stream.interrupt(day_start + 2600)
    assert again.planned == 400
    stream.interrupt(day_start + 3500)  # over the box: nothing left, not negative
    over = stream.interrupt(day_start + 3600)
    assert over.planned == 0 and over.left(day_start + 3700) == -100


def test_amending_a_fresh_cut_keeps_the_box_you_give(stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    stream.now(None, day_start + 100)
    part = stream.now("write report", day_start + 120, planned=900)
    assert (part.start, part.planned) == (day_start + 100, 900)


def test_needs_intention_between_ask_and_grace(stream: Stream, day_start: int) -> None:
    settings = stream.settings
    stream.ensure_genesis(day_start)
    stream.now(None, day_start + 1000)
    assert not stream.needs_intention(day_start + 1000 + settings.ask_blank_after - 1)
    assert stream.needs_intention(day_start + 1000 + settings.ask_blank_after)
    assert not stream.needs_intention(day_start + 1000 + settings.grace)
    stream.now("write report", day_start + 1100)
    assert not stream.needs_intention(day_start + 1000 + settings.ask_blank_after)
    stream.interrupt(day_start + 1300)
    assert not stream.needs_intention(day_start + 1300 + settings.ask_blank_after)


def test_timeboxes_typed_in_the_prompt(stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    now = day_start + 1000
    part = ops.now(stream, "write report ~.04", now)
    assert (part.intent, part.planned) == ("write report", 3456)
    assert ops.box(stream, "+.01", now + 100) == "timebox .0500, .0488 left"
    assert stream.current().planned == 3456 + 864 and stream.current().start == now
    assert "over" not in ops.box(stream, ".005", now + 200)
    assert stream.current().planned == 432
    assert ops.box(stream, "none", now + 300) == "no timebox"
    part = ops.now(stream, "reading ~none", now + 400)
    assert (part.intent, part.planned) == ("reading", None)
    for bad, error in (
        ("x ~soon", "timebox like"),
        ("x ~+.01", "extends the current slice"),
        ("~.01", "goes with an intention"),
    ):
        with pytest.raises((StreamError, ops.UsageError), match=error):
            ops.now(stream, bad, now + 500)


def test_a_planned_task_brings_its_own_box(stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    stream.store.add_plan("Write report", 3456)
    assert stream.now("write report", day_start + 1000).planned == 3456
    assert stream.now("write report", day_start + 2000, planned=600).planned == 600
    assert stream.now("email", day_start + 3000).planned == stream.settings.timebox


def test_tray_says_what_is_left_in_the_last_stretch(stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    stream.now("write report", day_start + 1000, planned=1000)
    warn = stream.settings.box_warn
    assert warn is not None
    assert report.tray_label(stream, day_start + 1100).endswith("/.0116")
    assert report.tray_label(stream, day_start + 2000 - warn).endswith(" left")
    assert report.tray_label(stream, day_start + 2100).endswith(" +.0012")
