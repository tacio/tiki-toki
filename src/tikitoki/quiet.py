"""What opens by itself must not catch what you were typing elsewhere.

A dialog that opens by itself (time's up, a slice with no intention, a focus
check) waits for a pause in your typing before it takes focus, and once open
it ignores keys until you have stopped for a moment: every key before that
restarts the wait. Only then do its keys do anything.

Free of GTK, so the timing can be tested.
"""

from __future__ import annotations

import time
from collections.abc import Callable

PAUSE = 1.5  # seconds without keyboard or mouse input before it opens
WAIT_AT_MOST = 30.0  # seconds it waits for such a pause; then it opens anyway, guarded
QUIET = 0.7  # seconds without a key, once open, before its keys count


def paused(idle_ms: int | None, waited: float) -> bool:
    """Whether a dialog waiting to open by itself may open now: you have paused
    (`idle_ms` since your last input; None when that is unknown), or it has waited
    long enough and its key guard will do."""
    return idle_ms is None or idle_ms >= PAUSE * 1000 or waited >= WAIT_AT_MOST


class KeyGuard:
    """Ignores keys until none came for `QUIET` seconds."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.since: float | None = None  # when the wait for quiet (re)started

    def start(self, guarded: bool = True) -> None:
        """A dialog opened; `guarded` if it opened by itself."""
        self.since = self.clock() if guarded else None

    def left(self) -> float:
        """Seconds until keys count; 0 once they do."""
        if self.since is None:
            return 0.0
        return max(0.0, QUIET - (self.clock() - self.since))

    def ready(self) -> bool:
        return self.left() == 0.0

    def press(self) -> bool:
        """A key came: True if it counts. One that does not restarts the wait."""
        if self.ready():
            self.since = None
            return True
        self.since = self.clock()
        return False
