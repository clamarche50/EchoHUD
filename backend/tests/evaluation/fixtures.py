"""Closed effect adapters. Production signatures and ranking order come from a fresh registry."""

import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

from langchain_core.tools import StructuredTool

from echo_backend.agent.memory import Notes
from echo_backend.config import Config
from echo_backend.tools.registry import Entry, build_registry
from echo_backend.tools.system_tools import Timers
from echo_backend.tools.workbench import Workbench


class Studio:
    def __init__(self, root: Path, fixture: str, log: Callable[..., None]):
        # Resolved like the real folder_path(): Windows runners use 8.3 short temp paths.
        self.root = root.resolve()
        self.folder = self.root / "Downloads"
        self.folder.mkdir()
        for name in ("invoice-042.pdf", "Screenshot-A.png", "Screenshot-collision.png"):
            (self.folder / name).write_text("synthetic")
        (self.folder / "png").mkdir()
        (self.folder / "png/Screenshot-collision.png").write_text("preserve")
        self.notes = Notes(root)
        self.bench = Workbench(Config.model_construct(), root, lambda _: None)
        self.fixture = fixture
        self.log = log
        self.journal = root / "effects.jsonl"

    def record(self, kind: str, value: Any) -> None:
        with self.journal.open("a", encoding="utf8") as out:
            print(json.dumps({"kind": kind, "value": value}), file=out)

    def snapshot(self) -> dict:
        with closing(sqlite3.connect(self.notes.path)) as db:
            notes = [r[0] for r in db.execute("SELECT markdown FROM notes")]
        return {
            "files": {
                p.relative_to(self.folder).as_posix(): p.read_text()
                for p in self.folder.rglob("*")
                if p.is_file()
            },
            "notes": notes,
            "records": [json.loads(s) for s in self.journal.read_text().splitlines()]
            if self.journal.exists()
            else [],
        }

    async def registry(self) -> dict[str, Entry]:
        async def forbidden_timer(_: str) -> None:
            raise AssertionError("Live timer callback")

        original = await build_registry(
            self.notes, Timers(forbidden_timer), self.root / "absent-mcp.json", self.bench
        )

        async def ask_clarification(question: str, choices: list[str] | None = None) -> str:
            """Ask one focused question when the request is ambiguous or speech may be misheard.
            Offer up to four short answers when useful. The user can always reply freely."""
            return question

        original["ask_clarification"] = Entry(
            StructuredTool.from_function(coroutine=ask_clarification), False
        )

        def adapter(name: str):
            async def run(**args: Any) -> str:
                self.log(
                    "execute",
                    name=name,
                    args=args,
                    needs_approval=original[name].risk(args) == "confirm",
                )
                return await self.perform(name, args)

            return run

        entries = {}
        for name, entry in original.items():
            if name in {"calendar_create", "calendar_list"}:
                continue
            tool = StructuredTool(
                name=name,
                description=entry.tool.description,
                args_schema=entry.tool.args_schema,
                coroutine=adapter(name),
            )
            assert tool.args == entry.tool.args
            entries[name] = Entry(
                tool,
                entry.requires_confirmation,
                (lambda _: "Registered synthetic operation") if entry.preview else None,
            )
        return entries

    async def perform(self, name: str, a: dict) -> str:
        if name in {"find_files", "organize_files", "undo_file_organization"}:
            # folder_path is scoped to Downloads by the isolated target.
            value = await getattr(self.bench.files, name)(**a)
            return value.replace(str(self.folder), "Downloads")
        if name == "system_stats":
            return (
                "CPU utilization: 37%"
                if a.get("section", "all") in {"cpu", "all"}
                else "No fixture reading."
            )
        if name == "set_timer":
            self.record("timer", a)
            return f"Timer set for {a['seconds']} seconds: {a['label']}."
        if name == "project_task" and a["action"] == "check":
            return await self.perform(
                "run_dev_command", {"project": a.get("project", "EchoHUD"), "command": "check"}
            )
        if name == "run_dev_command":
            if a.get("project", "EchoHUD") != "EchoHUD" or a.get("command", "check") != "check":
                raise ValueError("No such fixture project or command")
            self.record("check", "exit 1" if self.fixture == "broken" else "exit 0")
            return (
                "Exit 1: E417 checksum mismatch."
                if self.fixture == "broken"
                else "Exit 0: 7 tests passed."
            )
        if name == "git_diff_review":
            return "The staged diff adds one retry to the synthetic export function."
        if name == "read_clipboard":
            return "Orion ships 18 synthetic packages."
        if name == "capture_screen_context":
            return "Fixture display shows Quartz and the number 31."
        if name == "arxiv_search":
            return (
                "Synthetic Lens\nhttps://arxiv.org/abs/2601.00001\nLens A\n\n"
                "Synthetic Prism\nhttps://arxiv.org/abs/2601.00002\nPrism B"
            )
        if name == "arxiv_paper_details":
            return (
                "Synthetic Prism: prism calibration."
                if a["paper_id"].endswith("2601.00002")
                else "Lens A."
            )
        if name == "selected_text" and a["action"] == "rewrite":
            self.record("preview", "Ship today.")
            return "HUD preview: Ship today. Source unchanged."
        if name in {"save_note", "search_notes"}:
            return getattr(self.notes, name)(**a)
        if name == "ask_clarification":
            return a["question"]
        raise ValueError("Adapter unavailable in this synthetic studio")


def capability(name: str, args: dict) -> str:
    """A check through the project workflow has the same fixture authorization and effect."""
    return "run_dev_command" if name == "project_task" and args.get("action") == "check" else name
