from pathlib import Path
from unittest.mock import Mock

import pytest
from langchain_core.messages import AIMessage
from langchain_core.tools import StructuredTool

from echo_backend import main
from echo_backend.agent.graph import ConfirmationGate, run_turn
from echo_backend.agent.memory import checkpoints
from echo_backend.config import Config
from echo_backend.protocol import ControlCommand
from echo_backend.tools import desktop, file_tasks
from echo_backend.tools.cards import Cards
from echo_backend.tools.registry import Entry
from tests.test_agent_tools import ScriptedModel


async def test_two_workflows_reopen_same_database_and_resolve_their_displayed_revision(
    tmp_path, monkeypatch
):
    cfg = Config()
    roots = {task: tmp_path / task for task in ("one", "two")}
    sources = {}
    for task, root in roots.items():
        root.mkdir()
        for name in ("Alex first.pdf", "Alex second.pdf"):
            (root / name).write_text(task)
        adapter = file_tasks.FileTasks(Cards(lambda _: None), root)
        entry = Entry(StructuredTool.from_function(coroutine=adapter.find_files), False)
        sources[task] = {"find_files": entry}
        monkeypatch.setattr(file_tasks, "folder_path", lambda _, root=root: root)
        call = AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "find_files",
                    "id": "find-" + task,
                    "args": {"name": "Alex", "folder": "Documents"},
                }
            ],
        )
        async with checkpoints(tmp_path) as saver:
            answer = await run_turn(
                "Find Alex PDF files in Documents",
                cfg.agent,
                sources[task],
                saver,
                ConfirmationGate(lambda _: pytest.fail()),
                lambda _: None,
                lambda _: None,
                ScriptedModel(responses=[call]),
                thread_id=task,
            )
            ordered = list(adapter.cards.events.values())
            assert len(ordered) == 2 and [c.position for c in ordered] == [1, 2]
            assert [c.title for c in ordered] == [Path(c.body).name for c in ordered]
            assert answer.splitlines()[1] == "2. " + ordered[1].body
    for task, prompt in (("two", "Montre-moi le deuxième fichier"), ("one", "The second one")):
        async with checkpoints(tmp_path) as saver:
            reply = await run_turn(
                prompt,
                cfg.agent,
                sources[task],
                saver,
                ConfirmationGate(lambda _: pytest.fail()),
                lambda _: None,
                lambda _: None,
                ScriptedModel(responses=[]),
                thread_id=task,
            )
        assert (
            str(roots[task]) in reply and str(roots["one" if task == "two" else "two"]) not in reply
        )


async def test_content_approval_uses_invocation_metadata_and_denial_reads_nothing(
    tmp_path, monkeypatch
):
    import asyncio

    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    rt = main.Runtime(Config())
    pin, changed = Mock(), Mock()
    sample = Mock(
        side_effect=[
            desktop.InvocationSource(1, "source", pin),
            desktop.InvocationSource(2, "other", changed),
        ]
    )
    monkeypatch.setattr(rt.workbench.desktop, "sample_source", sample)
    read = Mock(return_value="fixture passage")
    clipboard = Mock()
    monkeypatch.setattr(desktop, "selection", read)
    monkeypatch.setattr(desktop.pyperclip, "paste", clipboard)
    monkeypatch.setattr(desktop.pyperclip, "copy", clipboard)
    await rt.control(
        ControlCommand(action="trigger_listen"), source=rt.workbench.desktop.sample_source()
    )
    # The window's focus changes during ASR; approval must not sample it again.
    for decision in (False, True):
        asking = asyncio.create_task(rt.gate.ask("selected_text", {"action": "read"}))
        await asyncio.sleep(0)
        read.assert_not_called()
        rt.resolve_confirmation(rt.gate.pending.action_id, decision)
        if await asking:
            assert await rt.workbench.desktop.selected_text("read") == "fixture passage"
    sample.assert_called_once()
    read.assert_called_once_with(pin)
    clipboard.assert_not_called()
    changed.validate.assert_not_called()


async def test_unsupported_selection_requires_explicit_content(tmp_path: Path, monkeypatch):
    adapter = desktop.Desktop(Config(), Cards(lambda _: None), tmp_path)
    monkeypatch.setattr(desktop, "selection", lambda *_: pytest.fail("Unexpected selection read"))
    monkeypatch.setattr(
        desktop.pyperclip, "paste", lambda: pytest.fail("Unexpected clipboard read")
    )
    assert "Paste the intended text" in await adapter.selected_text("read")
    card = next(iter(adapter.cards.events.values()))
    assert "Use this text" in card.choices
    await adapter.cards.choose(card.card_id, "Use this text", "User-supplied fixture")
    (result,) = adapter.cards.events.values()
    assert result.body == "User-supplied fixture" and "Replace" not in result.choices
