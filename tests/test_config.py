from __future__ import annotations

from pathlib import Path

from tikitoki.config import Settings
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


def test_window_titles_no_keeps_no_title(profile: Profile, tmp_path: Path) -> None:
    off = _settings(profile, tmp_path, "window_titles = no\nuntitled_apps = none\n")
    assert not off.keeps_title("Gedit", "gedit")
