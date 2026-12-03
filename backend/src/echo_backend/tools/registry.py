import json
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
from echo_backend.tools.weather import weather_forecast
from echo_backend.tools.workbench import Workbench


@dataclass(frozen=True)
class Entry:
    tool: BaseTool
    requires_confirmation: bool
    preview: Callable[[Mapping[str, object]], str | None] | None = None


class MCPServer(BaseModel):
    enabled: bool = True
    command: str
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)


async def build_registry(
    notes: Notes, timers: system_tools.Timers, config: Path, workbench: Workbench | None = None
) -> dict[str, Entry]:
    entries: dict[str, Entry] = {}

    def register(
        tool: BaseTool,
        confirm: bool,
        preview: Callable[[Mapping[str, object]], str | None] | None = None,
    ) -> None:
        if tool.name in entries:
            raise ValueError(f"Duplicate tool name: {tool.name}")
        entries[tool.name] = Entry(tool, confirm, preview)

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
    asynchronous: list[tuple[Callable[..., Awaitable[str]], bool]] = [
        (weather_forecast, True),
        (timers.set_timer, False),
        (dev_tools.git_inspect, False),
        (dev_tools.run_script, True),
        (dev_tools.arxiv_search, True),
        (arxiv_paper_details, True),
        (calendar_tools.calendar_list, False),
        (calendar_tools.calendar_create, True),
    ]
    if workbench:
        register(StructuredTool.from_function(workbench.desktop.window_layout), True)
        register(
            StructuredTool.from_function(coroutine=workbench.projects.project_task),
            True,
            workbench.projects.preview,
        )
        asynchronous.extend(
            [
                (workbench.desktop.selected_text, True),
                (workbench.files.find_files, False),
                (workbench.files.organize_files, False),
                (workbench.files.undo_file_organization, False),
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
