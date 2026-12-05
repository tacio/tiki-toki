"""The palette's catalogue: one path per action, and every `tt` command reachable."""

from __future__ import annotations

import argparse
from collections import Counter

from tikitoki import actions
from tikitoki.cli import parser
from tikitoki.menu import Menu


def _commands() -> set[str]:
    """Every `tt` command, with plan's actions as `plan add` and so on."""
    found: set[str] = set()
    top = parser()
    for action in top._actions:
        if not isinstance(action, argparse._SubParsersAction):
            continue
        for name, sub in action.choices.items():
            found.add(name)
            for inner in sub._actions:
                if isinstance(inner, argparse._SubParsersAction):
                    found.update(f"{name} {child}" for child in inner.choices)
    return found


def test_every_command_has_exactly_one_path() -> None:
    mirrored = Counter(command for action in actions.ACTIONS for command in action.mirrors)
    commands = _commands()
    assert {c: n for c, n in mirrored.items() if n > 1} == {}
    missing = commands - set(mirrored) - set(actions.EXCLUDED)
    assert missing == set()
    stale = (set(mirrored) | set(actions.EXCLUDED)) - commands
    assert stale == set()
    assert all(actions.EXCLUDED.values())
    assert not set(mirrored) & set(actions.EXCLUDED)


def test_keys_are_unique_per_screen_and_home_is_small() -> None:
    for screen in actions.SCREENS:
        keys = [action.key for action in actions.on(screen)]
        assert len(keys) == len(set(keys)), screen
        assert not {"escape", "tab", "up", "down"} & set(keys)
    assert [a.key for a in actions.on("home")] == ["n", "i", "a", "p", "m"]
    assert {a.screen for a in actions.ACTIONS} == set(actions.SCREENS)


def test_every_action_does_something() -> None:
    for action in actions.ACTIONS:
        assert callable(getattr(Menu, "do_" + action.id.replace("-", "_"))), action.id
