import type { AgentState, Step } from "./ws_client";
import type { DisplayPhase } from "./visualizer";

type Badge = {state: DisplayPhase; label: string; arguments?: string | null; run_id?: string | null};
const held = (badge: Badge) => badge.state === "tool_call" || badge.state === "tool_done";

export class ActivityTicker {
  private steps: Step[] = [];
  private pending: Badge[] = [];
  private timer?: number;
  private current?: Badge;
  private readonly badge: HTMLElement;
  private readonly reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
  private arrival?: Animation;
  constructor(
    private label: HTMLElement,
    private duration: HTMLElement,
    private list: HTMLOListElement,
  ) {
    this.badge = label.closest<HTMLElement>(".badge")!;
  }
  private show(badge: Badge): void {
    const changed = this.current?.state !== badge.state || this.current.run_id !== badge.run_id;
    this.current = badge;
    this.label.closest<HTMLElement>(".ticker")!.dataset.phase = badge.state;
    this.label.textContent = badge.label;
    this.label.title = [badge.label, badge.arguments].filter(Boolean).join(" ");
    this.duration.textContent = "";
    if (changed) {
      this.arrival?.cancel();
      if (!this.reducedMotion.matches) {
        this.arrival = this.badge.animate(
          [{ transform: "translateY(4px)", opacity: 0.4 }, { transform: "translateY(0)", opacity: 1 }],
          { duration: 160, easing: "ease-out" },
        );
      }
    }
    if (held(badge)) {
      this.timer = window.setTimeout(() => {
        this.timer = undefined;
        const next = this.pending.shift();
        if (next) this.show(next);
      }, 350);
    } else {
      const next = this.pending.shift();
      if (next) this.show(next);
    }
  }

  reset(state: DisplayPhase, label: string): void {
    window.clearTimeout(this.timer);
    this.timer = undefined;
    this.pending = [];
    this.show({state, label});
  }

  phase(badge: AgentState): void {
    if (badge.state === "listening") {
      this.reset(badge.state, badge.label);
      return;
    }
    if (this.timer === undefined) {
      this.show(badge);
      return;
    }
    const last = this.pending.at(-1) ?? this.current;
    if (last?.state === badge.state && last.label === badge.label && last.run_id === badge.run_id) return;
    if (this.pending.length && last && !held(last)) this.pending.pop();
    if (this.pending.length >= 24) this.pending.shift();
    this.pending.push(badge);
  }

  update(step: Step, traceOnly = false): void {
    this.steps = [
      step,
      ...this.steps.filter((item) => item.step_id !== step.step_id),
    ].slice(0, 5);
    if (!traceOnly) {
      this.label.textContent = step.label;
      this.label.title = step.label;
      this.duration.textContent = step.elapsed_ms === null ? "" : step.elapsed_ms + "ms";
    }
    this.list.replaceChildren(
      ...this.steps.map((item) => {
        const row = document.createElement("li");
        const time = document.createElement("small");
        time.textContent =
          item.elapsed_ms === null ? "…" : item.elapsed_ms + "ms";
        row.append(document.createTextNode(item.label), time);
        return row;
      }),
    );
  }
}
