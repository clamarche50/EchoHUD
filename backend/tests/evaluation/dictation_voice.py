"""Exercise continuous dictation through cached Whisper, Kokoro and real VAD without a mic."""

import asyncio
import os
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np


async def run():
    os.environ.update(HF_HUB_OFFLINE="1", LANGSMITH_TRACING="false", LANGCHAIN_TRACING_V2="false")
    from echo_backend import main
    from echo_backend.audio.vad_wake import VoiceDetector
    from echo_backend.config import Config
    from echo_backend.protocol import AssistantState

    with TemporaryDirectory() as temp, patch.object(main, "DATA_DIR", Path(temp)):
        runtime = main.Runtime(Config())
        detector = VoiceDetector(runtime.config)
        runtime.detector = detector
        for command, ending in (
            ("Start dictation", "Stop transcribing"),
            ("Transcribe my speech until I say blue lantern", "Blue lantern"),
        ):
            turn = runtime.start_turn(partial(runtime.respond, command))
            try:
                async with asyncio.timeout(120):
                    while runtime.dictation is None:
                        await asyncio.sleep(0.01)
                    session = runtime.dictation
                    for text in ("The library opens today.", "Please bring a book.", ending):
                        wave, rate = await asyncio.to_thread(runtime.speaker._synthesize, text)
                        pcm = np.interp(
                            np.arange(0, len(wave), rate / 16000), np.arange(len(wave)), wave
                        ).astype("float32")
                        for frame in np.pad(pcm, (2048, 32768 - len(pcm) % 512)).reshape(-1, 512):
                            result = detector.process(frame, AssistantState.LISTENING, 0.1)
                            if result and result.pcm is not None:
                                session.enqueue(result.pcm)
                    await turn
                card = list(runtime.workbench.cards.events.values())[-1]
                words = card.body.casefold()
                assert "library" in words and "book" in words and ending.casefold() not in words
                assert "Copy" in card.choices
                print(f"{ending}: {card.body}", flush=True)
            finally:
                turn.cancel()
                await asyncio.gather(turn, return_exceptions=True)


if __name__ == "__main__":
    asyncio.run(run())
