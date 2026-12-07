"""Local document operations bound to a task's explicitly selected sources."""

import asyncio
import difflib
import hashlib
import json
import os
import re
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from time import time
from typing import Literal, cast
from uuid import uuid4

from echo_backend.capabilities import diagnostics
from echo_backend.config import Config
from echo_backend.documents import Document, facts, read_selected, validate_draft
from echo_backend.drafts import alternatives
from echo_backend.foreground import check_effect
from echo_backend.protocol import TaskWorkRequest
from echo_backend.routines import Recipe, Routine
from echo_backend.tools.cards import Cards

RECIPES = {"compare", "checklist", "pack"}
SCHEMA = 1


@dataclass(frozen=True)
class WatchNotice:
    message: str
    announce: bool


class TaskWork:
    def __init__(self, data: Path, cards: Cards, config: Config) -> None:
        self.data, self.cards, self.config = data, cards, config
        self.lock = asyncio.Lock()

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.data / "selected-work.db")) as db, db:
            db.row_factory = sqlite3.Row
            db.executescript("""
                CREATE TABLE IF NOT EXISTS selection(pos INTEGER PRIMARY KEY,
                    path TEXT UNIQUE,sha TEXT);
                CREATE TABLE IF NOT EXISTS recipes(name TEXT PRIMARY KEY,
                    version INTEGER,scope TEXT);
                CREATE TABLE IF NOT EXISTS recipe_terms(name TEXT PRIMARY KEY,terms TEXT);
                CREATE TABLE IF NOT EXISTS receipts(id TEXT PRIMARY KEY,kind TEXT,scope TEXT,
                    destination TEXT,state TEXT);
                CREATE TABLE IF NOT EXISTS watches(path TEXT PRIMARY KEY,sha TEXT,expires REAL,
                    checked REAL,status TEXT);
                CREATE TABLE IF NOT EXISTS watch_policy(path TEXT PRIMARY KEY,announce INTEGER);
                CREATE TABLE IF NOT EXISTS aliases(name TEXT PRIMARY KEY,path TEXT);
                CREATE TABLE IF NOT EXISTS meeting(id INTEGER PRIMARY KEY,notes TEXT);
                CREATE TABLE IF NOT EXISTS preferences(kind TEXT PRIMARY KEY,
                    items TEXT,rev INTEGER);
            """)
            yield db

    def selected(self) -> list[tuple[str, str]]:
        with self.connection() as db:
            return [(r[0], r[1]) for r in db.execute("SELECT path,sha FROM selection ORDER BY pos")]

    def select(self, paths: list[str]) -> str:
        if len(paths) > 8 or len(set(paths)) != len(paths):
            raise ValueError("Select up to eight distinct local files.")
        rows = []
        for path in paths:
            target, data = read_selected(path)
            rows.append((str(target), hashlib.sha256(data).hexdigest()))
        check_effect()
        with self.connection() as db:
            db.execute("DELETE FROM selection")
            db.executemany(
                "INSERT INTO selection VALUES(?,?,?)", [(i, *row) for i, row in enumerate(rows)]
            )
            db.execute("DELETE FROM aliases WHERE path NOT IN (SELECT path FROM selection)")
            db.execute("DELETE FROM watches WHERE path NOT IN (SELECT path FROM selection)")
            db.execute("DELETE FROM watch_policy WHERE path NOT IN (SELECT path FROM watches)")
        return f"Selected {len(rows)} files for this task."

    def sources(self) -> list[Document]:
        selected = self.selected()
        if not selected:
            raise ValueError("Select files in the HUD first.")
        docs = [Document.load(p) for p, _ in selected]
        if any(d.sha != sha for d, (_, sha) in zip(docs, selected, strict=True)):
            raise ValueError("A selected file changed. Review and select it again.")
        return docs

    @staticmethod
    def scope(docs: list[Document]) -> str:
        return json.dumps([(str(d.path), d.sha) for d in docs], ensure_ascii=False)

    def verify(self, scope: str) -> None:
        if json.dumps(self.selected(), ensure_ascii=False) != scope:
            raise ValueError("The task selection changed. Review it again.")
        for path, digest in self.selected():
            if hashlib.sha256(read_selected(path)[1]).hexdigest() != digest:
                raise ValueError("Source changed. Request a new preview.")

    @staticmethod
    def evidence(docs: list[Document], recipe: str, terms: list[str]) -> str:
        lines = [f"{d.path.name} · {d.status} · SHA-256 {d.sha}" for d in docs]
        if recipe == "compare":
            if len(docs) != 2:
                raise ValueError("Select two files for comparison.")
            for doc in docs:
                for anchor, line in [(a, t) for a, t in doc.anchors if facts(t)][:18]:
                    lines.append(f"{doc.path.name}, {anchor}: {line[:400]}")
            a, b = docs
            matcher = difflib.SequenceMatcher(
                None,
                [t for _, t in a.anchors][:300],
                [t for _, t in b.anchors][:300],
                autojunk=False,
            )
            for op, old_start, old_end, new_start, new_end in [
                x for x in matcher.get_opcodes() if x[0] != "equal"
            ][:12]:
                for doc, chunk in (
                    (a, a.anchors[old_start:old_end]),
                    (b, b.anchors[new_start:new_end]),
                ):
                    if chunk:
                        anchor, text = chunk[0]
                        lines.append(f"{op} · {doc.path.name}, {anchor}: {text[:220]}")
            lines.append("Differences in meaning and conflicting values need review.")
        elif recipe == "checklist":
            instructions = docs[0]
            evidence = docs[1:]
            for anchor, line in instructions.anchors:
                if len(lines) > 40:
                    break
                if re.search(r"\b(?:must|required|doit|requis|fournir)\b", line, re.I):
                    lines.append(f"Candidate · {instructions.path.name}, {anchor}: {line[:220]}")
                    if not terms:
                        lines.append(
                            "Needs review. Confirm a required filename or literal in the checklist."
                        )
            if not terms:
                lines.append(
                    "Enter confirmed requirements, one literal or exact filename per line."
                )
            for term in terms:
                matches = [
                    f"{d.path.name}, {anchor}"
                    for d in evidence
                    for anchor, txt in d.anchors
                    if term.casefold() in txt.casefold()
                ][:4]
                names = [d.path.name for d in evidence if d.path.name.casefold() == term.casefold()]
                count = re.fullmatch(r"count\s+(\.\w+)\s*=\s*(\d+)", term, re.I)
                if count:
                    files = [
                        d.path.name
                        for d in evidence
                        if d.path.suffix.casefold() == count[1].casefold()
                    ]
                    lines.append(
                        f"{term}: {'verified' if len(files) == int(count[2]) else 'needs review'}"
                        f" · {len(files)} in selection · " + ", ".join(files)
                    )
                    continue
                size = re.fullmatch(r"size\s+(.+?)\s*<=\s*(\d+)\s*bytes", term, re.I)
                if size:
                    for d in evidence:
                        if d.path.name.casefold() == size[1].casefold():
                            n = d.path.stat().st_size
                            lines.append(
                                f"{term}: {'verified' if n <= int(size[2]) else 'needs review'}"
                                f" · {d.path.name}, {n} bytes"
                            )
                            break
                    else:
                        lines.append(f"{term}: missing from selection")
                    continue
                citations = names + matches
                state = (
                    "verified filename"
                    if names
                    else "verified literal"
                    if matches
                    else "unreadable evidence / needs review"
                    if any(d.status != "readable" for d in evidence)
                    else "missing from selection"
                )
                lines.append(
                    f"{term}: {state}" + (" — " + ", ".join(citations) if citations else "")
                )
        return "\n".join(lines)

    def receipt(self, key: str, kind: str, scope: str, dest: Path, state: str) -> None:
        with self.connection() as db:
            db.execute(
                "INSERT INTO receipts VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE "
                "SET state=excluded.state",
                (key, kind, scope, str(dest), state),
            )

    def publish_files(self, key: str, kind: str, scope: str, files: dict[str, bytes]) -> str:
        self.verify(scope)
        root = self.data / "exports"
        dest = root / key
        if root.resolve() != root or dest.resolve() != dest:
            raise ValueError("The output directory changed.")
        manifest = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
        if len({s.casefold() for s in files}) != len(files) or "manifest.json" in {
            s.casefold() for s in files
        }:
            raise ValueError("Duplicate or reserved output filename.")
        with self.connection() as db:
            row = db.execute("SELECT * FROM receipts WHERE id=?", (key,)).fetchone()
        if row and (row["scope"] != scope or row["kind"] != kind):
            raise ValueError("The receipt belongs to a different proposal.")
        if not row and dest.exists():
            raise ValueError("Output already exists. Request a new preview.")
        check_effect()
        self.receipt(key, kind, scope, dest, "in progress")
        dest.mkdir(parents=True, exist_ok=row is not None)
        expected = {
            **files,
            "manifest.json": json.dumps(manifest, indent=2, ensure_ascii=False).encode(),
        }
        if set(p.name for p in dest.iterdir()) - expected.keys():
            raise ValueError("Unexpected output files. Review the incomplete receipt.")
        for name, data in expected.items():
            path = dest / name
            if path.resolve() != path or path.parent != dest:
                raise ValueError("Output path changed.")
            check_effect()
            if not path.exists():
                with path.open("xb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
            if not path.is_file() or path.stat().st_size != len(data) or path.read_bytes() != data:
                raise ValueError("Output differs. Existing content was preserved.")
        self.receipt(key, kind, scope, dest, "verified")
        return f"Verified {len(files)} files and manifest in {dest}."

    async def execute(self, recipe: Recipe, terms: list[str], *, routine: bool = False) -> str:
        if recipe not in RECIPES:
            raise ValueError("Unsupported local routine.")
        docs = await asyncio.to_thread(self.sources)
        scope = self.scope(docs)

        def saved_contract() -> Routine:
            with self.connection() as db:
                saved = db.execute("SELECT version FROM recipes WHERE name=?", (recipe,)).fetchone()
                stored = db.execute(
                    "SELECT terms FROM recipe_terms WHERE name=?", (recipe,)
                ).fetchone()
            if not saved or saved[0] != SCHEMA:
                raise ValueError("Rehearse this version before running the routine.")
            return Routine(name=recipe, requirements=tuple(json.loads(stored[0]) if stored else []))

        contract = saved_contract() if routine else Routine(name=recipe, requirements=tuple(terms))
        terms = list(contract.requirements)
        signature = contract.signature
        deadline = time() + 600

        def fresh() -> None:
            if time() > deadline or (routine and saved_contract().signature != signature):
                raise ValueError("The rehearsal expired or changed. Review this run again.")
            self.verify(scope)

        body = "\n".join(contract.steps) + "\n\n" + self.evidence(docs, recipe, terms)
        key = uuid4().hex
        dest = self.data / "exports" / key

        async def save(_: str) -> str:
            await asyncio.to_thread(self.verify, scope)
            with self.connection() as db:
                db.execute("INSERT OR REPLACE INTO recipes VALUES (?,?,?)", (recipe, SCHEMA, scope))
                db.execute(
                    "INSERT OR REPLACE INTO recipe_terms VALUES (?,?)", (recipe, json.dumps(terms))
                )
            return f"Saved {recipe} routine for this task. Each run reviews the new sources."

        if recipe == "pack":
            if len({d.path.name.casefold() for d in docs}) != len(docs):
                raise ValueError("Select files with distinct names for this pack.")

            async def publish(_: str) -> str:
                def copy() -> str:
                    fresh()
                    data = {d.path.name: read_selected(str(d.path))[1] for d in docs}
                    if any(hashlib.sha256(data[d.path.name]).hexdigest() != d.sha for d in docs):
                        raise ValueError("Source changed before copying.")
                    return self.publish_files(key, recipe, scope, data)

                result = await asyncio.to_thread(copy)
                self.cards.show("Document pack receipt", result, {"Save pack routine": save})
                return result

            self.cards.show(
                "Review document pack",
                body
                + "\n\n"
                + "\n".join(str(dest / d.path.name) for d in docs)
                + "\n"
                + str(dest / "manifest.json"),
                {"Create verified pack": publish},
            )
        else:

            async def run_review(_: str) -> str:
                await asyncio.to_thread(fresh)
                self.cards.show("Document " + recipe, body, {"Save routine": save})
                return "Evidence is in the HUD."

            if routine:
                self.cards.show("Rehearse " + recipe, body, {"Run on these files": run_review})
            else:
                return await run_review("")
        return "Review the selected files and proposed outputs in the HUD."

    async def drafts(self, literals: list[str]) -> str:
        docs = await asyncio.to_thread(self.sources)
        if len(docs) != 1 or docs[0].status != "readable" or docs[0].path.suffix.lower() == ".pdf":
            raise ValueError("Select one readable UTF-8 text, Markdown or CSV source.")
        doc = docs[0]
        scope = self.scope(docs)
        raw = (await asyncio.to_thread(read_selected, str(doc.path)))[1]
        if hashlib.sha256(raw).hexdigest() != doc.sha:
            raise ValueError("The source changed.")
        original = raw.decode("utf-8-sig")
        csv_file = doc.path.suffix.lower() == ".csv"
        drafts = await alternatives(self.config, original, literals)
        for style, draft in drafts.items():

            async def review(text: str, name: str = style) -> str:
                validate_draft(original, text, literals, csv_file)
                await asyncio.to_thread(self.verify, scope)
                key = uuid4().hex
                filename = f"{doc.path.stem}-{name.lower()}{doc.path.suffix}"

                async def adopt(_: str) -> str:
                    return await asyncio.to_thread(
                        self.publish_files, key, "draft", scope, {filename: text.encode()}
                    )

                self.cards.show(
                    "Adopt " + name,
                    f"{self.data / 'exports' / key / filename}\n\n"
                    + "\n".join(
                        difflib.unified_diff(
                            original.splitlines(),
                            text.splitlines(),
                            fromfile=doc.path.name,
                            tofile=filename,
                            lineterm="",
                        )
                    ),
                    {"Save this version": adopt},
                )
                return "Protected values passed. Review this version before saving."

            self.cards.show(
                style + " draft · " + doc.sha[:10],
                draft,
                {"Review adoption": review},
                editable=True,
            )
        return "Both drafts are ready to edit and review."

    def watch(self, hours: int, announce: bool = False) -> str:
        selected = self.selected()
        if not 1 <= hours <= 168 or not selected:
            raise ValueError("Select files and choose an expiry within one week.")
        now = time()
        with self.connection() as db:
            db.executemany(
                "INSERT OR REPLACE INTO watches VALUES (?,?,?,?,?)",
                [(p, sha, now + 3600 * hours, now, "watching") for p, sha in selected],
            )
            db.executemany(
                "INSERT OR REPLACE INTO watch_policy VALUES (?,?)",
                [(p, int(announce)) for p, _ in selected],
            )
        return "Watching the selected files while this task is active."

    def poll_watches(self) -> list[WatchNotice]:
        now = time()
        with self.connection() as db:
            db.execute("DELETE FROM watches WHERE expires<=?", (now,))
            db.execute("DELETE FROM watch_policy WHERE path NOT IN (SELECT path FROM watches)")
            rows = db.execute(
                "SELECT watches.*,watch_policy.announce FROM watches "
                "LEFT JOIN watch_policy USING(path) WHERE status='watching'"
            ).fetchall()
        notices = []
        for row in rows:
            try:
                sha = hashlib.sha256(read_selected(row["path"])[1]).hexdigest()
                state = "changed" if sha != row["sha"] else "watching"
            except (ValueError, OSError):
                state = "unavailable"
            with self.connection() as db:
                changed = db.execute(
                    "UPDATE watches SET status=?,checked=? WHERE path=? AND sha=? "
                    "AND status='watching' AND expires>?",
                    (state, now, row["path"], row["sha"], time()),
                ).rowcount
            if changed and (state != "watching" or now - row["checked"] > 180):
                message = (
                    f"{Path(row['path']).name}: {state}. Last checked "
                    f"{datetime.fromtimestamp(row['checked'], UTC).isoformat(timespec='seconds')}."
                )
                if now - row["checked"] > 180:
                    message += " Changes between checks could not be observed."
                notices.append(WatchNotice(message, bool(row["announce"])))
        return notices

    def history(self) -> str:
        with self.connection() as db:
            rows = db.execute(
                "SELECT kind,state,destination FROM receipts ORDER BY rowid DESC LIMIT 20"
            )
            return "\n".join(" · ".join(r) for r in rows) or "No document receipts for this task."

    def alias(self, name: str, position: int) -> str:
        name = name.casefold().strip()
        if not name or len(name) > 80:
            raise ValueError("Use a short resource alias.")
        rows = self.selected()
        with self.connection() as db:
            if position == 0:
                db.execute("DELETE FROM aliases WHERE name=?", (name,))
                return "Alias removed."
            if not 1 <= position <= len(rows):
                raise ValueError("Choose a displayed file number.")
            db.execute("INSERT OR REPLACE INTO aliases VALUES (?,?)", (name, rows[position - 1][0]))
        return "Saved the alias for this task."

    def preferences(self, kind: str) -> list[str]:
        if not (self.data / "selected-work.db").exists():
            return []
        with self.connection() as db:
            row = db.execute("SELECT items FROM preferences WHERE kind=?", (kind,)).fetchone()
        return list(json.loads(row[0])) if row else []

    async def control(self, req: TaskWorkRequest) -> str:
        op = req.action
        if any(len(line) > 200 for line in req.lines) or any(
            len(path) > 2048 for path in req.paths
        ):
            raise ValueError("Shorten the selected paths or text.")
        if op == "select":
            return await asyncio.to_thread(self.select, req.paths)
        if op in {"compare", "checklist", "pack", "routine"}:
            recipe = req.value if op == "routine" else op
            if recipe not in ("compare", "checklist", "pack"):
                raise ValueError("Choose compare, checklist or pack.")
            return await self.execute(cast(Recipe, recipe), req.lines, routine=op == "routine")
        if op == "drafts":
            return await self.drafts(req.lines)
        if op == "forget_routine":
            if req.value not in RECIPES:
                raise ValueError("Choose a saved routine.")
            with self.connection() as db:
                db.execute("DELETE FROM recipes WHERE name=?", (req.value,))
                db.execute("DELETE FROM recipe_terms WHERE name=?", (req.value,))
            return "Removed the saved routine from this task."
        if op == "watch":
            return self.watch(req.number, req.announce)
        if op == "alias":
            return self.alias(req.value, req.number)
        if op == "unwatch":
            with self.connection() as db:
                db.execute("DELETE FROM watches")
                db.execute("DELETE FROM watch_policy")
            return "Stopped this task’s watches."
        if op in {"decision", "vocabulary"}:
            if len(req.lines) > 12 or any(len(line) > 100 for line in req.lines):
                raise ValueError("Keep up to 12 short entries per task.")
            with self.connection() as db:
                if req.lines:
                    db.execute(
                        "INSERT INTO preferences VALUES(?,?,1) ON CONFLICT(kind) DO UPDATE "
                        "SET items=excluded.items,rev=rev+1",
                        (op, json.dumps(req.lines)),
                    )
                else:
                    db.execute("DELETE FROM preferences WHERE kind=?", (op,))
            return "Updated " + op + " for this task."
        if op == "meeting":
            with self.connection() as db:
                if req.value:
                    db.execute("INSERT OR REPLACE INTO meeting VALUES(1,?)", (req.value,))
                record = db.execute("SELECT notes FROM meeting WHERE id=1").fetchone()
            self.cards.show(
                "Meeting re-entry", str(record[0]) if record else "No meeting note saved.", {}
            )
            return "Meeting notes are in the HUD."
        if op == "diagnostics":
            body = await asyncio.to_thread(diagnostics)
            target = self.data / "exports" / f"diagnostics-{uuid4().hex}.txt"

            async def save_report(_: str) -> str:
                if target.parent.resolve() != target.parent:
                    raise ValueError("Export directory changed.")
                check_effect()
                target.parent.mkdir(exist_ok=True)
                with target.open("x", encoding="utf8") as stream:
                    stream.write(body)
                return f"Saved local diagnostics to {target}."

            self.cards.show(
                "Local capabilities",
                body + f"\nLocal report: {target}",
                {"Save diagnostics": save_report},
            )
            return "Local diagnostics are in the HUD."
        if op == "history":
            self.cards.show("Document receipts", self.history(), {})
            return "Receipts are in the HUD."
        if op == "review":
            with self.connection() as db:
                aliases = list(db.execute("SELECT name,path FROM aliases ORDER BY name"))
                recipes = list(db.execute("SELECT name FROM recipes ORDER BY name"))
                watches = list(
                    db.execute("SELECT path,expires,status FROM watches WHERE expires>?", (time(),))
                )
            items = [f"{i}. {path}" for i, (path, _) in enumerate(self.selected(), 1)]
            items += [f"Alias {n}: {p}" for n, p in aliases]
            items += ["Routine: " + r[0] for r in recipes]
            for kind in ("decision", "vocabulary"):
                items.extend(f"{kind}: {value}" for value in self.preferences(kind))
            items += [
                f"Watching {p} until {datetime.fromtimestamp(e, UTC):%Y-%m-%d %H:%M UTC} ({st})"
                for p, e, st in watches
            ]
            self.cards.show("Selected work", "\n".join(items) or "Nothing selected.", {})
            return "Task selection is in the HUD."
        docs = await asyncio.to_thread(self.sources)
        scope = self.scope(docs)
        key = uuid4().hex
        kind = "handoff"
        if op == "resume":
            with self.connection() as db:
                row = db.execute(
                    "SELECT * FROM receipts WHERE state='in progress' AND "
                    "kind IN ('pack','handoff') ORDER BY rowid DESC LIMIT 1"
                ).fetchone()
            if row is None or row["scope"] != scope:
                raise ValueError("No matching incomplete pack for these selected sources.")
            key, kind = row["id"], row["kind"]
        if len({d.path.name.casefold() for d in docs}) != len(docs):
            raise ValueError("Select files with distinct names.")

        async def export(_: str) -> str:
            def publish() -> str:
                files = {d.path.name: read_selected(str(d.path))[1] for d in docs}
                if any(hashlib.sha256(files[d.path.name]).hexdigest() != d.sha for d in docs):
                    raise ValueError("A selected source changed.")
                return self.publish_files(key, kind, scope, files)

            return await asyncio.to_thread(publish)

        dest = self.data / "exports" / key
        self.cards.show(
            "Review local " + kind,
            "\n".join(f"{d.path} → {dest / d.path.name}" for d in docs)
            + f"\n{dest / 'manifest.json'}",
            {"Save verified files": export},
        )
        return "Review the local destination in the HUD."

    async def selected_work(
        self,
        action: Literal["list", "compare", "checklist", "pack", "history"],
        reference: str = "",
    ) -> str:
        """Review this task's explicitly selected documents, aliases, comparison or pack preview."""
        if action == "history":
            return self.history()
        if action == "list":
            with self.connection() as db:
                aliases = dict(db.execute("SELECT name,path FROM aliases"))
            if reference:
                return str(aliases.get(reference.casefold(), "No such alias in this task."))
            return (
                "\n".join(f"{i}. {path}" for i, (path, _) in enumerate(self.selected(), 1))
                or "No selected files."
            )
        return await self.execute(action, [reference] if reference else [])
