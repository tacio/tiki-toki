from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from tikitoki.exchange import ExchangeError, export_daykeep, export_jsonl, import_jsonl
from tikitoki.store import Mark, Store
from tikitoki.stream import Stream

from .conftest import EPOCH


def populate(stream: Stream, day_start: int) -> int:
    stream.ensure_genesis(day_start - 5000)
    stream.now("write report", day_start + 1000)
    stream.cut(day_start + 3000, "browsing", day_start + 9000)
    stream.presence(day_start + 9000, "away", "idle", day_start + 9100)
    stream.label(stream.current(), "lunch")
    stream.now("review", day_start + 12000)
    stream.now("oops", day_start + 13000)
    stream.merge(stream.current())  # leaves a tombstone
    store = stream.store
    first = store.open_span(day_start + 1000, "code", "report.md")
    store.extend_span(first, day_start + 3000)
    second = store.open_span(day_start + 3000, "firefox", "Reddit — 🦊")
    store.extend_span(second, day_start + 9000)
    return day_start + 15000


def exported(store: Store, stream: Stream, evidence: bool = True) -> list[str]:
    out = io.StringIO()
    export_jsonl(store, stream.profile, out, evidence=evidence)
    return out.getvalue().splitlines()


def test_jsonl_round_trip_is_lossless(stream: Stream, tmp_path: Path, day_start: int) -> None:
    populate(stream, day_start)
    lines = exported(stream.store, stream)
    header = json.loads(lines[0])
    assert header["tiki_toki"] == 3
    assert header["daykeep"] == {"epoch": "1987-07-28T06:00:00Z", "day_length": 86400}
    assert any(json.loads(line).get("deleted") for line in lines[1:])

    copy = Store(tmp_path / "copy.sqlite3")
    result = import_jsonl(copy, lines)
    assert (result.added, result.windows, result.conflicts) == (6, 2, 0)
    assert exported(copy, stream)[1:] == lines[1:]
    again = import_jsonl(copy, lines)
    assert (again.added, again.updated, again.unchanged, again.windows) == (0, 0, 6, 0)
    copy.close()


def test_most_recent_edit_wins(stream: Stream, tmp_path: Path, day_start: int) -> None:
    populate(stream, day_start)
    copy = Store(tmp_path / "copy.sqlite3")
    import_jsonl(copy, exported(stream.store, stream))
    target = stream.containing(day_start + 2000, day_start + 15000)
    with copy.change("you"):
        copy.update_mark(target.mark.id, label="writing, really")
    result = import_jsonl(stream.store, exported(copy, stream))
    assert result.updated == 1
    assert stream.containing(day_start + 2000, day_start + 15000).label == "writing, really"
    # The older version coming back does not undo the newer one.
    stale = import_jsonl(copy, exported(stream.store, stream))
    assert stale.updated == 0
    copy.close()


def test_conflicting_marks_and_dry_run(stream: Stream, tmp_path: Path, day_start: int) -> None:
    populate(stream, day_start)
    other = Store(tmp_path / "other.sqlite3")
    with other.change("you"):
        other.insert_mark(Mark.new(day_start + 1000, "here", "you", intent="something else"))
    result = import_jsonl(stream.store, exported(other, stream), dry_run=True)
    assert result.conflicts == 1
    before = exported(stream.store, stream)
    preview = import_jsonl(other, before, dry_run=True)
    assert preview.added > 0
    assert len(other.all_marks()) == 1  # nothing was written
    other.close()


def test_rejects_what_is_not_an_export(store: Store) -> None:
    with pytest.raises(ExchangeError, match="not a tiki-toki export"):
        import_jsonl(store, ['{"hello": 1}'])
    with pytest.raises(ExchangeError, match=":2: not JSON"):
        import_jsonl(store, ['{"tiki_toki": 1}', "{"])
    with pytest.raises(ExchangeError, match="unknown record kind"):
        import_jsonl(store, ['{"tiki_toki": 1}', '{"kind": "sheet"}'])


def test_daykeep_ranges_split_at_your_boundary(stream: Stream, day_start: int) -> None:
    now = populate(stream, day_start)
    out = io.StringIO()
    count = export_daykeep(stream, out, day_start - 5000, now, now)
    lines = out.getvalue().splitlines()
    assert count == len(lines)
    assert lines[0] == f"{stream.profile.stamp(day_start - 5000)} - 14370.0000"
    assert lines[1] == "14370.0000 - 14370.0116"
    only = io.StringIO()
    export_daykeep(stream, only, day_start - 5000, now, now, lambda p: p.slice.name == "lunch")
    assert only.getvalue() == "14370.1042 - 14370.1389\n"


@pytest.mark.skipif(shutil.which("daykeep") is None, reason="daykeep is not installed")
def test_daykeep_sums_our_export(stream: Stream, day_start: int) -> None:
    now = populate(stream, day_start)
    out = io.StringIO()
    export_daykeep(stream, out, day_start - 5000, now, now, lambda p: p.slice.presence == "here")
    env = {key: value for key, value in os.environ.items() if not key.startswith("DAYKEEP")}
    total = subprocess.run(
        ["daykeep", "-s", "-f", "-"],
        input=out.getvalue(),
        env={**env, "DAYKEEP_EPOCH": "1987-07-28 03:00 -0300", "XDG_CONFIG_HOME": "/nonexistent"},
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    here = sum(
        piece.length for piece in stream.pieces(day_start - 5000, now, now)
        if piece.slice.presence == "here"
    )
    # Each line's stamps are rounded to a step (8.64 s), so allow a step per line.
    lines = out.getvalue().count("\n")
    assert abs(float(total) - float(stream.profile.duration(here))) <= 0.0001 * lines
    assert stream.profile.epoch == EPOCH


def test_plans_and_checks_travel_with_the_record(
    stream: Stream, tmp_path: Path, day_start: int
) -> None:
    populate(stream, day_start)
    store = stream.store
    plan = store.add_plan("write report", 1500)
    store.add_plan("email", None)
    store.update_plan(plan.id, done_at=day_start + 2000)
    store.add_check(day_start + 1500, "m", "write report", "firefox", "no")
    store.add_check(day_start + 1600, "m", "email", "Mate-terminal", "yes", window=77)
    span = store.open_span(day_start + 1600, "Mate-terminal", "~", window=77)
    store.extend_span(span, day_start + 1700)
    lines = exported(store, stream)
    assert any('"window": 77' in line and '"kind": "check"' in line for line in lines)
    assert any('"window": 77' in line and '"kind": "window"' in line for line in lines)
    assert {json.loads(line).get("kind") for line in lines[1:]} == {
        "mark", "plan", "check", "window"
    }

    copy = Store(tmp_path / "copy.sqlite3")
    result = import_jsonl(copy, lines)
    assert (result.plans, result.checks) == (2, 2)
    assert exported(copy, stream)[1:] == lines[1:]
    again = import_jsonl(copy, lines)
    assert (again.plans, again.checks) == (0, 0)
    # A plan changed on the other copy comes back; the stale one does not undo it.
    copy.update_plan(plan.id, text="write the report")
    assert import_jsonl(store, exported(copy, stream)).plans == 1
    assert [p.text for p in store.plans(done_since=0)][0] == "write the report"
    assert import_jsonl(copy, exported(store, stream)).plans == 0
    copy.close()


def test_reads_version_1_exports(store: Store) -> None:
    mark = (
        '{"kind": "mark", "id": "m1", "at": "2026-11-30T06:00:00Z", "presence": "here",'
        ' "source": "you", "intent": "write report"}'
    )
    result = import_jsonl(store, ['{"tiki_toki": 1}', mark])
    assert result.added == 1
    imported = store.get_mark("m1")
    assert imported is not None and imported.planned is None
