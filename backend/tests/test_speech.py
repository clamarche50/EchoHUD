import asyncio
from collections.abc import AsyncIterator

import numpy as np
import pytest

from echo_backend.config import Config
from echo_backend.speech import tts


@pytest.mark.parametrize(
    ("speech_config", "model", "language"),
    [
        ("stt_model: distil-small.en", "large-v3-turbo", None),
        ("stt_model: distil-small.en\n  stt_language: en", "distil-small.en", "en"),
        ("stt_model: small\n  stt_language: fr", "small", "fr"),
    ],
)
def test_existing_speech_config(tmp_path, speech_config, model, language):
    from echo_backend.config import load_config

    config_file = tmp_path / "config.yaml"
    config_file.write_text("speech:\n  " + speech_config + "\n")
    speech = load_config(config_file).speech
    assert (speech.stt_model, speech.stt_language) == (model, language)


def test_multilingual_transcription_uses_current_local_spellings(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from echo_backend.speech import stt

    monkeypatch.setattr(stt, "CONFIG_DIR", tmp_path)
    decoder = stt.Transcriber(Config().speech)
    decoder.model = Mock()
    decoder.model.transcribe.return_value = ([SimpleNamespace(text=" Château Frontenac")], None)
    samples = np.zeros(512, dtype=np.float32)
    decoder._transcribe(samples)
    decoder.model.transcribe.assert_called_with(
        samples, language=None, task="transcribe", beam_size=5, hotwords=None
    )
    (tmp_path / "speech-vocabulary.txt").write_text(
        "Gare du Palais\nChâteau Frontenac\n", encoding="utf-8-sig"
    )
    decoder.settings.stt_language = "fr"
    assert decoder._transcribe(samples) == "Château Frontenac"
    decoder.model.transcribe.assert_called_with(
        samples,
        language="fr",
        task="transcribe",
        beam_size=5,
        hotwords="Gare du Palais, Château Frontenac",
    )


async def tokens(*parts: str) -> AsyncIterator[str]:
    for part in parts:
        yield part


async def test_sentence_boundaries_across_tokens() -> None:
    result = [s async for s in tts.sentences(tokens("One.", " Two", "! Three?", "\n", "Tail"))]
    assert result == ["One.", "Two!", "Three?", "Tail"]


async def test_first_sentence_ready_before_generation_finishes():
    release = asyncio.Event()

    async def stream():
        yield "Ready. "
        await release.wait()
        yield "Finished."

    chunks = tts.sentences(stream())
    assert await asyncio.wait_for(anext(chunks), 1) == "Ready."
    release.set()
    assert await anext(chunks) == "Finished."


@pytest.mark.parametrize(
    ("parts", "expected"),
    [
        (["Ready 😊 to go! ", "👩", "🏽‍💻 🇨", "🇦 1️⃣"], ["Ready to go!"]),
        (
            [
                "On Saturday, December 5, 2026, you have a *",
                "*Haircut appointment*",
                "* scheduled for **11:00 AM Eastern Time*",
                "*. Let me know if you need help ",
                "with anything else! 😊",
            ],
            [
                "On Saturday, December 5, 2026, you have a Haircut appointment scheduled for "
                "11:00 AM Eastern Time.",
                "Let me know if you need help with anything else!",
            ],
        ),
        (["**First. ", "Second.", "** Third."], ["First.", "Second.", "Third."]),
        (["Use 2 ** 3 or x**2. ", "Press *."], ["Use 2 ** 3 or x**2.", "Press *."]),
    ],
)
async def test_text_sent_to_synthesizer(
    monkeypatch: pytest.MonkeyPatch,
    parts: list[str],
    expected: list[str],
) -> None:
    speaker = tts.Speaker(Config(), lambda event: None)
    spoken: list[str] = []

    def synthesize(text: str) -> tuple[tts.PCM, int]:
        spoken.append(text)
        return np.empty(0, dtype=np.float32), 16000

    monkeypatch.setattr(speaker, "_synthesize", synthesize)
    await speaker.speak(tokens(*parts), lambda: None)
    assert spoken == expected


def test_delayed_playback_echo_and_independent_microphone_audio() -> None:
    rng = np.random.default_rng(17)
    samples = rng.normal(0, 0.2, 2048).astype(np.float32)
    speaker = tts.Speaker(Config(), lambda event: None)
    speaker.remember_output(samples, 16000)
    assert speaker.matches_output(samples[330:842] * 0.4)
    assert not speaker.matches_output(rng.normal(0, 0.2, 512).astype(np.float32))


async def test_interrupt_aborts_active_device(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[str] = []
    running = asyncio.Event()

    class Stream:
        def __init__(self, **kwargs: object) -> None:
            self.finished = kwargs["finished_callback"]

        def start(self) -> None:
            running.set()

        def abort(self) -> None:
            events.append("abort")

        def close(self) -> None:
            events.append("close")

    speaker = tts.Speaker(Config(), lambda event: None)
    monkeypatch.setattr(tts.sd, "OutputStream", Stream)
    monkeypatch.setattr(speaker, "_synthesize", lambda text: (np.ones(16000, np.float32), 16000))
    speaking = asyncio.create_task(speaker.speak(tokens("First. Second."), lambda: None))
    await asyncio.wait_for(running.wait(), 2)
    await asyncio.wait_for(speaker.interrupt(), 1)
    with pytest.raises(asyncio.CancelledError):
        await speaking
    assert events == ["abort", "close"]


async def test_finished_callback_returns_void(monkeypatch: pytest.MonkeyPatch) -> None:
    class Stream:
        def __init__(self, *, finished_callback, **kwargs):
            self.finished = finished_callback

        def start(self) -> None:
            assert self.finished() is None

        def abort(self) -> None:
            pass

        def close(self) -> None:
            pass

    monkeypatch.setattr(tts.sd, "OutputStream", Stream)
    speaker = tts.Speaker(Config(), lambda event: None)
    await asyncio.wait_for(speaker._play(np.zeros(512, np.float32), 16000), 1)

async def test_recognizer_switch_applies_live_and_survives_restart(tmp_path, monkeypatch):
    from echo_backend import config
    from echo_backend.main import Runtime
    from echo_backend.protocol import ControlCommand

    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr("echo_backend.main.DATA_DIR", tmp_path)
    runtime = Runtime(Config())
    for mode, model, language in (
        ("english", "distil-small.en", "en"),
        ("multilingual", "large-v3-turbo", None),
    ):
        previous = runtime.transcriber
        await runtime.control(ControlCommand(action="update_config", payload={"recognizer": mode}))
        assert runtime.transcriber is not previous
        assert runtime.snapshot().recognizer == mode
        speech = config.load_config().speech
        assert (speech.stt_model, speech.stt_language) == (model, language)
        assert runtime.transcriber.settings == speech
