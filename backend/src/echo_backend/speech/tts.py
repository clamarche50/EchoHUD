import asyncio
import re
from collections.abc import AsyncIterable, AsyncIterator, Callable
from contextlib import suppress
from contextvars import copy_context
from dataclasses import dataclass
from threading import Lock
from time import monotonic
from typing import Literal
from uuid import uuid4

import emoji
import numpy as np
import sounddevice as sd
from kokoro_onnx import Kokoro

from echo_backend.assets import cached_asset
from echo_backend.audio.capture import PCM, SpectrumAnalyzer
from echo_backend.config import CACHE_DIR, Config
from echo_backend.foreground import foreground
from echo_backend.protocol import SpectrumEvent

MODEL_RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
BOUNDARY = re.compile(r"(?<=[.!?])\s+")
BOLD_OPEN = re.compile(r"(?<![\w\\*])(?P<marker>\*{2,3})(?![\s*])")
BOLD_SPAN = re.compile(BOLD_OPEN.pattern + r"(?P<words>.+?)(?<![\s*])(?P=marker)(?![\w*])", re.S)


async def sentences(tokens: AsyncIterable[str]) -> AsyncIterator[str]:
    buffer = ""
    async for token in tokens:
        buffer += token
        if BOUNDARY.search(buffer):
            buffer = BOLD_SPAN.sub(r"\g<words>", buffer)
            while boundary := BOUNDARY.search(buffer):
                part = buffer[: boundary.start()].strip()
                if BOLD_OPEN.search(part):
                    # The closing marker may arrive in a later sentence or token.
                    break
                if part:
                    yield part
                buffer = buffer[boundary.end() :]
    if buffer.strip():
        yield BOLD_SPAN.sub(r"\g<words>", buffer).strip()


@dataclass
class SpeechSegment:
    segment_id: str
    generation_id: str | None
    text: str
    status: Literal["queued", "playing", "completed", "interrupted"] = "queued"


class MissingVoice(ValueError):
    pass


class Speaker:
    def __init__(self, config: Config, spectrum: Callable[[SpectrumEvent], None]) -> None:
        self.config = config
        self.spectrum = spectrum
        self.model: Kokoro | None = None
        self.voice_notice: Callable[[str],None] | None = None
        self.lock = Lock()
        self.task: asyncio.Task[None] | None = None
        self.playing = False
        self.last_segment: SpeechSegment | None = None
        self.last_completed: SpeechSegment | None = None
        self.reference = np.empty(0, dtype=np.float32)
        self.reference_time = 0.0

    def remember_output(self, chunk: PCM, rate: int) -> None:
        """Keep recent output at the microphone sample rate for acoustic echo matching."""
        if not chunk.size:
            return
        now = monotonic()
        if now - self.reference_time > 0.5:
            self.reference = np.empty(0, dtype=np.float32)
        samples = np.interp(np.arange(0, len(chunk), rate / 16000), np.arange(len(chunk)), chunk)
        self.reference = np.concatenate((self.reference, samples.astype(np.float32)))[-8000:]
        self.reference_time = now

    def matches_output(self, frame: PCM) -> bool:
        ref = self.reference
        if monotonic() - self.reference_time > 0.5 or ref.size < frame.size:
            return False
        # Compare all recent delays. Normalization tolerates different speaker/mic gains.
        energy = np.concatenate(([0.0], np.cumsum(ref * ref, dtype=np.float64)))
        power = (energy[frame.size :] - energy[: -frame.size]) * float(frame @ frame)
        correlation = np.correlate(ref, frame, mode="valid")
        return bool(np.any(correlation**2 > 0.45**2 * np.maximum(power, 1e-10)))

    def _synthesize(self, sentence: str) -> tuple[PCM, int]:
        with self.lock:
            if self.model is None:
                paths = [
                    cached_asset(MODEL_RELEASE + name, CACHE_DIR / "kokoro")
                    for name in ("kokoro-v1.0.onnx", "voices-v1.0.bin")
                ]
                self.model = Kokoro(str(paths[0]), str(paths[1]))
            settings = self.config.speech
            owner = foreground.get()
            french = bool(
                re.search(
                    r"\b(?:bonjour|votre|vous|voici|cette|sont|avec|pour|"
                    r"arrête|les|une|merci|français)\b",
                    sentence,
                    re.I,
                )
            )
            french = french or bool(
                owner
                and owner.language == "fr"
                and not re.search(r"\b(?:the|this|your|are|was|is|please)\b", sentence, re.I)
            )
            voice = settings.tts_french_voice if french else settings.tts_voice
            if voice not in self.model.get_voices():
                raise MissingVoice(
                    f"Voice {voice} unavailable. The written response is in the HUD."
                )
            return self.model.create(
                sentence,
                voice=voice,
                speed=self.config.speech.tts_speed,
                lang="fr-fr" if french else "en-us",
            )

    async def _play(
        self, samples: PCM, rate: int, started: Callable[[], None] = lambda: None
    ) -> None:
        if not len(samples):
            return
        loop = asyncio.get_running_loop()
        finished = asyncio.Event()
        cursor = 0
        analyzer = SpectrumAnalyzer(rate=rate, size=round(rate * 0.032))
        active = True
        owner = foreground.get()
        context = copy_context()

        def spectrum(chunk: PCM) -> None:
            if active and not (owner and owner.silent):
                self.remember_output(chunk, rate)
                self.spectrum(analyzer.analyze(chunk, "tts"))

        def output(data: PCM, count: int, timing: object, status: object) -> None:
            nonlocal cursor
            chunk = samples[cursor : cursor + count]
            data.fill(0)
            if owner and owner.silent:
                raise sd.CallbackAbort
            data[: len(chunk), 0] = chunk
            cursor += len(chunk)
            loop.call_soon_threadsafe(spectrum, chunk, context=context)
            if cursor >= len(samples):
                raise sd.CallbackStop

        def playback_finished() -> None:
            loop.call_soon_threadsafe(finished.set)

        stream = sd.OutputStream(
            samplerate=rate,
            channels=1,
            dtype="float32",
            device=self.config.audio.output_device,
            blocksize=analyzer.size,
            callback=output,
            finished_callback=playback_finished,
        )
        try:
            stream.start()
            self.playing = True
            started()
            await finished.wait()
        finally:
            active = False
            self.playing = False
            stream.abort()
            stream.close()

    async def _speak(self, tokens: AsyncIterable[str], started: Callable[[], None]) -> None:
        async for sentence in sentences(tokens):
            # Filter whole sentences because a streamed token can split an emoji sequence.
            sentence = " ".join(emoji.replace_emoji(sentence, replace=" ").split())
            if not sentence:
                continue
            owner = foreground.get()
            segment = SpeechSegment(uuid4().hex, owner.generation_id if owner else None, sentence)
            self.last_segment = segment

            def playing(current: SpeechSegment = segment) -> None:
                current.status = "playing"
                started()

            try:
                if owner and owner.silent:
                    return
                try:
                    pcm, rate = await asyncio.to_thread(self._synthesize, sentence)
                except MissingVoice as exc:
                    if self.voice_notice:
                        self.voice_notice(str(exc))
                    return
                if owner and owner.silent:
                    return
                await self._play(pcm, rate, playing)
                if len(pcm) and not (owner and owner.silent):
                    segment.status = "completed"
                    self.last_completed = segment
            finally:
                if segment.status != "completed":
                    segment.status = "interrupted"

    async def speak(self, tokens: AsyncIterable[str], started: Callable[[], None]) -> None:
        await self.interrupt()
        task = asyncio.create_task(self._speak(tokens, started))
        self.task = task
        try:
            await task
        finally:
            if self.task is task:
                self.task = None

    async def interrupt(self) -> None:
        task = self.task
        if task and not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
