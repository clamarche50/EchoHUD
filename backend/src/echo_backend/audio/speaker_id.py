"""Owner voice lock: a local speaker embedding decides whose "yes" approves a risky action.

The encoder is WeSpeaker ResNet34 (VoxCeleb, Apache-2.0) in ONNX form, downloaded on first
enrolment from a pinned revision and verified by SHA-256. The voice print is the mean of the
enrolment embeddings, stored as float16 in the OS keyring (never in a file). A mismatch never
falls back to accepting the voice: the user clicks Approve in the HUD instead.
"""

from __future__ import annotations

import base64
import hashlib
import json
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from typing import Any

import keyring
import numpy as np
from keyring.errors import KeyringError
from numpy.typing import NDArray

from echo_backend.assets import cached_asset
from echo_backend.audio.capture import PCM
from echo_backend.config import CACHE_DIR

MODEL_URL = (
    "https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM/resolve/"
    "f0c48c298fd835726c27956a5d617bad7115627e/voxceleb_resnet34_LM.onnx"
)
MODEL_SHA256 = "7bb2f06e9df17cdf1ef14ee8a15ab08ed28e8d0ef5054ee135741560df2ec068"
SERVICE = "EchoHUD voice print"
ACCOUNT = "owner"
MIN_SECONDS = 0.25
ENROL_SECONDS = 20.0
ENROL_UTTERANCES = 3
SAMPLE_RATE = 16000

Embedding = NDArray[np.float32]


def model_path(directory: Path = CACHE_DIR / "speaker") -> Path:
    path = cached_asset(MODEL_URL, directory)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != MODEL_SHA256:
        path.unlink(missing_ok=True)
        raise ValueError("The speaker model download was corrupted. Try enrolling again.")
    return path


class SpeakerEncoder:
    """Lazily loaded ONNX speaker encoder producing unit-length 256-dimension embeddings."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self.session: Any = None
        self.lock = Lock()

    def load(self) -> Any:
        with self.lock:
            if self.session is None:
                import onnxruntime

                options = onnxruntime.SessionOptions()
                options.intra_op_num_threads = 2
                self.session = onnxruntime.InferenceSession(
                    str(self.path or model_path()), options, providers=["CPUExecutionProvider"]
                )
            return self.session

    def embed(self, pcm: PCM) -> Embedding:
        pcm = voiced(pcm)
        if pcm.size < MIN_SECONDS * SAMPLE_RATE:
            raise ValueError("Too little speech to recognize the voice.")
        if pcm.size < SAMPLE_RATE:
            # Statistics pooling averages frames, so repeating a short reply keeps its identity
            # while giving the network enough context frames.
            pcm = np.tile(pcm, -(-SAMPLE_RATE // pcm.size))
        import torch
        import torchaudio.compliance.kaldi as kaldi

        waveform = torch.from_numpy(np.clip(pcm, -1, 1).astype(np.float32) * 32768).unsqueeze(0)
        features = kaldi.fbank(
            waveform,
            num_mel_bins=80,
            frame_length=25,
            frame_shift=10,
            dither=0.0,
            sample_frequency=SAMPLE_RATE,
            window_type="hamming",
        )
        features = features - features.mean(dim=0)
        session = self.load()
        vector = session.run(None, {session.get_inputs()[0].name: features.unsqueeze(0).numpy()})
        return normalize(np.asarray(vector[0][0], dtype=np.float32))


def voiced(pcm: PCM, frame: int = 320) -> PCM:
    """Drop silent 20 ms frames (wake tail, hangover) so short replies embed only speech."""
    count = pcm.size // frame
    if not count:
        return pcm
    frames = pcm[: count * frame].reshape(count, frame)
    energy = np.sqrt((frames.astype(np.float64) ** 2).mean(axis=1))
    loud = energy >= max(0.1 * float(energy.max()), 0.004)
    keep = loud | np.roll(loud, 1) | np.roll(loud, -1)
    return frames[keep].reshape(-1).astype(np.float32)


def normalize(vector: NDArray[Any]) -> Embedding:
    norm = float(np.linalg.norm(vector))
    return (vector / norm if norm else vector).astype(np.float32)


class VoicePrint:
    """The owner's voice print in the OS keyring."""

    def load(self) -> Embedding | None:
        try:
            raw = keyring.get_password(SERVICE, ACCOUNT)
        except KeyringError:
            return None
        if not raw:
            return None
        data = json.loads(raw)
        vector = np.frombuffer(base64.b64decode(data["v"]), dtype=np.float16)
        return normalize(vector.astype(np.float32))

    def save(self, vector: Embedding) -> None:
        # float16 keeps the secret under Windows Credential Manager's 2.5 KB blob limit.
        packed = base64.b64encode(normalize(vector).astype(np.float16).tobytes()).decode("ascii")
        record = json.dumps({"v": packed, "model": MODEL_SHA256[:12]})
        keyring.set_password(SERVICE, ACCOUNT, record)

    def delete(self) -> None:
        with suppress(KeyringError):
            keyring.delete_password(SERVICE, ACCOUNT)

    def enrolled(self) -> bool:
        return self.load() is not None


def similarity(a: Embedding, b: Embedding) -> float:
    return float(np.dot(normalize(a), normalize(b)))


@dataclass
class Enrollment:
    """Collects a few utterances (about 20 seconds in total) into one voice print."""

    embeddings: list[Embedding] = field(default_factory=list)
    seconds: float = 0.0

    def add(self, embedding: Embedding, pcm: PCM) -> None:
        self.embeddings.append(embedding)
        self.seconds += pcm.size / SAMPLE_RATE

    @property
    def complete(self) -> bool:
        return len(self.embeddings) >= ENROL_UTTERANCES and self.seconds >= ENROL_SECONDS

    def voice_print(self) -> Embedding:
        if not self.embeddings:
            raise ValueError("No speech was captured.")
        stacked = np.stack(self.embeddings)
        center = normalize(stacked.mean(axis=0))
        # Drop an outlier utterance (a cough, another voice) when there are enough samples.
        if len(self.embeddings) >= 4:
            keep = stacked @ center >= np.median(stacked @ center) - 0.15
            center = normalize(stacked[keep].mean(axis=0))
        return center


ENROLMENT_SCRIPT = (
    "Please read aloud, at your normal pace: “Hey EchoHUD, this is my voice. "
    "I use it to approve actions on my computer. The quick brown fox jumps over the lazy dog, "
    "and a gentle breeze moves the tall grass beside the river.”"
)


class OwnerLock:
    """Decides whether an approval utterance came from the enrolled owner."""

    def __init__(self, encoder: SpeakerEncoder | None = None, store: VoicePrint | None = None):
        self.encoder = encoder or SpeakerEncoder()
        self.store = store or VoicePrint()
        self.cached: Embedding | None = None
        self.loaded = False

    def owner(self) -> Embedding | None:
        if not self.loaded:
            self.cached, self.loaded = self.store.load(), True
        return self.cached

    def forget(self) -> None:
        self.store.delete()
        self.cached, self.loaded = None, True

    def enrol(self, enrollment: Enrollment) -> None:
        vector = enrollment.voice_print()
        self.store.save(vector)
        self.cached, self.loaded = vector, True

    def verify(self, pcm: PCM, threshold: float) -> tuple[bool, float]:
        """(accepted, score). Without an enrolled owner every voice is accepted."""
        owner = self.owner()
        if owner is None:
            return True, 1.0
        if voiced(pcm).size < MIN_SECONDS * SAMPLE_RATE:
            return False, 0.0
        try:
            score = similarity(self.encoder.embed(pcm), owner)
        except ValueError:
            return False, 0.0
        return score >= threshold, score
