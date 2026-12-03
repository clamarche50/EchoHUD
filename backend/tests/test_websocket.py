import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from echo_backend.config import Config
from echo_backend.main import Runtime, create_app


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
