from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np
import openwakeword
import torch
from openwakeword.model import Model
from silero_vad import load_silero_vad

from echo_backend.assets import cached_asset
from echo_backend.audio.capture import PCM
from echo_backend.config import CACHE_DIR, Config
from echo_backend.protocol import AssistantState


@dataclass
class Detection:
    kind: Literal["start", "utterance", "playback_command"]
    pcm: PCM | None = None


class VoiceDetector:
    def __init__(self, config: Config) -> None:
        self.config = config
        model = config.wake_word.model
        folder = CACHE_DIR / "wake"
        folder.mkdir(parents=True, exist_ok=True)
        custom = Path(model).expanduser()
        if not custom.is_file() and model not in openwakeword.MODELS:
            raise ValueError(f"Unknown wake-word model or missing file: {model}")
        for asset in openwakeword.FEATURE_MODELS.values():
            cached_asset(asset["download_url"].replace(".tflite", ".onnx"), folder)
        wake_path = (
            custom
            if custom.is_file()
            else cached_asset(
                openwakeword.MODELS[model]["download_url"].replace(".tflite", ".onnx"), folder
            )
        )
        self.wake = Model(
            wakeword_models=[str(wake_path)],
            inference_framework="onnx",
            melspec_model_path=str(folder / "melspectrogram.onnx"),
            embedding_model_path=str(folder / "embedding_model.onnx"),
        )
        self.vad = load_silero_vad(onnx=True)
        self.wake_buffer = np.empty(0, dtype=np.int16)
        self.frames: list[PCM] = []
        self.silent = 0
        self.voiced = False
        self.waited_samples = 0
        self.wake_tail = False
        self.barge_frames: list[PCM] = []
        self.barge_silence = 0
        self.barge_overlong = False
        # A follow-up or enrolment window replaces the wake word with a longer start timeout.
        self.start_timeout: float | None = None

    def listen_without_wake(self, seconds: float) -> None:
        """Open the microphone for one utterance after a reply, without the wake word."""
        self.reset()
        self.start_timeout = seconds

    def reset(self) -> None:
        self.frames.clear()
        self.barge_frames.clear()
        self.barge_silence = 0
        self.barge_overlong = False
        self.silent = 0
        self.voiced = False
        self.waited_samples = 0
        self.wake_tail = False
        self.wake_buffer = np.empty(0, dtype=np.int16)
        self.start_timeout = None
        self.wake.reset()
        self.vad.reset_states()

    def finish_segment(self) -> PCM | None:
        audio = np.concatenate(self.frames) if self.voiced and self.frames else None
        self.reset()
        return audio

    def process(
        self, frame: PCM, state: AssistantState, rms: float, *, echo: bool = False
    ) -> Detection | None:
        cfg = self.config
        speech = float(self.vad(torch.from_numpy(frame), 16000)) >= cfg.wake_word.vad_threshold
        if echo and state == AssistantState.LISTENING:
            speech = False  # EchoHUD's own reply (or its room echo) never opens a follow-up.
        if state == AssistantState.SPEAKING and cfg.audio.barge_in_enabled:
            # Segment a short command without feeding playback-time speech into a user turn.
            voiced = (
                speech
                and not echo
                and (bool(self.barge_frames) or rms >= cfg.audio.barge_in_rms_threshold)
            )
            if voiced:
                self.barge_silence = 0
                if len(self.barge_frames) < 96:
                    self.barge_frames.append(frame)
                else:
                    self.barge_overlong = True
            elif self.barge_frames:
                self.barge_silence += 1
                if self.barge_silence >= 8:
                    command = (
                        np.concatenate(self.barge_frames)
                        if len(self.barge_frames) >= 3 and not self.barge_overlong
                        else None
                    )
                    self.barge_frames.clear()
                    self.barge_overlong = False
                    self.barge_silence = 0
                    if command is not None:
                        return Detection("playback_command", command)
            return None
        self.barge_frames.clear()
        self.barge_overlong = False
        self.barge_silence = 0
        if state in (AssistantState.IDLE, AssistantState.ERROR):
            self.wake_buffer = np.concatenate(
                (self.wake_buffer, (np.clip(frame, -1, 1) * 32767).astype(np.int16))
            )
            if self.wake_buffer.size >= 1280:
                scores = self.wake.predict(self.wake_buffer[:1280])
                self.wake_buffer = self.wake_buffer[1280:]
                if max(scores.values(), default=0) >= cfg.wake_word.threshold:
                    self.reset()
                    self.wake_tail = speech
                    return Detection("start")
        elif state in (AssistantState.LISTENING, AssistantState.CONFIRMATION):
            self.frames.append(frame)
            if state == AssistantState.LISTENING and not self.voiced:
                self.waited_samples += len(frame)
                # VAD can still hear the end of "Jarvis" when the wake model fires.
                # Keep half a second of audio so a continuous command keeps its onset.
                rate = cfg.audio.sample_rate
                if (len(self.frames) - 1) * len(frame) >= rate // 2:
                    self.frames.pop(0)
                self.wake_tail = self.wake_tail and speech and self.waited_samples < rate // 2
                if self.wake_tail or not speech:
                    timeout = self.start_timeout or cfg.wake_word.speech_start_timeout_sec
                    if self.waited_samples >= timeout * rate:
                        self.reset()
                        return Detection("utterance")
                    return None
            self.voiced |= speech
            self.silent = 0 if speech else self.silent + len(frame)
            if (self.voiced and self.silent >= cfg.wake_word.silence_hangover_sec * 16000) or len(
                self.frames
            ) * 512 >= 30 * 16000:
                return Detection("utterance", self.finish_segment())
        return None
