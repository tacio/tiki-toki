"""Getting the record in and out: lossless JSONL, and daykeep `START - END` logs.

JSONL carries every mark (tombstones included) with the moment in UTC, so it
does not depend on any daykeep epoch; the stamp is there for human eyes. Import
merges by mark id, the most recent edit winning, so the same file can be
imported twice and two copies of the record can be merged. Plans merge the same
way by id; focus checks, like window spans, are observations added once.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

from . import clock
from .daykeep import Profile
from .store import CHECK_ANSWERS, PRESENCES, Check, Mark, Plan, Store, StoreError
from .stream import Piece, Stream

FORMAT_VERSION = 3  # 3: window ids on window spans and focus checks (juggles)
READABLE_VERSIONS = (1, 2, 3)
FAR_PAST = -(2**62)
FAR_FUTURE = 2**62


class ExchangeError(ValueError):
    pass


def iso(t: int) -> str:
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def from_iso(text: str) -> int:
    try:
        return int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp())
    except ValueError as error:
        raise ExchangeError(f"invalid time '{text}'") from error


def atomic_write(path: Path, content: str) -> None:
    """Write a whole file or nothing (temp file, fsync, rename; user-only)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=path.parent, delete=False
        ) as handle:
            temporary = handle.name
            os.fchmod(handle.fileno(), 0o600)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            Path(temporary).unlink(missing_ok=True)


# -- JSONL -------------------------------------------------------------------------


def _mark_line(mark: Mark, profile: Profile) -> dict[str, Any]:
    return {
        "kind": "mark",
        "id": mark.id,
        "at": iso(mark.at),
        "stamp": profile.stamp(mark.at),
        "presence": mark.presence,
        "source": mark.source,
        "intent": mark.intent,
        "label": mark.label,
        "note": mark.note,
        "created_at": mark.created_at,
        "updated_at": mark.updated_at,
        "deleted": mark.deleted,
        "planned": mark.planned,
    }


def _plan_line(plan: Plan) -> dict[str, Any]:
    return {
        "kind": "plan",
        "id": plan.id,
        "text": plan.text,
        "planned": plan.planned,
        "position": plan.position,
        "created_at": plan.created_at,
        "updated_at": plan.updated_at,
        "done_at": plan.done_at,
        "deleted": plan.deleted,
    }


def export_jsonl(
    store: Store,
    profile: Profile,
    out: TextIO,
    *,
    start: int | None = None,
    end: int | None = None,
    evidence: bool = False,
) -> int:
    """Write the header, then marks, plans and focus checks (and window spans).

    Returns the number of records. Plans are not tied to a moment, so every one
    is written whatever the range.
    """
    low = FAR_PAST if start is None else start
    high = FAR_FUTURE if end is None else end
    header = {
        "tiki_toki": FORMAT_VERSION,
        "exported_at": iso(clock.now()),
        "device_id": store.get_meta("device_id"),
        "daykeep": {"epoch": iso(profile.epoch), "day_length": profile.day_length},
    }
    out.write(json.dumps(header, ensure_ascii=False) + "\n")
    marks = [mark for mark in store.all_marks() if low <= mark.at < high]
    if start is not None:
        # The slice running at `start` begins with a mark before it.
        opening = store.live_marks(start, start + 1)
        if opening and opening[0].at < start:
            marks.insert(0, opening[0])
    for mark in marks:
        out.write(json.dumps(_mark_line(mark, profile), ensure_ascii=False) + "\n")
    count = len(marks)
    for plan in store.all_plans():
        out.write(json.dumps(_plan_line(plan), ensure_ascii=False) + "\n")
        count += 1
    for check in store.checks(low, high):
        line = {
            "kind": "check",
            "at": iso(check.at),
            "mark_id": check.mark_id,
            "intent": check.intent,
            "app": check.app,
            "answer": check.answer,
            "window": check.window,
        }
        out.write(json.dumps(line, ensure_ascii=False) + "\n")
        count += 1
    if evidence:
        for span in store.spans(low, high):
            line = {
                "kind": "window",
                "start": iso(span.start),
                "end": iso(span.end),
                "app": span.app,
                "title": span.title,
                "window": span.window,
            }
            out.write(json.dumps(line, ensure_ascii=False) + "\n")
            count += 1
    return count


@dataclass
class ImportReport:
    added: int = 0
    updated: int = 0
    unchanged: int = 0
    conflicts: int = 0
    windows: int = 0
    plans: int = 0
    checks: int = 0


class _DryRun(Exception):
    pass


def _parse_mark(record: dict[str, Any], where: str) -> Mark:
    try:
        mark = Mark(
            id=str(record["id"]),
            at=from_iso(str(record["at"])),
            presence=str(record["presence"]),
            source=str(record["source"]),
            intent=record.get("intent") or None,
            label=record.get("label") or None,
            note=record.get("note") or None,
            created_at=int(record.get("created_at", 0)),
            updated_at=int(record.get("updated_at", 0)),
            deleted=bool(record.get("deleted", False)),
            planned=_int_or_none(record.get("planned")),
        )
    except (KeyError, TypeError, ValueError) as error:
        raise ExchangeError(f"{where}: invalid mark ({error})") from error
    if mark.presence not in PRESENCES or not mark.id:
        raise ExchangeError(f"{where}: invalid mark")
    return mark


def _int_or_none(value: Any) -> int | None:
    return None if value is None else int(value)


def _parse_plan(record: dict[str, Any], where: str) -> Plan:
    try:
        plan = Plan(
            id=str(record["id"]),
            text=str(record["text"]),
            planned=_int_or_none(record.get("planned")),
            position=float(record["position"]),
            created_at=int(record.get("created_at", 0)),
            updated_at=int(record.get("updated_at", 0)),
            done_at=_int_or_none(record.get("done_at")),
            deleted=bool(record.get("deleted", False)),
        )
    except (KeyError, TypeError, ValueError) as error:
        raise ExchangeError(f"{where}: invalid plan ({error})") from error
    if not plan.id or not plan.text:
        raise ExchangeError(f"{where}: invalid plan")
    return plan


def _parse_check(record: dict[str, Any], where: str) -> Check:
    try:
        check = Check(
            id=0,
            at=from_iso(str(record["at"])),
            mark_id=str(record["mark_id"]),
            intent=record.get("intent") or None,
            app=str(record["app"]),
            answer=str(record["answer"]),
            window=_int_or_none(record.get("window")),
        )
    except (KeyError, TypeError, ValueError) as error:
        raise ExchangeError(f"{where}: invalid check ({error})") from error
    if check.answer not in CHECK_ANSWERS:
        raise ExchangeError(f"{where}: invalid check answer")
    return check


def import_jsonl(
    store: Store, lines: Iterable[str], *, name: str = "-", dry_run: bool = False
) -> ImportReport:
    report = ImportReport()
    records: list[tuple[str, dict[str, Any]]] = []
    for number, raw in enumerate(lines, start=1):
        if not raw.strip():
            continue
        where = f"{name}:{number}"
        try:
            value = json.loads(raw)
        except json.JSONDecodeError as error:
            raise ExchangeError(f"{where}: not JSON ({error.msg})") from error
        if not isinstance(value, dict):
            raise ExchangeError(f"{where}: expected an object")
        records.append((where, value))
    if not records or records[0][1].get("tiki_toki") not in READABLE_VERSIONS:
        raise ExchangeError(f"{name}: not a tiki-toki export (version {FORMAT_VERSION})")
    try:
        with store.change("import"):
            for where, record in records[1:]:
                kind = record.get("kind")
                if kind == "mark":
                    _merge_mark(store, _parse_mark(record, where), report)
                elif kind == "window":
                    try:
                        added = store.add_span(
                            from_iso(str(record["start"])), from_iso(str(record["end"])),
                            str(record["app"]), record.get("title") or None,
                            _int_or_none(record.get("window")),
                        )
                    except (KeyError, TypeError, ValueError) as error:
                        raise ExchangeError(f"{where}: invalid window") from error
                    report.windows += int(added)
                elif kind == "plan":
                    report.plans += _merge_plan(store, _parse_plan(record, where))
                elif kind == "check":
                    report.checks += int(store.add_imported_check(_parse_check(record, where)))
                else:
                    raise ExchangeError(f"{where}: unknown record kind {kind!r}")
            if dry_run:
                raise _DryRun
    except _DryRun:
        pass
    return report


def _merge_plan(store: Store, incoming: Plan) -> int:
    """Store a plan unless ours is the same or more recent; 1 if it changed anything."""
    local = store.get_plan(incoming.id)
    if local is not None and (local == incoming or incoming.updated_at <= local.updated_at):
        return 0
    store.put_plan(incoming)
    return 1


def _merge_mark(store: Store, incoming: Mark, report: ImportReport) -> None:
    local = store.get_mark(incoming.id)
    if local is not None:
        if local.content() == incoming.content():
            report.unchanged += 1
            return
        # Most recent edit wins; equal times fall back to a fixed order so two
        # copies merging each other's exports end up identical.
        theirs = (incoming.updated_at, json.dumps(incoming.content()))
        ours = (local.updated_at, json.dumps(local.content()))
        if theirs <= ours:
            report.unchanged += 1
            return
    try:
        store.put_imported(incoming)
    except StoreError:
        report.conflicts += 1
        return
    if local is None:
        report.added += 1
    else:
        report.updated += 1


# -- daykeep logs ----------------------------------------------------------------------


def export_daykeep(
    stream: Stream,
    out: TextIO,
    start: int,
    end: int,
    now: int,
    keep: Callable[[Piece], bool] = lambda piece: True,
) -> int:
    """Write `START - END` lines, one per slice per personal day; return the count.

    The stamps use your current daykeep profile, the same one `daykeep -f` reads.
    """
    profile = stream.profile
    count = 0
    for piece in stream.pieces(start, end, now):
        if not keep(piece):
            continue
        cursor = piece.start
        while cursor < piece.end:
            day_end = min(piece.end, profile.boundary(profile.day(cursor) + 1))
            out.write(f"{profile.stamp(cursor)} - {profile.stamp(day_end)}\n")
            count += 1
            cursor = day_end
    return count
