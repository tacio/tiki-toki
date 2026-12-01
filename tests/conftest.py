from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from tikitoki.config import Settings
from tikitoki.daykeep import Profile, parse_iso
from tikitoki.store import Store
from tikitoki.stream import Stream

# Your profile: day 0 began 1987-07-28 03:00 -0300; days turn over at 03:00 -0300.
EPOCH = parse_iso("1987-07-28 03:00 -0300", default_utc=True)
DAY = 86400


@pytest.fixture(autouse=True)
def fixed_zone(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A fixed UTC-3 zone without daylight saving, as daykeep's own tests use."""
    monkeypatch.setenv("TZ", "<-03>3")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.fixture
def profile() -> Profile:
    return Profile(EPOCH, DAY)


@pytest.fixture
def settings(profile: Profile) -> Settings:
    return Settings.load(profile, None)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    opened = Store(tmp_path / "data" / "tiki-toki.sqlite3")
    yield opened
    opened.close()


@pytest.fixture
def stream(store: Store, profile: Profile, settings: Settings) -> Stream:
    return Stream(store, profile, settings)


@pytest.fixture
def day_start(profile: Profile) -> int:
    """03:00 -0300 on day 14370 (2026-11-30)."""
    return profile.boundary(14370)
