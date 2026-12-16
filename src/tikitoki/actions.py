"""Every action in the palette, where it lives and its key. Free of GTK.

One path per action: each has exactly one screen and one key, and each `tt`
command is reached by exactly one action (`mirrors`), checked by the tests. The
palette, the panel's hint and the tray take their keys and labels from here.

    Home  N Now · I Interrupt · A Away · P Plan · M More
    Plan  A Add · Enter start now · Space done · Del remove · Alt+↑↓ move
    More  D Day · U Undo · E Export · I Import · F Forget · C Config · R Restart
          K Doctor · P Panel · Q Asking · X Ignore
    Day   L Label · B Timebox · S Split · J Join · V Move · E Evidence · ←→ day · H h:m
"""

from __future__ import annotations

from dataclasses import dataclass

# Right Win on a full keyboard; Ctrl+Alt+Z on a laptop, which has no right Win key.
HOTKEY_LABEL = "Right Win or Ctrl+Alt+Z"


@dataclass(frozen=True)
class Action:
    id: str
    screen: str
    key: str  # as the palette names keys: "n", "return", "space", "delete", "alt+up"
    label: str
    mirrors: tuple[str, ...] = ()  # the `tt` commands it does: "now", "plan add"
    service: bool = False  # needs the running service


ACTIONS: tuple[Action, ...] = (
    Action("now", "home", "n", "Now… (what you are doing)", ("now",)),
    Action("interrupt", "home", "i", "Interrupted", ("interrupt",)),
    Action("away", "home", "a", "Away (lock, screens off)", ("away",)),
    Action("plan", "home", "p", "Plan", ("plan",)),
    Action("more", "home", "m", "More"),
    Action("plan-add", "plan", "a", "Add…", ("plan add",)),
    Action("plan-start", "plan", "return", "Start now"),
    Action("plan-done", "plan", "space", "Done / not done", ("plan done",)),
    Action("plan-remove", "plan", "delete", "Remove", ("plan rm",)),
    Action("plan-up", "plan", "alt+up", "Move up", ("plan mv",)),
    Action("plan-down", "plan", "alt+down", "Move down"),
    Action("day", "more", "d", "Day (label, timebox, split, join, move)", ("day",)),
    Action("undo", "more", "u", "Undo… (your last change to the slices)", ("undo",)),
    Action("export", "more", "e", "Export…", ("export",)),
    Action("import", "more", "i", "Import…", ("import",)),
    Action("forget", "more", "f", "Forget window evidence…", ("forget",)),
    Action("config", "more", "c", "Edit config (then Restart service)", ("config",)),
    Action("restart", "more", "r", "Restart service", ("restart",)),
    Action("doctor", "more", "k", "Doctor", ("doctor",)),
    Action("panel", "more", "p", "Fold plan panel", ("panel",), service=True),
    Action("asking", "more", "q", "Pause asking", service=True),
    Action("ignore", "more", "x", "Ignore the window you were on…", ("ignore",), service=True),
    Action("label", "day", "l", "Label…", ("label",)),
    Action("box", "day", "b", "Timebox…", ("box",)),
    Action("split", "day", "s", "Split at…", ("cut",)),
    Action("join", "day", "j", "Join with previous", ("merge",)),
    Action("move", "day", "v", "Move start…", ("move",)),
    Action("evidence", "day", "e", "Evidence", ("evidence",)),
    Action("day-back", "day", "left", "Day before"),
    Action("day-next", "day", "right", "Day after"),
    Action("day-hm", "day", "h", "Hours and minutes"),
)

# `tt` commands with no action, and why.
EXCLUDED = {
    "status": "shown at the top of every screen",
    "prompt": "opens the palette itself",
    "daemon": "is the service the palette runs in",
}

SCREENS = ("home", "plan", "more", "day")


def on(screen: str) -> list[Action]:
    return [action for action in ACTIONS if action.screen == screen]


def get(action_id: str) -> Action:
    for action in ACTIONS:
        if action.id == action_id:
            return action
    raise KeyError(action_id)


KEY_NAMES = {
    "return": "Enter", "space": "Space", "delete": "Del", "escape": "Esc", "tab": "Tab",
    "alt+up": "Alt+↑", "alt+down": "Alt+↓", "left": "←", "right": "→",
}


def shown_key(key: str) -> str:
    return KEY_NAMES.get(key, key.upper())
