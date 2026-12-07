import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from echo_backend.config import Config
from echo_backend.main import Runtime, create_app


@pytest.mark.parametrize(
    ("phrase", "expected"),
    [("Do it.", True), ("stop", False), ("no", False), ("Oui !", True), ("Annule.", False)],
)
async def test_voice_confirmation_is_bound_to_pending_action(
    tmp_path, monkeypatch, phrase, expected
):
    from unittest.mock import AsyncMock

    import numpy as np

    from echo_backend.config import Config

    monkeypatch.setattr("echo_backend.main.DATA_DIR", tmp_path)
    rt = Runtime(Config())
    monkeypatch.setattr(rt.transcriber, "transcribe", AsyncMock(return_value=phrase))
    asking = asyncio.create_task(rt.gate.ask("git_commit_staged", {"message": "Review"}))
    await asyncio.sleep(0)
    await rt.confirm_voice(np.zeros(512), "expired")
    assert not asking.done()
    await rt.confirm_voice(np.zeros(512), rt.gate.pending.action_id)
    assert await asking is expected


def test_hud_confirmation_request_and_approval(tmp_path, monkeypatch):
    monkeypatch.setattr("echo_backend.main.DATA_DIR", tmp_path)
    outcomes = []

    async def ask(rt):
        outcomes.append(await rt.gate.ask("git_commit_staged", {"message": "Update tests"}))
        rt.transition(rt.state.IDLE)

    monkeypatch.setattr(Runtime, "capture", ask)
    with (
        TestClient(create_app(Config())) as client,
        client.websocket_connect("/ws", headers={"Origin": "tauri://localhost"}) as ws,
    ):
        while (event := ws.receive_json())["type"] != "confirmation_request":
            pass
        assert event["risk"] == "confirm" and event["parameters"]["message"] == "Update tests"
        ws.send_json(
            {
                "action": "confirm_action",
                "payload": {"approved": True, "action_id": event["action_id"]},
            }
        )
        assert ws.receive_json()["state"] == "IDLE" and outcomes == [True]


async def test_voice_turn_distinguishes_transcription_from_model_work(tmp_path, monkeypatch):
    import numpy as np

    monkeypatch.setattr("echo_backend.main.DATA_DIR", tmp_path)
    runtime = Runtime(Config())
    runtime.registry = {}
    observed = []

    async def transcribe(samples):
        observed.append(runtime.agent_state.label)
        return "Hello"

    async def run(*args, **kwargs):
        observed.append(runtime.agent_state.label)
        return ""

    async def speak(tokens, started):
        assert [text async for text in tokens] == []

    monkeypatch.setattr(runtime.transcriber, "transcribe", transcribe)
    monkeypatch.setattr("echo_backend.main.run_turn", run)
    monkeypatch.setattr(runtime.speaker, "speak", speak)
    await runtime.on_utterance(np.zeros(512, dtype=np.float32))
    assert observed == ["Transcribing...", "Preparing request..."]
    assert runtime.agent_state.state == "idle"


async def test_confirmation_wait_is_silent_and_result_is_spoken(tmp_path, monkeypatch):
    monkeypatch.setattr("echo_backend.main.DATA_DIR", tmp_path)
    runtime = Runtime(Config())
    runtime.registry = {}
    ready = asyncio.Event()
    spoken = []

    async def run(prompt, settings, registry, saver, gate, activity, token, **kwargs):
        ready.set()
        assert await gate.ask("open_google_maps", {"place": "Québec"})
        token("Map opened.")
        kwargs["spoken"]("Map opened.")
        return "Map opened."

    async def speak(tokens, started):
        async for text in tokens:
            spoken.append(text)

    monkeypatch.setattr("echo_backend.main.run_turn", run)
    monkeypatch.setattr(runtime.speaker, "speak", speak)
    task = asyncio.create_task(runtime.respond("Open a map"))
    await asyncio.wait_for(ready.wait(), 5)
    assert runtime.gate.pending and not spoken
    runtime.gate.resolve(runtime.gate.pending.action_id, True)
    await asyncio.wait_for(task, 5)
    assert spoken == ["Map opened."]


def test_hud_protocol_and_atomic_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr("echo_backend.main.DATA_DIR", tmp_path)

    async def silent_device(runtime: Runtime) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(Runtime, "capture", silent_device)
    with TestClient(create_app(Config())) as client:
        assert client.get("/health").json()["status"] == "ok"
        with client.websocket_connect("/ws", headers={"Origin": "tauri://localhost"}) as ws:
            assert ws.receive_json()["state"] == "IDLE"
            ws.send_json(
                {
                    "type": "control",
                    "action": "update_config",
                    "payload": {"llm_model": "", "wake_threshold": 0.7},
                }
            )
            assert ws.receive_json()["state"] == "ERROR"
            ws.send_json({"type": "control", "action": "toggle_mute"})
            muted = ws.receive_json()
            assert muted["muted"] and muted["wake_threshold"] == 0.5
            ws.send_json(
                {
                    "action": "update_config",
                    "payload": {"llm_model": "bench", "wake_threshold": 0.8},
                }
            )
            changed = ws.receive_json()
            assert (changed["llm_model"], changed["wake_threshold"]) == ("bench", 0.8)
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect("/ws", headers={"Origin": "https://example.org"}),
        ):
            pytest.fail("Untrusted browser origin accepted")


def test_agent_state_replay_and_legacy_client(monkeypatch, tmp_path):
    from echo_backend.protocol import AgentStateEvent, AssistantState

    monkeypatch.setattr("echo_backend.main.DATA_DIR", tmp_path)

    async def working(rt):
        rt.transition(AssistantState.TOOL_CALL)
        rt.phase(
            AgentStateEvent(state="tool_call", tool="system_stats", label="Running system_stats...")
        )
        await asyncio.Event().wait()

    monkeypatch.setattr(Runtime, "capture", working)
    with TestClient(create_app(Config())) as client:
        for endpoint in ["/ws?agent_state=1", "/ws", "/ws?agent_state=1"]:
            with client.websocket_connect(endpoint, headers={"Origin": "tauri://localhost"}) as ws:
                assert ws.receive_json()["type"] == "state"
                if "?" in endpoint:
                    assert ws.receive_json()["tool"] == "system_stats"
                ws.send_json({"action": "update_config", "payload": {}})
                assert ws.receive_json()["type"] == "state"


def test_reconnect_replays_pending_card_and_applies_edit_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("echo_backend.main.DATA_DIR", tmp_path)
    saved: list[str] = []

    async def copy(text: str) -> str:
        saved.append(text)
        return "Copied."

    async def preview(runtime: Runtime) -> None:
        runtime.workbench.cards.show("Draft", "Original", {"Copy": copy}, editable=True)
        await asyncio.Event().wait()

    monkeypatch.setattr(Runtime, "capture", preview)
    with TestClient(create_app(Config())) as client:
        with client.websocket_connect("/ws", headers={"Origin": "tauri://localhost"}) as first:
            assert first.receive_json()["type"] == "state"
            pending = first.receive_json()
            assert pending["editable"] and pending["body"] == "Original"
        with client.websocket_connect("/ws", headers={"Origin": "tauri://localhost"}) as second:
            assert second.receive_json()["type"] == "state"
            assert second.receive_json() == pending
            request = {
                "action": "card_choice",
                "payload": {"card_id": pending["card_id"], "choice": "Copy", "text": "Edited"},
            }
            second.send_json(request)
            assert second.receive_json()["removed"]
            assert second.receive_json()["text"] == "Copied."
            second.send_json(request)
            second.send_json({"action": "toggle_mute"})
            assert second.receive_json()["muted"]
        assert saved == ["Edited"]


def test_pending_approval_accepts_hud_decision(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("echo_backend.main.DATA_DIR", tmp_path)

    async def pending(runtime: Runtime) -> None:
        approved = await runtime.gate.ask("synthetic_tool", {})
        runtime.transition(runtime.state, "approved" if approved else "denied")

    monkeypatch.setattr(Runtime, "capture", pending)
    with (
        TestClient(create_app(Config())) as client,
        client.websocket_connect("/ws", headers={"Origin": "tauri://localhost"}) as hud,
    ):
        assert hud.receive_json()["state"] == "CONFIRMATION"
        action = hud.receive_json()["action_id"]
        hud.send_json(
            {"action": "confirm_action", "payload": {"action_id": action, "approved": False}}
        )
        assert hud.receive_json()["detail"] == "denied"


@pytest.mark.parametrize("reply_by_voice", [False, True])
async def test_clarification_resumes_checkpoint(tmp_path, monkeypatch, reply_by_voice):
    from typing import Self
    from unittest.mock import AsyncMock

    import numpy as np
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage, HumanMessage

    from echo_backend.agent.memory import checkpoints
    from echo_backend.protocol import ControlCommand

    class Model(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs) -> Self:
            assert "ask_clarification" in [t.name for t in tools]
            return self

    model = Model(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "ask_clarification",
                        "args": {
                            "question": "Which term did you mean?",
                            "choices": ["Idempotency", "Potency"],
                        },
                        "id": "q1",
                    }
                ],
            ),
            AIMessage(content="Idempotency means repeats have the same effect as one execution."),
        ]
    )
    monkeypatch.setattr("echo_backend.main.DATA_DIR", tmp_path)
    monkeypatch.setattr("echo_backend.agent.graph.ollama", lambda *a, **kw: model)
    runtime = Runtime(Config())
    runtime.registry = {}

    async def speak(tokens, started):
        async for _ in tokens:
            pass

    monkeypatch.setattr(runtime.speaker, "speak", speak)
    monkeypatch.setattr(
        runtime.transcriber, "transcribe", AsyncMock(return_value="Define idem potency.")
    )
    await runtime.on_utterance(np.zeros(512, dtype=np.float32))
    card = runtime.question
    assert card and card.choices == ["Idempotency", "Potency"]

    def send(value):
        return ControlCommand(
            action="card_choice", payload={"card_id": card.card_id, "choice": "Send", "text": value}
        )

    await runtime.control(send("  "))
    assert runtime.question is card
    if reply_by_voice:
        monkeypatch.setattr(
            runtime.transcriber, "transcribe", AsyncMock(return_value="Idempotency")
        )
        await runtime.on_utterance(np.zeros(512, dtype=np.float32))
    else:
        await runtime.control(send("Idempotency"))
        assert runtime.turn
        await runtime.turn
    assert runtime.question is None
    await runtime.control(send("Stale reply"))
    async with checkpoints(tmp_path) as saver:
        saved = await saver.aget_tuple({"configurable": {"thread_id": "desktop"}})
    messages = saved.checkpoint["channel_values"]["messages"]
    assert [m.text for m in messages if isinstance(m, HumanMessage)] == [
        "Define idem potency.",
        "Idempotency",
    ]
    assert messages[-1].text.startswith("Idempotency means")


@pytest.mark.parametrize(
    ("phrase", "silent", "held"),
    [
        ("TSP", False, False),
        ("stop doing that", False, False),
        ("Stop.", True, True),
        ("stop talking", True, False),
        ("Ordinary, stop talking.", True, False),
        ("Jarvis arrête de parler", True, False),
        ("Don't stop talking", False, False),
        ("Say stop talking", False, False),
        ("Why stop talking?", False, False),
        ("arrête", True, True),
    ],
)
async def test_spoken_stop_retains_text_and_generation(tmp_path, monkeypatch, phrase, silent, held):
    from unittest.mock import AsyncMock

    import numpy as np

    from echo_backend.protocol import AssistantState, TranscriptEvent

    monkeypatch.setattr("echo_backend.main.DATA_DIR", tmp_path)
    rt = Runtime(Config())
    turn = rt.start_turn(asyncio.Event().wait)
    response = TranscriptEvent(role="assistant", text="TSP is the traveling salesman problem.")
    rt.publish(response)
    rt.transition(AssistantState.SPEAKING)
    pcm = np.zeros(512)
    monkeypatch.setattr(rt.transcriber, "transcribe", AsyncMock(return_value=phrase))
    try:
        await asyncio.wait_for(rt.check_stop(pcm, turn), 1)
        assert rt.owner.silent is silent and rt.owner.held.is_set() is held
        assert rt.gate.pending is None and not turn.done()
        assert rt.last_transcript == response
    finally:
        turn.cancel()
        await asyncio.gather(turn, return_exceptions=True)

async def test_next_playback_segment_survives_busy_recognizer(tmp_path, monkeypatch):
    import numpy as np

    from echo_backend.protocol import AssistantState, TranscriptEvent

    monkeypatch.setattr("echo_backend.main.DATA_DIR", tmp_path)
    runtime = Runtime(Config())
    turn = runtime.start_turn(asyncio.Event().wait)
    text = TranscriptEvent(role="assistant", text="Keep this answer visible.")
    runtime.publish(text)
    runtime.transition(AssistantState.SPEAKING)
    word = np.zeros(512, dtype=np.float32)
    command = np.ones(512, dtype=np.float32)
    started, release = asyncio.Event(), asyncio.Event()
    segments = []

    async def recognize(pcm):
        segments.append(pcm)
        if pcm is word:
            started.set()
            await release.wait()
            return "ordinary"
        return "stop talking"

    monkeypatch.setattr(runtime.transcriber, "transcribe", recognize)
    runtime.pending_playback = (word, turn)
    worker = asyncio.create_task(runtime.playback_commands())
    try:
        await asyncio.wait_for(started.wait(), 1)
        runtime.pending_playback = (command, turn)
        release.set()
        await asyncio.wait_for(worker, 2)
        assert [id(pcm) for pcm in segments] == [id(word), id(command)]
        assert runtime.owner.silent and not runtime.owner.held.is_set() and not turn.done()
        assert runtime.last_transcript == text
    finally:
        release.set()
        turn.cancel()
        await asyncio.gather(worker, turn, return_exceptions=True)
