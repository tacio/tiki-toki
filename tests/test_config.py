from __future__ import annotations

from pathlib import Path

import pytest

from tikitoki.config import ConfigError, Settings
from tikitoki.daykeep import Profile


def _settings(profile: Profile, tmp_path: Path, text: str) -> Settings:
    path = tmp_path / "config"
    path.write_text(text)
    return Settings.load(profile, path)


def test_browsers_never_keep_titles_by_default(settings: Settings) -> None:
    assert not settings.keeps_title("Brave-browser", "brave-browser")
    assert not settings.keeps_title(None, "firefox")
    assert settings.keeps_title("com.mitchellh.ghostty", "ghostty")


def test_untitled_apps_is_configurable(profile: Profile, tmp_path: Path) -> None:
    mine = _settings(profile, tmp_path, "untitled_apps = Obsidian, discord\n")
    assert not mine.keeps_title("obsidian", None)
    assert mine.keeps_title("Brave-browser", "brave-browser")
    everyone = _settings(profile, tmp_path, "untitled_apps = none\n")
    assert everyone.keeps_title("Brave-browser", "brave-browser")


def test_desktop_controls_are_ignored_by_default(settings: Settings) -> None:
    assert settings.ignores("MintMenu.py", "mintmenu.py")
    assert settings.ignores(None, "mate-volume-control-status-icon")
    assert settings.ignores("Blueman-manager", "blueman-manager")
    assert not settings.ignores("com.mitchellh.ghostty", "ghostty")


def test_ignored_apps_is_configurable(profile: Profile, tmp_path: Path) -> None:
    mine = _settings(profile, tmp_path, "ignored_apps = CopyQ\n")
    assert mine.ignores("copyq", None) and not mine.ignores("MintMenu.py")
    nothing = _settings(profile, tmp_path, "ignored_apps = none\n")
    assert not nothing.ignores("MintMenu.py", "mintmenu.py")


def test_window_titles_no_keeps_no_title(profile: Profile, tmp_path: Path) -> None:
    off = _settings(profile, tmp_path, "window_titles = no\nuntitled_apps = none\n")
    assert not off.keeps_title("Gedit", "gedit")


def test_asking_and_timebox_settings(profile: Profile, tmp_path: Path) -> None:
    mine = _settings(
        profile, tmp_path,
        "timebox = none\nlearn_after = 0\ntrusted_apps = Mate-terminal\npanel_side = LEFT\n",
    )
    assert (mine.timebox, mine.learn_after, mine.panel_side) == (None, 0, "left")
    assert (mine.box_warn, mine.sound) == (173, True)
    assert mine.back_after == 86  # .001 of the day
    quiet = _settings(profile, tmp_path, "box_warn = none\nsound = no\nback_after = none\n")
    assert (quiet.box_warn, quiet.sound, quiet.back_after) == (None, False, None)
    assert mine.trusts("mate-terminal") and not mine.trusts("Telegram")
    for text, error in (
        ("ask_blank_after = .0050\n", "shorter than grace"),
        ("learn_after = some\n", "whole number"),
        ("panel_side = top\n", "auto or left or right"),
    ):
        with pytest.raises(ConfigError, match=error):
            _settings(profile, tmp_path, text)
    # Not asking about blank slices, the delay does not matter.
    assert _settings(profile, tmp_path, "ask_blank = no\nask_blank_after = .01\n")


def test_retired_settings_still_load(profile: Profile, tmp_path: Path) -> None:
    old = _settings(profile, tmp_path, "nudge_after = .003\nnudges = yes\ngrace = .005\n")
    assert old.grace == 432
