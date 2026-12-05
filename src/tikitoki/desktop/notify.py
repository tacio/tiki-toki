"""Notifications: after a long absence, offer to label it or resume; when a
timebox is up, say so.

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


class Notifier:
    def __init__(self) -> None:
        self.notify: Any = None
        self.current: Any = None  # keep the notification alive for its actions
        try:
            gi.require_version("Notify", "0.7")
            from gi.repository import Notify

            if Notify.init("Tiki-Toki"):
                self.notify = Notify
        except (ImportError, ValueError):
            LOGGER.warning("libnotify unavailable; time-up notifications are off")

    def tell(
        self, title: str, body: str, actions: list[tuple[str, str, Callable[[], None]]]
    ) -> None:
        """Show one notification, replacing the previous one; `actions` are (id, text, do)."""
        if self.notify is None:
            return
        if self.current is not None:
            with contextlib.suppress(Exception):  # an already-closed notification is fine
                self.current.close()
        notification = self.notify.Notification.new(title, body, "alarm-symbolic")
        notification.set_timeout(TIMEOUT_MS)
        for action, text, callback in actions:
            notification.add_action(action, text, lambda *_, do=callback: do())
        notification.connect("closed", lambda *_: self._closed(notification))
        try:
            notification.show()
        except Exception as error:
            LOGGER.warning("could not show the notification: %s", error)
            return
        self.current = notification

    def _closed(self, notification: Any) -> None:
        if self.current is notification:
            self.current = None
