import asyncio
import os
import subprocess
import sys
from collections.abc import Callable
from datetime import date, datetime
from functools import partial
from pathlib import Path
from typing import Literal
from uuid import uuid4

from platformdirs import user_desktop_path, user_documents_path, user_downloads_path

from echo_backend.agent.references import DisplayedList, Resource
from echo_backend.foreground import action_id, check_effect
from echo_backend.tools.cards import Cards, Choice, click
from echo_backend.tools.move_ledger import Move, MoveLedger
from echo_backend.tools.move_workflow import advance

Folder = Literal["Downloads", "Documents", "Desktop"]
DOCUMENTS = {
    ".pdf",
    ".txt",
    ".md",
    ".csv",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".gif",
    ".docx",
    ".xlsx",
    ".pptx",
}


def folder_path(folder: Folder) -> Path:
    return {
        "Downloads": user_downloads_path,
        "Documents": user_documents_path,
        "Desktop": user_desktop_path,
    }[folder]().resolve()


def open_item(path: Path, reveal: bool = False) -> str:
    if not path.exists() or path.resolve() != path or path.is_symlink():
        raise ValueError("The original file is unavailable.")
    if not reveal and not path.is_dir() and path.suffix.lower() not in DOCUMENTS:
        raise ValueError("Use Show in folder for this file type.")
    check_effect()
    if reveal and sys.platform == "win32":
        subprocess.Popen(["explorer.exe", "/select,", str(path)])
    elif reveal and sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(path)])
    else:
        target = path.parent if reveal else path
        if sys.platform == "win32":
            os.startfile(target)
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(target)])
    return "Opened in the file manager." if reveal else f"Opened {path.name}."


def find(folder: Path, words: str, extension: str, day: str) -> list[Path]:
    target = date.fromisoformat(day) if day else None
    terms = words.casefold().split()
    literal = Path(words.strip().casefold())
    filename_query = bool(literal.suffix and literal.name == words.strip().casefold())
    matches: list[tuple[float, Path]] = []
    related: list[tuple[float, Path]] = []
    if not folder.is_dir():
        raise ValueError(f"Folder unavailable: {folder}")
    for base, dirs, files in os.walk(folder):
        dirs[:] = [
            d
            for d in dirs
            if not d.startswith(".")
            and not Path(base, d).is_symlink()
            and Path(base, d).resolve() == Path(base, d)
        ]
        for name in files:
            p = Path(base, name)
            if extension and p.suffix.lower() != "." + extension.lower().lstrip("."):
                continue
            bucket = matches
            if filename_query:
                if name.casefold() != literal.name:
                    if (
                        p.suffix.casefold() != literal.suffix
                        or literal.stem not in p.stem.casefold()
                    ):
                        continue
                    bucket = related
            elif not all(t in name.casefold() for t in terms):
                continue
            try:
                if p.is_symlink() or not p.is_file():
                    continue
                st = p.stat()
            except OSError:
                continue
            stamp = getattr(st, "st_birthtime", st.st_mtime)
            if target is None or datetime.fromtimestamp(stamp).date() == target:
                bucket.append((stamp, p))
    return [p for _, p in sorted(matches or related, reverse=True)[:5]]


class FileTasks:
    def __init__(self, cards: Cards, directory: Path) -> None:
        self.cards = cards
        self.journal = directory / "file-moves.db"
        self.ledger = MoveLedger(self.journal)
        # Set by the undo journal so approved moves join the universal "undo that" history.
        self.on_applied: Callable[[str, int], None] | None = None

    async def find_files(
        self, name: str = "", folder: Folder = "Downloads", extension: str = "", day: str = ""
    ) -> str:
        """Find files by filename words, extension and optional local YYYY-MM-DD."""
        paths = await asyncio.to_thread(find, folder_path(folder), name, extension, day)
        resources: list[Resource] = []
        revision = uuid4().hex
        for rank, p in enumerate(paths, 1):
            buttons = {"Show in folder": click(partial(open_item, p, True))}
            if p.suffix.lower() in DOCUMENTS:
                buttons = {"Open": click(partial(open_item, p)), **buttons}
            key = self.cards.show(p.name, str(p), buttons, list_id=revision, position=rank)
            resources.append(Resource(kind="file", title=p.name, target=str(p), card_id=key))
        query = name.strip().casefold()
        approximate = bool(paths and Path(query).suffix and paths[0].name.casefold() != query)
        heading = "No exact filename match. Related files:" if approximate else ""
        return DisplayedList(revision, resources, heading=heading)

    async def organize_files(
        self,
        pattern: str,
        folder: Folder = "Downloads",
        group: Literal["month", "extension"] = "month",
    ) -> str:
        """Preview moving matching files (e.g. Screenshot*.png) into month or extension folders."""
        if not pattern or any(c in pattern for c in "/\\:") or pattern in {".", ".."}:
            raise ValueError("Use a filename pattern without a directory.")
        root = folder_path(folder)
        batch = action_id.get() or uuid4().hex
        previous = await asyncio.to_thread(self.ledger.rows, batch)
        if previous and previous[0]["state"] != "preview":
            return await self.file_outcomes(batch)
        moves: list[Move] = []
        for src in sorted(root.iterdir()):
            if not src.match(pattern) or src.resolve() != src or not src.is_file():
                continue
            st = src.stat()
            sub = (
                datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m")
                if group == "month"
                else src.suffix[1:].lower() or "Other"
            )
            dst = root / sub / src.name
            if not dst.exists() and dst.resolve() == dst:
                if len(moves) >= 100:
                    raise ValueError("Narrow the pattern to at most 100 files.")
                moves.append(await asyncio.to_thread(Move.inspect, src, dst))
        if not moves:
            return "No matching files can be moved."
        digest = await asyncio.to_thread(self.ledger.prepare, batch, moves)

        await asyncio.to_thread(advance, self.ledger, batch, digest, approve=False)

        async def apply(_: str) -> str:
            count = await asyncio.to_thread(advance, self.ledger, batch, digest, approve=True)
            if count:
                self.offer_undo(batch)
                if self.on_applied:
                    self.on_applied(batch, count)
            return f"Moved {count} of {len(moves)} files. Receipt {batch}."

        body = "\n".join(f"{Path(m.src).name} → {Path(m.dst).relative_to(root)}" for m in moves)
        self.cards.show(f"Move {len(moves)} files in {folder}?", body, {"Approve moves": apply})
        return "Review the exact file moves in the HUD and approve or cancel."

    def offer_undo(self, batch: str) -> None:
        async def undo(_: str) -> str:
            count = await asyncio.to_thread(self.ledger.transfer, batch, True)
            return f"Restored {count} files to their original locations."

        self.cards.show(
            "Undo file organization",
            "Restore unchanged files where the original name is available.",
            {"Undo": undo},
        )

    async def file_outcomes(self, batch: str = "") -> str:
        """Review file move receipts, resume an interrupted move or undo one unchanged file."""
        batches = await asyncio.to_thread(self.ledger.batches)
        if not batch:
            if not batches:
                return "No approved file moves for this task."
            if len(batches) > 1:
                choices: dict[str, Choice] = {}
                for index, receipt in enumerate(batches, 1):

                    async def inspect(_: str, key: str = receipt) -> str:
                        return await self.file_outcomes(key)

                    choices[f"Inspect {index}"] = inspect
                self.cards.show(
                    "File move history",
                    "\n".join(f"{i}. {key}" for i, key in enumerate(batches, 1)),
                    choices,
                )
                return "Choose a file move receipt in the HUD."
            batch = batches[0]
        rows = await asyncio.to_thread(self.ledger.reconcile, batch)
        if not rows:
            return "No such receipt for this task."
        lines = [f"{row['state']}: {row['src']} → {row['dst']}" for row in rows]
        actions = {}
        for row in rows:
            state = row["state"]
            if state in {"ready", "moving", "restoring", "moved"}:
                undo = state in {"restoring", "moved"}
                key = row["rowid"]

                def apply(reverse: bool = undo, index: int = key) -> str:
                    count = self.ledger.transfer(batch, reverse, index)
                    return "Verified file receipt." if count else "File changed or outcome unknown."

                label = ("Undo " if undo else "Resume ") + Path(row["src"]).name
                actions[label] = click(apply)
        self.cards.show("File outcomes", "\n".join(lines), actions)
        return f"Receipt {batch}. " + "\n".join(lines)

    async def undo_file_organization(self, filename: str = "", receipt: str = "") -> str:
        """Preview undo of a named original file or the last file organization batch."""
        if filename or receipt:
            candidates = []
            for batch in await asyncio.to_thread(self.ledger.batches):
                if receipt and batch != receipt:
                    continue
                for row in await asyncio.to_thread(self.ledger.reconcile, batch):
                    if row["state"] in {"moved", "restoring"} and (
                        not filename or Path(row["src"]).name.casefold() == filename.casefold()
                    ):
                        candidates.append((batch, row))
            if not candidates:
                return "No matching unchanged move in this task."
            if len(candidates) > 1:
                return "Choose the exact move in file outcomes: " + ", ".join(
                    sorted({batch for batch, _ in candidates})
                )
            batch, row = candidates[0]

            def restore() -> str:
                count = self.ledger.transfer(batch, True, row["rowid"])
                return "Restored the selected file." if count else "The file changed. Review again."

            self.cards.show(
                "Undo one file move", f"{row['dst']} → {row['src']}", {"Undo": click(restore)}
            )
            return "Review the original filename and approve Undo in the HUD."
        for batch in await asyncio.to_thread(self.ledger.batches):
            rows = await asyncio.to_thread(self.ledger.reconcile, batch)
            if any(row["state"] in {"moved", "restoring"} for row in rows):
                self.offer_undo(batch)
                return "Choose Undo in the HUD."
        return "No saved file moves to undo."
