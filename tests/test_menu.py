"""The palette's keys and screens, driven without GTK."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tikitoki import menu as palette
from tikitoki.config import Paths, listed
from tikitoki.menu import ConfirmFrame, DayFrame, Menu, PlanFrame, Reply, TextFrame, TextView
from tikitoki.stream import Stream


class FakeHost:
    def __init__(self) -> None:
        self.on = True
        self.open = True
        self.changes = 0
        self.app: str | None = "Blueman-manager"
        self.reloads = 0
        self.back: int | None = None

    def back_at(self) -> int | None:
        return self.back

    def asking(self) -> bool:
        return self.on

    def set_asking(self, on: bool) -> None:
        self.on = on

    def panel_open(self) -> bool:
        return self.open

    def toggle_panel(self) -> bool:
        self.open = not self.open
        return self.open

    def changed(self) -> None:
        self.changes += 1

    def status(self) -> dict[str, Any]:
        return {"pid": 1, "away": False}

    def focused_app(self) -> str | None:
        return self.app

    def reload_ignored(self) -> None:
        self.reloads += 1


class Clock:
    def __init__(self, at: int) -> None:
        self.at = at

    def __call__(self) -> int:
        return self.at


@pytest.fixture
def opened(tmp_path: Path) -> list[Path]:
    return []


def make(stream: Stream, tmp_path: Path, at: int, opened: list[Path],
         host: FakeHost | None = None) -> Menu:
    paths = Paths(tmp_path / "config" / "tiki-toki" / "config", tmp_path / "data",
                  tmp_path / "s.sock")
    later: list[Callable[[], None]] = []
    desk = palette.Desk(later=lambda _d, f: later.append(f), open_path=opened.append,
                        screens_off=lambda: True)
    return Menu(stream, paths, Clock(at), desk, host)


def keys(menu: Menu, *names: str) -> Reply:
    reply = Reply.HANDLED
    for name in names:
        reply = menu.press(name)
    return reply


def test_now_then_back_and_close(stream: Stream, tmp_path: Path, day_start: int,
                                 opened: list[Path]) -> None:
    stream.ensure_genesis(day_start)
    m = make(stream, tmp_path, day_start + 100, opened)
    assert [row.key for row in m.view().rows] == ["N", "I", "A", "P", "M"]
    assert keys(m, "n") is Reply.HANDLED and isinstance(m.frame, TextFrame)
    assert m.press("w") is Reply.PASS  # typing goes to the entry
    assert keys(m, "escape") is Reply.HANDLED and len(m.stack) == 1
    assert keys(m, "escape") is Reply.CLOSE

    m = make(stream, tmp_path, day_start + 100, opened)
    keys(m, "n")
    m.typed("write report ~.04")
    assert keys(m, "return") is Reply.CLOSE
    assert (stream.current().intent, stream.current().planned) == ("write report", 3456)


def test_unknown_keys_and_errors_keep_it_open(stream: Stream, tmp_path: Path,
                                              day_start: int, opened: list[Path]) -> None:
    stream.ensure_genesis(day_start)
    m = make(stream, tmp_path, day_start + 100, opened)
    assert keys(m, "z") is Reply.HANDLED and m.error and "No action for Z" in m.feedback
    keys(m, "n")
    m.typed("x ~soon")
    assert keys(m, "return") is Reply.HANDLED and m.error and "timebox like" in m.feedback
    assert isinstance(m.frame, TextFrame)


def test_arrows_wrap_and_enter_runs_the_selected_action(
    stream: Stream, tmp_path: Path, day_start: int, opened: list[Path]
) -> None:
    stream.ensure_genesis(day_start)
    stream.now("write report", day_start + 50)
    m = make(stream, tmp_path, day_start + 100, opened)
    keys(m, "up")
    assert m.view().selected == 4  # wrapped to More
    keys(m, "down", "down")
    assert m.view().selected == 1  # Interrupted
    assert keys(m, "return") is Reply.CLOSE
    assert stream.current().presence == "interrupted"
    m = make(stream, tmp_path, day_start + 200, opened)
    assert m.view().rows[1].text == "Back from interruption"


def test_back_from_an_interruption_cuts_at_your_first_input(
    stream: Stream, tmp_path: Path, day_start: int, opened: list[Path]
) -> None:
    stream.ensure_genesis(day_start)
    stream.now("write report", day_start + 50)
    stream.interrupt(day_start + 100)
    host = FakeHost()
    host.back = day_start + 500  # the service saw you idle, then typing from here
    m = make(stream, tmp_path, day_start + 800, opened, host)
    assert keys(m, "i") is Reply.CLOSE
    part = stream.current()
    assert (part.start, part.presence, part.intent) == (day_start + 500, "here", "write report")

    stream.interrupt(day_start + 900)
    host.back = day_start + 1200
    m = make(stream, tmp_path, day_start + 1500, opened, host)
    keys(m, "n")
    m.typed("review PR")
    assert keys(m, "return") is Reply.CLOSE
    assert (stream.current().start, stream.current().intent) == (day_start + 1200, "review PR")

    host.back = None  # Esc on the question: back is when you say
    stream.interrupt(day_start + 1600)
    m = make(stream, tmp_path, day_start + 2000, opened, host)
    keys(m, "i")
    assert stream.current().start == day_start + 2000


def test_service_actions_need_the_service(stream: Stream, tmp_path: Path, day_start: int,
                                          opened: list[Path]) -> None:
    stream.ensure_genesis(day_start)
    m = make(stream, tmp_path, day_start + 100, opened)
    keys(m, "m")
    rows = {row.key: row for row in m.view().rows}
    assert not rows["P"].enabled and not rows["Q"].enabled
    assert keys(m, "q") is Reply.HANDLED and m.error

    host = FakeHost()
    m = make(stream, tmp_path, day_start + 100, opened, host)
    assert keys(m, "m", "q") is Reply.CLOSE and not host.on
    m = make(stream, tmp_path, day_start + 100, opened, host)
    assert "asking is paused" in m.view().state
    keys(m, "m")
    assert {row.key: row.text for row in m.view().rows}["Q"] == "Resume asking"


def test_plans_are_added_started_and_ticked_only_by_you(
    stream: Stream, tmp_path: Path, day_start: int, opened: list[Path]
) -> None:
    stream.ensure_genesis(day_start)
    host = FakeHost()
    m = make(stream, tmp_path, day_start + 100, opened, host)
    keys(m, "p", "a")
    m.typed("review PR ~.01")
    assert keys(m, "return") is Reply.HANDLED and isinstance(m.frame, PlanFrame)
    keys(m, "a")
    m.typed("email")
    keys(m, "return")
    assert [row.text for row in m.view().rows] == ["review PR ~.0100", "email"]
    keys(m, "alt+down")  # review PR moves below email
    assert [row.text for row in m.view().rows] == ["email", "review PR ~.0100"]
    assert m.view().selected == 1

    assert keys(m, "return") is Reply.CLOSE  # start review PR now
    assert stream.current().intent == "review PR" and stream.current().planned == 864
    assert all(plan.done_at is None for plan in stream.store.plans())

    m = make(stream, tmp_path, day_start + 200, opened, host)
    assert "on plan: review PR" in m.view().state
    keys(m, "p", "2", "space")
    assert [p.text for p in stream.store.plans()] == ["email"]
    keys(m, "1", "delete")
    assert stream.store.plans() and "Del again" in m.feedback
    keys(m, "delete")
    assert stream.store.plans() == []


def test_day_screen_labels_splits_and_joins(stream: Stream, tmp_path: Path, day_start: int,
                                            opened: list[Path]) -> None:
    stream.ensure_genesis(day_start)
    stream.now("write report", day_start + 1000)
    m = make(stream, tmp_path, day_start + 5000, opened)
    keys(m, "m", "d")
    assert isinstance(m.frame, DayFrame) and m.view().selected == 1  # the slice you are in
    keys(m, "s")
    assert isinstance(m.frame, TextFrame) and m.frame.text == "@"
    stamp = stream.profile.stamp(day_start + 3000)
    m.typed(f"@{stamp} browsing")
    assert keys(m, "return") is Reply.HANDLED and isinstance(m.frame, DayFrame)
    split = stream.profile.parse(stamp, day_start + 5000)
    assert (stream.current().start, stream.current().label) == (split, "browsing")

    keys(m, "l")  # still on write report, now the slice before
    m.typed("writing")
    keys(m, "return")
    assert stream.back(1).label == "writing"

    keys(m, "b")
    assert m.error and "slice you are in" in m.feedback
    keys(m, "down", "j")
    assert isinstance(m.frame, ConfirmFrame)
    keys(m, "return")
    assert stream.current().start == day_start + 1000

    keys(m, "left")
    assert isinstance(m.frame, DayFrame) and m.frame.number == stream.profile.day(day_start) - 1
    keys(m, "right", "right")
    assert m.frame.number == stream.profile.day(day_start)  # not past today
    keys(m, "e")
    assert isinstance(m.frame, TextView) and "write report" in (m.view().block or "")
    assert keys(m, "return") is Reply.HANDLED and isinstance(m.frame, DayFrame)


def test_timebox_from_the_day_screen(stream: Stream, tmp_path: Path, day_start: int,
                                     opened: list[Path]) -> None:
    stream.ensure_genesis(day_start)
    stream.now("write report", day_start + 1000, planned=1728)
    m = make(stream, tmp_path, day_start + 2000, opened)
    keys(m, "m", "d", "b")
    m.typed("+.01")
    keys(m, "return")
    assert stream.current().planned == 1728 + 864 and isinstance(m.frame, DayFrame)


def test_undo_shows_what_it_reverts_first(stream: Stream, tmp_path: Path, day_start: int,
                                          opened: list[Path]) -> None:
    stream.ensure_genesis(day_start)
    stream.now("write report", day_start + 1000)
    m = make(stream, tmp_path, day_start + 2000, opened)
    keys(m, "m", "u")
    assert isinstance(m.frame, ConfirmFrame)
    assert "remove the cut at" in (m.view().block or "")
    assert stream.current().intent == "write report"
    assert keys(m, "return") is Reply.CLOSE
    assert stream.current().intent is None


def test_config_is_created_and_opened(stream: Stream, tmp_path: Path, day_start: int,
                                      opened: list[Path]) -> None:
    stream.ensure_genesis(day_start)
    m = make(stream, tmp_path, day_start + 100, opened)
    assert keys(m, "m", "c") is Reply.CLOSE
    assert len(opened) == 1 and opened[0].exists()
    opened[0].write_text("timebox = .04\n")
    make(stream, tmp_path, day_start + 100, opened).press("m")
    m = make(stream, tmp_path, day_start + 100, opened)
    keys(m, "m", "c")
    assert opened[1].read_text() == "timebox = .04\n"  # never overwritten


def test_ignore_the_window_you_were_on(stream: Stream, tmp_path: Path, day_start: int,
                                       opened: list[Path]) -> None:
    stream.ensure_genesis(day_start)
    host = FakeHost()
    m = make(stream, tmp_path, day_start + 100, opened, host)
    keys(m, "m")
    assert {row.key: row.text for row in m.view().rows}["X"].startswith("Ignore Blueman-manager")
    assert keys(m, "x") is Reply.HANDLED and isinstance(m.frame, ConfirmFrame)
    assert keys(m, "return") is Reply.CLOSE and host.reloads == 1
    assert "Blueman-manager" in listed(m.paths.config_file, "ignored_apps")

    host.app = None
    m = make(stream, tmp_path, day_start + 100, opened, host)
    assert keys(m, "m", "x") is Reply.HANDLED and m.error and len(m.stack) == 2


def test_export_asks_for_a_file(stream: Stream, tmp_path: Path, day_start: int,
                                opened: list[Path]) -> None:
    stream.ensure_genesis(day_start)
    stream.now("write report", day_start + 1000)
    m = make(stream, tmp_path, day_start + 2000, opened)
    keys(m, "m", "e")
    m.typed("--format nope")
    keys(m, "return")
    assert m.error and "invalid choice" in m.feedback and m.file is None
    m.typed("--format daykeep")
    keys(m, "return")
    assert m.file is not None and m.file.save and m.file.name.endswith(".txt")
    target = tmp_path / "out.txt"
    m.file.chosen(str(target))
    assert "write report" not in target.read_text() and " - " in target.read_text()
