import numpy as np
import pytest

from echo_backend.audio.capture import SpectrumAnalyzer


@pytest.mark.parametrize("frequency", [250, 1000, 4000])
def test_sine_band_and_energy(frequency: int) -> None:
    frame = (0.5 * np.sin(2 * np.pi * frequency * np.arange(512) / 16000)).astype(np.float32)
    event = SpectrumAnalyzer().analyze(frame)
    band = np.searchsorted(np.geomspace(20, 8000, 33), frequency, side="right") - 1
    assert len(event.bands) == 32
    assert np.argmax(event.bands) == band
    assert 0 <= min(event.bands) <= max(event.bands) <= 1
    assert event.rms == pytest.approx(0.5 / np.sqrt(2))


def test_silence() -> None:
    assert SpectrumAnalyzer().analyze(np.zeros(512, dtype=np.float32)).bands == [0.0] * 32
