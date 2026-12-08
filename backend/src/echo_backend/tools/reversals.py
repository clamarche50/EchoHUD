"""Inverses for built-in tools. A confirm-level tool without one is shown as "not undoable"."""

from __future__ import annotations

import asyncio
import re
import sqlite3
import subprocess
from collections.abc import Mapping
from contextlib import closing
from typing import Any

import pyperclip

from echo_backend.agent.memory import Notes
from echo_backend.foreground import action_id, check_effect
from echo_backend.tools.desktop import Desktop, match_window, windows
from echo_backend.tools.file_tasks import FileTasks
from echo_backend.tools.projects import Projects
from echo_backend.tools.reminders import Reminders
from echo_backend.tools.system_tools import Timers, write_clipboard
from echo_backend.tools.undo import Inverse, Reversal, UndoJournal

MEDIA_OPPOSITES = {
    "volume_up": "volume_down",
    "volume_down": "volume_up",
    "mute": "mute",
    "play_pause": "play_pause",
}


def _clipboard_before(_: Mapping[str, Any]) -> str | None:
    try:
        return str(pyperclip.paste())[:100_000]
    except pyperclip.PyperclipException:
        return None


def _clipboard(args: Mapping[str, Any], before: Any, _: str) -> Inverse | None:
    if before is None or before == args.get("text"):
        return None
    return Inverse("clipboard", {"text": before}, "Restore the previous clipboard")


def _note(_: Mapping[str, Any], __: Any, result: str) -> Inverse | None:
    match = re.fullmatch(r"Saved note (\d+)", result.strip())
    if not match:
        return None
    return Inverse("note_delete", {"rowid": int(match[1])}, "Delete the saved note")


def _reminder(args: Mapping[str, Any], _: Any, result: str) -> Inverse | None:
    key = action_id.get()
    if not key or not result.startswith("Reminder saved"):
        return None
    return Inverse("reminder_delete", {"id": key}, f"Delete the reminder “{args.get('title', '')}”")


def _timer(_: Mapping[str, Any], __: Any, result: str) -> Inverse | None:
    key = action_id.get()
    if not key or not result.startswith("Timer set"):
        return None
    return Inverse("timer_cancel", {"id": key}, "Cancel the timer")


def _media(args: Mapping[str, Any], _: Any, __: str) -> Inverse | None:
    opposite = MEDIA_OPPOSITES.get(str(args.get("action")))
    if opposite is None:
        return None
    label = {
        "volume_up": "Turn the volume back up",
        "volume_down": "Turn the volume back down",
        "mute": "Toggle mute back",
        "play_pause": "Toggle playback back",
    }[opposite]
    return Inverse("media", {"action": opposite}, label)


def _window(args: Mapping[str, Any], _: Any, __: str) -> Inverse | None:
    if args.get("action") != "minimize":
        return None
    return Inverse(
        "window_restore",
        {"title": str(args.get("title", ""))},
        f"Restore the window “{args.get('title', '')}”",
    )


class Reversals:
    """Builds reversals bound to one workbench and registers their handlers on the journal."""

    def __init__(
        self,
        journal: UndoJournal,
        *,
        notes: Notes,
        timers: Timers,
        reminders: Reminders | None = None,
        desktop: Desktop | None = None,
        files: FileTasks | None = None,
        projects: Projects | None = None,
    ) -> None:
        self.journal = journal
        self.notes, self.timers, self.reminders = notes, timers, reminders
        self.desktop, self.files, self.projects = desktop, files, projects
        journal.register("clipboard", self._restore_clipboard)
        journal.register("note_delete", self._delete_note)
        journal.register("timer_cancel", self._cancel_timer)
        journal.register("media", self._media)
        if reminders:
            journal.register("reminder_delete", self._delete_reminder)
        if desktop:
            journal.register("window_restore", self._restore_window)
            journal.register("layout_geometry", self._restore_geometry)
            journal.register("layout_saved", self._restore_saved_layout)
        if files:
            journal.register("file_batch", self._restore_files)
        if projects:
            journal.register("git_uncommit", self._uncommit)

    def for_tool(self, name: str) -> Reversal | None:
        table: dict[str, Reversal] = {
            "write_clipboard": Reversal(_clipboard, _clipboard_before),
            "save_note": Reversal(_note),
            "set_timer": Reversal(_timer),
            "media_control": Reversal(_media),
            "window_control": Reversal(_window),
        }
        if self.reminders:
            table["set_reminder"] = Reversal(_reminder)
        if self.desktop:
            table["window_layout"] = Reversal(self._layout_inverse, self._layout_before)
        if self.projects:
            table["git_commit_staged"] = Reversal(self._commit_inverse, self._commit_before)
        return table.get(name)

    # Handlers. Each re-validates the world before acting and raises when it changed.

    async def _restore_clipboard(self, payload: dict[str, Any]) -> str:
        check_effect()
        await asyncio.to_thread(write_clipboard, str(payload["text"]))
        return "Restored the previous clipboard."

    async def _delete_note(self, payload: dict[str, Any]) -> str:
        if not await asyncio.to_thread(self.notes.delete_note, int(payload["rowid"])):
            raise ValueError("the note was already removed")
        return "Deleted the saved note."

    async def _cancel_timer(self, payload: dict[str, Any]) -> str:
        if self.timers.cancel(str(payload["id"])):
            return "Cancelled the timer."
        return "The timer had already finished or was cancelled."

    async def _media(self, payload: dict[str, Any]) -> str:
        from echo_backend.tools.desktop import media_control

        await asyncio.to_thread(media_control, payload["action"])
        return "Reversed the media change."

    async def _delete_reminder(self, payload: dict[str, Any]) -> str:
        assert self.reminders
        if not await asyncio.to_thread(self.reminders.delete, str(payload["id"])):
            raise ValueError("the reminder was already completed or removed")
        return "Deleted the reminder."

    async def _restore_window(self, payload: dict[str, Any]) -> str:
        def restore() -> str:
            from echo_backend.tools.desktop import _desktop_windows

            window = match_window(str(payload["title"]), _desktop_windows())
            check_effect()
            window.restore(wait=True)
            return "Restored the window."

        return await asyncio.to_thread(restore)

    def _layout_before(self, args: Mapping[str, Any]) -> Any:
        assert self.desktop
        if args.get("action") in {"arrange", "restore"}:
            return {"windows": Desktop.window_geometry()}
        if args.get("action") == "save":
            path = self.desktop.data / "layouts.db"
            if not path.is_file():
                return {"previous": None}
            with closing(sqlite3.connect(path)) as db:
                try:
                    row = db.execute(
                        "SELECT windows FROM layouts WHERE name=?", (str(args.get("name", "")),)
                    ).fetchone()
                except sqlite3.OperationalError:
                    row = None
            return {"previous": row[0] if row else None}
        return None

    def _layout_inverse(self, args: Mapping[str, Any], before: Any, _: str) -> Inverse | None:
        if not isinstance(before, dict):
            return None
        if "windows" in before:
            return Inverse(
                "layout_geometry",
                {"windows": before["windows"]},
                "Put the windows back where they were",
            )
        name = str(args.get("name", ""))
        label = (
            f"Restore the previous “{name}” layout"
            if before.get("previous")
            else f"Forget the saved layout “{name}”"
        )
        return Inverse("layout_saved", {"name": name, "previous": before.get("previous")}, label)

    async def _restore_geometry(self, payload: dict[str, Any]) -> str:
        if not windows():
            raise ValueError("no windows are visible")
        result = await asyncio.to_thread(Desktop.apply_geometry, payload["windows"])
        return result + "."

    async def _restore_saved_layout(self, payload: dict[str, Any]) -> str:
        assert self.desktop
        path = self.desktop.data / "layouts.db"

        def apply() -> str:
            with closing(sqlite3.connect(path)) as db, db:
                check_effect()
                if payload.get("previous"):
                    db.execute(
                        "INSERT OR REPLACE INTO layouts VALUES (?,?)",
                        (payload["name"], payload["previous"]),
                    )
                    return f"Restored the previous {payload['name']} layout."
                db.execute("DELETE FROM layouts WHERE name=?", (payload["name"],))
                return f"Forgot the saved layout {payload['name']}."

        return await asyncio.to_thread(apply)

    async def _restore_files(self, payload: dict[str, Any]) -> str:
        assert self.files
        files = self.files
        count = await asyncio.to_thread(files.ledger.transfer, str(payload["batch"]), True)
        if not count:
            raise ValueError("the moved files changed since the move")
        return f"Restored {count} files to their original locations."

    def journal_file_moves(self, task: str) -> None:
        """Approved file moves happen in a HUD card, so they journal through this hook."""
        assert self.files

        def applied(batch: str, count: int) -> None:
            self.journal.record(
                "files-" + batch,
                "files-" + batch,
                task,
                "organize_files",
                {"batch": batch},
                Inverse("file_batch", {"batch": batch}, f"Move {count} files back"),
            )

        self.files.on_applied = applied

    def _commit_before(self, args: Mapping[str, Any]) -> Any:
        assert self.projects
        root = self.projects.profile(str(args.get("project", "EchoHUD"))).directory
        head = subprocess.run(
            ["git", "rev-parse", "--verify", "HEAD"],
            cwd=root.expanduser(),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return {
            "root": str(root.expanduser().resolve()),
            "parent": head.stdout.strip() if head.returncode == 0 else "",
        }

    def _commit_inverse(self, args: Mapping[str, Any], before: Any, _: str) -> Inverse | None:
        if not isinstance(before, dict) or not before.get("parent"):
            return None  # Never rewrite an initial commit.
        return Inverse(
            "git_uncommit",
            {**before, "message": str(args.get("message", ""))},
            "Undo the commit and keep its changes staged",
        )

    async def _uncommit(self, payload: dict[str, Any]) -> str:
        def apply() -> str:
            root = payload["root"]

            def git(*argv: str) -> str:
                out = subprocess.run(
                    ["git", *argv],
                    cwd=root,
                    capture_output=True,
                    text=True,
                    timeout=20,
                    check=False,
                )
                if out.returncode:
                    raise ValueError("Git could not verify the commit")
                return out.stdout

            parent, *message = git("show", "-s", "--format=%P%n%B", "HEAD").strip().splitlines()
            if (
                parent.split()[:1] != [payload["parent"]]
                or "\n".join(message).strip() != str(payload["message"]).strip()
            ):
                raise ValueError("new commits were made since; nothing was changed")
            check_effect()
            git("reset", "--soft", payload["parent"])
            return "Undid the commit. Its changes are still staged."

        return await asyncio.to_thread(apply)
