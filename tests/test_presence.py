from __future__ import annotations

from dataclasses import replace

from tikitoki.presence import GAP, Back, Presence, Returned
from tikitoki.stream import Stream


def marks(stream: Stream) -> list[tuple[int, str, str]]:
    return [(m.at, m.presence, m.source) for m in stream.store.live_marks()]


def tick(presence: Presence, now: int, idle: int | None) -> Returned | None:
    """A tick from a daemon that has been running all along (ticks every 2 s)."""
    presence.last_tick = now - 2
    return presence.tick(now, idle)


def started(stream: Stream, at: int) -> Presence:
    presence = Presence(stream, stream.settings)
    presence.start(at, None)
    return presence


def test_idle_cuts_at_last_input_and_returns_at_first(stream: Stream, day_start: int) -> None:
    presence = started(stream, day_start)
    stream.now("write report", day_start + 1000)
    away_after = stream.settings.away_after
    assert tick(presence, day_start + 2000, 60) is None  # reading; not away
    assert tick(presence, day_start + 2000 + away_after, away_after + 500) is None
    left = day_start + 1500
    assert marks(stream)[-1] == (left, "away", "idle")
    assert tick(presence, day_start + 4000, 600 + away_after) is None  # still idle
    came_back = tick(presence, day_start + 4500, 3)
    assert came_back == Returned(left, day_start + 4497 - left, "idle", "write report")
    assert marks(stream)[-1] == (day_start + 4497, "here", "back")
    assert not presence.away


def test_lock_during_idle_does_not_cut_twice(stream: Stream, day_start: int) -> None:
    presence = started(stream, day_start)
    idle = stream.settings.away_after + 100
    tick(presence, day_start + 1000, idle)
    presence.lock(day_start + 1001, True)
    tick(presence, day_start + 1100, idle + 100)
    assert [m[2] for m in marks(stream)] == ["genesis", "idle"]
    assert presence.lock(day_start + 2000, False) is None  # unlocking needs input...
    returned = tick(presence, day_start + 2002, 1)  # ...which the next tick sees
    assert returned is not None and returned.start == day_start + 1000 - idle
    assert marks(stream)[-1] == (day_start + 2001, "here", "back")


def test_lock_while_active_cuts_at_the_lock(stream: Stream, day_start: int) -> None:
    presence = started(stream, day_start)
    tick(presence, day_start + 1000, 5)
    presence.lock(day_start + 1003, True)
    assert marks(stream)[-1] == (day_start + 1003, "away", "lock")
    tick(presence, day_start + 1500, 1)  # input while locked is the greeter, not you
    assert presence.away
    presence.lock(day_start + 1600, False)
    assert tick(presence, day_start + 1602, 0) is not None


def test_sleep_signal_and_resume(stream: Stream, day_start: int) -> None:
    presence = started(stream, day_start)
    tick(presence, day_start + 1000, 2)
    presence.sleep(day_start + 1001, True)
    presence.sleep(day_start + 9000, False)
    assert tick(presence, day_start + 9002, 1) is not None
    assert [m[1:] for m in marks(stream)] == [
        ("here", "genesis"), ("away", "sleep"), ("here", "back")
    ]


def test_a_frozen_daemon_means_the_machine_slept(stream: Stream, day_start: int) -> None:
    presence = started(stream, day_start)
    tick(presence, day_start + 1000, 2)
    returned = presence.tick(day_start + 1000 + GAP + 3000, 4)  # frozen in between
    assert marks(stream)[-2:] == [
        (day_start + 1000, "away", "sleep"),
        (day_start + 1000 + GAP + 2996, "here", "back"),
    ]
    assert returned is not None and returned.source == "sleep"


def test_starting_after_the_machine_was_off(stream: Stream, day_start: int) -> None:
    started(stream, day_start)
    later = Presence(stream, stream.settings)
    later.start(day_start + 50_000, last_alive=day_start + 3000)
    assert marks(stream)[-1] == (day_start + 3000, "away", "off")
    returned = tick(later, day_start + 50_002, 1)
    assert returned is not None and returned.length == 50_001 - 3000
    # A quick restart (systemd after a crash) leaves the stream alone.
    again = Presence(stream, stream.settings)
    again.start(day_start + 50_030, last_alive=day_start + 50_010)
    assert len(marks(stream)) == 3


def test_stop_marks_off(stream: Stream, day_start: int) -> None:
    presence = started(stream, day_start)
    presence.stop(day_start + 700)
    assert marks(stream)[-1] == (day_start + 700, "away", "off")


def test_without_idle_data_unlock_returns_at_once(stream: Stream, day_start: int) -> None:
    presence = started(stream, day_start)
    tick(presence, day_start + 10, None)
    presence.lock(day_start + 20, True, reason="inactive")
    returned = presence.lock(day_start + 900, False, reason="inactive")
    assert returned is not None and returned.length == 880


def test_starting_while_you_are_idle(stream: Stream, day_start: int) -> None:
    """The stream begins this second; the away cut waits for the next tick."""
    presence = started(stream, day_start)
    tick(presence, day_start, 900)
    assert not presence.away and marks(stream) == [(day_start, "here", "genesis")]
    tick(presence, day_start + 2, 902)
    assert presence.away
    assert marks(stream)[-1] == (day_start + 1, "away", "idle")
    assert tick(presence, day_start + 4, 0) is not None


def test_locked_while_the_stream_says_here_is_recut(stream: Stream, day_start: int) -> None:
    presence = started(stream, day_start)
    tick(presence, day_start + 100, 1)
    presence.lock(day_start + 200, True)
    stream.now("over ssh", day_start + 300)  # an edit while the screen is locked
    tick(presence, day_start + 302, 1)
    assert marks(stream)[-1] == (day_start + 302, "away", "lock")


def test_idle_does_not_cut_an_interruption(stream: Stream, day_start: int) -> None:
    presence = started(stream, day_start)
    stream.now("write report", day_start + 1000)
    stream.interrupt(day_start + 1100)
    away_after = stream.settings.away_after
    assert tick(presence, day_start + 1100 + away_after + 600, away_after + 600) is None
    assert tick(presence, day_start + 3000, 2) is None
    assert marks(stream)[-1] == (day_start + 1100, "interrupted", "you")
    assert not presence.away


def test_idle_then_busy_in_an_interruption_looks_like_you_are_back(
    stream: Stream, day_start: int
) -> None:
    presence = started(stream, day_start)
    stream.now("write report", day_start + 1000)
    part = stream.interrupt(day_start + 1100)
    back_after = stream.settings.back_after
    assert back_after is not None
    tick(presence, day_start + 1200, 30)  # a short pause is not it
    tick(presence, day_start + 1300, 1)
    assert presence.back is None and presence.back_at() is None
    tick(presence, day_start + 1300 + back_after, back_after)  # on the phone
    assert presence.back is None
    tick(presence, day_start + 2000, 4)  # typing again
    assert presence.back == Back(part.mark.id, day_start + 1996)
    assert presence.back_at() == day_start + 1996
    # Nothing is cut by itself: you are still interrupted until you say.
    assert marks(stream)[-1] == (day_start + 1100, "interrupted", "you")
    # Idle again and back again: the later return is the one.
    tick(presence, day_start + 2100 + back_after, back_after + 100)
    tick(presence, day_start + 3000, 2)
    assert presence.back_at() == day_start + 2998
    # Once the interruption is over, it is no return from anything.
    stream.interrupt(day_start + 3100)
    assert presence.back_at() is None
    stream.interrupt(day_start + 3200)
    assert presence.back_at() is None  # a new interruption, not that one


def test_back_after_none_never_looks(stream: Stream, day_start: int) -> None:
    stream = Stream(stream.store, stream.profile, replace(stream.settings, back_after=None))
    presence = started(stream, day_start)
    stream.interrupt(day_start + 1000)
    tick(presence, day_start + 5000, 3900)
    tick(presence, day_start + 6000, 1)
    assert presence.back is None


def test_idle_outside_an_interruption_is_no_return(stream: Stream, day_start: int) -> None:
    presence = started(stream, day_start)
    stream.now("write report", day_start + 1000)
    tick(presence, day_start + 1200, 150)
    tick(presence, day_start + 1300, 1)
    stream.interrupt(day_start + 1400)
    tick(presence, day_start + 1500, 1)
    assert presence.back is None


def test_locking_during_an_interruption_cuts_away_and_offers_to_resume(
    stream: Stream, day_start: int
) -> None:
    presence = started(stream, day_start)
    stream.now("write report", day_start + 1000)
    stream.interrupt(day_start + 1100)
    tick(presence, day_start + 1200, 1)
    presence.lock(day_start + 1300, True)
    assert marks(stream)[-1] == (day_start + 1300, "away", "lock")
    presence.lock(day_start + 2000, False)
    returned = tick(presence, day_start + 2002, 1)
    assert returned is not None and returned.previous_intent == "write report"


def test_interrupting_before_the_return_tick_is_not_undone(
    stream: Stream, day_start: int
) -> None:
    presence = started(stream, day_start)
    away_after = stream.settings.away_after
    tick(presence, day_start + 1000 + away_after, away_after)
    assert presence.away
    # Back at the desk, you press the hotkey before the daemon's next tick.
    stream.interrupt(day_start + 3000)
    assert tick(presence, day_start + 3001, 1) is None
    assert marks(stream)[-1] == (day_start + 3000, "interrupted", "you")
    assert not presence.away


def test_restart_after_a_crash_during_an_interruption(stream: Stream, day_start: int) -> None:
    started(stream, day_start)
    stream.interrupt(day_start + 1000)
    presence = Presence(stream, stream.settings)
    presence.start(day_start + 5000, day_start + 1500)
    assert marks(stream)[-1] == (day_start + 1500, "away", "off")


def test_restart_in_the_same_second_still_comes_back(stream: Stream, day_start: int) -> None:
    old = started(stream, day_start)
    stream.now("write report", day_start + 1000)
    old.stop(day_start + 2000)  # the service restarts...
    presence = Presence(stream, stream.settings)
    presence.start(day_start + 2000, day_start + 2000)  # ...within the same second
    assert tick(presence, day_start + 2000, 1) is None  # cannot cut here yet
    assert presence.away
    returned = tick(presence, day_start + 2002, 1)
    assert returned is not None and returned.previous_intent == "write report"
    assert marks(stream)[-1] == (day_start + 2001, "here", "back")
    assert not presence.away
