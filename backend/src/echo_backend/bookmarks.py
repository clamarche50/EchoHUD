"""Explicit local work bookmarks and read-only resumption briefings."""

import asyncio
import hashlib
import json
import sqlite3
import subprocess
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

from echo_backend.config import Config
from echo_backend.foreground import check_effect
from echo_backend.protocol import BookmarkDraft
from echo_backend.tools import browser, file_tasks
from echo_backend.tools.cards import Choice
from echo_backend.tools.policy import Risk, call_risk, check_command
from echo_backend.tools.projects import project_profiles
from echo_backend.tools.workbench import Workbench
from echo_backend.workspace import Workspace


def fingerprint(spec: str, config: Config, data: Path) -> str:
    """Capture only a user-selected resource. Dirty Git trees need review before reuse."""
    if not spec or len(spec) > 2048 or any(ord(c) < 32 for c in spec):
        raise ValueError("Invalid bookmark resource.")
    if call_risk("project_task", {"target": spec}, True) == Risk.BLOCKED:
        raise ValueError("This resource is blocked by tool policy.")
    if spec.startswith("app:"):
        name = spec[4:].strip().casefold()
        argv = {k.casefold(): v for k, v in config.applications.items()}.get(name)
        if not argv:
            raise ValueError("Select a registered application.")
        check_command(argv)
        return json.dumps(argv, ensure_ascii=False)
    if spec.startswith("project:"):
        name = spec.removeprefix("project:").strip()
        profile = project_profiles(config).get(name.casefold())
        if not profile:
            raise ValueError(f"Unknown registered project {name}.")
        root = profile.directory.expanduser().resolve(strict=True)

        def git(*args: str) -> str:
            result = subprocess.run(
                ["git", "--no-optional-locks", "-C", str(root), *args],
                capture_output=True,
                timeout=5,
                check=False,
            )
            if result.returncode:
                raise ValueError("Git identity is unavailable.")
            return result.stdout.decode(errors="replace").strip()

        head = git("rev-parse", "HEAD")
        branch = git("rev-parse", "--abbrev-ref", "HEAD")
        dirty = bool(git("status", "--porcelain", "--untracked-files=normal"))
        profile_id = hashlib.sha256(profile.model_dump_json().encode()).hexdigest()
        return json.dumps([str(root), branch, head, profile_id, "dirty" if dirty else "clean"])
    if spec.startswith("layout:"):
        path = data / "layouts.db"
        if not path.is_file():
            raise ValueError("Saved layout unavailable.")
        with closing(sqlite3.connect(path)) as db:
            row = db.execute(
                "SELECT windows FROM layouts WHERE name=?", (spec[7:].strip(),)
            ).fetchone()
        if not row:
            raise ValueError("Saved layout unavailable.")
        return hashlib.sha256(str(row[0]).encode()).hexdigest()
    if spec.startswith(("https://", "http://")):
        parsed = urlsplit(spec)
        if (
            not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or any(c.isspace() or c == chr(92) for c in spec)
        ):
            raise ValueError("Use an explicit HTTP(S) address without embedded credentials.")
        _ = parsed.port
        return spec
    path = Path(spec)
    if (
        not path.is_absolute()
        or str(path).startswith(chr(92) * 2)
        or path.resolve(strict=True) != path
        or path.suffix.casefold() not in file_tasks.DOCUMENTS
        or not path.is_file()
    ):
        raise ValueError("Choose a regular local document by its absolute path.")
    stat = path.stat()
    if stat.st_size > 32 * 1024 * 1024:
        raise ValueError("Bookmark file verification supports files up to 32 MiB.")
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    after = path.stat()
    if (stat.st_ino, stat.st_mtime_ns, stat.st_size) != (
        after.st_ino,
        after.st_mtime_ns,
        after.st_size,
    ):
        raise ValueError("The document changed during capture.")
    return f"{stat.st_dev}/{stat.st_ino}/{digest}"


class Bookmarks:
    def __init__(self, workspace: Workspace, config: Config) -> None:
        self.workspace, self.config = workspace, config

    def read(self, key: str, revision: int) -> tuple[str, BookmarkDraft, dict[str, str]]:
        with self.workspace.connection() as db:
            row = db.execute(
                "SELECT task,draft,fingerprints FROM bookmarks WHERE id=? AND revision=?",
                (key, revision),
            ).fetchone()
        if not row:
            raise ValueError("The bookmark changed or was deleted. Select its current revision.")
        return row[0], BookmarkDraft.model_validate_json(row[1]), json.loads(row[2])

    def change(
        self, command: str, task: str, key: str, rev: int, draft: BookmarkDraft | None
    ) -> None:
        digest = self.workspace.command_digest(
            self.workspace.epoch, task, key, rev, draft.model_dump() if draft else None
        )
        with self.workspace.connection() as db:
            if self.workspace.repeated(db, command, digest):
                return
        stamps = {}
        if draft:
            if not draft.title.strip() or not draft.next_step.strip():
                raise ValueError("Supply a bookmark name and next step.")
            if len(set(draft.resources)) != len(draft.resources):
                raise ValueError("Each selected resource should appear once.")
            for spec in draft.resources:
                stamps[spec] = fingerprint(spec, self.config, self.workspace.task_directory(task))
        with self.workspace.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if self.workspace.repeated(db, command, digest):
                return
            if db.execute("SELECT active FROM workspace").fetchone()[0] != task:
                raise ValueError("The active task changed during capture.")
            check_effect()
            if not key:
                if (
                    not draft
                    or rev
                    or db.execute("SELECT count(*) FROM bookmarks").fetchone()[0] >= 100
                ):
                    raise ValueError("Invalid new bookmark or workspace bookmark limit reached.")
                db.execute(
                    "INSERT INTO bookmarks VALUES (?,?,1,?,?,?)",
                    (command, task, draft.title, draft.model_dump_json(), json.dumps(stamps)),
                )
            else:
                if draft:
                    changed = db.execute(
                        "UPDATE bookmarks SET revision=revision+1,title=?,draft=?,"
                        "fingerprints=? WHERE id=? AND task=? AND revision=?",
                        (draft.title, draft.model_dump_json(), json.dumps(stamps), key, task, rev),
                    )
                else:
                    changed = db.execute(
                        "DELETE FROM bookmarks WHERE id=? AND task=? AND revision=?",
                        (key, task, rev),
                    )
                if not changed.rowcount:
                    raise ValueError("Bookmark changed. Review its current revision.")
            db.execute("INSERT INTO commands VALUES (?,?)", (command, digest))
            db.execute("UPDATE workspace SET seq=seq+1")

    def status(self, spec: str, expected: str, data: Path) -> str:
        try:
            actual = fingerprint(spec, self.config, data)
        except (OSError, ValueError, subprocess.SubprocessError, sqlite3.Error):
            return "Missing, blocked or unavailable"
        if actual != expected:
            return "Changed since capture"
        if spec.startswith("project:") and json.loads(actual)[-1] == "dirty":
            return "Uncommitted changes need review"
        if spec.startswith(("http://", "https://")):
            return "Saved address; page contents unverified"
        return "Matches capture"

    def restore_choice(self, key: str, revision: int, spec: str, bench: Workbench) -> Choice:
        async def restore(_text: str) -> str:
            task, _, stamps = self.read(key, revision)
            if task != self.workspace.active:
                raise ValueError("Switch back to the original task.")
            state = await asyncio.to_thread(
                self.status, spec, stamps[spec], self.workspace.task_directory(task)
            )
            if state not in {"Matches capture", "Saved address; page contents unverified"}:
                raise ValueError(state + ". Review the resource and update the bookmark.")
            self.read(key, revision)
            check_effect()
            if spec.startswith("project:"):
                return await bench.projects.project_task("restore", spec[8:].strip())
            if spec.startswith("layout:"):
                return await asyncio.to_thread(bench.desktop.restore_layout, spec[7:].strip())
            try:
                if spec.startswith("app:"):
                    await asyncio.to_thread(bench.desktop.launch_app, spec[4:].strip())
                elif spec.startswith(("http://", "https://")):
                    await asyncio.to_thread(browser.open_chrome, spec)
                else:
                    await asyncio.to_thread(file_tasks.open_item, Path(spec))
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                return f"Launch failed for {spec}: {exc}"
            return f"Open request sent for {spec}. Application display is unverified."

        return restore

    async def review(self, key: str, rev: int, bench: Workbench) -> None:
        task, draft, stamps = self.read(key, rev)
        lines = ["Next step: " + draft.next_step]
        if draft.notes:
            lines.append("Notes: " + draft.notes)
        actions: dict[str, Choice] = {}
        for i, (spec, stamp) in enumerate(stamps.items(), 1):
            state = await asyncio.to_thread(
                self.status, spec, stamp, self.workspace.task_directory(task)
            )
            lines.append(f"{i}. {spec} — {state}")
            if state in {"Matches capture", "Saved address; page contents unverified"}:
                if spec.startswith("project:"):
                    args: Mapping[str, object] = {"action": "restore", "project": spec[8:].strip()}
                    lines.append(
                        bench.projects.preview(args) or "Project configuration unavailable."
                    )
                actions[f"Open {i}"] = self.restore_choice(key, rev, spec, bench)
        self.read(key, rev)
        if self.workspace.active != task:
            raise ValueError("The active task changed during review.")
        self.dismiss(key, bench)
        bench.cards.show(draft.title, "\n".join(lines), actions, transient=True, bookmark_id=key)

    @staticmethod
    def dismiss(key: str, bench: Workbench) -> None:
        for card in list(bench.cards.events.values()):
            if card.bookmark_id == key or card.bookmark_editor == key:
                bench.cards.dismiss(card.card_id)
