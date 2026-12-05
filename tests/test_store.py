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
        assert store.get_meta("schema_version") == "4"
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


SCHEMA_3 = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE windows (
    id INTEGER PRIMARY KEY, start INTEGER NOT NULL, end INTEGER NOT NULL,
    app TEXT NOT NULL, title TEXT
);
CREATE TABLE checks (
    id INTEGER PRIMARY KEY, at INTEGER NOT NULL, mark_id TEXT NOT NULL, intent TEXT,
    app TEXT NOT NULL, answer TEXT NOT NULL CHECK (answer IN ('yes', 'no', 'none'))
);
INSERT INTO meta VALUES ('schema_version', '3'), ('device_id', 'abc');
INSERT INTO windows(start, end, app, title) VALUES (100, 200, 'Code', 'a.py');
INSERT INTO checks(at, mark_id, intent, app, answer) VALUES (150, 'm1', 'x', 'Code', 'yes');
"""


def test_schema_3_learns_window_ids_and_keeps_evidence(tmp_path: Path) -> None:
    path = tmp_path / "tiki-toki.sqlite3"
    old = sqlite3.connect(path)
    old.executescript(SCHEMA_3)
    old.close()

    store = Store(path)
    try:
        assert store.get_meta("schema_version") == "4"
        assert [(s.app, s.title, s.window) for s in store.spans(0, 1000)] == [
            ("Code", "a.py", None)
        ]
        assert [(c.intent, c.window) for c in store.checks(0, 1000)] == [("x", None)]
        assert list((tmp_path / "backups").glob("*pre-migration*"))
        store.open_span(300, "Code", "b.py", window=42)
        store.add_check(310, "m2", "y", "Code", "yes", window=42)
        assert store.spans(0, 1000)[-1].window == 42
        assert store.bindings(42, "Code", 1000) == ["y"]
    finally:
        store.close()


SCHEMA_2 = SCHEMA_1.replace("('here', 'away')", "('here', 'away', 'interrupted')").replace(
    "('schema_version', '1')", "('schema_version', '2')"
)


def test_schema_2_learns_timeboxes_plans_and_checks(tmp_path: Path) -> None:
    path = tmp_path / "tiki-toki.sqlite3"
    old = sqlite3.connect(path)
    old.executescript(SCHEMA_2)
    old.close()

    store = Store(path)
    try:
        assert store.get_meta("schema_version") == "4"
        assert [(m.id, m.intent, m.planned) for m in store.live_marks()] == [
            ("m1", "write report", None),
            ("m2", None, None),
        ]
        assert list((tmp_path / "backups").glob("*pre-migration*"))
        with store.change("you"):
            store.insert_mark(Mark.new(300, "here", "you", intent="x", planned=600))
        assert store.live_marks()[-1].planned == 600
        assert store.plans() == [] and store.checks(0, 10**10) == []
    finally:
        store.close()


def test_planned_is_undone_like_the_rest(store: Store) -> None:
    with store.change("you"):
        mark = store.insert_mark(Mark.new(100, "here", "you", intent="x", planned=600))
    with store.change("you"):
        store.update_mark(mark.id, planned=1200)
    store.undo()
    restored = store.get_mark(mark.id)
    assert restored is not None and restored.planned == 600


def test_plans_keep_their_order_and_done_ones_fade(store: Store) -> None:
    a = store.add_plan("write report", 1500)
    b = store.add_plan("email", None)
    c = store.add_plan("reading", 600)
    assert [p.text for p in store.plans()] == ["write report", "email", "reading"]
    store.reorder_plans([c.id, a.id, b.id])
    assert [p.text for p in store.plans()] == ["reading", "write report", "email"]
    store.update_plan(a.id, done_at=1000)
    assert [p.text for p in store.plans()] == ["reading", "email"]
    assert [p.text for p in store.plans(done_since=900)] == ["reading", "write report", "email"]
    store.update_plan(b.id, deleted=True)
    assert [p.text for p in store.plans(done_since=900)] == ["reading", "write report"]
    assert len(store.all_plans()) == 3


def test_checks_count_confirmations_per_intention(store: Store) -> None:
    first = store.add_check(100, "m1", "Write report", "Brave-browser")
    store.answer_check(first, "yes")
    store.add_check(200, "m2", "write report", "Brave-browser", "yes")
    store.add_check(300, "m2", "write report", "Telegram", "no")
    store.add_check(400, "m3", "email", "Brave-browser", "yes")
    assert store.confirmations("write report", "Brave-browser") == 2
    assert store.confirmations("write report", "Telegram") == 0
    assert [c.answer for c in store.checks_of("m2")] == ["yes", "no"]
    assert [c.at for c in store.checks(200, 400)] == [200, 300]
    with pytest.raises(StoreError, match="invalid answer"):
        store.answer_check(first, "maybe")


def test_peek_undo_shows_the_last_change_without_making_it(store: Store) -> None:
    from tikitoki.store import Mark

    assert store.peek_undo() == []
    with store.change("you"):
        mark = store.insert_mark(Mark.new(100, "here", "you", intent="a"))
    with store.change("daemon"):
        store.insert_mark(Mark.new(200, "away", "idle"))
    [(op, before, after)] = store.peek_undo()
    assert (op, before, after and after.id) == ("insert", None, mark.id)
    assert store.get_mark(mark.id) is not None
