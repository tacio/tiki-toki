from __future__ import annotations

from tikitoki import quiet
from tikitoki.quiet import KeyGuard


class Clock:
    def __init__(self) -> None:
        self.at = 100.0

    def __call__(self) -> float:
        return self.at


def test_keys_count_only_after_a_quiet_moment() -> None:
    clock = Clock()
    guard = KeyGuard(clock)
    guard.start()
    assert not guard.ready() and guard.left() == quiet.QUIET
    # Still typing: every key is swallowed and starts the wait over.
    for _ in range(5):
        clock.at += quiet.QUIET / 2
        assert not guard.press()
    assert guard.left() == quiet.QUIET
    clock.at += quiet.QUIET
    assert guard.ready() and guard.press()
    # Once keys count, a quick next key counts too.
    clock.at += 0.05
    assert guard.press()


def test_opened_on_purpose_takes_keys_at_once() -> None:
    guard = KeyGuard(Clock())
    assert guard.ready()  # nothing opened yet
    guard.start(guarded=False)
    assert guard.ready() and guard.press()


def test_opens_by_itself_only_in_a_pause() -> None:
    assert not quiet.paused(200, 1.0)  # you are typing
    assert quiet.paused(int(quiet.PAUSE * 1000), 1.0)
    assert quiet.paused(None, 0.0)  # idle time unknown: the key guard has to do
    assert quiet.paused(0, quiet.WAIT_AT_MOST)  # never pausing: open anyway, guarded
