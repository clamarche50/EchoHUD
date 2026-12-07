import asyncio
from contextlib import suppress
from contextvars import ContextVar
from pathlib import Path
from threading import Lock

import torch
from faster_whisper import WhisperModel
from faster_whisper.utils import download_model
from huggingface_hub.errors import LocalEntryNotFoundError

from echo_backend.audio.capture import PCM
from echo_backend.config import CACHE_DIR, CONFIG_DIR, Speech

task_vocabulary: ContextVar[tuple[str, ...]] = ContextVar("task_vocabulary", default=())


class Transcriber:
    def __init__(self, settings: Speech) -> None:
        self.settings = settings
        self.last_language = ""
        self.model: WhisperModel | None = None
        self.lock = Lock()

    def _weights(self) -> str:
        requested = self.settings.stt_model
        directory = Path(requested).expanduser()
        if directory.is_dir():
            return str(directory)
        cache = str(CACHE_DIR / "whisper")
        with suppress(LocalEntryNotFoundError):
            local = Path(download_model(requested, cache_dir=cache, local_files_only=True))
            if (local / "model.bin").is_file() and (local / "tokenizer.json").is_file():
                return str(local)
        return str(download_model(requested, cache_dir=cache))

    def _transcribe(self, audio: PCM) -> str:
        with self.lock:
            # Limit the spelling hints so the decoder retains room for the utterance.
            hotwords = ""
            with (
                suppress(OSError, UnicodeError),
                (CONFIG_DIR / "speech-vocabulary.txt").open(encoding="utf-8-sig") as f,
            ):
                hotwords = ", ".join(w.strip() for w in f.read(1024).splitlines() if w.strip())
            hints = task_vocabulary.get()
            if hints:
                hotwords = ", ".join([*hints, hotwords]).strip(", ")[:1024]
            # CTranslate2 supports CPU and CUDA. Apple Silicon uses its CPU backend.
            devices = ["cuda", "cpu"] if torch.cuda.is_available() else ["cpu"]
            for device in devices:
                compute = "int8" if device == "cpu" else self.settings.stt_compute_type
                try:
                    if self.model is None:
                        self.model = WhisperModel(
                            self._weights(),
                            device=device,
                            compute_type="float16" if compute == "auto" else compute,
                            download_root=str(CACHE_DIR / "whisper"),
                        )
                    segments, info = self.model.transcribe(
                        audio,
                        language=self.settings.stt_language,
                        task="transcribe",
                        beam_size=1 if self.settings.stt_model == "distil-small.en" else 5,
                        hotwords=hotwords or None,
                    )
                    text = " ".join(s.text.strip() for s in segments).strip()
                    self.last_language = getattr(info, "language", "") or ""
                    return text
                except (RuntimeError, ValueError):
                    self.model = None
                    if device == "cpu":
                        raise
            raise RuntimeError("No transcription backend available")

    async def transcribe(self, audio: PCM) -> str:
        return await asyncio.to_thread(self._transcribe, audio)
