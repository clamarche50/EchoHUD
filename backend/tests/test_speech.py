import asyncio
from collections.abc import AsyncIterator

import numpy as np
import pytest

from echo_backend.config import Config
from echo_backend.speech import tts


async def tokens(*parts: str) -> AsyncIterator[str]:
    for part in parts:
        yield part


async def test_sentence_boundaries_across_tokens() -> None:
    result = [s async for s in tts.sentences(tokens("One.", " Two", "! Three?", "\n", "Tail"))]
    assert result == ["One.", "Two!", "Three?", "Tail"]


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
