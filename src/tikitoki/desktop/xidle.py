"""Seconds since your last keyboard or mouse input, from the X screensaver extension
(the same XScreenSaverQueryInfo call bring-back-personal uses), and turning the
screens off when you say you are going away.

Free of GTK: `tt away` uses it from the terminal too.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import logging
import shutil
import subprocess

LOGGER = logging.getLogger(__name__)


class _Info(ctypes.Structure):
    _fields_ = [
        ("window", ctypes.c_ulong),
        ("state", ctypes.c_int),
        ("kind", ctypes.c_int),
        ("since", ctypes.c_ulong),
        ("idle", ctypes.c_ulong),
        ("event_mask", ctypes.c_ulong),
    ]


class XIdle:
    def __init__(self) -> None:
        self.display: int | None = None
        x11_name, xss_name = ctypes.util.find_library("X11"), ctypes.util.find_library("Xss")
        if not x11_name or not xss_name:
            LOGGER.warning("libX11/libXss not found; idle time is unknown")
            return
        self.x11 = ctypes.cdll.LoadLibrary(x11_name)
        self.xss = ctypes.cdll.LoadLibrary(xss_name)
        self.x11.XOpenDisplay.restype = ctypes.c_void_p
        self.x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self.x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        self.x11.XDefaultRootWindow.restype = ctypes.c_ulong
        self.xss.XScreenSaverQueryInfo.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(_Info)
        ]
        self.xss.XScreenSaverQueryInfo.restype = ctypes.c_int
        display = self.x11.XOpenDisplay(None)
        if not display:
            LOGGER.warning("cannot open the X display; idle time is unknown")
            return
        self.display = display
        self.root = self.x11.XDefaultRootWindow(display)
        self.info = _Info()

    @property
    def available(self) -> bool:
        return self.display is not None

    def seconds(self) -> int | None:
        idle = self.milliseconds()
        return None if idle is None else idle // 1000

    def milliseconds(self) -> int | None:
        if self.display is None:
            return None
        if not self.xss.XScreenSaverQueryInfo(self.display, self.root, ctypes.byref(self.info)):
            return None
        return int(self.info.idle)


DPMS_MODE_OFF = 3


def screens_off() -> bool:
    """Turn the screens off now (DPMS), as `xset dpms force off` does."""
    x11_name, xext_name = ctypes.util.find_library("X11"), ctypes.util.find_library("Xext")
    if x11_name and xext_name:
        x11 = ctypes.cdll.LoadLibrary(x11_name)
        xext = ctypes.cdll.LoadLibrary(xext_name)
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XFlush.argtypes = [ctypes.c_void_p]
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        xext.DPMSCapable.argtypes = [ctypes.c_void_p]
        xext.DPMSCapable.restype = ctypes.c_int
        xext.DPMSEnable.argtypes = [ctypes.c_void_p]
        xext.DPMSForceLevel.argtypes = [ctypes.c_void_p, ctypes.c_ushort]
        xext.DPMSForceLevel.restype = ctypes.c_int
        display = x11.XOpenDisplay(None)
        if display:
            try:
                if xext.DPMSCapable(display):
                    xext.DPMSEnable(display)
                    done = bool(xext.DPMSForceLevel(display, DPMS_MODE_OFF))
                    x11.XFlush(display)
                    if done:
                        return True
            finally:
                x11.XCloseDisplay(display)
    if shutil.which("xset"):
        result = subprocess.run(["xset", "dpms", "force", "off"], check=False, timeout=5)
        return result.returncode == 0
    LOGGER.warning("cannot turn the screens off (no DPMS, no xset)")
    return False
