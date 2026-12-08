import asyncio
import json
import math
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from langchain_core.tools import BaseTool, StructuredTool
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.sessions import Connection
from pydantic import BaseModel, Field

from echo_backend.agent.memory import Notes
from echo_backend.tools import calendar_tools, dev_tools, system_tools
from echo_backend.tools.arxiv import arxiv_paper_details
from echo_backend.tools.browser import open_chrome
from echo_backend.tools.desktop import media_control, window_control
from echo_backend.tools.file_tasks import DOCUMENTS
from echo_backend.tools.groceries import GroceryRequest, grocery_deals
from echo_backend.tools.groceries import preview as grocery_preview
from echo_backend.tools.policy import Risk, call_risk
from echo_backend.tools.reversals import Reversals
from echo_backend.tools.undo import Reversal
from echo_backend.tools.weather import weather_forecast
from echo_backend.tools.web_lookup import web_search
from echo_backend.tools.workbench import Workbench


@dataclass(frozen=True)
class Entry:
    tool: BaseTool
    requires_confirmation: bool
    preview: Callable[[Mapping[str, object]], str | None | Awaitable[str]] | None = None
    undo: Reversal | None = None

    def risk(self, args: Mapping[str, object]) -> Risk:
        return call_risk(self.tool.name, args, self.requires_confirmation)


ALIASES = {
    "web_search": "internet web lookup online information sources actualités sur le web",
    "grocery_deals": "grocery groceries deals coupons flyers cheapest prices supermarkets beer "
    "shopping list épicerie épiceries rabais aubaines circulaires bière lait spéciaux",
    "find_files": "filename folder documents desktop downloads dossier bureau trouve recherche "
    "fichier fichiers facture téléchargement téléchargements "
    + " ".join(sorted(ext.lstrip(".") for ext in DOCUMENTS)),
    "calendar_create": "book schedule appointment meeting teams meet",
    "calendar_list": "agenda upcoming appointments schedule",
    "read_clipboard": "paste copied clipboard summarize résume presse papiers",
    "write_clipboard": "copy clipboard",
    "arxiv_search": "papers research publications articles arxiv optique recherche",
    "selected_text": "sélectionné sélectionnée sélection surligné reformule réécris "
    "raccourcis concise highlighted selected rewrite shorten condense",
    "set_timer": "minuteur minuterie décompte countdown seconds secondes minutes",
    "window_control": "close minimize focus window",
    "media_control": "mute volume music playback pause skip louder quieter",
    "run_dev_command": (
        "tests pytest lint build script check checks project projet commande "
        "configurée vérifications vérification exécuté enregistrée configured saved registered"
    ),
    "git_diff_review": "review changes patch staged commit message",
    "search_codebase": "architecture repo implementation function class definition",
    "show_result": "code snippet diff table markdown detailed",
    "work_bookmark": "bookmark resume where left off reprendre travail signet reprendre tâche",
    "system_stats": "cpu gpu ram processor utilization percentage storage battery uptime pc stats",
    "open_google_maps": (
        "maps pin place address navigate directions route driving walking phone "
        "itinéraire trajet adresse pied voiture vélo épingle"
    ),
}


def tool_document(name: str, tool: BaseTool) -> str:
    """The text a tool is embedded from for semantic routing."""
    return f"{name.replace('_', ' ')}. {ALIASES.get(name, '')} {tool.description}"[:1200]


def select_tools(
    prompt: str, registry: dict[str, Entry], similarity: Mapping[str, float] | None = None
) -> list[BaseTool]:
    """Rank by inverse document frequency with extra weight for names and synonyms.

    With `similarity` (cosine scores from a local embedding model) the ranking blends both
    signals, so tools added by MCP servers or routines route well without hand-written aliases.
    """

    def words(text: str) -> set[str]:
        return set(re.findall(r"[^\W_]+", text.casefold())) - {
            "the",
            "a",
            "of",
            "an",
            "and",
            "to",
            "in",
            "for",
            "with",
            "my",
            "can",
            "you",
            "is",
            "this",
            "or",
        }

    query = words(prompt)
    names = {k: words(k + " " + ALIASES.get(k, "")) for k in registry}
    docs = {k: names[k] | words(v.tool.description) for k, v in registry.items()}
    weights = {w: math.log1p(len(docs) / (1 + sum(w in d for d in docs.values()))) for w in query}

    def score(k: str) -> float:
        return sum(weights[w] * (3 if w in names[k] else 1) for w in query & docs[k])

    core = [
        k
        for k in ("active_window_title", "capture_screen_context", "ask_clarification")
        if k in registry
    ]
    candidates = [k for k in registry if k not in core]
    lexical = {k: score(k) for k in candidates}
    if similarity:
        top = max(lexical.values(), default=0.0) or 1.0
        known = [similarity[k] for k in candidates if k in similarity]
        low, high = (min(known), max(known)) if known else (0.0, 1.0)
        spread = high - low or 1.0

        def blended(k: str) -> float:
            semantic = (similarity.get(k, low) - low) / spread
            return 0.6 * lexical[k] / top + 0.4 * semantic

        ranked = sorted(candidates, key=blended, reverse=True)
    else:
        ranked = sorted(candidates, key=lexical.__getitem__, reverse=True)
    return [registry[k].tool for k in [*core, *ranked[:6]]]


class MCPServer(BaseModel):
    enabled: bool = True
    command: str
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)


async def build_registry(
    notes: Notes,
    timers: system_tools.Timers,
    config: Path,
    workbench: Workbench | None = None,
    reversals: Reversals | None = None,
) -> dict[str, Entry]:
    entries: dict[str, Entry] = {}

    def register(
        tool: BaseTool,
        confirm: bool,
        preview: Callable[[Mapping[str, object]], str | None | Awaitable[str]] | None = None,
    ) -> None:
        if tool.name in entries:
            raise ValueError(f"Duplicate tool name: {tool.name}")
        undo = reversals.for_tool(tool.name) if reversals else None
        entries[tool.name] = Entry(tool, confirm, preview, undo)

    sync: list[tuple[Callable[..., str], bool]] = [
        (open_chrome, True),
        (notes.save_note, True),
        (notes.search_notes, False),
        (system_tools.read_clipboard, True),
        (system_tools.write_clipboard, True),
        (system_tools.gpu_telemetry, False),
        (system_tools.active_window_title, False),
    ]
    for function, confirm in sync:
        register(StructuredTool.from_function(function), confirm)

    async def system_stats(section: system_tools.StatSection = "all") -> str:
        """Measure this computer's live CPU or GPU utilization, RAM, disk space, cumulative network
        traffic, battery or uptime. Use all for a system overview."""
        rows = await asyncio.to_thread(system_tools.system_readings, section)
        if section == "all" and workbench:
            workbench.cards.show("System statistics", "\n".join(rows), {})
            return ". ".join(rows[:2]) + ". Full system statistics are in the HUD."
        return "\n".join(rows)

    register(StructuredTool.from_function(coroutine=system_stats), False)
    register(
        StructuredTool.from_function(coroutine=grocery_deals, args_schema=GroceryRequest),
        True,
        grocery_preview,
    )
    asynchronous: list[tuple[Callable[..., Awaitable[str]], bool]] = [
        (web_search, True),
        (weather_forecast, True),
        (timers.set_timer, False),
        (dev_tools.git_inspect, False),
        (dev_tools.run_script, True),
        (dev_tools.arxiv_search, False),
        (arxiv_paper_details, False),
        (calendar_tools.calendar_list, False),
        (calendar_tools.calendar_create, True),
    ]
    if workbench:
        desktop_controls: list[tuple[Callable[..., str], bool]] = [
            (media_control, False),
            (window_control, True),
            (workbench.desktop.launch_app, True),
        ]
        for function, confirm in desktop_controls:
            register(StructuredTool.from_function(function), confirm)
        register(
            StructuredTool.from_function(coroutine=workbench.projects.run_dev_command),
            True,
            workbench.projects.command_preview,
        )
        register(
            StructuredTool.from_function(coroutine=workbench.projects.project_job),
            True,
            workbench.projects.job_preview,
        )
        register(StructuredTool.from_function(workbench.desktop.window_layout), True)
        register(
            StructuredTool.from_function(coroutine=workbench.projects.git_commit_staged),
            True,
            workbench.projects.commit_preview,
        )
        register(
            StructuredTool.from_function(coroutine=workbench.projects.project_task),
            True,
            workbench.projects.preview,
        )
        asynchronous.extend(
            [
                (workbench.desktop.capture_screen_context, False),
                (workbench.desktop.show_result, False),
                (workbench.desktop.open_google_maps, True),
                (workbench.projects.search_codebase, False),
                (workbench.projects.git_status_summary, False),
                (workbench.projects.git_diff_review, False),
                (workbench.desktop.selected_text, True),
                (workbench.files.find_files, False),
                (workbench.files.organize_files, False),
                (workbench.files.undo_file_organization, False),
                (workbench.files.file_outcomes, False),
                (workbench.documents.selected_work, True),
                (workbench.reminders.set_reminder, True),
                (workbench.reminders.list_reminders, False),
                (workbench.meetings.prepare_meeting, True),
            ]
        )
    for coroutine, confirm in asynchronous:
        register(StructuredTool.from_function(coroutine=coroutine), confirm)
    if config.exists():
        servers = json.loads(config.read_text(encoding="utf-8-sig"))["mcpServers"]
        connections: dict[str, Connection] = {}
        for name, raw in servers.items():
            server = MCPServer.model_validate(raw)
            if server.enabled:
                connections[name] = {
                    "transport": "stdio",
                    "command": server.command,
                    "args": server.args,
                    "env": server.env or None,
                }
        if connections:
            client = MultiServerMCPClient(connections, tool_name_prefix=True)
            for tool in await client.get_tools():
                register(tool, True)
    return entries
