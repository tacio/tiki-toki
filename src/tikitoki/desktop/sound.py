"""Sounds from the desktop's sound theme: a soft one shortly before a timebox is
up, a longer one when it is. Played with canberra-gtk-play, else paplay or pw-play
on the freedesktop theme's file; nothing when none of them is there.
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

from gi.repository import GLib

LOGGER = logging.getLogger(__name__)
THEME = Path("/usr/share/sounds/freedesktop/stereo")
SOON = "message"  # the box is nearly up
UP = "complete"  # the box is up


def play(event: str) -> None:
    """Play the theme's sound for `event` without waiting for it."""
    player = shutil.which("canberra-gtk-play")
    if player:
        command = [player, "-i", event, "-d", "Tiki-Toki"]
    else:
        file = THEME / f"{event}.oga"
        player = shutil.which("paplay") or shutil.which("pw-play")
        if player is None or not file.exists():
            LOGGER.warning("no sound player found; sounds are off")
            return
        command = [player, str(file)]
    try:
        # Without DO_NOT_REAP_CHILD, GLib reaps the player itself.
        GLib.spawn_async(command, flags=GLib.SpawnFlags.STDOUT_TO_DEV_NULL
                         | GLib.SpawnFlags.STDERR_TO_DEV_NULL)
    except GLib.Error as error:
        LOGGER.warning("could not play %s: %s", event, error)
