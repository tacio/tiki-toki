from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from tikitoki import ops
from tikitoki.cli import main

from .conftest import EPOCH

DAY = 14370
Run = Callable[..., tuple[int, str, str]]


@pytest.fixture
def tt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> Run:
    """Run `tt` at a pinned moment, against a temporary record and your profile."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("TIKITOKI_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("DAYKEEP_EPOCH", "1987-07-28 03:00 -0300")
    monkeypatch.delenv("DAYKEEP_DAY_LENGTH", raising=False)
    start = EPOCH + DAY * 86400

    def run(*argv: str, at: float = 0.0) -> tuple[int, str, str]:
        monkeypatch.setenv("TIKITOKI_NOW", f"@{start + round(at * 86400)}")
        code = main(list(argv))
        out, err = capsys.readouterr()
        return code, out, err

    return run


def test_a_day_from_the_terminal(tt: Run) -> None:
    code, _, err = tt("status")
    assert code == 1 and "has not started" in err

    assert tt("now", at=0.3)[1].startswith("since 14370.3000  .0000")
    code, out, _ = tt("now", "write", "report", "~.02", at=0.4)
    assert code == 0 and "write report  [intended, box .0200, .0200 left]" in out
    code, out, _ = tt("cut", ".45", "browsing", at=0.52)
    assert code == 0 and "cut at 14370.4500 (label)" in out
    assert tt("label", "-1", "writing", at=0.53)[0] == 0
    assert "since 14370.4500  .0800  browsing" in tt(at=0.53)[1]

    code, out, _ = tt("day", "--no-apps", at=0.6)
    assert code == 0
    assert "writing ← meant write report" in out
    assert "here .3000 · interrupted .0000 (0 times) · away .0000" in out
    assert "intended .0500 · labelled after .1500 · unaccounted .1000" in out

    assert tt("undo", at=0.6)[0] == 0
    after = tt("day", "--no-apps", at=0.6)[1]
    assert "  .4000    .0500/.0200          write report\n" in after and "writing" not in after


def test_slice_reference_or_label(tt: Run) -> None:
    tt("now", "a", at=0.1)
    tt("now", "b", at=0.2)
    tt("label", "2024 planning", at=0.25)  # one quoted word: all label
    assert "2024 planning" in tt("status", at=0.25)[1]
    tt("label", "-1", "A", at=0.25)
    tt("label", ".15", "still A", at=0.25)
    assert "still A ← meant a" in tt("day", at=0.25)[1]


def test_move_merge_and_errors(tt: Run) -> None:
    tt("now", "a", at=0.1)
    tt("now", "b", at=0.2)
    assert tt("move", "0", ".25", at=0.3)[0] == 0
    assert "since 14370.2500" in tt(at=0.3)[1]
    code, _, err = tt("move", "0", ".05", at=0.3)
    assert code == 1 and "past the cut before" in err
    code, _, err = tt("move", "0", ".31", at=0.3)
    assert code == 1 and "has not happened" in err
    code, _, err = tt("cut", "nonsense", at=0.3)
    assert code == 1 and "invalid stamp" in err
    assert tt("merge", "0", at=0.3)[0] == 0
    assert "since 14370.1000" in tt(at=0.3)[1]


def test_export_import_round_trip(tt: Run, tmp_path: Path) -> None:
    tt("now", "a", at=0.1)
    tt("now", "b", at=0.2)
    target = tmp_path / "out" / "record.jsonl"
    assert tt("export", "-o", str(target), at=0.3)[0] == 0
    lines = target.read_text().splitlines()
    assert json.loads(lines[0])["tiki_toki"] == 3
    code, out, _ = tt("import", "--dry-run", str(target), at=0.3)
    assert "would import: 0 added, 0 updated, 2 unchanged" in out
    code, out, _ = tt("export", "--format", "daykeep", "--name", "a", at=0.3)
    assert out == "14370.1000 - 14370.2000\n"
    code, _, err = tt("export", "--label", "a", at=0.3)
    assert code == 2 and "filters apply to --format daykeep" in err


def test_broken_daykeep_config_is_a_usage_error(
    tt: Run, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DAYKEEP_EPOCH")
    config = tmp_path / "config" / "daykeep" / "config"
    config.parent.mkdir(parents=True)
    config.write_text("epoch = sometime\n")
    code, _, err = tt("status")
    assert code == 2 and "config:1: invalid date" in err


def test_config_prints_defaults(tt: Run) -> None:
    code, out, _ = tt("config")
    assert code == 0 and "grace = .005" in out and "timebox = none" in out
    assert "untitled_apps = Brave-browser" in out


def test_interrupt_from_the_terminal(tt: Run) -> None:
    tt("now", "write", "report", at=0.4)
    code, out, _ = tt("interrupt", at=0.5)
    assert code == 0 and out.startswith("interrupted at 14370.5000")
    assert "[interrupted]" in tt("status", at=0.505)[1]
    code, out, _ = tt("interrupt", at=0.51)
    assert out.startswith("back to write report at 14370.5100, after an interruption of .0100")
    day = tt("day", at=0.6)[1]
    assert "intr" in day and "interrupted .0100 (1 time)" in day
    ranges = tt("export", "--format", "daykeep", "--presence", "interrupted", at=0.6)[1]
    assert ranges.strip() == "14370.5000 - 14370.5100"


def test_back_to_a_labelled_slice(tt: Run) -> None:
    tt("now", at=0.4)
    tt("label", "linkedin", at=0.45)
    tt("interrupt", at=0.5)
    code, out, _ = tt("interrupt", at=0.51)
    assert code == 0 and out.startswith("back to linkedin at 14370.5100")
    assert "since 14370.5100  .0000  linkedin" in tt(at=0.51)[1]


def test_timeboxes_and_plans_from_the_terminal(tt: Run) -> None:
    code, out, _ = tt("plan", at=0.1)
    assert code == 0 and "no plans" in out
    tt("plan", "add", "write", "report", "~.04", at=0.1)
    tt("plan", "add", "email", at=0.1)
    code, out, _ = tt("plan", "add", "review", at=0.1)
    assert out.splitlines() == ["  1  write report ~.0400", "  2  email", "  3  review"]
    assert "box .0400, .0400 left" in tt("now", "write", "report", at=0.2)[1]
    assert "   ← now" in tt("plan", at=0.2)[1]
    assert tt("box", at=0.21)[1].strip() == "timebox .0400, .0300 left"
    assert tt("box", "+.01", at=0.21)[1].strip() == "timebox .0500, .0400 left"
    assert tt("box", at=0.26)[1].strip() == "timebox .0500, over by .0100"
    assert tt("box", "none", at=0.26)[1].strip() == "no timebox"
    out = tt("plan", "mv", "3", "1", at=0.3)[1]
    assert out.splitlines()[0] == "  1  review"
    out = tt("plan", "done", "2", at=0.3)[1]
    assert out.splitlines() == ["  1  review", "  2  email", "  ✓  write report ~.0400"]
    assert "✓" not in tt("plan", at=1.3)[1]  # done ones fade when the day turns over
    code, _, err = tt("plan", "rm", "7", at=1.3)
    assert code == 1 and "no open plan 7" in err
    code, _, err = tt("now", "x", "~+.01", at=1.3)
    assert code == 2 and "tt box +LEN" in err


def test_undo_dry_run_changes_nothing(tt: Run) -> None:
    tt("now", "a", at=0.1)
    tt("now", "b", at=0.2)
    code, out, _ = tt("undo", "--dry-run", at=0.3)
    assert code == 0 and out.startswith("would undo:") and "remove the cut at 14370.2000 (b)" in out
    assert "  b  " in tt(at=0.3)[1]
    tt("label", "c", at=0.3)
    out = tt("undo", "--dry-run", at=0.3)[1]
    assert "label back to none (now c)" in out


def test_ignore_keeps_your_config_and_reaches_the_service(
    tt: Run, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    monkeypatch.setattr("tikitoki.control.Client.call",
                        lambda self, command, *a, **k: calls.append(command))
    config = tmp_path / "config" / "tiki-toki" / "config"
    config.parent.mkdir(parents=True)
    config.write_text("# mine\ntimebox = .04\nignored_apps = MintMenu.py\n")
    assert tt("ignore", "CopyQ")[1] == "ignoring CopyQ: its windows are no evidence of anything\n"
    assert config.read_text() == "# mine\ntimebox = .04\nignored_apps = MintMenu.py, CopyQ\n"
    assert calls == ["reload-ignored"]
    assert "already ignored" in tt("ignore", "copyq")[1]
    assert tt("ignore")[1] == "ignored: MintMenu.py, CopyQ\n"
    tt("ignore", "--remove", "mintmenu.py")
    tt("ignore", "-r", "CopyQ")
    assert config.read_text().endswith("ignored_apps = none\n")
    assert tt("ignore", "a, b")[0] == 2

    config.write_text("timebox = .04\n")  # unset: the defaults, then one more
    tt("ignore", "CopyQ")
    assert "Blueman-manager" in config.read_text() and config.read_text().startswith("timebox")


def test_config_edit_creates_it_once(
    tt: Run, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[list[str]] = []

    def fake_run(command: list[str], check: bool = False) -> None:
        opened.append(command)

    monkeypatch.setattr("tikitoki.cli.subprocess.run", fake_run)
    monkeypatch.setenv("EDITOR", "pluma --new-window")
    config = tmp_path / "config" / "tiki-toki" / "config"
    code, out, _ = tt("config", "--edit")
    assert code == 0 and config.exists() and "tt restart" in out
    assert opened == [["pluma", "--new-window", str(config)]]
    config.write_text("timebox = .04\n")
    tt("config", "--edit")
    assert config.read_text() == "timebox = .04\n"


def test_away_locks_then_turns_the_screens_off(
    tt: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[object] = []

    class Done:
        returncode = 0
        stderr = ""

    def fake_run(command: list[str], **_: object) -> Done:
        calls.append(command)
        return Done()

    monkeypatch.setattr("tikitoki.ops.subprocess.run", fake_run)
    monkeypatch.setattr("tikitoki.ops.shutil.which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr("tikitoki.cli.time.sleep", lambda _s: calls.append("wait"))
    monkeypatch.setattr("tikitoki.cli.screens_off", lambda: calls.append("off") or True)
    code, out, _ = tt("away")
    assert code == 0 and "locked" in out
    assert calls == [["mate-screensaver-command", "--lock"], "wait", "off"]

    Done.returncode, Done.stderr = 1, "no session"
    calls.clear()
    code, _, err = tt("away")
    assert code == 2 and "could not lock the session" in err and "off" not in calls
    assert calls == [list(command) for command in ops.LOCKERS]  # each locker tried in turn

    monkeypatch.setattr("tikitoki.ops.shutil.which",
                        lambda name: None if name == "mate-screensaver-command" else name)
    Done.returncode = 0
    calls.clear()
    assert tt("away")[0] == 0 and calls[0] == ["xdg-screensaver", "lock"]
