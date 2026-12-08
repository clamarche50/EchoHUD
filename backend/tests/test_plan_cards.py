from pathlib import Path
from typing import Self
from unittest.mock import AsyncMock

import pytest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage
from langchain_core.tools import StructuredTool

from echo_backend.agent.graph import ConfirmationGate, run_turn
from echo_backend.agent.memory import Notes, checkpoints
from echo_backend.config import Agent
from echo_backend.protocol import ConfirmationEvent
from echo_backend.tools.registry import Entry
from echo_backend.tools.reversals import Reversals
from echo_backend.tools.system_tools import Timers
from echo_backend.tools.undo import Inverse, Reversal, UndoJournal

REQUEST = "Open the Website project, restore the Writing layout, start a 25-minute timer"


class ScriptedModel(FakeMessagesListChatModel):
    def bind_tools(self, tools: object, **kwargs: object) -> Self:
        return self


def call(name: str, args: dict[str, object], key: str) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": key}])


def build(effects: list[str], journal: UndoJournal | None = None) -> dict[str, Entry]:
    def project_task(action: str, project: str = "EchoHUD") -> str:
        """Run project checks or reopen a project workspace."""
        effects.append(f"project:{action}:{project}")
        return f"Opened {project}."

    def window_layout(action: str, name: str = "") -> str:
        """Restore a saved window layout."""
        effects.append(f"layout:{name}")
        return f"Restored 3 of 3 windows in {name}."

    def set_timer(seconds: int, label: str = "") -> str:
        """Start a countdown."""
        effects.append(f"timer:{seconds}")
        return f"Timer set for {seconds} seconds."

    def open_chrome(url: str = "") -> str:
        """Open Chrome."""
        effects.append(f"chrome:{url}")
        return "Opened."

    layout_undo = Reversal(
        lambda a, b, r: Inverse("layout_test", {"name": a["name"]}, "Undo layout")
    )
    timer_undo = Reversal(lambda a, b, r: Inverse("timer_test", {}, "Cancel the timer"))
    if journal:

        async def undo_layout(payload: dict[str, object]) -> str:
            effects.append(f"undo-layout:{payload['name']}")
            return "Windows back."

        async def undo_timer(_: dict[str, object]) -> str:
            effects.append("undo-timer")
            return "Timer cancelled."

        journal.register("layout_test", undo_layout)
        journal.register("timer_test", undo_timer)
    return {
        "project_task": Entry(StructuredTool.from_function(project_task), True),
        "window_layout": Entry(
            StructuredTool.from_function(window_layout), True, None, layout_undo
        ),
        "set_timer": Entry(StructuredTool.from_function(set_timer), False, None, timer_undo),
        "open_chrome": Entry(StructuredTool.from_function(open_chrome), True),
    }


PLAN = [
    call("project_task", {"action": "restore", "project": "Website"}, "p1"),
    call("window_layout", {"action": "restore", "name": "Writing"}, "p2"),
    call("set_timer", {"seconds": 1500, "label": "Focus"}, "p3"),
]


async def run(
    tmp_path: Path,
    registry: dict[str, Entry],
    responses: list[AIMessage],
    decide: object,
    prompt: str = REQUEST,
    journal: UndoJournal | None = None,
) -> tuple[str, list[ConfirmationEvent]]:
    asked: list[ConfirmationEvent] = []

    def notify(event: ConfirmationEvent) -> None:
        asked.append(event)
        decide(gate, event)  # type: ignore[operator]

    gate = ConfirmationGate(notify)
    async with checkpoints(tmp_path) as saver:
        answer = await run_turn(
            prompt,
            Agent(),
            registry,
            saver,
            gate,
            lambda _: None,
            lambda _: None,
            ScriptedModel(responses=responses),
            thread_id="task",
            journal=journal,
            batch_id="plan-1",
        )
    return answer, asked


async def test_one_card_for_the_whole_plan_with_a_removed_step(tmp_path: Path) -> None:
    effects: list[str] = []

    def keep_first_and_last(gate: ConfirmationGate, event: ConfirmationEvent) -> None:
        gate.resolve(event.action_id, True, steps=[0, 2])

    answer, asked = await run(tmp_path, build(effects), PLAN, keep_first_and_last)
    assert len(asked) == 1 and asked[0].tool_name == "plan"
    steps = asked[0].steps or []
    assert [(s.tool, s.risk, s.undoable) for s in steps] == [
        ("project_task", "confirm", False),
        ("window_layout", "confirm", True),
        ("set_timer", "safe", True),
    ]
    assert "not undoable" in asked[0].summary.splitlines()[1]
    assert effects == ["project:restore:Website", "timer:1500"]
    assert "Skipped (removed from the plan): restore the Writing layout" in answer
    assert "Opened Website." in answer and "Timer set for 1500 seconds." in answer


async def test_declined_plan_runs_nothing(tmp_path: Path) -> None:
    effects: list[str] = []
    answer, _ = await run(
        tmp_path, build(effects), PLAN, lambda g, e: g.resolve(e.action_id, False)
    )
    assert effects == [] and answer == "Plan declined or expired. No action was taken."


async def test_blocked_step_fails_the_whole_plan(tmp_path: Path) -> None:
    effects: list[str] = []
    responses = [
        call("set_timer", {"seconds": 60, "label": "Tea"}, "t"),
        call("open_chrome", {"url": "file:///home/me/.ssh/id_rsa"}, "c"),
    ]
    answer, asked = await run(
        tmp_path,
        build(effects),
        responses,
        lambda g, e: pytest.fail("A blocked plan was offered for approval"),
        prompt="Start a 1-minute timer and open Chrome",
    )
    assert asked == [] and effects == []
    assert answer == "Blocked by desktop safety policy. The plan was not started."


async def test_invalid_arguments_are_refused_before_display(tmp_path: Path) -> None:
    effects: list[str] = []
    responses = [
        call("set_timer", {"seconds": "soon"}, "t"),
        call("open_chrome", {"url": ""}, "c"),
    ]
    answer, asked = await run(
        tmp_path,
        build(effects),
        responses,
        lambda g, e: pytest.fail("Invalid plan was offered"),
        prompt="Start a timer and open Chrome",
    )
    assert asked == [] and effects == []
    assert answer.startswith("I couldn't plan “Start a timer”: set_timer has an invalid seconds")


async def test_step_outside_its_instruction_is_refused(tmp_path: Path) -> None:
    effects: list[str] = []
    responses = [call("project_task", {"action": "draft_pr", "project": "Website"}, "x")]
    answer, _ = await run(
        tmp_path,
        build(effects),
        responses,
        lambda g, e: pytest.fail("Offered"),
        prompt="Open the Website project and start a 25-minute timer",
    )
    assert effects == [] and "does not perform" in answer


async def test_one_at_a_time_asks_again_for_each_risky_step(tmp_path: Path) -> None:
    effects: list[str] = []

    def stepwise(gate: ConfirmationGate, event: ConfirmationEvent) -> None:
        if event.tool_name == "plan":
            gate.resolve(event.action_id, True, stepwise=True)
        else:
            gate.resolve(event.action_id, event.tool_name == "project_task")

    answer, asked = await run(tmp_path, build(effects), PLAN, stepwise)
    assert [e.tool_name for e in asked] == ["plan", "project_task", "window_layout"]
    assert effects == ["project:restore:Website"]
    assert "Opened Website." in answer


async def test_undo_that_reverses_the_whole_plan(tmp_path: Path) -> None:
    effects: list[str] = []
    journal = UndoJournal(tmp_path / "actions.db")
    await run(
        tmp_path,
        build(effects, journal),
        PLAN,
        lambda g, e: g.resolve(e.action_id, True),
        journal=journal,
    )
    rows = journal.last_batch("task")
    assert [r.tool for r in rows] == ["window_layout", "set_timer"]
    assert await journal.undo(rows) == ["Timer cancelled.", "Windows back."]
    assert effects[-2:] == ["undo-timer", "undo-layout:Writing"]


async def test_real_reversals_mark_confirm_tools_without_inverse(tmp_path: Path) -> None:
    from echo_backend.tools.registry import build_registry

    notes, timers = Notes(tmp_path), Timers(AsyncMock())
    rev = Reversals(UndoJournal(tmp_path / "a.db"), notes=notes, timers=timers)
    registry = await build_registry(notes, timers, tmp_path / "missing", reversals=rev)
    undoable = {name for name, entry in registry.items() if entry.undo}
    assert {"write_clipboard", "save_note", "set_timer"} <= undoable
    assert "run_script" not in undoable and "web_search" not in undoable
