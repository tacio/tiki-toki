from __future__ import annotations

from dataclasses import replace

from tikitoki.config import Settings
from tikitoki.focus import Checker
from tikitoki.stream import Stream


def started(stream: Stream, day_start: int) -> Checker:
    stream.ensure_genesis(day_start)
    span = stream.store.open_span(day_start + 990, "Code", None)
    stream.store.extend_span(span, day_start + 1100)
    stream.now("write report", day_start + 1000)
    return Checker(stream.store, stream.settings)


def test_asks_about_a_new_application_in_an_intended_slice(
    stream: Stream, day_start: int
) -> None:
    checker = started(stream, day_start)
    part = stream.current()
    question = checker.question(part, "Brave-browser")
    assert question is not None
    assert (question.app, question.intent, question.mark_id) == (
        "Brave-browser", "write report", part.mark.id
    )
    # Not about the application you started the slice in.
    assert checker.question(part, "Code") is None


def test_yes_holds_for_the_rest_of_the_slice(stream: Stream, day_start: int) -> None:
    checker = started(stream, day_start)
    part = stream.current()
    store = stream.store
    asked = store.add_check(day_start + 1200, part.mark.id, part.intent, "Telegram")
    assert checker.question(part, "Telegram") is not None  # not answered: ask again
    store.answer_check(asked, "no")
    assert checker.question(part, "Telegram") is not None  # still not part of it
    store.answer_check(asked, "yes")
    assert checker.question(part, "Telegram") is None


def test_learns_after_enough_yeses_for_the_same_intention(
    stream: Stream, day_start: int
) -> None:
    checker = started(stream, day_start)
    store = stream.store
    store.add_check(day_start - 5000, "old1", "Write Report", "Brave-browser", "yes")
    assert checker.question(stream.current(), "Brave-browser") is not None
    store.add_check(day_start - 4000, "old2", "write report", "Brave-browser", "yes")
    assert checker.question(stream.current(), "Brave-browser") is None
    # Another intention has learned nothing.
    stream.now("email", day_start + 2000)
    assert checker.question(stream.current(), "Brave-browser") is not None
    always = Checker(store, replace(stream.settings, learn_after=0))
    stream.now("write report", day_start + 3000)
    assert always.question(stream.current(), "Brave-browser") is not None


def test_leaves_you_alone(stream: Stream, settings: Settings, day_start: int) -> None:
    checker = started(stream, day_start)
    trusting = Checker(stream.store, replace(settings, trusted_apps=frozenset({"mate-terminal"})))
    assert trusting.question(stream.current(), "Mate-terminal") is None
    off = Checker(stream.store, replace(settings, focus_checks=False))
    assert off.question(stream.current(), "Telegram") is None
    stream.now(None, day_start + 5000)  # no intention: the blank-slice prompt asks instead
    assert checker.question(stream.current(), "Telegram") is None
    stream.interrupt(day_start + 6000)
    assert checker.question(stream.current(), "Telegram") is None
