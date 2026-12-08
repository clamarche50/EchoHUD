from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest

from echo_backend.audio import vad_wake
from echo_backend.config import Config
from echo_backend.protocol import AssistantState

QUIET = np.zeros(512, dtype=np.float32)
SPEECH = np.ones(512, dtype=np.float32)


@pytest.fixture
def detector(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> vad_wake.VoiceDetector:
    wake_model = Mock()
    wake_model.predict.return_value = {"hey_jarvis": 1.0}
    vad = Mock(side_effect=lambda frame, rate: frame[0].item())
    monkeypatch.setattr(vad_wake, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(vad_wake, "cached_asset", lambda url, folder: folder / "model.onnx")
    monkeypatch.setattr(vad_wake, "Model", lambda **kwargs: wake_model)
    monkeypatch.setattr(vad_wake, "load_silero_vad", lambda **kwargs: vad)
    return vad_wake.VoiceDetector(Config())


def wake(detector: vad_wake.VoiceDetector) -> None:
    for _ in range(3):
        result = detector.process(SPEECH, AssistantState.IDLE, 1.0)
    assert result is not None and result.kind == "start"


def test_barge_in_during_playback_keeps_user_speech(detector: vad_wake.VoiceDetector) -> None:
    for _ in range(5):
        assert detector.process(SPEECH, AssistantState.SPEAKING, 0.5, echo=True) is None
    assert detector.process(SPEECH, AssistantState.SPEAKING, 0.01) is None
    for _ in range(3):
        assert detector.process(SPEECH, AssistantState.SPEAKING, 0.5) is None
    for _ in range(7):
        assert detector.process(QUIET, AssistantState.SPEAKING, 0.0) is None
    end = detector.process(QUIET, AssistantState.SPEAKING, 0.0)
    assert end and end.kind == "playback_command" and end.pcm is not None
    assert np.count_nonzero(end.pcm) == 3 * 512
    assert not detector.frames


def test_late_start_after_wake_word_tail(detector: vad_wake.VoiceDetector) -> None:
    wake(detector)
    for frame in [SPEECH] * 4 + [QUIET] * 151:  # 4.96 seconds since waking
        assert detector.process(frame, AssistantState.LISTENING, 0.5) is None
    for frame in [SPEECH] * 12 + [QUIET] * 37:
        assert detector.process(frame, AssistantState.LISTENING, 0.5) is None
    end = detector.process(QUIET, AssistantState.LISTENING, 0.0)
    assert end is not None and end.pcm is not None
    assert np.count_nonzero(end.pcm) == 12 * 512


@pytest.mark.parametrize("use_wake_word", [True, False])
def test_silent_start_returns_to_standby(
    detector: vad_wake.VoiceDetector, use_wake_word: bool
) -> None:
    if use_wake_word:
        wake(detector)
    for _ in range(156):  # 4.992 seconds
        assert detector.process(QUIET, AssistantState.LISTENING, 0.0) is None
    end = detector.process(QUIET, AssistantState.LISTENING, 0.0)
    assert end is not None and end.kind == "utterance" and end.pcm is None


def test_command_in_same_breath_keeps_onset(detector: vad_wake.VoiceDetector) -> None:
    wake(detector)
    for frame in [SPEECH] * 23 + [QUIET] * 37:
        assert detector.process(frame, AssistantState.LISTENING, 0.5) is None
    end = detector.process(QUIET, AssistantState.LISTENING, 0.0)
    assert end is not None and end.pcm is not None
    assert np.count_nonzero(end.pcm) == 23 * 512


def test_follow_up_ignores_own_voice_and_times_out(detector: vad_wake.VoiceDetector) -> None:
    detector.listen_without_wake(2.0)
    # EchoHUD's own reply tail reaches the microphone: it must never become a user turn.
    for _ in range(40):
        assert detector.process(SPEECH, AssistantState.LISTENING, 0.5, echo=True) is None
    for _ in range(30):
        result = detector.process(QUIET, AssistantState.LISTENING, 0.0)
        if result:
            break
    assert result is not None and result.kind == "utterance" and result.pcm is None
    assert detector.start_timeout is None  # The window closes after one attempt.


def test_follow_up_captures_speech_without_wake_word(detector: vad_wake.VoiceDetector) -> None:
    detector.listen_without_wake(6.0)
    for frame in [QUIET] * 20 + [SPEECH] * 10 + [QUIET] * 37:
        assert detector.process(frame, AssistantState.LISTENING, 0.5) is None
    end = detector.process(QUIET, AssistantState.LISTENING, 0.0)
    assert end is not None and end.pcm is not None
    assert np.count_nonzero(end.pcm) == 10 * 512
