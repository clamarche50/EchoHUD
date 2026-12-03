from __future__ import annotations

import os
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field


class AssistantState(StrEnum):
    IDLE = "IDLE"
    LISTENING = "LISTENING"
    THINKING = "THINKING"
    TOOL_CALL = "TOOL_CALL"
    SPEAKING = "SPEAKING"
    CONFIRMATION = "CONFIRMATION"
    ERROR = "ERROR"


class StateEvent(BaseModel):
    type: Literal["state"] = "state"
    state: AssistantState
    backend_pid: int = Field(default_factory=os.getpid)
    detail: str | None = None
    muted: bool = False
    wake_threshold: float = 0.5
    llm_model: str = "qwen3.5:9b"


class ActivityStep(BaseModel):
    step_id: str
    node: str  # e.g., "agent", "tools", "memory", "mcp:git"
    label: str  # e.g., "Thinking...", "Executing cmd: deploy.ps1...", "Analyzing logs..."
    status: Literal["running", "done", "error"] = "running"
    elapsed_ms: int | None = None


class ActivityEvent(BaseModel):
    type: Literal["activity"] = "activity"
    step: ActivityStep


class SpectrumEvent(BaseModel):
    type: Literal["spectrum"] = "spectrum"
    source: Literal["mic", "tts"]
    bands: list[Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]] = Field(
        min_length=32, max_length=32
    )
    rms: float = Field(ge=0.0, allow_inf_nan=False)


class TranscriptEvent(BaseModel):
    type: Literal["transcript"] = "transcript"
    role: Literal["user", "assistant"]
    text: str
    is_final: bool = True


class ConfirmationEvent(BaseModel):
    type: Literal["confirmation"] = "confirmation"
    action_id: str
    tool_name: str
    summary: str


class CardEvent(BaseModel):
    type: Literal["card"] = "card"
    card_id: str
    title: str = ""
    body: str = ""
    choices: list[str] = Field(default_factory=list)
    editable: bool = False
    removed: bool = False


class CalendarStatus(BaseModel):
    type: Literal["calendars"] = "calendars"
    linked: dict[str, str]
    busy: bool = False
    detail: str = ""


class ControlCommand(BaseModel):
    type: Literal["control"] = "control"
    action: Literal[
        "toggle_mute",
        "trigger_listen",
        "interrupt",
        "confirm_action",
        "update_config",
        "card_choice",
        "calendar_account",
    ]
    payload: dict[str, Any] = Field(default_factory=dict)


ServerEvent = (
    StateEvent
    | ActivityEvent
    | SpectrumEvent
    | TranscriptEvent
    | ConfirmationEvent
    | CardEvent
    | CalendarStatus
)
