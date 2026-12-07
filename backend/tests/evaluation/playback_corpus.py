"""Synthetic microphone frames through production VAD, echo filter, Whisper and stop controls."""

import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np


async def run():
    os.environ.update(HF_HUB_OFFLINE="1", LANGSMITH_TRACING="false", LANGCHAIN_TRACING_V2="false")
    from echo_backend import main
    from echo_backend.audio.vad_wake import VoiceDetector
    from echo_backend.config import Config
    from echo_backend.protocol import AssistantState, TranscriptEvent
    from echo_backend.speech import stt

    with (
        TemporaryDirectory(prefix="echohud-voice-fixture-") as temp,
        patch.object(main, "DATA_DIR", Path(temp)),
        patch.object(stt, "CONFIG_DIR", Path(temp)),
    ):
        cfg = Config()
        runtime = main.Runtime(cfg)
        vad = VoiceDetector(cfg)
        trials = [
            ("Ordinary.", False, False),
            ("Ordinary, stop talking.", False, True),
            ("Stop talking.", False, True),
            ("Don't stop talking.", False, False),
            ("Jarvis, arrête de parler.", False, True),
            ("Stop talking.", True, False),
        ]
        for text, echo, wanted in trials:
            vad.reset()
            wav, rate = await asyncio.to_thread(runtime.speaker._synthesize, text)
            x = np.interp(np.arange(0, len(wav), rate / 16000), np.arange(len(wav)), wav).astype(
                "float32"
            )
            frames = np.pad(x, (1024, 8192 - len(x) % 512)).reshape(-1, 512)
            turn = runtime.start_turn(asyncio.Event().wait)
            transcript = TranscriptEvent(role="assistant", text="Read this answer while I speak.")
            runtime.publish(transcript)
            runtime.transition(AssistantState.SPEAKING)
            try:
                for frame in frames:
                    if echo:
                        runtime.speaker.remember_output(frame, 16000)
                    match = runtime.speaker.matches_output(frame)
                    detected = vad.process(
                        frame,
                        AssistantState.SPEAKING,
                        float(np.sqrt(np.mean(frame**2))),
                        echo=match,
                    )
                    if detected and detected.pcm is not None:
                        await runtime.check_stop(detected.pcm, turn)
                got = runtime.owner.silent
                print(f"{text!r} echo={echo} stopped={got} expected={wanted}", flush=True)
                assert got == wanted and runtime.last_transcript == transcript and not turn.done()
            finally:
                turn.cancel()
                await asyncio.gather(turn, return_exceptions=True)


if __name__ == "__main__":
    asyncio.run(run())
