"""The present moment, which tests can pin like daykeep's DAYKEEP_NOW."""

from __future__ import annotations

import os
import time


class ClockError(ValueError):
    pass


def _pinned() -> int | None:
    value = os.environ.get("TIKITOKI_NOW", "")
    if not value:
        return None
    if not value.startswith("@") or not value[1:].lstrip("-").isdigit():
        raise ClockError(f"TIKITOKI_NOW must be @UNIX_SECONDS, not {value!r}")
    return int(value[1:])


def now() -> int:
    """Whole seconds since the Unix epoch; daykeep keeps whole seconds too."""
    pinned = _pinned()
    return pinned if pinned is not None else int(time.time())


def now_ms() -> int:
    """Millisecond time used only to order edits (last writer wins on import)."""
    pinned = _pinned()
    return pinned * 1000 if pinned is not None else time.time_ns() // 1_000_000
