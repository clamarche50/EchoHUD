from datetime import datetime
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import StructuredTool

from echo_backend.agent.graph import ConfirmationGate, run_turn
from echo_backend.agent.memory import checkpoints
from echo_backend.config import Agent
from echo_backend.protocol import ConfirmationEvent
from echo_backend.tools.registry import Entry
from echo_backend.voice_routines import (
    RoutineStore,
    draft,
    forget_request,
    parse,
    recent_calls,
    save_request,
)
from echo_backend.watchers import AppStarted, ClockTick, NetworkJoined


def turn(prompt: str, *calls: tuple[str, dict[str, object], str]) -> list[object]:
    messages: list[object] = [HumanMessage(content=prompt)]
    if calls:
        messages.append(
            AIMessage(
                content="",
                tool_calls=[
                    {"name": n, "args": a, "id": f"{n}{i}"} for i, (n, a, _) in enumerate(calls)
                ],
            )
        )
        messages.extend(
            ToolMessage(
                content="ok",
                tool_call_id=f"{n}{i}",
                name=n,
                additional_kwargs={"outcome": outcome},
            )
            for i, (n, _, outcome) in enumerate(calls)
        )
    messages.append(AIMessage(content="Done."))
    return messages


def test_requests() -> None:
    assert save_request("Save that as Start my day") == "Start my day"
    assert save_request("save what we just did as “Morning”.") == "Morning"
    assert save_request("Enregistre ça comme routine Démarrage") == "Démarrage"
    assert save_request("Save the file") is None
    assert forget_request("Delete the routine Start my day") == "Start my day"


def test_recent_calls_stop_at_the_previous_conversation() -> None:
    history = [
        *turn("open chrome", ("open_chrome", {"url": ""}, "success")),
        *turn("what is the weather?"),
        *turn(
            "open the Website project",
            ("project_task", {"action": "restore", "project": "Website"}, "success"),
        ),
        *turn(
            "restore Writing and capture the screen",
            ("window_layout", {"action": "restore", "name": "Writing"}, "success"),
            ("capture_screen_context", {"question": "x"}, "success"),
            ("set_timer", {"seconds": 5}, "denied"),
        ),
    ]
    steps = recent_calls(history, {"open_chrome", "project_task", "window_layout", "set_timer",
                                   "capture_screen_context"})  # fmt: skip
    assert [(s.tool, s.args.get("name") or s.args.get("project")) for s in steps] == [
        ("project_task", "Website"),
        ("window_layout", "Writing"),
    ]


def test_draft_round_trip_with_parameters_and_triggers() -> None:
    steps = recent_calls(
        turn("x", ("project_task", {"action": "restore", "project": "Website"}, "success")),
        {"project_task"},
    )
    text = draft("Start my day", steps).replace(
        '"project": "Website"', '"project": "{project=Website}"'
    )
    text = text.replace("When: ", "When: time 8:30 | wifi Office")
    routine = parse(text)
    assert routine.phrases == ["Start my day"]
    assert [t.kind for t in routine.triggers] == ["time", "wifi"]
    assert routine.parameters() == {"project": "Website"}
    assert routine.calls()[0].args == {"action": "restore", "project": "Website"}
    assert routine.calls({"project": "Blog"})[0].args["project"] == "Blog"
    with pytest.raises(ValueError, match="HH:MM"):
        parse(text.replace("time 8:30", "time soon"))
    with pytest.raises(ValueError, match="invalid arguments"):
        parse(text.replace('{"action"', "{action"))


def test_store_matches_phrases_and_triggers(tmp_path: Path) -> None:
    store = RoutineStore(tmp_path / "routines.yaml")
    store.put(
        parse(
            "Routine: Start my day\nSay: start my day | morning setup\n"
            "When: time 08:30 | app Teams.exe | wifi Office\nSteps:\n"
            '1. project_task {"action": "restore", "project": "{project=Website}"}'
        )
    )
    assert "Every run is shown as a plan card" in (tmp_path / "routines.yaml").read_text("utf-8")
    routine, values = store.match_phrase("Run start my day with project Blog") or (None, None)
    assert routine is not None and values == {"project": "Blog"}
    assert store.match_phrase("Morning setup.") is not None
    assert store.match_phrase("start my daily report") is None
    at = datetime(2026, 12, 8, 8, 30).astimezone()
    assert [r.name for r in store.triggered_by(ClockTick(local=at))] == ["Start my day"]
    assert store.triggered_by(AppStarted(app="teams.exe"))
    assert store.triggered_by(NetworkJoined(ssid="Home")) == []
    assert store.remove("start my day") and store.load() == []


async def test_routine_replays_through_one_plan_card(tmp_path: Path) -> None:
    effects: list[str] = []

    def project_task(action: str, project: str = "EchoHUD") -> str:
        """Reopen a project."""
        effects.append(f"{action}:{project}")
        return f"Opened {project}."

    def set_timer(seconds: int, label: str = "") -> str:
        """Start a countdown."""
        effects.append(f"timer:{seconds}")
        return "Timer set."

    registry = {
        "project_task": Entry(StructuredTool.from_function(project_task), True),
        "set_timer": Entry(StructuredTool.from_function(set_timer), False),
    }
    asked: list[ConfirmationEvent] = []

    def approve(event: ConfirmationEvent) -> None:
        asked.append(event)
        gate.resolve(event.action_id, True)

    gate = ConfirmationGate(approve)

    class NoModel:
        def bind_tools(self, tools: object) -> "NoModel":
            raise AssertionError("A routine must not ask the model to plan")

    async with checkpoints(tmp_path) as saver:
        answer = await run_turn(
            "start my day",
            Agent(plan_cards=False),
            registry,
            saver,
            gate,
            lambda _: None,
            lambda _: None,
            NoModel(),  # type: ignore[arg-type]
            routine=[
                ("project_task", {"action": "restore", "project": "Blog"}),
                ("set_timer", {"seconds": 1500, "label": "Focus"}),
            ],
            require_approval=True,
        )
    assert len(asked) == 1 and [s.tool for s in asked[0].steps or []] == [
        "project_task",
        "set_timer",
    ]
    assert effects == ["restore:Blog", "timer:1500"]
    assert "Opened Blog." in answer


async def test_routine_with_removed_tool_is_refused(tmp_path: Path) -> None:
    async with checkpoints(tmp_path) as saver:
        answer = await run_turn(
            "start my day",
            Agent(),
            {},
            saver,
            ConfirmationGate(lambda _: pytest.fail("offered")),
            lambda _: None,
            lambda _: None,
            None,  # type: ignore[arg-type]
            routine=[("old_tool", {})],
        )
    assert (
        answer
        == "The routine step “old_tool” is no longer valid: old_tool is not an available tool."
    )
