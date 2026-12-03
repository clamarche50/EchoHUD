import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

import numpy as np
import sounddevice as sd
from numpy.typing import NDArray

from echo_backend.config import Audio
from echo_backend.protocol import SpectrumEvent

PCM = NDArray[np.float32]


class SpectrumAnalyzer:
    def __init__(self, rate: int = 16000, size: int = 512) -> None:
        self.window = np.hanning(size)
        self.size = size
        frequencies = np.fft.rfftfreq(size, 1 / rate)
        edges = np.geomspace(20, 8000, 33)
        self.bins = np.clip(np.searchsorted(edges, frequencies, side="right") - 1, 0, 31)
        self.valid = (frequencies >= 20) & (frequencies <= 8000)

    def analyze(self, pcm: PCM, source: Literal["mic", "tts"] = "mic") -> SpectrumEvent:
        samples = np.zeros(self.size, dtype=np.float32)
        used = min(self.size, pcm.size)
        samples[:used] = pcm[:used]
        amplitudes = np.abs(np.fft.rfft(samples * self.window)) * (2 / self.window.sum())
        peaks = np.zeros(32)
        np.maximum.at(peaks, self.bins[self.valid], amplitudes[self.valid])
        bands = np.clip((20 * np.log10(np.maximum(peaks, 1e-4)) + 80) / 80, 0, 1)
        return SpectrumEvent(
            source=source, bands=bands.tolist(), rms=float(np.sqrt(np.mean(np.square(samples))))
        )


@asynccontextmanager
async def microphone(config: Audio) -> AsyncIterator[asyncio.Queue[PCM]]:
    loop = asyncio.get_running_loop()
    frames: asyncio.Queue[PCM] = asyncio.Queue(maxsize=32)

    def enqueue(samples: PCM) -> None:
        if frames.full():
            frames.get_nowait()
        frames.put_nowait(samples)

    def capture(data: PCM, count: int, timing: object, status: object) -> None:
        loop.call_soon_threadsafe(enqueue, data[:, 0].copy())

    with sd.InputStream(
        samplerate=config.sample_rate,
        blocksize=config.block_size,
        channels=1,
        dtype="float32",
        device=config.input_device,
        callback=capture,
    ):
        yield frames
