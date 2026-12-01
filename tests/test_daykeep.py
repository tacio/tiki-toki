from __future__ import annotations

import os
import random
import shutil
import subprocess
from pathlib import Path

import pytest

from tikitoki.daykeep import DEFAULT_EPOCH, DaykeepError, Profile, parse_iso

from .conftest import EPOCH


def test_documented_durations() -> None:
    profile = Profile()
    assert profile.duration(90 * 60) == ".0625"
    assert profile.duration(60) == ".0007"
    assert profile.duration(15 * 60) == ".0104"
    assert profile.duration(3600) == ".0417"
    assert profile.duration(3 * 3600) == ".1250"
    assert profile.duration(8 * 3600) == ".3333"
    assert profile.duration(18 * 60) == ".0125"
    assert profile.duration(86400) == "1.0000"
    assert profile.duration(0) == ".0000"
    assert profile.duration(-5400) == "-.0625"


def test_hours_and_minutes_round_half_up() -> None:
    assert Profile.hm(12 * 3600 + 46 * 60) == "12h 46m"
    assert Profile.hm(43 * 60) == "0h 43m"
    assert Profile.hm(36 * 3600) == "36h 0m"
    assert Profile.hm(89) == "0h 1m"
    assert Profile.hm(90) == "0h 2m"


def test_stamps_pad_and_roll_over() -> None:
    profile = Profile()
    start = profile.boundary(100)
    assert profile.stamp(start) == "00100.0000"
    assert profile.stamp(start + 86395) == "00100.9999"
    assert profile.stamp(start + 86396) == "00101.0000"
    assert profile.stamp(DEFAULT_EPOCH - 10800) == "-0001.8750"
    assert profile.fraction(start + 43200) == ".5000"


def test_your_epoch_carries_its_offset(profile: Profile) -> None:
    # 2026-11-30 03:00 -0300 starts day 14370, whatever the machine's zone.
    assert profile.day(parse_iso("2026-11-30 06:00 +0000", default_utc=True)) == 14370
    assert profile.day(parse_iso("2026-11-30 05:59:59 +0000", default_utc=True)) == 14369
    assert profile.stamp(parse_iso("2026-11-30 18:56:07 +0000", default_utc=True)) == (
        "14370.5390"
    )


def test_epoch_without_offset_is_utc() -> None:
    assert parse_iso("2000-01-01 03:00", default_utc=True) == DEFAULT_EPOCH + 3 * 3600
    assert parse_iso("2000-01-01 03:00 -0300", default_utc=True) == DEFAULT_EPOCH + 6 * 3600
    with pytest.raises(DaykeepError):
        parse_iso("2000-02-30", default_utc=True)


def test_parse_references(profile: Profile) -> None:
    now = profile.boundary(14370) + 50000
    assert profile.parse("14370.25", now) == profile.boundary(14370) + 21600
    assert profile.parse(".5", now) == profile.boundary(14370) + 43200
    assert profile.parse("69.5", now) == profile.boundary(14369) + 43200
    assert profile.parse("71.5", now) == profile.boundary(14271) + 43200
    assert profile.parse("+71.5", now) == profile.boundary(14371) + 43200
    assert profile.parse("-.0104", now) == now - 899
    # A clock time is the most recent one not after now (local -03:00).
    assert profile.parse("10:00", now) == parse_iso("2026-11-30 10:00 -0300", default_utc=True)
    assert profile.parse("23:00", now) == parse_iso("2026-11-29 23:00 -0300", default_utc=True)
    for bad in ("", "abc", "1.2.3", "25:00", ".1234567890"):
        with pytest.raises(DaykeepError):
            profile.parse(bad, now)


def test_parse_days_and_durations(profile: Profile) -> None:
    now = profile.boundary(14370) + 100
    assert profile.parse_day(None, now) == 14370
    assert profile.parse_day("-1", now) == 14369
    assert profile.parse_day("70", now) == 14370
    assert profile.parse_day("71", now) == 14271
    assert profile.parse_day("+71", now) == 14371
    assert profile.parse_day("14000", now) == 14000
    assert profile.parse_duration(".0035") == 302
    assert profile.parse_duration("1.5") == 129600
    with pytest.raises(DaykeepError):
        profile.parse_day("70.5", now)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_settings_resolve_like_daykeep(tmp_path: Path) -> None:
    home = tmp_path / "home"
    env = {"HOME": str(home)}
    assert Profile.load(env) == Profile()
    _write(home / ".config/daykeep/config", "# mine\nepoch = 1987-07-28 03:00 -0300\n")
    assert Profile.load(env) == Profile(EPOCH, 86400)
    _write(tmp_path / "xdg/daykeep/config", "day_length = 90000\n")
    assert Profile.load({**env, "XDG_CONFIG_HOME": str(tmp_path / "xdg")}) == Profile(
        DEFAULT_EPOCH, 90000
    )
    # A relative XDG_CONFIG_HOME is ignored, as daykeep ignores it.
    assert Profile.load({**env, "XDG_CONFIG_HOME": "xdg"}) == Profile(EPOCH, 86400)
    # Each setting independently: environment, then file, then default.
    assert Profile.load({**env, "DAYKEEP_DAY_LENGTH": "3"}) == Profile(EPOCH, 3)
    assert Profile.load({**env, "DAYKEEP_EPOCH": ""}) == Profile(EPOCH, 86400)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("epoch 2000-01-01\n", ":1: expected 'key = value'"),
        ("\nzone = UTC\n", ":2: unknown setting 'zone'"),
        ("day_length = 0\n", ":1: day length must be"),
        ("day_length = 1e3\n", ":1: day length must be"),
        ("epoch = yesterday\n", ":1: invalid date"),
    ],
)
def test_config_errors_name_the_line(tmp_path: Path, content: str, message: str) -> None:
    _write(tmp_path / ".config/daykeep/config", content)
    with pytest.raises(DaykeepError, match=message):
        Profile.load({"HOME": str(tmp_path)})


# -- the installed daykeep as an oracle ---------------------------------------------------

DAYKEEP = shutil.which("daykeep")
oracle = pytest.mark.skipif(DAYKEEP is None, reason="daykeep is not installed")
LENGTHS = [86400, 90000, 10001, 10000, 9999, 43200, 3]


def _daykeep(args: list[str], **env: str) -> list[str]:
    assert DAYKEEP is not None
    clean = {key: value for key, value in os.environ.items() if not key.startswith("DAYKEEP")}
    result = subprocess.run(
        [DAYKEEP, *args],
        env={**clean, "XDG_CONFIG_HOME": "/nonexistent", "TZ": "<-03>3", **env},
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.split("\n")[:-1]


@oracle
@pytest.mark.parametrize("length", LENGTHS)
def test_stamps_match_daykeep(length: int) -> None:
    rng = random.Random(length)
    profile = Profile(EPOCH, length)
    moments = [EPOCH + rng.randrange(0, 40 * 365 * 86400) for _ in range(300)]
    moments += [profile.boundary(14370) + offset for offset in (-1, 0, 1)]
    dates = [f"{_utc(t)} +0000" for t in moments]
    theirs = _daykeep(
        ["-u", "-c", *dates],
        DAYKEEP_EPOCH="1987-07-28 03:00 -0300",
        DAYKEEP_DAY_LENGTH=str(length),
    )
    assert theirs == [profile.stamp(t) for t in moments]


@oracle
@pytest.mark.parametrize("length", [86400, 90000, 3])
def test_durations_match_daykeep(length: int) -> None:
    rng = random.Random(-length)
    profile = Profile(0, length)
    for seconds in [0, 1, 4, 5, 60, 899, 5400, 86395, 86396, 86400, 200000] + [
        rng.randrange(0, 3 * 86400) for _ in range(40)
    ]:
        env = {
            "DAYKEEP_EPOCH": "1970-01-01 00:00 +0000",
            "DAYKEEP_DAY_LENGTH": str(length),
            "DAYKEEP_NOW": f"@{seconds}",
        }
        assert _daykeep(["-s", "00000.0000 -"], **env) == [profile.duration(seconds)]
        assert _daykeep(["-s", "--hm", "00000.0000 -"], **env) == [profile.hm(seconds)]


def _utc(t: int) -> str:
    from datetime import UTC, datetime

    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%d %H:%M:%S")
