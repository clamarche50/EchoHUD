from __future__ import annotations

import os
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

from echo_backend.config import DEFAULT_LLM_MODEL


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
    llm_model: str = DEFAULT_LLM_MODEL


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


class AudioControlState(BaseModel):
    """Only sent to sockets requesting audio_controls=1."""

    type: Literal["audio_controls"] = "audio_controls"
    task_id: str
    turn_id: str | None = None
    generation_id: str | None = None
    can_listen: bool
    audio_enabled: bool
    effects_held: bool
    source_label: str = ""
    input_mode: Literal["standby", "listening", "approval", "busy", "muted", "unavailable"]
    playback: Literal["quiet", "playing", "stopped"]


class PlanStep(BaseModel):
    """One step of a plan card. Clients that predate plans ignore the list."""

    index: int = Field(ge=0)
    tool: str
    summary: str = Field(max_length=300)
    risk: Literal["safe", "confirm"]
    undoable: bool


class ConfirmationEvent(BaseModel):
    type: Literal["confirmation_request"] = "confirmation_request"
    risk: Literal["confirm"] = "confirm"
    parameters: dict[str, Any] = Field(default_factory=dict)
    action_id: str
    tool_name: str
    summary: str
    attendees: list[str] | None = None
    steps: list[PlanStep] | None = None
    # With voice lock on, a spoken approval must come from the enrolled owner.
    voice_lock: bool = False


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
    artifact_id: str | None = None
    revision: int = Field(default=1, ge=1)
    restored: bool = False
    list_id: str | None = None
    position: int | None = Field(default=None, ge=1)
    transient: bool = False
    bookmark_editor: str | None = None
    bookmark_id: str | None = None


class CalendarStatus(BaseModel):
    type: Literal["calendars"] = "calendars"
    linked: dict[str, str]
    busy: bool = False
    detail: str = ""


class TaskInfo(BaseModel):
    task_id: str
    title: str


class BookmarkDraft(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    next_step: str = Field(min_length=1, max_length=1000)
    notes: str = Field(default="", max_length=2000)
    resources: list[str] = Field(default_factory=list, max_length=12)


class BookmarkInfo(BaseModel):
    bookmark_id: str
    task_id: str
    revision: int
    title: str
    draft: BookmarkDraft | None = None


class TaskWorkRequest(BaseModel):
    action: Literal[
        "select",
        "compare",
        "checklist",
        "pack",
        "drafts",
        "routine",
        "forget_routine",
        "watch",
        "unwatch",
        "alias",
        "meeting",
        "vocabulary",
        "decision",
        "history",
        "diagnostics",
        "handoff",
        "review",
        "resume",
    ]
    paths: list[str] = Field(default_factory=list, max_length=8)
    lines: list[str] = Field(default_factory=list, max_length=20)
    value: str = Field(default="", max_length=2048)
    number: int = Field(default=0, ge=0, le=168)
    announce: bool = False


class WorkspaceSnapshot(BaseModel):
    type: Literal["workspace_snapshot"] = "workspace_snapshot"
    version: Literal[1] = 1
    epoch: str
    seq: int
    active: str
    tasks: list[TaskInfo]
    cards: list[CardEvent]
    bookmarks: list[BookmarkInfo] = Field(default_factory=list)
    grocery_search: bool = True
    task_work: bool = True


class WorkspaceAck(BaseModel):
    type: Literal["workspace_ack"] = "workspace_ack"
    command_id: str
    accepted: bool
    detail: str = ""


class ControlCommand(BaseModel):
    type: Literal["control"] = "control"
    action: Literal[
        "toggle_mute",
        "trigger_listen",
        "pin_source",
        "interrupt",
        "stop_audio",
        "cancel_task",
        "take_floor",
        "workspace",
        "confirm_action",
        "update_config",
        "card_choice",
        "calendar_account",
        "meeting_contacts",
        "meeting_guests",
        "privacy",
        "memory",
        "voice_enrollment",
    ]
    payload: dict[str, Any] = Field(default_factory=dict)


class ReferenceEvent(BaseModel):
    """What "this" resolved to for the current turn, shown as a "Using: …" chip."""

    type: Literal["reference"] = "reference"
    kind: Literal["selection", "card", "pointer", "clipboard", "window"]
    label: str = Field(max_length=200)


class FactItem(BaseModel):
    fact_id: str
    text: str
    source: str = ""
    created: float


class PrivacyStatus(BaseModel):
    """Per-feature privacy switches and the user's remembered facts and routines."""

    type: Literal["privacy"] = "privacy"
    paused: bool = False
    recall: bool = False
    recall_days: int = 7
    moments: bool = True
    suggest_facts: bool = True
    follow_up: bool = True
    owner_lock: bool = False
    enrolled: bool = False
    enrolling: bool = False
    enrolment_script: str = ""
    facts: list[FactItem] = Field(default_factory=list)
    routines: list[str] = Field(default_factory=list)
    detail: str = ""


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
    | AudioControlState
    | WorkspaceSnapshot
    | WorkspaceAck
    | ReferenceEvent
    | PrivacyStatus
)
