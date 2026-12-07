from __future__ import annotations

from dataclasses import replace

import pytest

from tikitoki import juggle, ops, report, suggest
from tikitoki.config import Settings
from tikitoki.focus import Checker
from tikitoki.plan import PlanList
from tikitoki.store import Store
from tikitoki.stream import Stream, StreamError

BOX = 1728  # a configured timebox, .02 of an 86400-second day


@pytest.fixture
def settings(settings: Settings) -> Settings:
    """Juggles carry a box on: these run with `timebox = .02` configured."""
    return replace(settings, timebox=BOX)


def test_parts_and_changes() -> None:
    assert juggle.parts("write report  &  review PR & Write Report") == (
        "write report", "review PR"
    )
    assert juggle.parts("Q&A prep") == ("Q&A prep",)  # only a spaced & separates
    assert juggle.parts(" & a & ") == ("a",)
    assert juggle.parts(None) == ()
    assert juggle.join(["a", "b"]) == "a & b" and juggle.join([]) is None
    assert juggle.change("+ review PR") == ("+", "review PR")
    assert juggle.change("-review PR") == ("-", "review PR")
    assert juggle.change("review PR") is None


def test_add_and_drop_carry_the_box(stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    ops.now(stream, "write report", day_start + 1000)
    part = ops.now(stream, "+ review PR", day_start + 1600)
    assert (part.start, part.intent, part.planned) == (
        day_start + 1600, "write report & review PR", BOX - 600
    )
    assert part.intents == ("write report", "review PR")
    part = ops.now(stream, "+ deploy & email", day_start + 1700)
    assert part.intents == ("write report", "review PR", "deploy", "email")
    assert part.planned == BOX - 700
    part = ops.now(stream, "- Review PR", day_start + 1800)  # any case
    assert part.intent == "write report & deploy & email"
    assert part.planned == BOX - 800
    # Saying it plainly ends the juggle, with a box of its own.
    part = ops.now(stream, "email", day_start + 1900)
    assert (part.intent, part.planned) == ("email", BOX)


def test_what_cannot_be_juggled(stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    ops.now(stream, "write report & review PR", day_start + 1000)
    with pytest.raises(StreamError, match="already on “review PR”"):
        ops.now(stream, "+ Review PR", day_start + 1100)
    with pytest.raises(StreamError, match="not something you are on"):
        ops.now(stream, "- email", day_start + 1100)
    with pytest.raises(StreamError, match="say what to add"):
        ops.now(stream, "+", day_start + 1100)
    ops.now(stream, "- review PR", day_start + 1200)
    with pytest.raises(StreamError, match="all you are doing"):
        ops.now(stream, "- write report", day_start + 1300)


def test_a_box_that_is_over_starts_fresh_and_one_you_give_wins(
    stream: Stream, day_start: int
) -> None:
    stream.ensure_genesis(day_start)
    ops.now(stream, "write report", day_start + 1000)
    assert ops.now(stream, "+ review PR", day_start + 1000 + BOX + 50).planned == BOX
    assert ops.now(stream, "+ deploy ~.04", day_start + 5000).planned == 3456
    ops.now(stream, "email ~none", day_start + 6000)
    assert ops.now(stream, "+ chat", day_start + 6100).planned is None  # no box stays none


def test_adding_to_nothing_is_an_intention(stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    part = ops.now(stream, "+ review PR", day_start + 3000)
    assert (part.intent, part.planned) == ("review PR", BOX)


def test_juggles_survive_interruptions(stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    ops.now(stream, "write report & review PR", day_start + 1000)
    stream.interrupt(day_start + 1100)
    part = stream.interrupt(day_start + 1300)
    assert part.intents == ("write report", "review PR")
    stream.interrupt(day_start + 1400)
    # + during an interruption adds to what it would resume, and ends it.
    part = ops.now(stream, "+ deploy", day_start + 1500)
    assert (part.presence, part.intents) == ("here", ("write report", "review PR", "deploy"))
    assert part.planned == BOX - 100 - 100


def bound_juggle(stream: Stream, day_start: int) -> None:
    """write report & review PR from +1000 to +2000, three windows, two bound."""
    store = stream.store
    stream.ensure_genesis(day_start)
    ops.now(stream, "write report & review PR", day_start + 1000)
    mark = stream.current().mark.id
    for start, end, app, window in (
        (1000, 1300, "Code", 11),
        (1300, 1500, "Mate-terminal", 12),
        (1500, 1800, "Mate-terminal", 13),
    ):
        span = store.open_span(day_start + start, app, None, window)
        store.extend_span(span, day_start + end)
    store.add_check(day_start + 1003, mark, "write report", "Code", "yes", window=11)
    store.add_check(day_start + 1303, mark, "review PR", "Mate-terminal", "yes", window=12)
    stream.now("lunch", day_start + 2000)


def test_time_splits_by_the_windows_you_bound(stream: Stream, day_start: int) -> None:
    bound_juggle(stream, day_start)
    settings = stream.settings
    assert juggle.split(
        stream.store, settings, "write report & review PR", day_start + 1000, day_start + 2000
    ) == [("write report", 300), ("review PR", 200), (None, 500)]
    # A window id that came back for another application is not bound.
    span = stream.store.open_span(day_start + 2100, "Firefox", None, 12)
    stream.store.extend_span(span, day_start + 2200)
    assert juggle.bound(
        stream.store, settings, ("write report", "review PR"), "Firefox", 12
    ) is None


def test_an_application_learned_for_one_intention_is_bound(
    stream: Stream, store: Store, day_start: int
) -> None:
    names = ("write report", "review PR")
    settings = stream.settings
    for at in (day_start - 500, day_start - 400):
        store.add_check(at, "old", "write report", "Firefox", "yes")
    assert juggle.bound(store, settings, names, "Firefox", 99) == "write report"
    assert juggle.bound(store, settings, names, "Firefox", 99, before=day_start - 450) is None
    for at in (day_start - 300, day_start - 200):
        store.add_check(at, "old", "review PR", "Firefox", "yes")
    assert juggle.bound(store, settings, names, "Firefox", 99) is None  # learned for both
    assert juggle.bound(store, replace(settings, learn_after=0), names, "Firefox", 99) is None


def test_asks_once_per_window_which_intention(stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    span = stream.store.open_span(day_start + 990, "Code", None, 11)
    stream.store.extend_span(span, day_start + 1100)
    part = ops.now(stream, "write report & review PR", day_start + 1000)
    checker = Checker(stream.store, stream.settings)
    # Even the application you started in: in a juggle it could be either.
    question = checker.question(part, "Code", 11)
    assert question is not None
    assert (question.choices, question.window) == (("write report", "review PR"), 11)
    asked = stream.store.add_check(day_start + 1010, part.mark.id, part.intent, "Code",
                                   window=11)
    assert checker.question(part, "Code", 11) is not None  # not answered yet
    stream.store.answer_check(asked, "yes", "review PR")
    assert checker.question(part, "Code", 11) is None
    assert checker.focus(part, "Code", 11) == "review PR"
    assert checker.question(part, "Code", 14) is not None  # another window of it
    trusting = Checker(stream.store, replace(stream.settings,
                                             trusted_apps=frozenset({"code"})))
    assert trusting.question(part, "Code", 14) is None
    # Dropped to one intention: back to the plain question, and no focus to show.
    part = ops.now(stream, "- write report", day_start + 1200)
    assert checker.focus(part, "Code", 11) is None


def test_views_show_the_focus_and_the_split(stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    ops.now(stream, "write report & review PR & deploy", day_start + 1000)
    now = day_start + 1100
    assert report.tray_label(stream, now, "review PR").startswith("review PR (+2) ")
    assert report.tray_label(stream, now).startswith("write report & review P… ")

    bound_juggle(stream, day_start + 10000)
    day = report.day(stream, stream.profile.day(day_start + 11000), day_start + 12500)
    assert "write report .0035 · review PR .0023 · shared .0058" in day
    totals = day.split("\n\n")[-1]
    assert "write report" in totals and "  .0058  write report & review PR" in totals


def test_a_labelled_juggle_counts_under_its_label(stream: Stream, day_start: int) -> None:
    bound_juggle(stream, day_start)
    part = stream.containing(day_start + 1500, day_start + 3000)
    stream.label(part, "pairing")
    day = report.day(stream, stream.profile.day(day_start), day_start + 3000)
    totals = day.split("\n\n")[-1]
    assert "pairing" in totals and "review PR\n" not in totals + "\n"


def test_plans_and_suggestions_know_the_juggle(stream: Stream, store: Store,
                                              day_start: int) -> None:
    stream.ensure_genesis(day_start)
    store.add_plan("review PR", None)
    ops.now(stream, "email", day_start + 100)
    ops.now(stream, "write report & review PR", day_start + 200)
    on = PlanList.matching(store.plans(), stream.current().intent)
    assert on is not None and on.text == "review PR"
    doing = stream.current().intents
    assert suggest.names(store, "- ", True, doing) == [
        ("− write report", "- write report"), ("− review PR", "- review PR"),
    ]
    assert suggest.names(store, "+ e", True, doing) == [("email", "+ email")]
    assert suggest.names(store, "-", True, ("email",)) == []  # one thing: nothing to drop
