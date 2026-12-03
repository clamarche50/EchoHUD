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
export type Step = {
  step_id: string;
  node: string;
  label: string;
  status: "running" | "done" | "error";
  elapsed_ms: number | null;
};
export type ServerEvent =
  | {type: "calendars"; linked: Record<string, string>; busy: boolean; detail: string}
  | CardEvent
  | {
      type: "state";
      state: State;
      backend_pid?: number;
      detail: string | null;
      muted: boolean;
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
      type: "confirmation";
      action_id: string;
      tool_name: string;
      summary: string;
    };
export type CardEvent = {
  type: "card"; card_id: string; title: string; body: string;
  choices: string[]; editable: boolean; removed: boolean;
};
type Action =
  | "trigger_listen"
  | "toggle_mute"
  | "interrupt"
  | "calendar_account"
  | "card_choice"
  | "confirm_action"
  | "update_config";

function object(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isEvent(value: unknown): value is ServerEvent {
  if (!object(value)) return false;
  switch (value.type) {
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
    case "confirmation":
      return (
        typeof value.action_id === "string" &&
        typeof value.tool_name === "string" &&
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
    const ws = new WebSocket("ws://127.0.0.1:8765/ws");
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
