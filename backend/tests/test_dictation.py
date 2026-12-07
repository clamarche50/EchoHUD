import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock

import numpy as np

from echo_backend import main
from echo_backend.audio.vad_wake import Detection
from echo_backend.config import Config
from echo_backend.dictation import DEFAULT_STOP, Dictation, dictation_request
from echo_backend.protocol import AssistantState
from echo_backend.tools.browser import blank_chrome_request
from echo_backend.tools.policy import Risk, call_risk


def test_start_phrase_and_word_boundaries():
    assert dictation_request("Start dictation.") == DEFAULT_STOP
    assert dictation_request('Transcribe my speech until I say “Blue lantern”.') == "Blue lantern"
    request = "Can you transcribe the paragraph I'm going to say out loud?"
    assert dictation_request(request) == DEFAULT_STOP
    assert dictation_request("Transcribe this audio file.") is None
    session = Dictation("end note")
    assert not session.append("Weekend notes are ready.")
    assert not session.append("Send them. End")
    assert session.append("note.") and session.text == "Weekend notes are ready. Send them."


async def test_microphone_pause_continuation_final_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    rt = main.Runtime(Config())
    frames = asyncio.Queue()

    @asynccontextmanager
    async def microphone(_):
        yield frames

    detector = Mock()
    detector.process.side_effect = lambda frame, *_args, **_kwargs: Detection(
        "utterance", frame if frame[0] else None
    )
    monkeypatch.setattr(main, "microphone", microphone)
    monkeypatch.setattr(main, "VoiceDetector", lambda _: detector)
    monkeypatch.setattr(main, "run_turn", AsyncMock(side_effect=AssertionError("unexpected LLM")))
    copied = []
    monkeypatch.setattr("echo_backend.tools.system_tools.write_clipboard", copied.append)
    monkeypatch.setattr(rt.transcriber, "transcribe", AsyncMock(side_effect=[
        "Transcribe my speech until I say blue lantern.",
        "Open a Chrome tab.", "Keep these words. Blue", "lantern.",
    ]))
    capture = asyncio.create_task(rt.capture())
    try:
        async with asyncio.timeout(5):
            while rt.detector is None:
                await asyncio.sleep(0.01)
            rt.transition(AssistantState.LISTENING)
            await frames.put(np.ones(512, dtype=np.float32))
            while rt.dictation is None:
                await asyncio.sleep(0.01)
            for value in (0, 1, 0, 1, 1):
                await frames.put(np.full(512, value, dtype=np.float32))
            await rt.turn
        assert rt.dictation is None and rt.state == AssistantState.IDLE
        card, = rt.workbench.cards.events.values()
        assert card.body == "Open a Chrome tab. Keep these words."
        assert card.editable and copied == []
        await rt.workbench.cards.choose(card.card_id, "Copy", "Edited text.")
        assert copied == ["Edited text."]
    finally:
        capture.cancel()
        await asyncio.gather(capture, return_exceptions=True)


async def test_blank_chrome_dispatch_bypasses_model_and_approval(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    rt = main.Runtime(Config())
    launch = Mock(return_value="Opened blank Chrome.")
    monkeypatch.setattr(main, "open_chrome", launch)
    monkeypatch.setattr(main, "build_registry", AsyncMock(side_effect=AssertionError))
    await rt.respond("Open a Chrome page.")
    launch.assert_called_once_with("", False)
    assert rt.gate.pending is None and blank_chrome_request("Open a new Chrome window") is True
    assert blank_chrome_request("Open a Chrome tab to example.org") is None
    assert call_risk("open_chrome", {}, True) == Risk.SAFE
    assert call_risk("open_chrome", {"url": "example.org"}, True) == Risk.CONFIRM
