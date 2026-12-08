"""Task-owned receipts for registered commands. Only live process handles can be cancelled."""

import asyncio
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Awaitable, Callable, Iterator
from contextlib import closing, contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import psutil
from filelock import FileLock, Timeout

from echo_backend.foreground import action_id, check_effect

current_job: ContextVar[tuple["Jobs", str] | None] = ContextVar("current_job", default=None)


def process_started(pid: int) -> None:
    active = current_job.get()
    if active:
        jobs, key = active
        with jobs.connection() as db:
            db.execute(
                "INSERT OR REPLACE INTO processes VALUES (?,?,?,?)",
                (key, pid, psutil.boot_time(), psutil.Process(pid).create_time()),
            )


def processes_escaped(described: list[str]) -> None:
    """Record processes a command left running after its own cleanup (e.g. a `setsid` daemon)."""
    active = current_job.get()
    if active and described:
        jobs, key = active
        jobs.detached[key] = described


def inputs(root: Path, argv: list[str], database: Path) -> str:
    """Fingerprint Git inputs, untracked contents, command and process environment."""
    digest = hashlib.sha256()
    try:

        def git(*args: str) -> bytes:
            return subprocess.check_output(
                ["git", *args], cwd=root, stderr=subprocess.DEVNULL, timeout=10
            )

        digest.update(git("rev-parse", "--verify", "HEAD"))
        digest.update(git("ls-files", "--stage", "-z"))
        names = git("ls-files", "--modified", "--others", "--exclude-standard", "-z")
        if len(names) > 1_000_000:
            return ""
        total = 0
        for name in sorted(set(names.split(b"\0")) - {b""}):
            path = root / os.fsdecode(name)
            if path == database or path == Path(str(database) + "-journal"):
                continue
            if path.resolve() != path or not path.is_relative_to(root):
                return ""
            digest.update(name + b"\0")
            if path.is_file():
                total += path.stat().st_size
                if total > 64 * 1024**2:
                    return ""
                with path.open("rb") as f:
                    digest.update(hashlib.file_digest(f, "sha256").digest())
            else:
                digest.update(b"absent")
        exe = Path(shutil.which(argv[0]) or argv[0]).resolve(strict=True)
        digest.update(
            json.dumps(
                [
                    str(root),
                    argv,
                    sys.version,
                    str(exe),
                    exe.stat().st_mtime_ns,
                    sorted(os.environ.items()),
                ]
            ).encode()
        )
        return digest.hexdigest()
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""


class Jobs:
    def __init__(self, data: Path, locks: Path) -> None:
        self.db = data / "command-jobs.db"
        self.locks = locks
        self.live: dict[str, asyncio.Task[str]] = {}
        self.detached: dict[str, list[str]] = {}
        # Notified when a background command fails (for the "Explain failure" Moment).
        self.on_failed: Callable[[Path, list[str], str], None] | None = None

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.db)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute(
                "CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, root TEXT, "
                "command TEXT, started TEXT, state TEXT, identity TEXT, output TEXT,"
                "summary TEXT)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS processes(attempt TEXT PRIMARY KEY,"
                "pid INTEGER,boot REAL,created REAL)"
            )
            yield db

    def receipt(self, key: str) -> str:
        with self.connection() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (key,)).fetchone()
        if row is None:
            return "Unknown job in this task."
        state = row["state"]
        if state == "running" and key not in self.live:
            state = "outcome unknown after restart"
        return f"{key} · {state} · {row['started']} · {row['summary']}\n{row['output']}".strip()

    def recent(self) -> list[str]:
        with self.connection() as db:
            return [r[0] for r in db.execute("SELECT id FROM jobs ORDER BY rowid DESC LIMIT 20")]

    async def verified(self, root: Path, argv: list[str]) -> str:
        if not argv:
            return "No configured check for this project."
        signature = await asyncio.to_thread(inputs, root, argv, self.db)
        with self.connection() as db:
            row = db.execute(
                "SELECT summary FROM jobs WHERE root=? AND command=? AND identity=? "
                "AND identity!='' AND state IN ('passed','failed') "
                "ORDER BY rowid DESC LIMIT 1",
                (str(root), json.dumps(argv), signature),
            ).fetchone()
        return str(row[0]) if row else "No verified check for these inputs and environment."

    def start(
        self, root: Path, argv: list[str], run: Callable[[], Awaitable[tuple[int, str]]]
    ) -> tuple[str, asyncio.Task[str] | None]:
        key = action_id.get() or uuid4().hex
        check_effect()
        with self.connection() as db:
            if db.execute("SELECT 1 FROM jobs WHERE id=?", (key,)).fetchone():
                return key, self.live.get(key)
            self.locks.mkdir(parents=True, exist_ok=True)
            lock = FileLock(
                self.locks / (hashlib.sha256(os.fsencode(str(root))).hexdigest() + ".lock"),
                thread_local=False,
            )
            try:
                lock.acquire(timeout=0)
            except Timeout as exc:
                raise ValueError("A command is already running for this project.") from exc
            stamp = datetime.now(UTC).isoformat(timespec="seconds")
            try:
                db.execute(
                    "INSERT INTO jobs VALUES (?,?,?,?,'running','','','')",
                    (key, str(root), json.dumps(argv), stamp),
                )
                db.commit()
            except BaseException:
                lock.release()
                raise

        async def worker() -> str:
            state, summary, output, signature = "unknown", "Execution outcome unknown.", "", ""
            try:
                before = await asyncio.to_thread(inputs, root, argv, self.db)
                context = current_job.set((self, key))
                try:
                    code, output = await run()
                finally:
                    current_job.reset(context)
                state = "failed" if code else "passed"
                summary = f"{stamp}: {' '.join(argv)} exited {code}."
                if before and before == await asyncio.to_thread(inputs, root, argv, self.db):
                    signature = before
            except asyncio.CancelledError:
                state, summary = "cancelled", "Stopped. Earlier or detached effects need review."
            except (OSError, ValueError, TimeoutError) as exc:
                summary = f"Command ended without a verified exit ({type(exc).__name__})."
            finally:
                if escaped := self.detached.pop(key, None):
                    summary += (
                        f" Still running outside EchoHUD's control: {', '.join(escaped)}."
                        " Review or stop them yourself."
                    )
                with self.connection() as db:
                    db.execute(
                        "UPDATE jobs SET state=?,identity=?,summary=?,output=? WHERE id=?",
                        (state, signature, summary, output, key),
                    )
                if state == "failed" and self.on_failed:
                    self.on_failed(root, argv, output)
            return self.receipt(key)

        task = asyncio.create_task(worker())
        self.live[key] = task

        def release(done: asyncio.Task[str]) -> None:
            if done.cancelled():
                with self.connection() as db:
                    db.execute(
                        "UPDATE jobs SET state='cancelled',summary='Cancelled before dispatch.' "
                        "WHERE id=? AND state='running'",
                        (key,),
                    )
            self.live.pop(key, None)
            lock.release()

        task.add_done_callback(release)
        return key, task

    async def cancel(self, key: str) -> str:
        task = self.live.get(key)
        if task and not task.done():
            check_effect()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        return self.receipt(key)
