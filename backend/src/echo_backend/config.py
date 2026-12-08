from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

import yaml
from platformdirs import user_cache_path, user_config_path, user_data_path
from pydantic import BaseModel, ConfigDict, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

CONFIG_DIR = user_config_path("echohud", appauthor=False)
DEFAULT_LLM_MODEL = "qwen3.5:2b"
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


class Voice(Section):
    # Only the enrolled owner's voice can approve risky actions; others can still ask.
    owner_lock: bool = False
    owner_threshold: float = Field(default=0.45, gt=0, lt=1)
    # After a spoken reply, listen this long for a follow-up without the wake word. 0 disables.
    follow_up_sec: float = Field(default=6.0, ge=0, le=15)


class Speech(Section):
    stt_model: str = "large-v3-turbo"
    stt_language: str | None = Field(default=None, pattern=r"^[a-z]{2,3}$")
    stt_compute_type: Literal["auto", "float16", "int8"] = "auto"
    tts_voice: str = "af_heart"
    tts_french_voice: str = "ff_siwis"
    tts_speed: float = Field(default=1.05, ge=0.5, le=2)


RECOGNIZERS: dict[str, tuple[str, str | None]] = {
    "english": ("distil-small.en", "en"),
    "multilingual": ("large-v3-turbo", None),
}


def save_recognizer(mode: str) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=CONFIG_DIR, mode="w", delete=False, encoding="ascii") as out:
        out.write(mode)
    temp = Path(out.name)
    try:
        temp.replace(CONFIG_DIR / "recognizer.txt")
    finally:
        temp.unlink(missing_ok=True)


class Agent(Section):
    adaptive_thinking: bool = True
    ollama_base_url: str = "http://127.0.0.1:11434"
    allow_remote_inference: bool = False
    llm_model: str = Field(default=DEFAULT_LLM_MODEL, min_length=1)
    # Local Ollama embedding model for tool routing, memory facts and Recall. Empty disables
    # semantic search; EchoHUD then falls back to lexical matching.
    embedding_model: str = "embeddinggemma"
    # Blend embeddings into tool routing too. Off by default: with qwen3.5:2b the 100 frozen
    # release sequences scored 99/100 keyword-only and 96/100 with embeddinggemma, which
    # promoted look-alike tools (docs/IMPLEMENTATION_LOG.md, December 8, 2026).
    embedding_routing: bool = False
    # Compound requests become one plan card with per-step undo.
    plan_cards: bool = True
    temperature: float = Field(default=0.3, ge=0, le=2)
    system_prompt: str = "You are EchoHUD, a local voice assistant. Keep spoken responses brief."
    confirm_destructive_tools: Literal[True] = True


class Project(Section):
    commands: dict[str, list[str]] = Field(default_factory=dict)
    directory: Path
    check: list[str] = Field(default_factory=list)
    editor: list[str] = Field(default_factory=lambda: ["code", "."])
    terminal: list[str] = Field(default_factory=list)
    documents: list[str] = Field(default_factory=list)
    base_branch: str | None = None
    layout: str | None = None


class Config(BaseSettings):
    applications: dict[str, list[str]] = Field(default_factory=dict)
    model_config = SettingsConfigDict(env_prefix="ECHOHUD_")

    server: Server = Field(default_factory=Server)
    audio: Audio = Field(default_factory=Audio)
    wake_word: WakeWord = Field(default_factory=WakeWord)
    speech: Speech = Field(default_factory=Speech)
    voice: Voice = Field(default_factory=Voice)
    agent: Agent = Field(default_factory=Agent)
    projects: dict[str, Project] = Field(default_factory=dict)


def load_config(path: Path | None = None) -> Config:
    path = path or CONFIG_DIR / "config.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8-sig")) if path.exists() else None
    # Older installers copied the English-only default into config.yaml.
    # A language setting in a newer file makes that choice explicit.
    speech = data.get("speech") if isinstance(data, dict) else None
    if (
        isinstance(speech, dict)
        and speech.get("stt_model") == "distil-small.en"
        and "stt_language" not in speech
    ):
        del speech["stt_model"]
    config = Config() if data is None else Config.model_validate(data)
    preference = path.with_name("recognizer.txt")
    if preference.exists():
        pair = RECOGNIZERS.get(preference.read_text(encoding="utf-8").strip())
        if pair:
            config.speech.stt_model, config.speech.stt_language = pair
    return config
