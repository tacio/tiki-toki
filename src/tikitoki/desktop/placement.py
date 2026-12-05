"""Where the plan panel (and the focus question beside it) go.

`panel_monitor` is `primary` or a connector name (`eDP-1`, `HDMI-1-0`).
`panel_side = auto` takes the side of that monitor at the edge of the whole
screen, the only kind of edge where windows can be kept clear of the panel;
on an inner edge (between two monitors) the panel floats above them instead.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import gi

gi.require_version("Gdk", "3.0")
from gi.repository import Gdk  # noqa: E402

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class Spot:
    monitor: Any  # Gdk.Monitor
    side: str  # "left" or "right"
    outer: bool  # that side is an edge of the whole screen
    screen_width: int


def choose(monitor_name: str, side: str) -> Spot:
    display = Gdk.Display.get_default()
    screen = Gdk.Screen.get_default()
    count = display.get_n_monitors()
    monitors = [display.get_monitor(i) for i in range(count)]
    names = [str(screen.get_monitor_plug_name(i) or "") for i in range(count)]
    chosen = None
    if monitor_name != "primary":
        lowered = [name.lower() for name in names]
        if monitor_name.lower() in lowered:
            chosen = monitors[lowered.index(monitor_name.lower())]
        else:
            LOGGER.warning(
                "no monitor %s (there are %s); using the primary one",
                monitor_name, ", ".join(names),
            )
    if chosen is None:
        chosen = display.get_primary_monitor() or monitors[0]
    rects = [m.get_geometry() for m in monitors]
    left_edge = min(r.x for r in rects)
    right_edge = max(r.x + r.width for r in rects)
    geometry = chosen.get_geometry()
    at_left = geometry.x == left_edge
    at_right = geometry.x + geometry.width == right_edge
    if side == "auto":
        side = "left" if at_left and not at_right else "right"
    outer = at_left if side == "left" else at_right
    return Spot(chosen, side, outer, right_edge)
