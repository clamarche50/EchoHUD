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
export type ServerEvent =
  | AgentState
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
    };
export type Contact = {name: string; email: string};
export type CardEvent = {
  type: "card"; card_id: string; title: string; body: string;
  clarification?: boolean; choices: string[]; editable: boolean; removed: boolean;
};
type Action =
  | "trigger_listen"
  | "toggle_mute"
  | "interrupt"
  | "calendar_account"
  | "meeting_contacts"
  | "meeting_guests"
  | "card_choice"
  | "confirm_action"
  | "update_config";

function object(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isEvent(value: unknown): value is ServerEvent {
  if (!object(value)) return false;
  switch (value.type) {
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
    private receive: (event: ServerEvent) => void,
    private offline: () => void,
  ) {}

  connect(): void {
    const ws = new WebSocket("ws://127.0.0.1:8765/ws?agent_state=1");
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
