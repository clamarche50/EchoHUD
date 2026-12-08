export const states = [
  "IDLE",
  "LISTENING",
  "THINKING",
  "TOOL_CALL",
  "SPEAKING",
  "CONFIRMATION",
  "ERROR",
] as const;
export type State = (typeof states)[number];
const phases = ["idle", "listening", "thinking", "tool_call", "tool_progress",
  "tool_done", "tool_error", "responding"] as const;
export type Phase = (typeof phases)[number];
export type AgentState = {type: "agent_state"; state: Phase; label: string;
  tool?: string | null; arguments?: string | null; run_id?: string | null};
export type Step = {
  step_id: string;
  node: string;
  label: string;
  status: "running" | "done" | "error";
  elapsed_ms: number | null;
};
export type AudioControls = {
  type: "audio_controls"; task_id: string; turn_id: string | null; generation_id: string | null;
  can_listen: boolean; audio_enabled: boolean; effects_held: boolean;
  input_mode?: "standby" | "listening" | "approval" | "busy" | "muted" | "unavailable";
  playback?: "quiet" | "playing" | "stopped";
  source_label?: string;
};
export type PlanStep = {
  index: number; tool: string; summary: string; risk: "safe" | "confirm"; undoable: boolean;
};
export type ReferenceKind = "selection" | "card" | "pointer" | "clipboard" | "window";
export type ReferenceEvent = {type: "reference"; kind: ReferenceKind; label: string};
export type FactItem = {fact_id: string; text: string; source: string; created: number};
export type PrivacyStatus = {
  type: "privacy"; paused: boolean; recall: boolean; recall_days: number; moments: boolean;
  suggest_facts: boolean; follow_up: boolean; owner_lock: boolean; enrolled: boolean;
  enrolling: boolean; enrolment_script: string; facts: FactItem[]; routines: string[];
  detail: string;
};
export type ServerEvent =
  | AgentState
  | ReferenceEvent
  | PrivacyStatus
  | AudioControls
  | WorkspaceSnapshot
  | {type: "workspace_ack"; command_id: string; accepted: boolean; detail: string}
  | {type: "meeting_contacts"; action_id: string; contacts: Contact[]; more: boolean; detail: string}
  | {type: "calendars"; linked: Record<string, string>; busy: boolean; detail: string}
  | CardEvent
  | {
      type: "state";
      state: State;
      backend_pid?: number;
      detail: string | null;
      muted: boolean;
      recognizer?: "english" | "multilingual" | "custom";
      wake_threshold: number;
      llm_model: string;
    }
  | { type: "activity"; step: Step }
  | { type: "spectrum"; source: "mic" | "tts"; bands: number[]; rms: number }
  | {
      type: "transcript";
      role: "user" | "assistant";
      text: string;
      is_final: boolean;
    }
  | {
      type: "confirmation" | "confirmation_request";
      risk?: "confirm";
      parameters?: Record<string,unknown>;
      action_id: string;
      tool_name: string;
      summary: string;
      attendees?: string[] | null;
      steps?: PlanStep[] | null;
      voice_lock?: boolean;
    };
export type Contact = {name: string; email: string};
export type CardEvent = {
  type: "card"; card_id: string; title: string; body: string;
  clarification?: boolean; choices: string[]; editable: boolean; removed: boolean;
  artifact_id?: string | null; revision?: number; restored?: boolean;
  list_id?: string | null; position?: number | null;
  bookmark_editor?: string | null;
};
export type WorkspaceSnapshot = {
  type: "workspace_snapshot"; version: 1; epoch: string; seq: number; active: string;
  tasks: {task_id: string; title: string}[]; cards: CardEvent[];
  bookmarks?: BookmarkInfo[];
  grocery_search?: boolean;
  task_work?: boolean;
};
export type BookmarkDraft = {title:string; next_step:string; notes:string; resources:string[]};
export type BookmarkInfo = {bookmark_id:string; task_id:string; revision:number; title:string; draft:BookmarkDraft | null};
type Action =
  | "workspace"
  | "pin_source"
  | "stop_audio" | "take_floor" | "cancel_task"
  | "trigger_listen"
  | "toggle_mute"
  | "interrupt"
  | "calendar_account"
  | "meeting_contacts"
  | "meeting_guests"
  | "card_choice"
  | "confirm_action"
  | "update_config"
  | "privacy"
  | "memory"
  | "voice_enrollment";

function object(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isBookmark(value: unknown): boolean {
  if (!object(value) || typeof value.bookmark_id !== "string" || typeof value.task_id !== "string"
    || typeof value.title !== "string" || !Number.isSafeInteger(value.revision)) return false;
  const draft = value.draft;
  return draft === null || (object(draft) && typeof draft.title === "string"
    && typeof draft.next_step === "string" && typeof draft.notes === "string"
    && Array.isArray(draft.resources) && draft.resources.every((s:unknown) => typeof s === "string"));
}

const referenceKinds: readonly string[] = ["selection", "card", "pointer", "clipboard", "window"];

function isPlanStep(value: unknown): boolean {
  return object(value) && Number.isSafeInteger(value.index) && typeof value.tool === "string"
    && typeof value.summary === "string" && (value.risk === "safe" || value.risk === "confirm")
    && typeof value.undoable === "boolean";
}

function isFact(value: unknown): boolean {
  return object(value) && typeof value.fact_id === "string" && typeof value.text === "string"
    && typeof value.source === "string" && typeof value.created === "number";
}

export function isEvent(value: unknown): value is ServerEvent {
  if (!object(value)) return false;
  switch (value.type) {
    case "reference":
      return typeof value.kind === "string" && referenceKinds.includes(value.kind)
        && typeof value.label === "string";
    case "privacy":
      return [value.paused, value.recall, value.moments, value.suggest_facts, value.follow_up,
        value.owner_lock, value.enrolled, value.enrolling].every(v => typeof v === "boolean")
        && Number.isSafeInteger(value.recall_days) && typeof value.enrolment_script === "string"
        && typeof value.detail === "string"
        && Array.isArray(value.facts) && value.facts.every(isFact)
        && Array.isArray(value.routines) && value.routines.every((r: unknown) => typeof r === "string");
    case "workspace_ack":
      return typeof value.command_id === "string" && typeof value.accepted === "boolean"
        && typeof value.detail === "string";
    case "workspace_snapshot":
      return value.version === 1 && typeof value.epoch === "string" && typeof value.active === "string"
        && (value.task_work === undefined || typeof value.task_work === "boolean")
        && (value.grocery_search === undefined || typeof value.grocery_search === "boolean")
        && (value.bookmarks === undefined || (Array.isArray(value.bookmarks) && value.bookmarks.every(isBookmark)))
        && typeof value.seq === "number" && Number.isSafeInteger(value.seq) && value.seq >= 0
        && Array.isArray(value.tasks) && value.tasks.every((t: unknown) => object(t)
          && typeof t.task_id === "string" && typeof t.title === "string")
        && Array.isArray(value.cards) && value.cards.every((c: unknown) => object(c) && c.type === "card" && isEvent(c));
    case "audio_controls":
      return typeof value.task_id === "string"
        && (value.generation_id === null || typeof value.generation_id === "string")
        && (value.turn_id === null || typeof value.turn_id === "string")
        && (value.turn_id === null) === (value.generation_id === null)
        && [value.audio_enabled, value.effects_held, value.can_listen].every(v => typeof v === "boolean");
    case "agent_state":
      return phases.some(p => p === value.state) && typeof value.label === "string"
        && [value.tool, value.run_id, value.arguments].every(v => v == null || typeof v === "string");
    case "meeting_contacts":
      return typeof value.action_id === "string" && typeof value.detail === "string"
        && typeof value.more === "boolean" && Array.isArray(value.contacts)
        && value.contacts.every((c: unknown) => object(c) && typeof c.name === "string" && typeof c.email === "string");
    case "calendars":
      return object(value.linked) && Object.values(value.linked).every(v => typeof v === "string")
        && typeof value.busy === "boolean" && typeof value.detail === "string";
    case "card":
      return typeof value.card_id === "string" && typeof value.title === "string"
        && (value.artifact_id == null || typeof value.artifact_id === "string")
        && (value.revision === undefined || (typeof value.revision === "number" && Number.isSafeInteger(value.revision) && value.revision >= 1))
        && (value.restored === undefined || typeof value.restored === "boolean")
        && typeof value.body === "string" && typeof value.editable === "boolean"
        && typeof value.removed === "boolean" && Array.isArray(value.choices)
        && value.choices.every((item: unknown) => typeof item === "string");
    case "state":
      return (
        states.some((state) => state === value.state) &&
        (value.backend_pid === undefined || (typeof value.backend_pid === "number" && Number.isSafeInteger(value.backend_pid) && value.backend_pid > 0)) &&
        typeof value.muted === "boolean" &&
        (value.detail === null || typeof value.detail === "string") &&
        typeof value.llm_model === "string" &&
        typeof value.wake_threshold === "number"
      );
    case "spectrum":
      return (
        (value.source === "mic" || value.source === "tts") &&
        typeof value.rms === "number" &&
        Array.isArray(value.bands) &&
        value.bands.length === 32 &&
        value.bands.every(
          (v: unknown) => typeof v === "number" && v >= 0 && v <= 1,
        )
      );
    case "transcript":
      return (
        (value.role === "user" || value.role === "assistant") &&
        typeof value.text === "string" &&
        typeof value.is_final === "boolean"
      );
    case "confirmation_request":
    case "confirmation":
      return (
        typeof value.action_id === "string" &&
        typeof value.tool_name === "string" &&
        (value.attendees == null || (Array.isArray(value.attendees) && value.attendees.every((a: unknown) => typeof a === "string"))) &&
        (value.steps == null || (Array.isArray(value.steps) && value.steps.every(isPlanStep))) &&
        (value.voice_lock === undefined || typeof value.voice_lock === "boolean") &&
        typeof value.summary === "string"
      );
    case "activity": {
      const step = value.step;
      return (
        object(step) &&
        typeof step.step_id === "string" &&
        typeof step.label === "string" &&
        typeof step.node === "string" &&
        (step.elapsed_ms === null || typeof step.elapsed_ms === "number") &&
        (step.status === "running" ||
          step.status === "error" ||
          step.status === "done")
      );
    }
    default:
      return false;
  }
}

export class Client {
  private socket?: WebSocket;
  private retry = 250;

  constructor(
    receive: (event: ServerEvent) => void,
    offline: () => void,
  ) { this.receive = receive; this.offline = offline; }
  private receive: (event: ServerEvent) => void;
  private offline: () => void;

  connect(): void {
    const ws = new WebSocket("ws://127.0.0.1:8765/ws?agent_state=1&audio_controls=1&workspace=1");
    this.socket = ws;
    ws.onmessage = ({ data }: MessageEvent<string>) => {
      let event: unknown;
      try {
        event = JSON.parse(data);
      } catch {
        ws.close(1002, "Invalid JSON");
        return;
      }
      if (isEvent(event)) { this.retry = 250; this.receive(event); }
      else ws.close(1002, "Invalid event");
    };
    ws.onclose = () => {
      this.offline();
      window.setTimeout(() => this.connect(), this.retry);
      this.retry = Math.min(this.retry * 2, 8000);
    };
  }

  send(action: Action, payload: Record<string, unknown> = {}): boolean {
    if (this.socket?.readyState !== WebSocket.OPEN) return false;
    this.socket.send(JSON.stringify({ type: "control", action, payload }));
    return true;
  }
}
