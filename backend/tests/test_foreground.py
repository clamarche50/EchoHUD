import asyncio
import threading
from functools import partial

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk
from langchain_core.tools import StructuredTool

from echo_backend import main
from echo_backend.agent.graph import ConfirmationGate, run_turn
from echo_backend.agent.memory import Notes, checkpoints
from echo_backend.agent.models import endpoint, ollama
from echo_backend.config import Agent, Config
from echo_backend.foreground import Superseded, check_effect
from echo_backend.protocol import AssistantState, ControlCommand, SpectrumEvent, TranscriptEvent
from echo_backend.tools.registry import Entry


async def test_listen_wins_after_approval_at_native_write(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    rt = main.Runtime(Config())
    notes = Notes(tmp_path)
    at_write, release, finished = (threading.Event() for _ in range(3))

    def before_sql():
        at_write.set()
        assert release.wait(5)
        check_effect()

    monkeypatch.setattr("echo_backend.agent.memory.check_effect", before_sql)

    def write():
        try:
            notes.save_note("Superseded fixture")
        except Superseded:
            pass
        finally:
            finished.set()

    async def approved():
        if await rt.gate.ask("save_note", {"markdown": "Superseded fixture"}):
            await asyncio.to_thread(write)

    turn = rt.start_turn(approved)
    await asyncio.sleep(0)
    action = rt.gate.pending.action_id
    assert rt.gate.resolve(action, True)
    try:
        assert await asyncio.to_thread(at_write.wait, 3)
        owner = rt.audio_controls()
        await rt.control(ControlCommand(action="take_floor", payload=owner.model_dump()))
        assert turn.cancelled() and rt.state == AssistantState.LISTENING
        assert not rt.gate.resolve(action, True)
    finally:
        release.set()
    assert await asyncio.to_thread(finished.wait, 3)
    assert notes.search_notes("Superseded fixture") == "No matching notes."


async def test_stop_allows_silent_text_and_stale_task_cancel_is_ignored(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    rt = main.Runtime(Config())
    rt.registry = {}
    first, resume = asyncio.Event(), asyncio.Event()
    spoken = []

    async def produce(*args, spoken, **kwargs):
        token = args[6]
        token("First. ")
        spoken("First. ")
        await resume.wait()
        token("Second.")
        spoken("Second.")
        return "First. Second."

    async def play(tokens, started):
        async for word in tokens:
            spoken.append(word)
            started()
            first.set()

    monkeypatch.setattr(main, "run_turn", produce)
    monkeypatch.setattr(rt.speaker, "speak", play)
    turn = rt.start_turn(partial(rt.respond, "Fixture"))
    await asyncio.wait_for(first.wait(), 3)
    previous = rt.audio_controls().model_dump()
    await rt.control(ControlCommand(action="stop_audio", payload=previous))
    assert rt.gate.pending is None and not turn.done()
    resume.set()
    await asyncio.wait_for(turn, 3)
    assert rt.last_transcript == TranscriptEvent(role="assistant", text="First. Second.")
    assert spoken == ["First. "]
    next_turn = rt.start_turn(asyncio.Event().wait)
    await rt.control(ControlCommand(action="cancel_task", payload=previous))
    assert not next_turn.done()
    await rt.control(ControlCommand(action="cancel_task", payload=rt.audio_controls().model_dump()))
    assert next_turn.cancelled() and rt.owner is None and rt.state == AssistantState.IDLE


async def test_superseded_worker_cannot_emit_late_spectrum_or_replace_text(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    rt = main.Runtime(Config())
    entered = asyncio.Event()

    async def late():
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            rt.publish(SpectrumEvent(source="tts", bands=[1] * 32, rms=1))
            rt.publish(TranscriptEvent(role="assistant", text="old"))
            rt.transition(AssistantState.SPEAKING)

    rt.start_turn(late)
    await entered.wait()
    await rt.control(ControlCommand(action="trigger_listen"))
    assert rt.last_spectrum == 0 and rt.last_transcript is None
    assert rt.state == AssistantState.LISTENING


def test_negotiated_and_original_clients_share_one_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DATA_DIR", tmp_path)

    async def no_audio(rt):
        await asyncio.Event().wait()

    monkeypatch.setattr(main.Runtime, "capture", no_audio)
    headers = {"Origin": "tauri://localhost"}
    with (
        TestClient(main.create_app(Config())) as client,
        client.websocket_connect("/ws", headers=headers) as legacy,
        client.websocket_connect("/ws?audio_controls=1", headers=headers) as modern,
    ):
        assert legacy.receive_json()["state"] == modern.receive_json()["state"] == "IDLE"
        caps = modern.receive_json()
        assert caps["type"] == "audio_controls"
        legacy.send_json({"action": "take_floor", "payload": caps})
        legacy.send_json({"action": "update_config"})
        assert legacy.receive_json()["state"] == "IDLE"
        modern.send_json({"action": "take_floor", "payload": caps})
        assert legacy.receive_json()["state"] == "LISTENING"


async def test_late_tool_chunks_never_reach_display_or_speech(tmp_path, monkeypatch):
    model = ollama(Agent())

    async def chunks(self, messages, **kwargs):
        for part in [
            AIMessageChunk(content="<thi", additional_kwargs={"reasoning_content": "secret"}),
            AIMessageChunk(content="nk>internal</thi"),
            AIMessageChunk(content="nk>Opened it."),
            AIMessageChunk(
                content="",
                tool_call_chunks=[
                    {"name": "open_chrome", "id": "fixture", "args": "{}", "index": 0}
                ],
            ),
        ]:
            yield ChatGenerationChunk(message=part)

    monkeypatch.setattr(type(model), "_astream", chunks)
    calls = []

    def open_chrome() -> str:
        """Open Chrome."""
        calls.append(1)
        return "Receipt " + "x" * 500

    registry = {"open_chrome": Entry(StructuredTool.from_function(open_chrome), True)}
    spoken, display = [], []
    gate = ConfirmationGate(lambda req: gate.resolve(req.action_id, True))
    async with checkpoints(tmp_path) as saver:
        answer = await run_turn(
            "Open Chrome",
            Agent(),
            registry,
            saver,
            gate,
            lambda _: None,
            display.append,
            model,
            spoken=spoken.append,
        )
    assert calls == [1] and display == [answer] and answer == "Receipt " + "x" * 500
    assert spoken == ["The result is in the HUD."]


def test_model_endpoints_are_explicit_and_private_helpers_stay_local():
    cfg = Agent(ollama_base_url="http://example.invalid")
    with pytest.raises(ValueError, match="loopback"):
        endpoint(cfg)
    cfg.allow_remote_inference = True
    assert endpoint(cfg) == cfg.ollama_base_url
    with pytest.raises(ValueError, match="loopback"):
        endpoint(cfg, private_content=True)


async def test_replaceable_updates_remain_bounded_and_keep_final_text():
    from echo_backend.delivery import Outbox, SlowClient
    from echo_backend.protocol import StateEvent

    queue = Outbox(phases=False, audio=False, capacity=4)
    for i in range(3000):
        queue.put_nowait(SpectrumEvent(source="mic", bands=[0] * 32, rms=i))
        queue.put_nowait(TranscriptEvent(role="assistant", text=str(i), is_final=False))
    queue.put_nowait(TranscriptEvent(role="assistant", text="complete"))
    assert len(queue.pending) == 2
    assert (await queue.get()).rms == 2999
    assert (await queue.get()).text == "complete"
    for _ in range(5):
        queue.put_nowait(StateEvent(state=AssistantState.IDLE))
    with pytest.raises(SlowClient):
        await queue.get()


def test_file_format_and_folder_route_with_distractors():
    from echo_backend.tools.registry import select_tools

    def lookup() -> str:
        """Find an item."""
        return ""

    registry = {
        name: Entry(StructuredTool.from_function(lookup, name=name), False)
        for name in [*(f"lookup_{i}" for i in range(40)), "find_files"]
    }
    for prompt in ("Which CSV is in Documents?", "Quel DOCX est sur le bureau ?"):
        assert select_tools(prompt, registry)[0].name == "find_files"
