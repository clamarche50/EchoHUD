"""Local control-path timing. Native mode plays zeros and never opens a microphone."""

import argparse
import asyncio
import json
import math
import tempfile
from pathlib import Path
from statistics import median
from time import perf_counter
from unittest.mock import Mock, patch

import numpy as np

from echo_backend import main
from echo_backend.audio import vad_wake
from echo_backend.config import Config
from echo_backend.protocol import AssistantState, ControlCommand, SpectrumEvent


def endpointing(directory: Path) -> dict:
    cfg = Config()
    with (
        patch.object(vad_wake, "CACHE_DIR", directory),
        patch.object(vad_wake, "cached_asset", return_value=directory / "fixture.onnx"),
        patch.object(vad_wake, "Model", return_value=Mock()),
        patch.object(vad_wake, "load_silero_vad", return_value=Mock(side_effect=lambda f, _: f[0])),
    ):
        detector = vad_wake.VoiceDetector(cfg)
    quiet = np.zeros(cfg.audio.block_size, dtype=np.float32)
    detector.process(quiet + 1, AssistantState.LISTENING, 1)
    for frames in range(1, 1000):
        detected = detector.process(quiet, AssistantState.LISTENING, 0)
        if detected:
            assert detected.pcm is not None
            return {
                "configured_ms": cfg.wake_word.silence_hangover_sec * 1000,
                "silence_frames": frames,
                "endpoint_audio_ms": frames * quiet.size * 1000 / cfg.audio.sample_rate,
            }
    raise AssertionError("No utterance endpoint")


async def stop_sample(runtime: main.Runtime) -> float:
    first_buffer = asyncio.Event()

    async def text():
        yield "Synthetic output."

    def spectrum(event: SpectrumEvent):
        first_buffer.set()

    def synthesize(sentence: str):
        return np.zeros(48000, dtype=np.float32), 24000

    async def play():
        await runtime.speaker.speak(text(), lambda: runtime.transition(AssistantState.SPEAKING))

    with (
        patch.object(runtime.speaker, "_synthesize", synthesize),
        patch.object(runtime.speaker, "spectrum", spectrum),
    ):
        task = runtime.start_turn(play)
        try:
            await asyncio.wait_for(first_buffer.wait(), 4)
            command = ControlCommand(
                action="stop_audio", payload=runtime.audio_controls().model_dump()
            )
            start = perf_counter()
            await runtime.control(command)
            return (perf_counter() - start) * 1000
        finally:
            await runtime.interrupt()
            await asyncio.gather(task, return_exceptions=True)


async def measure(native: bool, repetitions: int) -> None:
    with tempfile.TemporaryDirectory() as tmp, patch.object(main, "DATA_DIR", Path(tmp)):
        result = {"synthetic_endpoint": endpointing(Path(tmp))}
        if native:
            runtime = main.Runtime(Config())
            samples = [await stop_sample(runtime) for _ in range(repetitions)]
            result["native_dispatch_to_stream_close_ms"] = {
                "samples": samples,
                "p50": median(samples),
                "p95": sorted(samples)[math.ceil(0.95 * len(samples)) - 1],
            }
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native-output", action="store_true")
    parser.add_argument("--repetitions", type=int, choices=range(1, 51), default=10)
    args = parser.parse_args()
    asyncio.run(measure(args.native_output, args.repetitions))
