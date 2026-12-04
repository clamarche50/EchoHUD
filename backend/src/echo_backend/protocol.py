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
    recognizer: str = "multilingual"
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


class AgentStateEvent(BaseModel):
    type: Literal["agent_state"] = "agent_state"
    state: Literal[
        "idle",
        "listening",
        "thinking",
        "tool_call",
        "tool_progress",
        "tool_done",
        "tool_error",
        "responding",
    ]
    label: str
    tool: str | None = None
    run_id: str | None = None
    arguments: str | None = Field(default=None, max_length=48)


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
    type: Literal["confirmation_request"] = "confirmation_request"
    risk: Literal["confirm"] = "confirm"
    parameters: dict[str, Any] = Field(default_factory=dict)
    action_id: str
    tool_name: str
    summary: str
    attendees: list[str] | None = None


class Contact(BaseModel):
    name: str
    email: str


class MeetingContacts(BaseModel):
    type: Literal["meeting_contacts"] = "meeting_contacts"
    action_id: str
    contacts: list[Contact] = Field(default_factory=list)
    more: bool = False
    detail: str = ""


class CardEvent(BaseModel):
    type: Literal["card"] = "card"
    clarification: bool = False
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
        "meeting_contacts",
        "meeting_guests",
    ]
    payload: dict[str, Any] = Field(default_factory=dict)


ServerEvent = (
    StateEvent
    | AgentStateEvent
    | ActivityEvent
    | SpectrumEvent
    | TranscriptEvent
    | ConfirmationEvent
    | CardEvent
    | CalendarStatus
    | MeetingContacts
)
