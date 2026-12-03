from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from tikitoki.store import Mark, Store, StoreError

SCHEMA_1 = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE marks (
    id TEXT PRIMARY KEY,
    at INTEGER NOT NULL,
    presence TEXT NOT NULL CHECK (presence IN ('here', 'away')),
    source TEXT NOT NULL,
    intent TEXT,
    label TEXT,
    note TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    deleted INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX marks_live_at ON marks(at) WHERE deleted = 0;
INSERT INTO meta VALUES ('schema_version', '1'), ('device_id', 'abc');
INSERT INTO marks VALUES ('m1', 100, 'here', 'you', 'write report', NULL, NULL, 1, 2, 0);
INSERT INTO marks VALUES ('m2', 200, 'away', 'idle', NULL, 'lunch', NULL, 3, 4, 0);
"""


def test_schema_1_learns_interruptions_and_keeps_everything(tmp_path: Path) -> None:
    path = tmp_path / "tiki-toki.sqlite3"
    old = sqlite3.connect(path)
    old.executescript(SCHEMA_1)
    old.close()

    store = Store(path)
    try:
        assert store.get_meta("schema_version") == "2"
        assert store.get_meta("device_id") == "abc"
        assert [(m.id, m.at, m.presence, m.intent, m.label) for m in store.live_marks()] == [
            ("m1", 100, "here", "write report", None),
            ("m2", 200, "away", None, "lunch"),
        ]
        assert list((tmp_path / "backups").glob("*pre-migration*"))
        with store.change("you"):
            store.insert_mark(Mark.new(300, "interrupted", "you"))
        with pytest.raises(StoreError, match="already starts"), store.change("you"):
            store.insert_mark(Mark.new(300, "here", "you"))  # the index came back
    finally:
        store.close()
    Store(path).close()  # reopening a current database changes nothing
