from pathlib import Path

import numpy as np
import pytest

from echo_backend.audio import speaker_id
from echo_backend.audio.speaker_id import (
    Enrollment,
    OwnerLock,
    SpeakerEncoder,
    VoicePrint,
    normalize,
    voiced,
)
from echo_backend.config import CACHE_DIR

RATE = 16000


class MemoryKeyring:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, account: str) -> str | None:
        return self.values.get((service, account))

    def set_password(self, service: str, account: str, value: str) -> None:
        assert len(value.encode("utf-16-le")) < 2560  # Windows Credential Manager blob limit.
        self.values[(service, account)] = value

    def delete_password(self, service: str, account: str) -> None:
        self.values.pop((service, account), None)


class FakeEncoder(SpeakerEncoder):
    """Maps the PCM's constant level to a direction, so "voices" are distinguishable."""

    def embed(self, pcm: np.ndarray) -> np.ndarray:  # type: ignore[override]
        level = float(np.abs(voiced(pcm)).mean())
        return normalize(np.array([np.cos(level * 10), np.sin(level * 10), 0.1], np.float32))


def tone(level: float, seconds: float) -> np.ndarray:
    return np.full(int(RATE * seconds), level, dtype=np.float32)


def test_voiced_trims_silence() -> None:
    pcm = np.concatenate([np.zeros(RATE), tone(0.3, 0.5), np.zeros(RATE)])
    assert 0.5 * RATE <= voiced(pcm).size <= 0.5 * RATE + 2 * 320


def test_voice_print_round_trips_through_keyring(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(speaker_id, "keyring", MemoryKeyring())
    store = VoicePrint()
    assert not store.enrolled()
    vector = normalize(np.arange(256, dtype=np.float32) + 1)
    store.save(vector)
    loaded = store.load()
    assert loaded is not None and float(loaded @ vector) > 0.999
    store.delete()
    assert store.load() is None


def test_owner_lock_accepts_owner_and_rejects_others(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(speaker_id, "keyring", MemoryKeyring())
    lock = OwnerLock(FakeEncoder(Path("unused")), VoicePrint())
    # Without enrolment every voice approves, as before the feature existed.
    assert lock.verify(tone(0.05, 1), 0.45)[0]
    enrollment = Enrollment()
    for _ in range(3):
        pcm = tone(0.05, 8)
        enrollment.add(lock.encoder.embed(pcm), pcm)
    assert enrollment.complete
    lock.enrol(enrollment)
    assert lock.verify(tone(0.05, 1.2), 0.45)[0]
    assert not lock.verify(tone(0.2, 1.2), 0.45)[0]
    assert not lock.verify(tone(0.05, 0.1), 0.45)[0]  # Too short never approves.
    lock.forget()
    assert lock.verify(tone(0.2, 1.2), 0.45)[0]


def test_enrollment_needs_enough_speech() -> None:
    enrollment = Enrollment()
    for _ in range(3):
        enrollment.add(normalize(np.ones(3, np.float32)), tone(0.1, 2))
    assert not enrollment.complete  # Three utterances but only 6 seconds.


MODEL = CACHE_DIR / "speaker" / "voxceleb_resnet34_LM.onnx"
KOKORO = CACHE_DIR / "kokoro"


@pytest.mark.skipif(
    not MODEL.is_file() or not (KOKORO / "kokoro-v1.0.onnx").is_file(),
    reason="Needs the downloaded speaker and Kokoro models",
)
def test_real_encoder_separates_synthetic_voices() -> None:
    from kokoro_onnx import Kokoro

    tts = Kokoro(str(KOKORO / "kokoro-v1.0.onnx"), str(KOKORO / "voices-v1.0.bin"))

    def say(text: str, voice: str) -> np.ndarray:
        audio, rate = tts.create(text, voice=voice, speed=1.0, lang="en-us")
        index = np.round(np.arange(0, len(audio), rate / RATE)).astype(int)
        return np.asarray(audio[index[index < len(audio)]], dtype=np.float32)

    encoder = SpeakerEncoder(MODEL)
    enrollment = Enrollment()
    for sentence in (
        "The quick brown fox jumps over the lazy dog near the river bank.",
        "I use my voice to approve actions on this computer every day.",
        "A gentle breeze moves the tall grass beside the quiet lake.",
    ):
        pcm = say(sentence, "am_michael")
        enrollment.add(encoder.embed(pcm), pcm)
    owner = enrollment.voice_print()

    def score(voice: str) -> float:
        pcm = np.concatenate([np.zeros(8000, np.float32), say("Yes, confirm.", voice)])
        return float(encoder.embed(pcm) @ owner)

    assert score("am_michael") >= 0.45
    for other in ("am_adam", "bm_george", "af_heart"):
        assert score(other) < 0.45
