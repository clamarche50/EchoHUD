"""Local task scopes and durable HUD drafts. Executable callbacks are process-local."""

import hashlib
import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4

from filelock import FileLock

from echo_backend.protocol import (
    BookmarkDraft,
    BookmarkInfo,
    CardEvent,
    TaskInfo,
    WorkspaceSnapshot,
)


class Workspace:
    def __init__(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        self.directory = directory
        self.path = directory / "workspace.db"
        self.epoch = uuid4().hex
        with FileLock(str(self.path) + ".lock", timeout=5):
            existing = self.path.is_file()
            with self.connection() as db:
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version == 2:
                    return
                if version not in (0, 1):
                    raise ValueError("This workspace requires a newer version of EchoHUD.")
                if existing:
                    backup = directory / f"workspace.before-v2.{uuid4().hex}.db"
                    with closing(sqlite3.connect(backup)) as copy:
                        db.backup(copy)
                        if copy.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                            raise ValueError("Workspace backup verification failed.")
                bookmark_schema = """
                    CREATE TABLE bookmarks(
                        id TEXT PRIMARY KEY, task TEXT NOT NULL REFERENCES tasks(id),
                        revision INTEGER NOT NULL, title TEXT NOT NULL, draft TEXT NOT NULL,
                        fingerprints TEXT NOT NULL);
                    PRAGMA user_version=2;
                    COMMIT;
                """
                if version == 1:
                    db.executescript("BEGIN IMMEDIATE;" + bookmark_schema)
                    return
                db.executescript(
                    """
                    BEGIN IMMEDIATE;
                    CREATE TABLE tasks(id TEXT PRIMARY KEY, title TEXT NOT NULL,
                                       last_answer TEXT NOT NULL DEFAULT '');
                    INSERT INTO tasks(id,title) VALUES ('desktop', 'Desktop');
                    CREATE TABLE workspace(
                        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                        active TEXT NOT NULL REFERENCES tasks(id), seq INTEGER NOT NULL);
                    INSERT INTO workspace VALUES (1,'desktop',0);
                    CREATE TABLE cards(
                        task TEXT NOT NULL REFERENCES tasks(id), id TEXT NOT NULL,
                        artifact TEXT NOT NULL, revision INTEGER NOT NULL,
                        title TEXT NOT NULL, body TEXT NOT NULL, editable INTEGER NOT NULL,
                        list_id TEXT, position INTEGER,
                        PRIMARY KEY(task,id), UNIQUE(task,artifact));
                    CREATE TABLE commands(id TEXT PRIMARY KEY, digest TEXT NOT NULL);
                """
                    + bookmark_schema
                )

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=1)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            yield db

    @property
    def active(self) -> str:
        with self.connection() as db:
            return str(db.execute("SELECT active FROM workspace").fetchone()[0])

    def task_directory(self, task_id: str) -> Path:
        if task_id == "desktop":
            return self.directory
        if len(task_id) != 32 or any(c not in "0123456789abcdef" for c in task_id):
            raise ValueError("Unknown task.")
        return self.directory / "tasks" / task_id

    @staticmethod
    def command_digest(*values: object) -> str:
        return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()

    @staticmethod
    def repeated(db: sqlite3.Connection, command_id: str, digest: str) -> bool:
        row = db.execute("SELECT digest FROM commands WHERE id=?", (command_id,)).fetchone()
        if row and row[0] != digest:
            raise ValueError("This command ID already belongs to another operation.")
        return bool(row)

    def switch(
        self, command_id: str, epoch: str, expected: str, *, task_id: str = "", title: str = ""
    ) -> str:
        if epoch != self.epoch or len(command_id) != 36:
            raise ValueError("Refresh the workspace and try again.")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            current = str(db.execute("SELECT active FROM workspace").fetchone()[0])
            digest = self.command_digest(epoch, "task", expected, task_id, title)
            if self.repeated(db, command_id, digest):
                return current
            if expected != current:
                raise ValueError("The active task has changed.")
            if title:
                title = title.strip()
                if not 1 <= len(title) <= 100:
                    raise ValueError("Use a task title of 1 to 100 characters.")
                if db.execute("SELECT count(*) FROM tasks").fetchone()[0] >= 100:
                    raise ValueError("The workspace has reached its 100-task limit.")
                task_id = uuid4().hex
                db.execute("INSERT INTO tasks(id,title) VALUES (?,?)", (task_id, title))
            elif not db.execute("SELECT 1 FROM tasks WHERE id=?", (task_id,)).fetchone():
                raise ValueError("Unknown task.")
            db.execute("UPDATE workspace SET active=?,seq=seq+1", (task_id,))
            db.execute("INSERT INTO commands VALUES (?,?)", (command_id, digest))
        return task_id

    def record_card(self, task: str, card: CardEvent) -> bool:
        # Questions and due reminders have their own live handlers. Persist only work products.
        if card.transient or card.clarification or "Snooze 10 min" in card.choices:
            return False
        with self.connection() as db:
            if card.removed:
                changed = db.execute(
                    "DELETE FROM cards WHERE task=? AND id=?", (task, card.card_id)
                )
            else:
                changed = db.execute(
                    "INSERT INTO cards VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(task,id) DO NOTHING",
                    (
                        task,
                        card.card_id,
                        card.artifact_id or card.card_id,
                        card.revision,
                        card.title,
                        card.body,
                        card.editable,
                        card.list_id,
                        card.position,
                    ),
                )
            if changed.rowcount:
                db.execute("UPDATE workspace SET seq=seq+1")
            return bool(changed.rowcount)

    def save_draft(
        self, task: str, key: str, revision: int, body: str, command_id: str
    ) -> CardEvent | None:
        if len(body) > 16000:
            raise ValueError("Drafts support up to 16,000 characters.")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            digest = self.command_digest(self.epoch, "edit", task, key, revision, body)
            if self.repeated(db, command_id, digest):
                return None
            old = db.execute(
                "SELECT title,artifact FROM cards WHERE task=? AND id=? "
                "AND revision=? AND editable=1",
                (task, key, revision),
            ).fetchone()
            if not old:
                raise ValueError("The draft changed or was closed. Your local edit is recoverable.")
            new = CardEvent(
                card_id=uuid4().hex,
                artifact_id=old[1],
                revision=revision + 1,
                title=old[0],
                body=body,
                editable=True,
                restored=True,
                choices=["Close"],
            )
            db.execute(
                "UPDATE cards SET id=?,body=?,revision=? WHERE task=? AND id=?",
                (new.card_id, body, new.revision, task, key),
            )
            db.execute("INSERT INTO commands VALUES (?,?)", (command_id, digest))
            db.execute("UPDATE workspace SET seq=seq+1")
            return new

    def restored_cards(self, task_id: str) -> list[CardEvent]:
        with self.connection() as db:
            return [
                CardEvent(
                    card_id=key,
                    artifact_id=artifact,
                    revision=rev,
                    title=title,
                    body=body,
                    editable=bool(editable),
                    restored=True,
                    choices=["Close"],
                    list_id=list_id,
                    position=pos,
                )
                for key, artifact, rev, title, body, editable, list_id, pos in db.execute(
                    "SELECT id,artifact,revision,title,body,editable,list_id,position "
                    "FROM cards WHERE task=? ORDER BY rowid",
                    (task_id,),
                )
            ]

    def answer(self, task: str) -> str:
        with self.connection() as db:
            return str(
                db.execute("SELECT last_answer FROM tasks WHERE id=?", (task,)).fetchone()[0]
            )

    def save_answer(self, task: str, answer: str) -> None:
        with self.connection() as db:
            db.execute("UPDATE tasks SET last_answer=? WHERE id=?", (answer[:32000], task))
            db.execute("UPDATE workspace SET seq=seq+1")

    def snapshot(self, cards: list[CardEvent]) -> WorkspaceSnapshot:
        with self.connection() as db:
            db.execute("BEGIN")
            active, seq = db.execute("SELECT active,seq FROM workspace").fetchone()
            tasks = [
                TaskInfo(task_id=k, title=v)
                for k, v in db.execute("SELECT id,title FROM tasks ORDER BY rowid")
            ]
            bookmarks = [
                BookmarkInfo(
                    bookmark_id=k,
                    task_id=task,
                    revision=rev,
                    title=title,
                    draft=BookmarkDraft.model_validate_json(body) if task == active else None,
                )
                for k, task, rev, title, body in db.execute(
                    "SELECT id,task,revision,title,draft FROM bookmarks ORDER BY title,id"
                )
            ]
        return WorkspaceSnapshot(
            epoch=self.epoch, seq=seq, active=active, tasks=tasks, cards=cards, bookmarks=bookmarks
        )
