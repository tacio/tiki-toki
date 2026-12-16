from __future__ import annotations

from dataclasses import replace

from tikitoki.config import Settings
from tikitoki.focus import Checker
from tikitoki.stream import Stream

CODE = 11  # the window you were on when the slice began


def started(stream: Stream, day_start: int) -> Checker:
    stream.ensure_genesis(day_start)
    span = stream.store.open_span(day_start + 990, "Code", None, CODE)
    stream.store.extend_span(span, day_start + 1100)
    stream.now("write report", day_start + 1000)
    return Checker(stream.store, stream.settings)


def test_asks_about_each_window_in_an_intended_slice(stream: Stream, day_start: int) -> None:
    checker = started(stream, day_start)
    part = stream.current()
    question = checker.question(part, "Brave-browser", 42)
    assert question is not None
    assert (question.app, question.intent, question.mark_id, question.window) == (
        "Brave-browser", "write report", part.mark.id, 42
    )
    # Even the window you were on when the slice began: it may be left over.
    assert checker.question(part, "Code", CODE) is not None


def test_yes_holds_for_the_window_and_the_intention(stream: Stream, day_start: int) -> None:
    checker = started(stream, day_start)
    part = stream.current()
    store = stream.store
    asked = store.add_check(day_start + 1200, part.mark.id, part.intent, "Mate-terminal",
                            window=7)
    assert checker.question(part, "Mate-terminal", 7) is not None  # not answered: ask again
    store.answer_check(asked, "no")
    assert checker.question(part, "Mate-terminal", 7) is not None  # still not part of it
    store.answer_check(asked, "yes")
    assert checker.question(part, "Mate-terminal", 7) is None
    # Another terminal is another window: one per task.
    assert checker.question(part, "Mate-terminal", 8) is not None
    # Back to the same intention after an interruption: still yes.
    stream.interrupt(day_start + 1500)
    stream.interrupt(day_start + 1600)
    assert stream.current().mark.id != part.mark.id
    assert checker.question(stream.current(), "Mate-terminal", 7) is None
    # Another intention asks again.
    stream.now("email", day_start + 2000)
    assert checker.question(stream.current(), "Mate-terminal", 7) is not None


def test_without_a_window_a_yes_holds_for_the_application(
    stream: Stream, day_start: int
) -> None:
    checker = started(stream, day_start)
    part = stream.current()
    stream.store.add_check(day_start + 1200, part.mark.id, part.intent, "Telegram", "yes")
    assert checker.question(part, "Telegram") is None


def test_learns_only_for_windows_opened_in_the_slice(stream: Stream, day_start: int) -> None:
    checker = started(stream, day_start)
    store = stream.store
    store.add_check(day_start - 5000, "old1", "Write Report", "Brave-browser", "yes")
    store.add_check(day_start - 4000, "old2", "write report", "Brave-browser", "yes")
    part = stream.current()
    opened_now = day_start + 1050
    assert checker.question(part, "Brave-browser", 42, opened_now) is None
    # Open before the slice began, or not seen opening: perhaps left over, so asked.
    assert checker.question(part, "Brave-browser", 42, day_start + 900) is not None
    assert checker.question(part, "Brave-browser", 42) is not None
    # One yes is not enough to learn.
    store.add_check(day_start - 3000, "old3", "email", "Brave-browser", "yes")
    stream.now("email", day_start + 2000)
    assert checker.question(stream.current(), "Brave-browser", 43, day_start + 2050) is not None
    always = Checker(store, replace(stream.settings, learn_after=0))
    stream.now("write report", day_start + 3000)
    assert always.question(stream.current(), "Brave-browser", 44, day_start + 3050) is not None


def test_leaves_you_alone(stream: Stream, settings: Settings, day_start: int) -> None:
    checker = started(stream, day_start)
    trusting = Checker(stream.store, replace(settings, trusted_apps=frozenset({"mate-terminal"})))
    assert trusting.question(stream.current(), "Mate-terminal", 7) is None
    off = Checker(stream.store, replace(settings, focus_checks=False))
    assert off.question(stream.current(), "Telegram", 9) is None
    stream.now(None, day_start + 5000)  # no intention: the blank-slice prompt asks instead
    assert checker.question(stream.current(), "Telegram", 9) is None
    stream.interrupt(day_start + 6000)
    assert checker.question(stream.current(), "Telegram", 9) is None
