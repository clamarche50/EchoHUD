from pathlib import Path
from typing import Literal

import yaml
from platformdirs import user_cache_path, user_config_path, user_data_path
from pydantic import BaseModel, ConfigDict, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

CONFIG_DIR = user_config_path("echohud", appauthor=False)
CACHE_DIR = user_cache_path("echohud", appauthor=False)
DATA_DIR = user_data_path("echohud", appauthor=False)


class Section(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, validate_assignment=True)


class Server(Section):
    host: Literal["127.0.0.1"] = "127.0.0.1"
    port: Literal[8765] = 8765


class Audio(Section):
    sample_rate: Literal[16000] = 16000
    block_size: Literal[512] = 512
    input_device: str | int | None = None
    output_device: str | int | None = None
    barge_in_enabled: bool = True
    barge_in_rms_threshold: float = Field(default=0.045, gt=0, le=1)


class WakeWord(Section):
    model: str = "hey_jarvis"
    threshold: float = Field(default=0.5, gt=0, le=1)
    vad_threshold: float = Field(default=0.5, gt=0, le=1)
    speech_start_timeout_sec: float = Field(default=5.0, ge=1, le=30)
    silence_hangover_sec: float = Field(default=1.2, gt=0, le=15)


class Speech(Section):
    stt_model: str = "distil-small.en"
    stt_compute_type: Literal["auto", "float16", "int8"] = "auto"
    tts_voice: str = "af_heart"
    tts_speed: float = Field(default=1.05, ge=0.5, le=2)


class Agent(Section):
    ollama_base_url: str = "http://127.0.0.1:11434"
    llm_model: str = Field(default="qwen3.5:9b", min_length=1)
    temperature: float = Field(default=0.3, ge=0, le=2)
    system_prompt: str = "You are EchoHUD, a local voice assistant. Keep spoken responses brief."
    confirm_destructive_tools: Literal[True] = True


class Project(Section):
    directory: Path
    check: list[str] = Field(default_factory=list)
    editor: list[str] = Field(default_factory=lambda: ["code", "."])
    terminal: list[str] = Field(default_factory=list)
    documents: list[str] = Field(default_factory=list)
    base_branch: str | None = None
    layout: str | None = None


class Config(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ECHOHUD_")

    server: Server = Field(default_factory=Server)
    audio: Audio = Field(default_factory=Audio)
    wake_word: WakeWord = Field(default_factory=WakeWord)
    speech: Speech = Field(default_factory=Speech)
    agent: Agent = Field(default_factory=Agent)
    projects: dict[str, Project] = Field(default_factory=dict)


def load_config(path: Path | None = None) -> Config:
    path = path or CONFIG_DIR / "config.yaml"
    if not path.exists():
        return Config()
    data = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    return Config.model_validate({} if data is None else data)
