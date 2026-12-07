"""Recoverable, no-clobber moves in the original per-task file journal."""

import hashlib
import json
import os
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import astuple, dataclass
from pathlib import Path
from time import time
from uuid import uuid4

from echo_backend.foreground import check_effect


@dataclass(frozen=True)
class Move:
    src: str
    dst: str
    ino: str
    size: int
    stamp: int
    sha: str
    dev: str

    @classmethod
    def inspect(cls, src: Path, dst: Path) -> "Move":
        with src.open("rb") as stream:
            st = os.fstat(stream.fileno())
            sha = hashlib.file_digest(stream, "sha256").hexdigest()
        return cls(
            str(src), str(dst), str(st.st_ino), st.st_size, st.st_mtime_ns, sha, str(st.st_dev)
        )

    def matches(self, path: Path) -> bool:
        if not path.is_file() or path.resolve() != path:
            return False
        st = path.stat()
        if (str(st.st_ino), st.st_size, st.st_mtime_ns) != (self.ino, self.size, self.stamp):
            return False
        if not self.sha:  # Original journal stored only inode, size and timestamp.
            return True
        return self.dev == str(st.st_dev) and self.sha == Move.inspect(path, path).sha


class MoveLedger:
    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "CREATE TABLE IF NOT EXISTS moves(batch TEXT, src TEXT, dst TEXT,"
                "ino TEXT, size INTEGER, stamp INTEGER)"
            )
            fields = {r[1] for r in db.execute("PRAGMA table_info(moves)")}
            if "state" not in fields:
                if db.execute("SELECT 1 FROM moves LIMIT 1").fetchone():
                    backup = self.path.with_name(f"file-moves.before-receipts.{uuid4().hex}.db")
                    with (
                        closing(sqlite3.connect(self.path)) as src,
                        closing(sqlite3.connect(backup)) as dest,
                    ):
                        src.backup(dest)
                        if dest.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                            raise ValueError("Could not verify file journal backup.")
                db.execute("ALTER TABLE moves ADD COLUMN state TEXT DEFAULT 'legacy'")
                db.execute("ALTER TABLE moves ADD COLUMN sha TEXT DEFAULT ''")
                db.execute("ALTER TABLE moves ADD COLUMN dev TEXT DEFAULT ''")
            db.execute(
                "CREATE TABLE IF NOT EXISTS move_approvals(batch TEXT PRIMARY KEY,"
                " digest TEXT NOT NULL, approved INTEGER DEFAULT 0, expires REAL NOT NULL)"
            )
            if "expires" not in {r[1] for r in db.execute("PRAGMA table_info(move_approvals)")}:
                db.execute("ALTER TABLE move_approvals ADD COLUMN expires REAL DEFAULT 0")
            yield db

    def prepare(self, batch: str, moves: Sequence[Move]) -> str:
        rows = [astuple(move) for move in moves]
        digest = hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()
        with self.connect() as db:
            saved = db.execute(
                "SELECT digest FROM move_approvals WHERE batch=?", (batch,)
            ).fetchone()
            if saved:
                if saved[0] != digest:
                    raise ValueError("The files changed. Request a new preview.")
            else:
                db.execute(
                    "INSERT INTO move_approvals VALUES (?,?,0,?)", (batch, digest, time() + 600)
                )
                db.executemany(
                    "INSERT INTO moves(batch,src,dst,ino,size,stamp,sha,dev,state)"
                    " VALUES (?,?,?,?,?,?,?,?,'preview')",
                    [(batch, *row) for row in rows],
                )
        return digest

    def approve(self, batch: str, digest: str) -> None:
        check_effect()
        with self.connect() as db:
            if not db.execute(
                "UPDATE move_approvals SET approved=1 WHERE batch=? AND digest=? "
                "AND (approved=1 OR expires>=?)",
                (batch, digest, time()),
            ).rowcount:
                raise ValueError("Proposal changed or expired. Request a new preview.")
            db.execute("UPDATE moves SET state='ready' WHERE batch=? AND state='preview'", (batch,))

    def rows(self, batch: str) -> list[sqlite3.Row]:
        with self.connect() as db:
            return db.execute(
                "SELECT rowid,* FROM moves WHERE batch=? ORDER BY rowid", (batch,)
            ).fetchall()

    def batches(self) -> list[str]:
        with self.connect() as db:
            return [
                r[0]
                for r in db.execute(
                    "SELECT batch FROM moves WHERE state!='preview' GROUP BY batch "
                    "ORDER BY max(rowid) DESC LIMIT 20"
                )
            ]

    @staticmethod
    def classify(move: Move, state: str) -> str:
        a, b = Path(move.src), Path(move.dst)
        if state in {"preview", "restored", "blocked", "unknown"}:
            return state
        reverse = state == "restoring"
        if reverse:
            a, b = b, a
        if a.resolve() != a or b.resolve() != b:
            return "unknown"
        src, dst = move.matches(a), move.matches(b)
        if state in {"moved", "legacy"}:
            return "moved" if dst and not a.exists() else "unknown"
        if state == "ready":
            return state if src and not b.exists() else "blocked"
        if not a.exists() and dst:
            return "restored" if reverse else "moved"
        if src and (not b.exists() or (dst and a.samefile(b))):
            return state
        return "unknown"

    @staticmethod
    def from_row(row: sqlite3.Row) -> Move:
        return Move(*(row[k] for k in ("src", "dst", "ino", "size", "stamp", "sha", "dev")))

    def reconcile(self, batch: str) -> list[sqlite3.Row]:
        with self.connect() as db:
            for row in db.execute("SELECT rowid,* FROM moves WHERE batch=?", (batch,)).fetchall():
                try:
                    state = self.classify(self.from_row(row), row["state"])
                except OSError:
                    state = "unknown"
                db.execute("UPDATE moves SET state=? WHERE rowid=?", (state, row["rowid"]))
        return self.rows(batch)

    def transfer(self, batch: str, undo: bool, selected: int | None = None) -> int:
        count = 0
        for item in self.rows(batch):
            key = item["rowid"]
            if selected is not None and key != selected:
                continue
            # Commit intent before the filesystem effect. The following transaction serializes
            # effect writers, even when a different backend opens the same journal.
            with self.connect() as db:
                if undo:
                    db.execute(
                        "UPDATE moves SET state='restoring' WHERE rowid=? "
                        "AND state IN ('moved','legacy')",
                        (key,),
                    )
                elif item["state"] == "ready":
                    current = self.classify(self.from_row(item), "ready")
                    db.execute(
                        "UPDATE moves SET state=? WHERE rowid=? AND state='ready'",
                        ("moving" if current == "ready" else current, key),
                    )
            with self.connect() as db:
                row = db.execute("SELECT * FROM moves WHERE rowid=?", (key,)).fetchone()
                move = self.from_row(row)
                state = self.classify(move, row["state"])
                intended, final = ("restoring", "restored") if undo else ("moving", "moved")
                if state == intended:
                    a, b = (
                        (Path(move.dst), Path(move.src))
                        if undo
                        else (Path(move.src), Path(move.dst))
                    )
                    try:
                        check_effect()
                        b.parent.mkdir(exist_ok=True)
                        if not b.exists():
                            os.link(a, b)
                        if not a.samefile(b) or not move.matches(a):
                            raise OSError("Source changed")
                        check_effect()
                        a.unlink()
                        state = self.classify(move, intended)
                    except OSError:
                        state = "unknown"
                db.execute("UPDATE moves SET state=? WHERE rowid=?", (state, key))
                if state == final:
                    count += 1
        return count
