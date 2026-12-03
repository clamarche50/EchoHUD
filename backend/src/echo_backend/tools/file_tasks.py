import asyncio
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import date, datetime
from functools import partial
from pathlib import Path
from typing import Literal
from uuid import uuid4

from platformdirs import user_desktop_path, user_documents_path, user_downloads_path

from echo_backend.tools.cards import Cards, click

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
    matches: list[tuple[float, Path]] = []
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
            if not all(t in name.casefold() for t in terms) or (
                extension and p.suffix.lower() != "." + extension.lower().lstrip(".")
            ):
                continue
            try:
                if p.is_symlink() or not p.is_file():
                    continue
                st = p.stat()
            except OSError:
                continue
            stamp = getattr(st, "st_birthtime", st.st_mtime)
            if target is None or datetime.fromtimestamp(stamp).date() == target:
                matches.append((stamp, p))
    return [p for _, p in sorted(matches, reverse=True)[:5]]


class FileTasks:
    def __init__(self, cards: Cards, directory: Path) -> None:
        self.cards = cards
        self.journal = directory / "file-moves.db"

    async def find_files(
        self, name: str = "", folder: Folder = "Downloads", extension: str = "", day: str = ""
    ) -> str:
        """Find files by filename words, extension and optional local YYYY-MM-DD."""
        paths = await asyncio.to_thread(find, folder_path(folder), name, extension, day)
        for p in paths:
            buttons = {"Show in folder": click(partial(open_item, p, True))}
            if p.suffix.lower() in DOCUMENTS:
                buttons = {"Open": click(partial(open_item, p)), **buttons}
            self.cards.show(p.name, str(p), buttons)
        return "\n".join(str(p) for p in paths) or "No files matched those clues."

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
        moves = []
        for src in sorted(root.iterdir()):
            if not src.match(pattern) or src.is_symlink() or not src.is_file():
                continue
            st = src.stat()
            sub = (
                datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m")
                if group == "month"
                else src.suffix[1:].lower() or "Other"
            )
            dst = root / sub / src.name
            if not dst.exists() and dst.resolve() == dst:
                moves.append((str(src), str(dst), str(st.st_ino), st.st_size, st.st_mtime_ns))
        if not moves:
            return "No matching files can be moved."
        batch = uuid4().hex

        async def apply(_: str) -> str:
            with closing(sqlite3.connect(self.journal)) as db, db:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS moves "
                    "(batch TEXT, src TEXT, dst TEXT, ino TEXT, size INTEGER, stamp INTEGER)"
                )
                db.executemany(
                    "INSERT INTO moves VALUES (?,?,?,?,?,?)", [(batch, *row) for row in moves]
                )
            count = await asyncio.to_thread(self.transfer, batch, False)
            if count:
                self.offer_undo(batch)
            return f"Moved {count} of {len(moves)} files."

        body = "\n".join(f"{Path(s).name} → {Path(d).relative_to(root)}" for s, d, *_ in moves)
        self.cards.show(f"Move {len(moves)} files in {folder}?", body, {"Approve moves": apply})
        return "Review the exact file moves in the HUD and approve or cancel."

    def transfer(self, batch: str, undo: bool) -> int:
        count = 0
        with closing(sqlite3.connect(self.journal)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            for row, src, dst, ino, size, stamp in db.execute(
                "SELECT rowid,src,dst,ino,size,stamp FROM moves WHERE batch=?",
                (batch,),
            ).fetchall():
                a, b = (Path(dst), Path(src)) if undo else (Path(src), Path(dst))
                try:
                    if a.resolve() != a or b.resolve() != b:
                        raise OSError("Path changed")
                    stat = a.stat()
                    if (str(stat.st_ino), stat.st_size, stat.st_mtime_ns) != (ino, size, stamp):
                        raise OSError("File changed")
                    b.parent.mkdir(exist_ok=True)
                    # Recover an interrupted link/unlink pair without overwriting another file.
                    if not (undo and b.exists() and a.samefile(b)):
                        os.link(a, b)
                    try:
                        a.unlink()
                    except OSError:
                        if not undo and a.exists() and a.samefile(b):
                            b.unlink()
                        raise
                    count += 1
                    if undo:
                        db.execute("DELETE FROM moves WHERE rowid=?", (row,))
                except OSError:
                    if not undo:
                        db.execute("DELETE FROM moves WHERE rowid=?", (row,))
        return count

    def offer_undo(self, batch: str) -> None:
        async def undo(_: str) -> str:
            count = await asyncio.to_thread(self.transfer, batch, True)
            return f"Restored {count} files to their original locations."

        self.cards.show(
            "Undo file organization",
            "Restore unchanged files where the original name is available.",
            {"Undo": undo},
        )

    async def undo_file_organization(self) -> str:
        """Offer undo for the last saved file organization batch, including after restart."""
        if self.journal.exists():
            with closing(sqlite3.connect(self.journal)) as db:
                row = db.execute("SELECT batch FROM moves ORDER BY rowid DESC LIMIT 1").fetchone()
            if row:
                self.offer_undo(row[0])
                return "Choose Undo in the HUD."
        return "No saved file moves to undo."
