"""SQLite storage: marks (what you declare), window spans (what was observed), history.

Times are exact Unix seconds, independent of any daykeep epoch. Every change to
a mark is recorded in `history`, grouped per command, so it can be undone and,
later, merged with another device.
"""

from __future__ import annotations

import json
import os
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import clock, tags

SCHEMA_VERSION = 4

# Where you were during a slice: at the machine, away from it, or pulled off
# what you were doing by an interruption (a call, someone at the door).
PRESENCES = ("here", "away", "interrupted")

MARKS_TABLE = """
CREATE TABLE IF NOT EXISTS {name} (
    id TEXT PRIMARY KEY,
    at INTEGER NOT NULL,
    presence TEXT NOT NULL CHECK (presence IN ('here', 'away', 'interrupted')),
    source TEXT NOT NULL,
    intent TEXT,
    label TEXT,
    note TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    deleted INTEGER NOT NULL DEFAULT 0,
    planned INTEGER
);
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
""" + MARKS_TABLE.format(name="marks") + """
CREATE UNIQUE INDEX IF NOT EXISTS marks_live_at ON marks(at) WHERE deleted = 0;

CREATE TABLE IF NOT EXISTS windows (
    id INTEGER PRIMARY KEY,
    start INTEGER NOT NULL,
    end INTEGER NOT NULL,
    app TEXT NOT NULL,
    title TEXT,
    window INTEGER
);
CREATE INDEX IF NOT EXISTS windows_start ON windows(start);

CREATE TABLE IF NOT EXISTS history (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    batch TEXT NOT NULL,
    at INTEGER NOT NULL,
    actor TEXT NOT NULL,
    op TEXT NOT NULL CHECK (op IN ('insert', 'update', 'delete')),
    mark_id TEXT NOT NULL,
    before_json TEXT,
    after_json TEXT,
    undone INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS history_batch ON history(batch);

CREATE TABLE IF NOT EXISTS plans (
    id TEXT PRIMARY KEY,
    text TEXT NOT NULL,
    planned INTEGER,
    position REAL NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    done_at INTEGER,
    deleted INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS checks (
    id INTEGER PRIMARY KEY,
    at INTEGER NOT NULL,
    mark_id TEXT NOT NULL,
    intent TEXT,
    app TEXT NOT NULL,
    answer TEXT NOT NULL CHECK (answer IN ('yes', 'no', 'none')),
    window INTEGER
);
CREATE INDEX IF NOT EXISTS checks_at ON checks(at);
CREATE INDEX IF NOT EXISTS checks_mark ON checks(mark_id);
CREATE INDEX IF NOT EXISTS checks_window ON checks(window) WHERE window IS NOT NULL;
"""

# Fields that describe a slice; timestamps of the edit itself are bookkeeping.
CONTENT_FIELDS = ("at", "presence", "source", "intent", "label", "note", "deleted", "planned")


class StoreError(ValueError):
    pass


@dataclass(frozen=True)
class Mark:
    """A cut in the stream. The slice it starts runs until the next live mark."""

    id: str
    at: int
    presence: str
    source: str
    intent: str | None = None
    label: str | None = None
    note: str | None = None
    created_at: int = 0
    updated_at: int = 0
    deleted: bool = False
    planned: int | None = None  # the timebox: how long you meant to give it, in seconds

    @classmethod
    def new(
        cls,
        at: int,
        presence: str,
        source: str,
        *,
        intent: str | None = None,
        label: str | None = None,
        planned: int | None = None,
    ) -> Mark:
        stamp = clock.now_ms()
        return cls(
            uuid.uuid4().hex, at, presence, source, intent, label, None, stamp, stamp,
            planned=planned,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> Mark:
        return cls(
            id=str(value["id"]),
            at=int(value["at"]),
            presence=str(value["presence"]),
            source=str(value["source"]),
            intent=_optional(value.get("intent")),
            label=_optional(value.get("label")),
            note=_optional(value.get("note")),
            created_at=int(value.get("created_at", 0)),
            updated_at=int(value.get("updated_at", 0)),
            deleted=bool(value.get("deleted", False)),
            planned=_optional_int(value.get("planned")),
        )

    def content(self) -> tuple[Any, ...]:
        return tuple(getattr(self, name) for name in CONTENT_FIELDS)


@dataclass(frozen=True)
class Span:
    """The focused window, observed from start to end."""

    id: int
    start: int
    end: int
    app: str
    title: str | None
    window: int | None = None  # the X window id, so windows of one application differ


def _optional(value: Any) -> str | None:
    return None if value is None or value == "" else str(value)


def _optional_int(value: Any) -> int | None:
    return None if value is None or value == "" else int(value)


@dataclass(frozen=True)
class Plan:
    """Something you mean to do, waiting in the plan list. It never starts by itself."""

    id: str
    text: str
    planned: int | None
    position: float
    created_at: int
    updated_at: int
    done_at: int | None = None
    deleted: bool = False


@dataclass(frozen=True)
class Check:
    """A focus question: was this application part of what the slice intended?"""

    id: int
    at: int
    mark_id: str
    intent: str | None
    app: str
    answer: str  # yes, no, or none (not answered)
    window: int | None = None  # in a juggle: the window asked about, bound by a yes


CHECK_ANSWERS = ("yes", "no", "none")


def _row_mark(row: sqlite3.Row) -> Mark:
    return Mark(
        row["id"], row["at"], row["presence"], row["source"], row["intent"], row["label"],
        row["note"], row["created_at"], row["updated_at"], bool(row["deleted"]),
        row["planned"],
    )


def _row_plan(row: sqlite3.Row) -> Plan:
    return Plan(
        row["id"], row["text"], row["planned"], row["position"], row["created_at"],
        row["updated_at"], row["done_at"], bool(row["deleted"]),
    )


def _row_check(row: sqlite3.Row) -> Check:
    return Check(
        row["id"], row["at"], row["mark_id"], row["intent"], row["app"], row["answer"],
        row["window"],
    )


class Store:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fresh = not path.exists()
        self.connection = sqlite3.connect(path, isolation_level=None, timeout=5)
        self.connection.row_factory = sqlite3.Row
        if fresh:
            os.chmod(path, 0o600)
        self.connection.execute("PRAGMA journal_mode = WAL")
        self.connection.execute("PRAGMA busy_timeout = 5000")
        self._depth = 0
        self._batch: tuple[str, str] | None = None
        self._migrate()

    def close(self) -> None:
        self.connection.close()

    # -- schema --------------------------------------------------------------

    def _migrate(self) -> None:
        has_meta = self.connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'meta'"
        ).fetchone()
        version = SCHEMA_VERSION
        if has_meta:
            row = self.connection.execute(
                "SELECT value FROM meta WHERE key = 'schema_version'"
            ).fetchone()
            version = int(row[0]) if row else SCHEMA_VERSION
            if version > SCHEMA_VERSION:
                raise StoreError(f"database schema {version} is newer than this tiki-toki")
            if version < SCHEMA_VERSION:
                self.backup("pre-migration")
        # One `if version == N:` block per migration, each leaving version N + 1.
        if version == 1:
            self._allow_interruptions()
            version = 2
        if version == 2:
            self._add_timeboxes()
            version = 3
        if version == 3:
            self._add_window_ids()
            version = 4
        self.connection.executescript(SCHEMA)
        self.set_meta("schema_version", str(SCHEMA_VERSION))
        if self.get_meta("device_id") is None:
            self.set_meta("device_id", uuid.uuid4().hex)

    def _allow_interruptions(self) -> None:
        """Schema 1 → 2: widen the presence check. SQLite cannot alter a CHECK, so the
        table is rebuilt; SCHEMA then recreates its index."""
        columns = "id, at, presence, source, intent, label, note, created_at, updated_at, deleted"
        with self.transaction() as connection:
            connection.execute(MARKS_TABLE.format(name="marks_v2"))
            connection.execute(f"INSERT INTO marks_v2({columns}) SELECT {columns} FROM marks")
            connection.execute("DROP TABLE marks")
            connection.execute("ALTER TABLE marks_v2 RENAME TO marks")

    def _add_timeboxes(self) -> None:
        """Schema 2 → 3: marks carry a planned length; plans and checks are new tables.

        A schema 1 table rebuilt just above already has the column."""
        columns = {row[1] for row in self.connection.execute("PRAGMA table_info(marks)")}
        if "planned" not in columns:
            self.connection.execute("ALTER TABLE marks ADD COLUMN planned INTEGER")

    def _add_window_ids(self) -> None:
        """Schema 3 → 4: window spans and focus checks know which window (juggles).

        Schema 1 and 2 have no checks table yet; SCHEMA creates it with the column."""
        for table in ("windows", "checks"):
            columns = {row[1] for row in self.connection.execute(f"PRAGMA table_info({table})")}
            if columns and "window" not in columns:
                self.connection.execute(f"ALTER TABLE {table} ADD COLUMN window INTEGER")

    def backup(self, label: str = "manual") -> Path:
        directory = self.path.parent / "backups"
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f")
        destination = directory / f"{self.path.stem}-{label}-{stamp}.sqlite3"
        target = sqlite3.connect(destination)
        try:
            self.connection.backup(target)
        finally:
            target.close()
        os.chmod(destination, 0o600)
        return destination

    # -- transactions ----------------------------------------------------------

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        if self._depth:
            self._depth += 1
            try:
                yield self.connection
            finally:
                self._depth -= 1
            return
        self.connection.execute("BEGIN IMMEDIATE")
        self._depth = 1
        try:
            yield self.connection
        except BaseException:
            self.connection.execute("ROLLBACK")
            raise
        else:
            self.connection.execute("COMMIT")
        finally:
            self._depth = 0

    @contextmanager
    def change(self, actor: str) -> Iterator[None]:
        """One undoable command: every mark change inside shares a history batch."""
        if self._batch is not None:
            yield
            return
        self._batch = (uuid.uuid4().hex, actor)
        try:
            with self.transaction():
                yield
        finally:
            self._batch = None

    # -- meta --------------------------------------------------------------------

    def get_meta(self, key: str) -> str | None:
        row = self.connection.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return None if row is None else str(row[0])

    def set_meta(self, key: str, value: str) -> None:
        self.connection.execute(
            "INSERT INTO meta(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    # -- marks -------------------------------------------------------------------

    def get_mark(self, mark_id: str) -> Mark | None:
        row = self.connection.execute("SELECT * FROM marks WHERE id = ?", (mark_id,)).fetchone()
        return None if row is None else _row_mark(row)

    def live_marks(self, start: int | None = None, end: int | None = None) -> list[Mark]:
        """Live marks in time order.

        With a range, returns the marks needed to build every slice that overlaps
        [start, end): the last mark at or before start, those inside, and the
        first one at or after end (which closes the last slice).
        """
        if start is None or end is None:
            rows = self.connection.execute(
                "SELECT * FROM marks WHERE deleted = 0 ORDER BY at"
            ).fetchall()
            return [_row_mark(row) for row in rows]
        rows = self.connection.execute(
            """
            SELECT * FROM (
                SELECT * FROM marks WHERE deleted = 0 AND at <= ? ORDER BY at DESC LIMIT 1
            )
            UNION SELECT * FROM marks WHERE deleted = 0 AND at > ? AND at < ?
            UNION SELECT * FROM (
                SELECT * FROM marks WHERE deleted = 0 AND at >= ? ORDER BY at LIMIT 1
            )
            ORDER BY at
            """,
            (start, start, end, end),
        ).fetchall()
        return [_row_mark(row) for row in rows]

    def first_mark(self) -> Mark | None:
        row = self.connection.execute(
            "SELECT * FROM marks WHERE deleted = 0 ORDER BY at LIMIT 1"
        ).fetchone()
        return None if row is None else _row_mark(row)

    def last_marks(self, count: int) -> list[Mark]:
        rows = self.connection.execute(
            "SELECT * FROM marks WHERE deleted = 0 ORDER BY at DESC LIMIT ?", (count,)
        ).fetchall()
        return [_row_mark(row) for row in reversed(rows)]

    def all_marks(self) -> list[Mark]:
        """Every mark including tombstones, for export and merge."""
        rows = self.connection.execute("SELECT * FROM marks ORDER BY at, id").fetchall()
        return [_row_mark(row) for row in rows]

    def recent_names(self, limit: int) -> list[str]:
        """Distinct intentions and labels, most recently used first."""
        rows = self.connection.execute(
            """
            SELECT name FROM (
                SELECT intent AS name, at FROM marks WHERE deleted = 0 AND intent IS NOT NULL
                UNION ALL
                SELECT label AS name, at FROM marks WHERE deleted = 0 AND label IS NOT NULL
            ) GROUP BY name ORDER BY MAX(at) DESC LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [str(row[0]) for row in rows]

    def recent_intents(self, limit: int) -> list[str]:
        rows = self.connection.execute(
            "SELECT intent FROM marks WHERE deleted = 0 AND intent IS NOT NULL "
            "GROUP BY intent ORDER BY MAX(at) DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [str(row[0]) for row in rows]

    def _record(self, op: str, mark_id: str, before: Mark | None, after: Mark | None) -> None:
        if self._batch is None:
            raise StoreError("mark changes must happen inside Store.change()")
        batch, actor = self._batch
        self.connection.execute(
            "INSERT INTO history(batch, at, actor, op, mark_id, before_json, after_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                batch, clock.now(), actor, op, mark_id,
                None if before is None else json.dumps(before.to_dict()),
                None if after is None else json.dumps(after.to_dict()),
            ),
        )

    def _write(self, mark: Mark) -> None:
        try:
            self.connection.execute(
                """
                INSERT INTO marks(id, at, presence, source, intent, label, note,
                                  created_at, updated_at, deleted, planned)
                VALUES (:id, :at, :presence, :source, :intent, :label, :note,
                        :created_at, :updated_at, :deleted, :planned)
                ON CONFLICT(id) DO UPDATE SET
                    at = excluded.at, presence = excluded.presence, source = excluded.source,
                    intent = excluded.intent, label = excluded.label, note = excluded.note,
                    created_at = excluded.created_at, updated_at = excluded.updated_at,
                    deleted = excluded.deleted, planned = excluded.planned
                """,
                {**mark.to_dict(), "deleted": int(mark.deleted)},
            )
        except sqlite3.IntegrityError as error:
            raise StoreError("another slice already starts at that moment") from error

    def insert_mark(self, mark: Mark) -> Mark:
        self._write(mark)
        self._record("insert", mark.id, None, mark)
        return mark

    def update_mark(self, mark_id: str, **changes: Any) -> Mark:
        before = self.get_mark(mark_id)
        if before is None:
            raise StoreError(f"no mark {mark_id}")
        after = replace(before, **changes, updated_at=max(clock.now_ms(), before.updated_at + 1))
        self._write(after)
        self._record("delete" if after.deleted and not before.deleted else "update",
                     mark_id, before, after)
        return after

    def delete_mark(self, mark_id: str) -> Mark:
        return self.update_mark(mark_id, deleted=True)

    def put_imported(self, mark: Mark) -> None:
        """Store a mark exactly as another copy of the record had it."""
        before = self.get_mark(mark.id)
        self._write(mark)
        self._record("insert" if before is None else "update", mark.id, before, mark)

    def peek_undo(self, actor: str = "you") -> list[tuple[str, Mark | None, Mark | None]]:
        """What `undo` would revert: (op, before, after) per mark, changing nothing."""
        row = self.connection.execute(
            "SELECT batch FROM history WHERE actor = ? AND undone = 0 ORDER BY seq DESC LIMIT 1",
            (actor,),
        ).fetchone()
        if row is None:
            return []
        entries = self.connection.execute(
            "SELECT * FROM history WHERE batch = ? ORDER BY seq", (str(row[0]),)
        ).fetchall()

        def mark(raw: str | None) -> Mark | None:
            return None if raw is None else Mark.from_dict(json.loads(raw))

        return [
            (str(entry["op"]), mark(entry["before_json"]), mark(entry["after_json"]))
            for entry in entries
        ]

    def undo(self, actor: str = "you") -> int:
        """Revert the latest not-yet-undone command by `actor`; return marks touched."""
        row = self.connection.execute(
            "SELECT batch FROM history WHERE actor = ? AND undone = 0 ORDER BY seq DESC LIMIT 1",
            (actor,),
        ).fetchone()
        if row is None:
            raise StoreError("nothing to undo")
        batch = str(row[0])
        entries = self.connection.execute(
            "SELECT * FROM history WHERE batch = ? ORDER BY seq DESC", (batch,)
        ).fetchall()
        with self.change("undo"):
            for entry in entries:
                current = self.get_mark(entry["mark_id"])
                after = Mark.from_dict(json.loads(entry["after_json"]))
                if current is None or current.content() != after.content():
                    raise StoreError("that slice has changed since; nothing was undone")
                if entry["before_json"] is None:
                    self.update_mark(current.id, deleted=True)
                else:
                    before = Mark.from_dict(json.loads(entry["before_json"]))
                    restored = {name: getattr(before, name) for name in CONTENT_FIELDS}
                    self.update_mark(current.id, **restored)
            self.connection.execute("UPDATE history SET undone = 1 WHERE batch = ?", (batch,))
        return len(entries)

    # -- window evidence -----------------------------------------------------------

    def open_span(
        self, start: int, app: str, title: str | None, window: int | None = None
    ) -> int:
        cursor = self.connection.execute(
            "INSERT INTO windows(start, end, app, title, window) VALUES (?, ?, ?, ?, ?)",
            (start, start, app, title, window),
        )
        return int(cursor.lastrowid or 0)

    def extend_span(self, span_id: int, end: int) -> None:
        self.connection.execute(
            "UPDATE windows SET end = MAX(end, ?) WHERE id = ?", (end, span_id)
        )

    def retitle_span(
        self, span_id: int, app: str, title: str | None, window: int | None = None
    ) -> None:
        """Rewrite a span that lasted only moments instead of keeping a sliver."""
        self.connection.execute(
            "UPDATE windows SET app = ?, title = ?, window = ? WHERE id = ?",
            (app, title, window, span_id),
        )

    def spans(self, start: int, end: int) -> list[Span]:
        rows = self.connection.execute(
            "SELECT * FROM windows WHERE end > ? AND start < ? ORDER BY start, id",
            (start, end),
        ).fetchall()
        return [
            Span(r["id"], r["start"], r["end"], r["app"], r["title"], r["window"]) for r in rows
        ]

    def add_span(
        self, start: int, end: int, app: str, title: str | None, window: int | None = None
    ) -> bool:
        """Add an imported span unless the same observation is already stored."""
        exists = self.connection.execute(
            "SELECT 1 FROM windows WHERE start = ? AND app = ? AND title IS ?",
            (start, app, title),
        ).fetchone()
        if exists:
            return False
        self.connection.execute(
            "INSERT INTO windows(start, end, app, title, window) VALUES (?, ?, ?, ?, ?)",
            (start, end, app, title, window),
        )
        return True

    def forget_spans(self, before: int) -> int:
        with self.transaction():
            removed = self.connection.execute(
                "DELETE FROM windows WHERE end <= ?", (before,)
            ).rowcount
            self.connection.execute(
                "UPDATE windows SET start = ? WHERE start < ? AND end > ?",
                (before, before, before),
            )
        return int(removed)

    # -- plans -------------------------------------------------------------------

    def get_plan(self, plan_id: str) -> Plan | None:
        row = self.connection.execute("SELECT * FROM plans WHERE id = ?", (plan_id,)).fetchone()
        return None if row is None else _row_plan(row)

    def plans(self, done_since: int | None = None) -> list[Plan]:
        """Live plans in order: open ones, and those done at or after `done_since`."""
        rows = self.connection.execute(
            "SELECT * FROM plans WHERE deleted = 0 AND (done_at IS NULL OR done_at >= ?) "
            "ORDER BY position, created_at",
            (done_since if done_since is not None else 2**62,),
        ).fetchall()
        return [_row_plan(row) for row in rows]

    def all_plans(self) -> list[Plan]:
        """Every plan including tombstones, for export and merge."""
        rows = self.connection.execute("SELECT * FROM plans ORDER BY position, id").fetchall()
        return [_row_plan(row) for row in rows]

    def add_plan(self, text: str, planned: int | None) -> Plan:
        row = self.connection.execute("SELECT MAX(position) FROM plans").fetchone()
        position = (row[0] or 0) + 1
        stamp = clock.now_ms()
        plan = Plan(uuid.uuid4().hex, text, planned, position, stamp, stamp)
        self.put_plan(plan)
        return plan

    def update_plan(self, plan_id: str, **changes: Any) -> Plan:
        before = self.get_plan(plan_id)
        if before is None:
            raise StoreError(f"no plan {plan_id}")
        after = replace(before, **changes, updated_at=max(clock.now_ms(), before.updated_at + 1))
        self.put_plan(after)
        return after

    def reorder_plans(self, ids: list[str]) -> None:
        """Give these plans positions 1, 2, … in this order."""
        with self.transaction():
            for position, plan_id in enumerate(ids, start=1):
                self.update_plan(plan_id, position=float(position))

    def put_plan(self, plan: Plan) -> None:
        self.connection.execute(
            """
            INSERT INTO plans(id, text, planned, position, created_at, updated_at, done_at,
                              deleted)
            VALUES (:id, :text, :planned, :position, :created_at, :updated_at, :done_at,
                    :deleted)
            ON CONFLICT(id) DO UPDATE SET
                text = excluded.text, planned = excluded.planned,
                position = excluded.position, created_at = excluded.created_at,
                updated_at = excluded.updated_at, done_at = excluded.done_at,
                deleted = excluded.deleted
            """,
            {**asdict(plan), "deleted": int(plan.deleted)},
        )

    # -- focus checks -----------------------------------------------------------

    def add_check(
        self, at: int, mark_id: str, intent: str | None, app: str, answer: str = "none",
        window: int | None = None,
    ) -> int:
        if answer not in CHECK_ANSWERS:
            raise StoreError(f"invalid answer {answer!r}")
        cursor = self.connection.execute(
            "INSERT INTO checks(at, mark_id, intent, app, answer, window) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (at, mark_id, intent, app, answer, window),
        )
        return int(cursor.lastrowid or 0)

    def answer_check(self, check_id: int, answer: str, intent: str | None = None) -> None:
        """Record the answer; in a juggle, a yes names the intention (`intent`)."""
        if answer not in CHECK_ANSWERS:
            raise StoreError(f"invalid answer {answer!r}")
        self.connection.execute(
            "UPDATE checks SET answer = ?, intent = COALESCE(?, intent) WHERE id = ?",
            (answer, intent, check_id),
        )

    def checks(self, start: int, end: int) -> list[Check]:
        rows = self.connection.execute(
            "SELECT * FROM checks WHERE at >= ? AND at < ? ORDER BY at, id", (start, end)
        ).fetchall()
        return [_row_check(row) for row in rows]

    def checks_of(self, mark_id: str) -> list[Check]:
        rows = self.connection.execute(
            "SELECT * FROM checks WHERE mark_id = ? ORDER BY at, id", (mark_id,)
        ).fetchall()
        return [_row_check(row) for row in rows]

    def confirmations(self, intent: str, app: str, before: int = 2**62) -> int:
        """How often (before `before`) you said `app` was part of this intention
        (ignoring case and tags)."""
        rows = self.connection.execute(
            "SELECT intent FROM checks WHERE answer = 'yes' AND app = ? "
            "AND intent IS NOT NULL AND at < ?",
            (app, before),
        ).fetchall()
        wanted = tags.key(intent)
        return sum(1 for row in rows if tags.key(row[0]) == wanted)

    def bindings(self, window: int, app: str, before: int) -> list[str]:
        """The intentions you said this window was for (before `before`), newest first."""
        rows = self.connection.execute(
            "SELECT intent FROM checks WHERE window = ? AND app = ? AND answer = 'yes' "
            "AND intent IS NOT NULL AND at < ? ORDER BY at DESC, id DESC",
            (window, app, before),
        ).fetchall()
        return [str(row[0]) for row in rows]

    def add_imported_check(self, check: Check) -> bool:
        """Add an imported check unless the same question is already stored."""
        exists = self.connection.execute(
            "SELECT 1 FROM checks WHERE at = ? AND app = ?", (check.at, check.app)
        ).fetchone()
        if exists:
            return False
        self.add_check(
            check.at, check.mark_id, check.intent, check.app, check.answer, check.window
        )
        return True
