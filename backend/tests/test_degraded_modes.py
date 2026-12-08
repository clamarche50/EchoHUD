"""A denied permission, a headless session or an absent app/model leaves the rest working.

The runtime here is real; only the operating system's answers are replaced: the microphone
refuses access, no display server exists, and nothing listens on the model server's port.
"""

import sys
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from echo_backend import main
from echo_backend.config import Agent, Audio, Config
from echo_backend.protocol import AssistantState, ServerEvent, TranscriptEvent
from echo_backend.watchers import sources


def closed_port() -> str:
    import socket

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    return f"http://127.0.0.1:{port}"  # Released: connections are refused.


@pytest.fixture
def degraded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> main.Runtime:
    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    monkeypatch.setattr(main, "CONFIG_DIR", tmp_path)
    for name in ("DISPLAY", "WAYLAND_DISPLAY"):
        monkeypatch.delenv(name, raising=False)

    @asynccontextmanager
    async def denied(_: Audio) -> AsyncIterator[None]:
        raise PermissionError("Microphone access denied by the operating system")
        yield

    # The real window probe on a Linux session without a usable window library.
    monkeypatch.setattr(sources.sys, "platform", "linux")
    monkeypatch.setitem(sys.modules, "pywinctl", None)
    monkeypatch.setattr(main, "microphone", denied)
    return main.Runtime(Config(agent=Agent(ollama_base_url=closed_port())))


def transcripts(rt: main.Runtime) -> Callable[[], list[str]]:
    events: list[ServerEvent] = []
    original = rt.publish

    def publish(event: ServerEvent) -> None:
        events.append(event)
        original(event)

    rt.publish = publish  # type: ignore[method-assign]

    def answers() -> list[str]:
        return [
            e.text
            for e in events
            if isinstance(e, TranscriptEvent) and e.role == "assistant" and e.is_final
        ]

    return answers


async def test_core_features_survive_denied_microphone_no_display_and_no_model(
    degraded: main.Runtime, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = degraded
    answers = transcripts(rt)

    async def speak(tokens: AsyncIterator[str], started: Callable[[], None]) -> None:
        async for _ in tokens:
            started()

    monkeypatch.setattr(rt.speaker, "speak", speak)
    try:
        await rt.capture()
        assert rt.state == AssistantState.ERROR and "denied" in (rt.audio_error or "")

        await rt.typed_turn("Set a five-minute timer")
        assert answers()[-1] == "Timer set for 300 seconds." and len(rt.timers.tasks) == 1
        assert rt.state == AssistantState.IDLE

        await rt.typed_turn("Remember that my desk is in room 4B")
        assert [f.text for f in rt.companion.facts.facts()] == ["my desk is in room 4B"]

        # The model is unreachable: the request fails visibly, nothing crashes.
        await rt.typed_turn("Why is the sky blue?")
        assert rt.state == AssistantState.ERROR
        assert rt.detail == "The local model server isn't running. Start Ollama, then try again."

        # Unrelated features still work afterwards.
        await rt.typed_turn("Set a two-minute timer")
        assert answers()[-1] == "Timer set for 120 seconds." and len(rt.timers.tasks) == 2
        assert rt.state == AssistantState.IDLE
        status = rt.companion.status()
        assert status.facts and not status.recall
    finally:
        await rt.timers.close()


def test_missing_model_and_unknown_failures_are_named(degraded: main.Runtime) -> None:
    from ollama import ResponseError

    model = degraded.config.agent.llm_model
    missing = ExceptionGroup("turn", [ResponseError(f"model '{model}' not found", 404)])
    assert degraded.failure_detail(missing, "Reply failed.") == (
        f"The model {model} isn't installed. Run: ollama pull {model}"
    )
    assert degraded.failure_detail(ValueError("x"), "Reply failed.") == (
        "Reply failed. Check backend logs."
    )
    import httpx

    elsewhere = httpx.ConnectError("refused", request=httpx.Request("GET", "http://10.0.0.9/"))
    assert degraded.failure_detail(elsewhere, "Reply failed.") == (
        "Reply failed. Check backend logs."
    )


def test_absent_application_is_named_without_launching(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess

    from echo_backend.tools.cards import Cards
    from echo_backend.tools.desktop import Desktop

    def launched(*args: object, **kwargs: object) -> None:
        pytest.fail("Nothing may be launched for an absent application")

    monkeypatch.setattr(subprocess, "Popen", launched)
    config = Config(applications={"Spotify": ["echohud-absent-player"]})
    desktop = Desktop(config, Cards(lambda _: None), tmp_path)
    with pytest.raises(ValueError, match="Spotify isn't installed here: echohud-absent-player"):
        desktop.launch_app("Spotify")
