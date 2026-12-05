"""Reserve a strip at the screen's edge for a window (EWMH struts), through Xlib.

PyGObject cannot write 32-bit X properties, so this talks to libX11 directly.
Struts are measured from the edges of the whole screen, so a side panel only
reserves space on a monitor that touches that edge.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import logging
from dataclasses import dataclass

LOGGER = logging.getLogger(__name__)
PROP_MODE_REPLACE = 0


@dataclass(frozen=True)
class Edge:
    side: str  # "left" or "right"
    width: int  # how far into the screen the strip reaches from that edge
    top: int  # the strip's first and last rows, in screen coordinates
    bottom: int


def values(edge: Edge) -> list[int]:
    """_NET_WM_STRUT_PARTIAL: left, right, top, bottom, then start/end of each."""
    left = edge.width if edge.side == "left" else 0
    right = edge.width if edge.side == "right" else 0
    return [
        left, right, 0, 0,
        edge.top if left else 0, edge.bottom if left else 0,
        edge.top if right else 0, edge.bottom if right else 0,
        0, 0, 0, 0,
    ]


def reserve(xid: int, edge: Edge | None) -> bool:
    """Set (or, with None, clear) the window's strut. False if Xlib is unavailable."""
    name = ctypes.util.find_library("X11") or "libX11.so.6"
    try:
        xlib = ctypes.cdll.LoadLibrary(name)
    except OSError as error:
        LOGGER.warning("no libX11 (%s); the plan panel will not reserve space", error)
        return False
    xlib.XOpenDisplay.restype = ctypes.c_void_p
    xlib.XOpenDisplay.argtypes = [ctypes.c_char_p]
    xlib.XInternAtom.restype = ctypes.c_ulong
    xlib.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    xlib.XChangeProperty.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong,
        ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_int,
    ]
    xlib.XFlush.argtypes = [ctypes.c_void_p]
    xlib.XCloseDisplay.argtypes = [ctypes.c_void_p]
    display = xlib.XOpenDisplay(None)
    if not display:
        return False
    try:
        cardinal = xlib.XInternAtom(display, b"CARDINAL", 0)
        partial = values(edge) if edge else [0] * 12
        properties = ((b"_NET_WM_STRUT_PARTIAL", partial), (b"_NET_WM_STRUT", partial[:4]))
        for atom_name, data in properties:
            atom = xlib.XInternAtom(display, atom_name, 0)
            # Format 32 properties are arrays of C longs, whatever their size.
            array = (ctypes.c_long * len(data))(*data)
            xlib.XChangeProperty(
                display, xid, atom, cardinal, 32, PROP_MODE_REPLACE, array, len(data)
            )
        xlib.XFlush(display)
    finally:
        xlib.XCloseDisplay(display)
    return True
