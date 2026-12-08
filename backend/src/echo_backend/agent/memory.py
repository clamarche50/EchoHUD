import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, closing
from pathlib import Path

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from echo_backend.foreground import action_id, check_effect


@asynccontextmanager
async def checkpoints(directory: Path) -> AsyncIterator[AsyncSqliteSaver]:
    directory.mkdir(parents=True, exist_ok=True)
    async with AsyncSqliteSaver.from_conn_string(str(directory / "conversation.db")) as saver:
        yield saver


class Notes:
    def __init__(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / "notes.db"
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS notes USING fts5(markdown)")

    def save_note(self, markdown: str) -> str:
        """Save a Markdown note in the local searchable notebook."""
        if not markdown.strip():
            raise ValueError("The note is empty")
        with closing(sqlite3.connect(self.path)) as db, db:
            check_effect()
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "CREATE TABLE IF NOT EXISTS note_receipts(id TEXT PRIMARY KEY, note INTEGER)"
            )
            key = action_id.get()
            if key:
                previous = db.execute(
                    "SELECT note,markdown FROM note_receipts JOIN notes "
                    "ON notes.rowid=note WHERE id=?",
                    (key,),
                ).fetchone()
                if previous:
                    if previous[1] != markdown:
                        raise ValueError("Note approval changed. Request a fresh preview.")
                    return f"Saved note {previous[0]}"
            check_effect()
            row = db.execute("INSERT INTO notes(markdown) VALUES (?)", (markdown,))
            if key:
                db.execute("INSERT INTO note_receipts VALUES (?,?)", (key, row.lastrowid))
            return f"Saved note {row.lastrowid}"

    def delete_note(self, rowid: int) -> bool:
        with closing(sqlite3.connect(self.path)) as db, db:
            check_effect()
            return db.execute("DELETE FROM notes WHERE rowid=?", (rowid,)).rowcount > 0

    def search_notes(self, phrase: str) -> str:
        """Find notes containing the given words as a phrase."""
        query = '"' + phrase.replace('"', '""') + '"'
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute(
                "SELECT markdown FROM notes WHERE notes MATCH ? ORDER BY rank LIMIT 8", (query,)
            )
            return "\n".join(row[0] for row in rows) or "No matching notes."
