import type { Step } from "./ws_client";

export class ActivityTicker {
  private steps: Step[] = [];
  constructor(
    private label: HTMLElement,
    private duration: HTMLElement,
    private list: HTMLOListElement,
  ) {}
  update(step: Step): void {
    this.steps = [
      step,
      ...this.steps.filter((item) => item.step_id !== step.step_id),
    ].slice(0, 5);
    this.label.textContent = step.label;
    this.duration.textContent =
      step.elapsed_ms === null ? "" : step.elapsed_ms + "ms";
    this.label.parentElement?.classList.toggle(
      "running",
      step.status === "running",
    );
    if (!matchMedia("(prefers-reduced-motion: reduce)").matches) {
      this.label.animate(
        [
          { transform: "translateY(4px)", opacity: 0 },
          { transform: "none", opacity: 1 },
        ],
        { duration: 150 },
      );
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
