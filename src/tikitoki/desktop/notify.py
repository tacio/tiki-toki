"""The return nudge: after a long absence, offer to label it or resume.

It auto-dismisses and never asks twice; with dunst, click (or middle-click)
the notification for the default action, or open its context menu for the rest.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable
from typing import Any

import gi

LOGGER = logging.getLogger(__name__)
TIMEOUT_MS = 20_000


class Nudger:
    def __init__(self) -> None:
        self.notify: Any = None
        self.current: Any = None  # keep the notification alive for its actions
        try:
            gi.require_version("Notify", "0.7")
            from gi.repository import Notify

            if Notify.init("Tiki-Toki"):
                self.notify = Notify
        except (ImportError, ValueError):
            LOGGER.warning("libnotify unavailable; return nudges are off")

    def returned(
        self,
        title: str,
        body: str,
        label_it: Callable[[], None],
        resume: tuple[str, Callable[[], None]] | None,
    ) -> None:
        if self.notify is None:
            return
        if self.current is not None:
            with contextlib.suppress(Exception):  # an already-closed notification is fine
                self.current.close()
        notification = self.notify.Notification.new(title, body, "alarm-symbolic")
        notification.set_timeout(TIMEOUT_MS)
        notification.add_action("default", "Label it…", lambda *_: label_it())
        if resume is not None:
            text, callback = resume
            notification.add_action("resume", text, lambda *_: callback())
        notification.connect("closed", lambda *_: self._closed(notification))
        try:
            notification.show()
        except Exception as error:
            LOGGER.warning("could not show the nudge: %s", error)
            return
        self.current = notification

    def _closed(self, notification: Any) -> None:
        if self.current is notification:
            self.current = None
