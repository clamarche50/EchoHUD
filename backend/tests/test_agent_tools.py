import asyncio
from datetime import date, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Self
from zoneinfo import ZoneInfo

import httpx
import pynvml
import pytest
import torch
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import StructuredTool
from ollama import ResponseError

from echo_backend.agent.graph import (
    ConfirmationGate,
    calendar_date_issue,
    prompt_window,
    run_turn,
    safe_args,
    selection_rewrite,
    tool_label,
)
from echo_backend.agent.memory import Notes, checkpoints
from echo_backend.config import Agent
from echo_backend.protocol import ActivityEvent, ConfirmationEvent
from echo_backend.tools.calendar_tools import calendar_create, calendar_list
from echo_backend.tools.registry import Entry, build_registry
from echo_backend.tools.system_tools import Timers, gpu_telemetry


async def test_dynamic_routing_and_reasoning(tmp_path: Path) -> None:
    from unittest.mock import AsyncMock

    from echo_backend.agent.graph import needs_reasoning, ollama
    from echo_backend.config import Config
    from echo_backend.tools.registry import select_tools
    from echo_backend.tools.workbench import Workbench

    bench = Workbench(Config(), tmp_path, lambda _: None)
    registry = await build_registry(Notes(tmp_path), Timers(AsyncMock()), tmp_path / "mcp", bench)
    for prompt, wanted in [
        ("schedule a Teams meeting", "calendar_create"),
        ("run the pytest tests", "run_dev_command"),
        ("find a function definition in the repo", "search_codebase"),
        ("what wind is forecast tomorrow?", "weather_forecast"),
        ("review my staged changes", "git_diff_review"),
    ]:
        names = {t.name for t in select_tools(prompt, registry)}
        assert {wanted, "capture_screen_context", "active_window_title"} <= names
        assert len(names) <= 8 < len(registry)
    assert not needs_reasoning("turn up the volume")
    assert needs_reasoning("Debug the architecture of my code")
    assert ollama(Agent()).reasoning is False
    assert ollama(Agent(), thinking=True).reasoning is True


async def test_image_payload_reaches_model_without_checkpointing(tmp_path, monkeypatch):
    import base64
    import io

    from PIL import Image

    from echo_backend.config import Config
    from echo_backend.tools import desktop
    from echo_backend.tools.cards import Cards

    uri = desktop.image_url(Image.new("RGB", (2560, 1440), "red"))
    assert Image.open(io.BytesIO(base64.b64decode(uri.split(",")[1]))).size == (1280, 720)
    monkeypatch.setattr(desktop, "screen_image", lambda monitor, source: uri)
    model = ScriptedModel(responses=[AIMessage(content="A red screen.")])

    class VisionModel:
        async def ainvoke(self, messages):
            assert messages[-1].content[1]["image_url"]["url"] == uri
            return AIMessage(content="A red screen.")

    monkeypatch.setattr("echo_backend.agent.graph.ollama", lambda config: VisionModel())
    capture = desktop.Desktop(Config(), Cards(lambda _: None), tmp_path).capture_screen_context
    registry = {
        "capture_screen_context": Entry(StructuredTool.from_function(coroutine=capture), False)
    }
    async with checkpoints(tmp_path) as saver:
        result = await run_turn(
            "Look at my screen",
            Agent(),
            registry,
            saver,
            ConfirmationGate(lambda _: pytest.fail()),
            lambda _: None,
            lambda _: None,
            model,
        )
        checkpoint = await saver.aget_tuple({"configurable": {"thread_id": "desktop"}})
        assert result == "A red screen." and uri not in str(checkpoint.checkpoint)


async def test_blocked_command_never_reaches_confirmation_or_execution(tmp_path):
    def run_dev_command(command: str) -> str:
        """Test project command."""
        pytest.fail("Executed blocked command")

    tool = Entry(StructuredTool.from_function(run_dev_command), True)
    model = ScriptedModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {"name": "run_dev_command", "args": {"command": "rm -rf /"}, "id": "unsafe"}
                ],
            )
        ]
    )
    async with checkpoints(tmp_path) as saver:
        result = await run_turn(
            "Run a command",
            Agent(),
            {"run_dev_command": tool},
            saver,
            ConfirmationGate(lambda _: pytest.fail("Asked for approval")),
            lambda _: None,
            lambda _: None,
            model,
        )
    assert "Blocked" in result


class ScriptedModel(FakeMessagesListChatModel):
    def bind_tools(self, tools: object, **kwargs: object) -> Self:
        return self


@pytest.mark.parametrize(
    ("prompt", "section"),
    [
        ("What's the CPU usage % of my PC?", "cpu"),
        ("Show all system stats", "all"),
        ("Why does my build have high CPU usage?", None),
        ("Show my uptime", "uptime"),
    ],
)
def test_stat_requests(prompt, section):
    from echo_backend.tools.system_tools import requested_stats

    assert requested_stats(prompt) == section


async def test_stats_graph_reads_local_value_without_browser_or_model(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock, Mock

    from echo_backend.tools import system_tools

    sample = Mock(return_value=28.5)
    monkeypatch.setattr(system_tools.psutil, "cpu_percent", sample)
    registry = await build_registry(Notes(tmp_path), Timers(AsyncMock()), tmp_path / "missing")
    async with checkpoints(tmp_path) as saver:
        result = await run_turn(
            "What's my CPU usage?",
            Agent(),
            registry,
            saver,
            ConfirmationGate(lambda _: pytest.fail("Requested browser approval")),
            lambda _: None,
            lambda _: None,
            ScriptedModel(responses=[]),
        )
    assert result == "CPU: 28.5% utilization"
    assert sample.call_args.kwargs["interval"] > 0


def test_local_dashboard_requires_explicit_host():
    from echo_backend.agent.graph import unrequested_local_url

    for host in ("localhost", "127.0.0.1", "[::1]"):
        assert unrequested_local_url(f"http://{host}:8080/system-stats", "Show me my PC stats.")
        assert not unrequested_local_url(f"http://{host}:8080/", f"Open {host}:8080.")
    assert not unrequested_local_url("https://example.org/path", "Open the page")


@pytest.mark.parametrize("approve", [True, False])
async def test_maps_confirmation_and_device_followup(tmp_path, monkeypatch, approve):
    from unittest.mock import AsyncMock, Mock

    from echo_backend.config import Config
    from echo_backend.tools import browser
    from echo_backend.tools.workbench import Workbench

    launch = Mock()
    monkeypatch.setattr(browser, "open_chrome", launch)
    bench = Workbench(Config(), tmp_path, lambda _: None)
    registry = await build_registry(
        Notes(tmp_path), Timers(AsyncMock()), tmp_path / "absent", bench
    )
    gate = ConfirmationGate(lambda event: gate.resolve(event.action_id, approve))
    call = {
        "name": "open_google_maps",
        "args": {"place": "Old Québec", "directions": True},
        "id": "map",
    }
    model = ScriptedModel(responses=[AIMessage(content="", tool_calls=[call])])
    async with checkpoints(tmp_path) as saver:
        result = await run_turn(
            "Open directions to Old Québec in Google Maps",
            Agent(),
            registry,
            saver,
            gate,
            lambda _: None,
            lambda _: None,
            model,
        )
        if approve:
            assert "Opened directions" in result
            reply = await run_turn(
                "Send it to my phone",
                Agent(),
                registry,
                saver,
                gate,
                lambda _: None,
                lambda _: None,
                ScriptedModel(responses=[]),
            )
            assert "Select your phone" in reply
        else:
            assert "declined" in result
    assert launch.call_count == int(approve)


def test_reasoning_telemetry_excludes_model_thoughts() -> None:
    from langchain_core.messages import AIMessageChunk

    from echo_backend.agent.graph import ActivityStream

    events: list[ActivityEvent] = []
    phases = []
    telemetry = ActivityStream(events.append, phases.append)
    run = {"name": "chat", "run_id": "a", "metadata": {"langgraph_node": "agent"}}
    telemetry.handle({**run, "event": "on_chat_model_start"})
    chunk = AIMessageChunk(content="", additional_kwargs={"reasoning_content": "private thought"})
    for _ in range(2):
        telemetry.handle({**run, "event": "on_chat_model_stream", "data": {"chunk": chunk}})
    telemetry.handle({**run, "event": "on_chat_model_end"})
    assert [(e.step.label, e.step.status) for e in events] == [
        ("Thinking...", "running"),
        ("Reasoning...", "running"),
        ("Reasoning...", "done"),
    ]
    assert [e.label for e in phases] == ["Thinking...", "Reasoning..."]
    assert all("private thought" not in e.model_dump_json() for e in phases)


def test_tool_lifecycle_sanitizes_inputs_and_custom_progress(monkeypatch):
    from echo_backend.agent.graph import ActivityStream

    monkeypatch.setenv("EXAMPLE_TOKEN", "hidden-value")
    phases = []
    stream = ActivityStream(lambda _: None, phases.append)
    run = {"name": "system_stats", "run_id": "t", "metadata": {"langgraph_node": "tools"}}
    stream.handle(
        {
            **run,
            "event": "on_tool_start",
            "data": {
                "input": {"section": "cpu", "password": "hidden-value", "text": "private document"}
            },
        }
    )
    stream.handle(
        {
            **run,
            "run_id": "nested",
            "parent_ids": ["t"],
            "event": "on_custom_event",
            "data": {"message": "Sampling hidden-value"},
        }
    )
    stream.handle({**run, "event": "on_tool_end", "data": {"output": "private document"}})
    assert [e.state for e in phases] == ["tool_call", "tool_progress", "tool_done"]
    assert all(e.run_id == "t" and e.tool == "system_stats" for e in phases)
    assert "cpu" in phases[0].arguments and len(phases[0].arguments) <= 48
    assert all(
        "hidden-value" not in e.model_dump_json() and "private document" not in e.model_dump_json()
        for e in phases
    )


async def test_blocked_configured_command_cannot_be_approved(tmp_path: Path) -> None:
    from unittest.mock import AsyncMock

    from echo_backend.config import Config, Project
    from echo_backend.tools.workbench import Workbench

    cfg = Config(
        projects={
            "demo": Project(directory=tmp_path, commands={"inspect": ["cat", "credentials.json"]})
        }
    )
    bench = Workbench(cfg, tmp_path, lambda _: pytest.fail("Unexpected card"))
    registry = await build_registry(Notes(tmp_path), Timers(AsyncMock()), tmp_path / "mcp", bench)
    model = ScriptedModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "run_dev_command",
                        "args": {"command": "inspect", "project": "demo"},
                        "id": "demo-inspect",
                    }
                ],
            )
        ]
    )
    async with checkpoints(tmp_path) as saver:
        result = await run_turn(
            "Run the inspect command in project demo",
            cfg.agent,
            registry,
            saver,
            ConfirmationGate(lambda _: pytest.fail("Unexpected confirmation")),
            lambda _: None,
            lambda _: None,
            model,
        )
    assert "Blocked" in result


def test_selection_rewrite_routing() -> None:
    assert selection_rewrite("Make the selected text sound friendlier.")
    assert selection_rewrite("Jarvis, could you make this paragraph a little friendlier?")
    assert not selection_rewrite("Rewrite my clipboard to sound friendlier.")
    assert not selection_rewrite("Don't rewrite the selected paragraph.")


def test_model_window_preserves_followup_and_tool_results() -> None:
    first = HumanMessage(content="Old request")
    big = AIMessage(content="older reply " * 2000)
    search = HumanMessage(content="Find a paper.")
    call = AIMessage(content="", tool_calls=[{"name": "arxiv_search", "id": "q", "args": {}}])
    paper = ToolMessage(content="Paper: https://arxiv.org/abs/2612.01891", tool_call_id="q")
    latest = HumanMessage(content="Tell me more about this paper.")
    assert prompt_window([first, big, search, call, paper, latest], 1000) == [
        search,
        call,
        paper,
        latest,
    ]
    large = paper.model_copy(update={"content": "word " * 4000})
    window = prompt_window([search, call, large], 1500)
    assert window[:2] == [search, call]
    assert isinstance(window[-1], ToolMessage) and window[-1].tool_call_id == "q"
    assert len(str(window[-1].content)) < 1500 and len(large.content) == 20000
    assert prompt_window([first, big, latest], 100) == [latest]


async def test_context_retry_does_not_replay_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []
    rejected = []
    original = ScriptedModel._generate

    def generate(self, messages, *args, **kwargs):
        if any(isinstance(m, ToolMessage) and len(m.content) > 3000 for m in messages):
            rejected.append(True)
            raise ResponseError("prompt longer than context length", 400)
        return original(self, messages, *args, **kwargs)

    monkeypatch.setattr(ScriptedModel, "_generate", generate)

    def search_notes(phrase: str) -> str:
        """Search the test notebook."""
        calls.append(phrase)
        return "violet cabinet. " * 310

    call = {"name": "search_notes", "id": "note", "args": {"phrase": "spare keys"}}
    model = ScriptedModel(
        responses=[
            AIMessage(content="", tool_calls=[call]),
            AIMessage(content=""),
            AIMessage(content="Violet cabinet."),
        ]
    )
    tool = Entry(StructuredTool.from_function(search_notes), False)
    async with checkpoints(tmp_path) as saver:
        answer = await run_turn(
            "Find my spare keys",
            Agent(),
            {"search_notes": tool},
            saver,
            ConfirmationGate(lambda e: None),
            lambda e: None,
            lambda s: None,
            model,
        )
    assert rejected and calls == ["spare keys"] and answer == "Violet cabinet."


async def test_arxiv_failure_is_spoken_once_after_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from echo_backend.tools import arxiv

    monkeypatch.setattr(arxiv, "_cooldown_until", 0)
    monkeypatch.setattr(arxiv, "_next_request", 0)
    hosts = []

    def request(req: httpx.Request) -> httpx.Response:
        hosts.append(req.url.host)
        if req.url.host == "export.arxiv.org":
            return httpx.Response(429)
        raise httpx.ReadTimeout("no response", request=req)

    monkeypatch.setattr(
        httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(request))
    )
    tool = Entry(StructuredTool.from_function(coroutine=arxiv.arxiv_search), True)
    call = {"name": "arxiv_search", "id": "paper", "args": {"query": "speech recognition"}}
    model = ScriptedModel(responses=[AIMessage(content="", tool_calls=[call])])
    requests: asyncio.Queue[ConfirmationEvent] = asyncio.Queue()
    gate = ConfirmationGate(requests.put_nowait)
    spoken: list[str] = []
    async with checkpoints(tmp_path) as saver:
        task = asyncio.create_task(
            run_turn(
                "Search arXiv",
                Agent(),
                {"arxiv_search": tool},
                saver,
                gate,
                lambda e: None,
                spoken.append,
                model,
            )
        )
        approval = await asyncio.wait_for(requests.get(), 5)
        assert "DataCite" in approval.summary and "speech recognition" in approval.summary
        assert not hosts
        assert gate.resolve(approval.action_id, True)
        result = await asyncio.wait_for(task, 5)
    assert spoken == [result]
    assert "arXiv API is limiting requests, and DataCite timed out" in result
    assert hosts == ["export.arxiv.org", "api.datacite.org"]


@pytest.mark.parametrize("approve", [True, False])
async def test_graph_waits_for_matching_approval(tmp_path: Path, approve: bool) -> None:
    calls: list[str] = []

    def run_script(script: str) -> str:
        """Record an execution in the integration test."""
        calls.append(script)
        return "OK"

    model = ScriptedModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {"name": "run_script", "id": "call-1", "args": {"script": "build.ps1"}}
                ],
            ),
            AIMessage(content=""),
            AIMessage(content="Finished."),
        ]
    )
    requests: asyncio.Queue[ConfirmationEvent] = asyncio.Queue()
    gate = ConfirmationGate(requests.put_nowait)
    events: list[ActivityEvent] = []
    tokens: list[str] = []
    tool = Entry(StructuredTool.from_function(run_script), True)
    async with checkpoints(tmp_path) as saver:
        task = asyncio.create_task(
            run_turn(
                "Build",
                Agent(),
                {"run_script": tool},
                saver,
                gate,
                events.append,
                tokens.append,
                model,
            )
        )
        request = await asyncio.wait_for(requests.get(), 8)
        assert "build.ps1" in request.summary and not calls and not task.done()
        assert not gate.resolve("stale", True)
        assert gate.resolve(request.action_id, approve)
        assert not gate.resolve(request.action_id, True)
        expected = "Finished." if approve else "User declined or confirmation expired."
        assert await asyncio.wait_for(task, 8) == expected
        checkpoint = await saver.aget_tuple({"configurable": {"thread_id": "desktop"}})
        assert (
            checkpoint
            and checkpoint.checkpoint["channel_values"]["messages"][-1].content == expected
        )
    assert calls == (["build.ps1"] if approve else [])
    assert "".join(tokens) == expected
    labels = {event.step.label for event in events}
    assert {"Thinking...", "Analyzing...", "Synthesizing..."} <= labels
    assert ("Executing cmd: build.ps1..." in labels) == approve
    started = {e.step.step_id for e in events if e.step.status == "running"}
    ended = {
        e.step.step_id for e in events if e.step.status == "done" and e.step.elapsed_ms is not None
    }
    assert started == ended


def test_private_and_long_labels(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EXAMPLE_API_KEY", "private-value")
    label = tool_label("run_script", {"script": "private-value" + "x" * 80 + ".ps1"})
    assert len(label) <= 48 and "private-value" not in label
    assert "abc" not in safe_args({"nested": {"password": "abc"}})


async def test_builtins_and_note_storage(tmp_path: Path) -> None:
    async def alert(message: str) -> None:
        raise AssertionError(message)

    notes = Notes(tmp_path)
    registry = await build_registry(notes, Timers(alert), tmp_path / "mcp_servers.json")
    assert {
        "open_chrome",
        "weather_forecast",
        "grocery_deals",
        "web_search",
        "calendar_create",
        "calendar_list",
        "run_script",
        "search_notes",
        "save_note",
        "active_window_title",
        "arxiv_search",
        "arxiv_paper_details",
        "git_inspect",
        "gpu_telemetry",
        "system_stats",
        "read_clipboard",
        "write_clipboard",
        "set_timer",
    } == set(registry)
    assert registry["calendar_create"].requires_confirmation
    assert registry["weather_forecast"].requires_confirmation
    assert registry["open_chrome"].requires_confirmation
    notes.save_note("Oslo train at noon")
    assert Notes(tmp_path).search_notes("Oslo train") == "Oslo train at noon"


def test_gpu_cpu_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    def unavailable() -> None:
        raise pynvml.NVMLError_LibraryNotFound()

    monkeypatch.setattr(pynvml, "nvmlInit", unavailable)
    monkeypatch.setattr(torch.backends.mps, "is_available", lambda: False)
    assert gpu_telemetry().startswith("CPU")


async def test_local_calendar_round_trip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("echo_backend.calendar_display.get_localzone", lambda: ZoneInfo("UTC"))
    monkeypatch.setattr("echo_backend.calendar_accounts.accounts", lambda: ())
    monkeypatch.delenv("ECHOHUD_CALDAV_URL", raising=False)
    monkeypatch.setenv("ECHOHUD_ICS_FILE", str(tmp_path / "events.ics"))
    receipt = await calendar_create(
        "Review", "2026-01-05T14:00:00+00:00", "2026-01-05T15:00:00+00:00"
    )
    assert "calendar.ics" in receipt and "2026" in receipt
    assert "Monday, January 5, 2026 at 2:00 PM UTC Review" in await calendar_list()


def test_tomorrow_rejects_stale_year_before_approval() -> None:
    today = date(2026, 12, 31)
    target = datetime.combine(today + timedelta(days=1), datetime.min.time()).replace(hour=14)
    prompt = "Add my dentist appointment tomorrow at 2 pm."
    assert calendar_date_issue(prompt, {"start": "2023-10-25T14:00:00-07:00"}, today)
    assert calendar_date_issue(prompt, {"start": target.astimezone().isoformat()}, today) is None


@pytest.mark.parametrize(
    "prompt", ["Start a countdown timer for 5mins.", "Set a five-minute timer"]
)
async def test_direct_timer_uses_tool_without_model_or_approval(
    tmp_path: Path, prompt: str
) -> None:
    async def alert(message: str) -> None:
        pytest.fail(message)

    timers = Timers(alert)
    registry = await build_registry(Notes(tmp_path), timers, tmp_path / "mcp.json")
    tokens: list[str] = []
    try:
        async with checkpoints(tmp_path) as saver:
            result = await run_turn(
                prompt,
                Agent(),
                registry,
                saver,
                ConfirmationGate(lambda req: pytest.fail(req.summary)),
                lambda event: None,
                tokens.append,
                ScriptedModel(responses=[]),
            )
        assert result == "".join(tokens) == "Timer set for 300 seconds."
        assert len(timers.tasks) == 1
    finally:
        await timers.close()


@pytest.mark.parametrize("fails", [False, True])
async def test_planner_answer_is_spoken_once_and_failure_is_checkpointed(
    tmp_path: Path, fails: bool
) -> None:
    def probe() -> str:
        """Read-only synthetic tool."""
        raise RuntimeError("test failure")

    answer = AIMessage(content="First final answer.")
    responses = [answer, AIMessage(content="Unexpected second answer.")]
    if fails:
        responses.insert(
            0, AIMessage(content="", tool_calls=[{"name": "probe", "id": "test", "args": {}}])
        )
    model = ScriptedModel(responses=responses)
    spoken: list[str] = []
    async with checkpoints(tmp_path) as saver:
        result = await run_turn(
            "Hello",
            Agent(),
            {"probe": Entry(StructuredTool.from_function(probe), False)},
            saver,
            ConfirmationGate(lambda _: None),
            lambda _: None,
            spoken.append,
            model,
        )
        saved = await saver.aget_tuple({"configurable": {"thread_id": "desktop"}})
        assert saved is not None
        messages = saved.checkpoint["channel_values"]["messages"]
    assert model.i == (2 if fails else 1)
    assert spoken == [result] == ["First final answer."]
    assert messages[-1].content == result
    if fails:
        tool_result = next(m for m in messages if isinstance(m, ToolMessage))
        assert tool_result.status == "error" and "RuntimeError" in tool_result.content


async def test_paper_followup_uses_display_order_after_restart(tmp_path: Path) -> None:
    search_calls = []
    lookups = []

    def search(query: str) -> str:
        """Return synthetic object detection papers."""
        search_calls.append(query)
        return "\n\n".join(
            f"Detector {i}\nhttps://arxiv.org/abs/2401.0000{i}v2\n" + "Summary. " * 350
            for i in range(1, 4)
        )

    def details(paper_id: str) -> str:
        """Look up one synthetic paper."""
        lookups.append(paper_id)
        return f"Exact details for {paper_id}"

    opened = []

    def open_site(url: str, new_window: bool = False) -> str:
        """Record a browser request without opening Chrome."""
        opened.append((url, new_window))
        return "Opened the requested paper."

    registry = {
        "open_chrome": Entry(StructuredTool.from_function(open_site, name="open_chrome"), True),
        "arxiv_search": Entry(StructuredTool.from_function(search, name="arxiv_search"), True),
        "arxiv_paper_details": Entry(
            StructuredTool.from_function(details, name="arxiv_paper_details"), True
        ),
    }
    approvals = []

    def approve(request: ConfirmationEvent) -> None:
        approvals.append(request)
        gate.resolve(request.action_id, True)

    gate = ConfirmationGate(approve)
    model = ScriptedModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {"name": "arxiv_search", "args": {"query": "object detection"}, "id": "search"}
                ],
            )
        ]
    )
    for prompt, expected in [
        ("Find object detection papers", "1. Detector 1"),
        ("I want more details on the first one", "Exact details for 2401.00001v2"),
        ("Pull up #2 on the previous list", "Exact details for 2401.00002v2"),
        ("Open the third paper in a new window", "Opened the requested paper."),
        ("Details on the fourth paper", "Which paper did you mean"),
    ]:
        async with checkpoints(tmp_path) as saver:
            spoken = []
            answer = await run_turn(
                prompt, Agent(), registry, saver, gate, lambda _: None, spoken.append, model
            )
            assert answer.startswith(expected) and "".join(spoken) == answer
    assert opened == [("https://arxiv.org/abs/2401.00003v2", True)]
    assert search_calls == ["object detection"]
    assert lookups == ["2401.00001v2", "2401.00002v2"]
    assert [r.tool_name for r in approvals] == [
        "arxiv_search",
        "arxiv_paper_details",
        "arxiv_paper_details",
        "open_chrome",
    ]


def test_paper_context_expiry_and_older_reordered_lists() -> None:
    from echo_backend.agent.paper_context import CONTEXT_TURNS, resolve_paper

    history = [
        HumanMessage(content="Find papers"),
        ToolMessage(
            name="arxiv_search",
            tool_call_id="q",
            content="Alpha\nhttps://arxiv.org/abs/2401.00001\nA\n\nBeta\nhttps://arxiv.org/abs/2401.00002\nB",
        ),
        AIMessage(content="1. Beta\n2. Alpha"),
    ]
    assert resolve_paper("Tell me more about the first paper", history) == ("lookup", "2401.00002")
    assert resolve_paper("Find papers on first aid", history) is None
    for _ in range(CONTEXT_TURNS):
        history.extend([HumanMessage(content="Another topic"), AIMessage(content="Answer")])
    resolution = resolve_paper("Details on the first paper", history)
    assert resolution and resolution[0] == "clarify"


def test_long_tool_turn_retains_visible_answer() -> None:
    q = HumanMessage(content="Retrieve report")
    result = ToolMessage(content="raw " * 3000, tool_call_id="t")
    a = AIMessage(content="Revenue grew ten percent.")
    followup = HumanMessage(content="Compared to when?")
    assert prompt_window([q, result, a, followup], 1000) == [q, a, followup]
