"""Whether you are at the machine, turned into cuts in the stream.

Pure logic with no desktop dependencies: the daemon feeds it idle time, lock,
sleep and heartbeat observations, and it cuts the stream as you leave (at your
last input) and come back. Time away stays in the stream as an away slice; it
is never inferred to be anything, only left for you to label.

During an interruption you said where you are, so idle time does not cut it
into an away slice: a phone call leaves the keyboard alone. Locking the
screen, suspending or shutting down still do. Idle a while (`back_after`) and
then at the keyboard again looks like the interruption is over: that first
input is kept as `back`, for the daemon to ask whether you are back. Nothing
cuts by itself.
"""

from __future__ import annotations

from dataclasses import dataclass

from .config import Settings
from .stream import Stream

# Seconds without a tick that mean the daemon was frozen or stopped (suspend, crash).
GAP = 60


@dataclass(frozen=True)
class Returned:
    """You came back after `length` seconds away, which began at `start`."""

    start: int
    length: int
    source: str
    previous_intent: str | None


@dataclass(frozen=True)
class Back:
    """In the interruption `mark`, you were idle a while and came back to the
    keyboard at `at`, which looks like it is over."""

    mark: str
    at: int


class Presence:
    def __init__(self, stream: Stream, settings: Settings) -> None:
        self.stream = stream
        self.settings = settings
        self.reasons: set[str] = set()
        self.last_tick: int | None = None
        self.has_idle = False
        self.idle_in: str | None = None  # the interruption you were idle in, a while
        self.back: Back | None = None

    @property
    def away(self) -> bool:
        return bool(self.reasons)

    def start(self, now: int, last_alive: int | None) -> None:
        """Resume after the daemon (or the machine) was not running."""
        self.stream.ensure_genesis(now)
        current = self.stream.current()
        if last_alive is not None and now - last_alive > GAP and current.presence != "away":
            self._leave(last_alive, "off", now)
        if self.stream.current().presence == "away":
            # Coming back is decided by the first input, or the first tick without idle data.
            self.reasons = {"idle"}
        self.last_tick = now

    def tick(self, now: int, idle: int | None) -> Returned | None:
        """Called every few seconds with seconds since your last input (None if unknown)."""
        if self.last_tick is not None and now - self.last_tick > GAP and not self.away:
            # The process was frozen: the machine slept without a signal reaching us.
            self._leave(self.last_tick, "sleep", now)
            self.reasons.add("idle")
        self.last_tick = now
        if idle is None:
            if self.reasons == {"idle"} and not self.has_idle:
                self.reasons.clear()
                return self._arrive(now, now)
            return None
        self.has_idle = True
        current = self.stream.current()
        presence = current.presence
        if presence == "interrupted":
            self._watch_interruption(current.mark.id, current.start, now, idle)
        if idle >= self.settings.away_after:
            if presence == "here":
                self._leave(now - idle, "idle", now)
            # Only once the stream says away: a cut that cannot be placed yet
            # (the slice began this very second) is retried on the next tick.
            if self.stream.current().presence == "away":
                self.reasons.add("idle")
        elif "idle" in self.reasons:
            self.reasons.discard("idle")
            if not self.reasons:
                return self._arrive(now - idle, now)
        elif self.reasons and presence != "away":
            # Locked or asleep while the stream says otherwise: an edit, or a cut that had to wait.
            self._leave(now, "sleep" if "sleep" in self.reasons else "lock", now)
        return None

    def back_at(self) -> int | None:
        """Where the interruption you are in seems to have ended: your first input
        after a while idle (see `back`). None once you moved on from it."""
        back = self.back
        if back is None or not self.stream.started():
            return None
        current = self.stream.current()
        if (
            current.presence != "interrupted"
            or current.mark.id != back.mark
            or back.at <= current.start
        ):
            return None
        return back.at

    def lock(self, now: int, locked: bool, reason: str = "lock") -> Returned | None:
        """Screen locked or session switched away (`reason` keeps the causes apart)."""
        return self._hold(now, locked, reason, "lock")

    def sleep(self, now: int, sleeping: bool) -> Returned | None:
        self.last_tick = now
        return self._hold(now, sleeping, "sleep", "sleep")

    def stop(self, now: int) -> None:
        if not self.away:
            self._leave(now, "off", now)
        self.reasons.add("off")

    # -- internals -------------------------------------------------------------------

    def _watch_interruption(self, mark: str, start: int, now: int, idle: int) -> None:
        back_after = self.settings.back_after
        if back_after is None:
            return
        if idle >= back_after:
            self.idle_in = mark
        elif self.idle_in == mark:
            self.idle_in = None
            if now - idle > start:
                self.back = Back(mark, now - idle)

    def _hold(self, now: int, active: bool, reason: str, source: str) -> Returned | None:
        if active:
            if not self.away:
                self._leave(now, source, now)
            self.reasons.add(reason)
            return None
        if reason not in self.reasons:
            return None
        self.reasons.discard(reason)
        if self.has_idle:
            # Return at the first input, which the next tick sees.
            self.reasons.add("idle")
            return None
        if not self.reasons:
            return self._arrive(now, now)
        return None

    def _leave(self, at: int, source: str, now: int) -> None:
        self.stream.presence(at, "away", source, now)

    def _arrive(self, at: int, now: int) -> Returned | None:
        away = self.stream.current()
        if away.presence != "away":
            # You already cut (say, into an interruption) before the first tick saw you.
            return None
        previous = self.stream.intent_to_resume()
        mark = self.stream.presence(at, "here", "back", now)
        if mark is None:
            # The away slice began this very second (say, a restart): retry next tick.
            self.reasons.add("idle")
            return None
        return Returned(away.start, mark.at - away.start, away.mark.source, previous)
