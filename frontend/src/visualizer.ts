import type { State } from "./ws_client";

const colors: Record<State, string> = {
  IDLE: "#8fabb3",
  LISTENING: "#6cf5c4",
  THINKING: "#b5a1ff",
  TOOL_CALL: "#ffc48c",
  SPEAKING: "#7bdcfa",
  CONFIRMATION: "#f9d577",
  ERROR: "#ff9b9b",
};

export class Visualizer {
  private target = new Float32Array(32);
  private shown = new Float32Array(32);
  private last = 0;
  private previous = 0;

  constructor(private canvas: HTMLCanvasElement) {
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const draw = (now: number) => {
      requestAnimationFrame(draw);
      if (now - this.previous < 15) return;
      this.previous = now;
      const { width, height } = canvas.getBoundingClientRect();
      const scale = window.devicePixelRatio;
      if (
        canvas.width !== Math.round(width * scale) ||
        canvas.height !== Math.round(height * scale)
      ) {
        canvas.width = Math.round(width * scale);
        canvas.height = Math.round(height * scale);
      }
      ctx.setTransform(scale, 0, 0, scale, 0, 0);
      ctx.clearRect(0, 0, width, height);
      ctx.fillStyle = getComputedStyle(canvas).color;
      const pitch = width / 32;
      for (let i = 0; i < 32; i++) {
        const value = now - this.last < 180 ? this.target[i] : 0;
        this.shown[i] +=
          (value - this.shown[i]) * (value > this.shown[i] ? 0.5 : 0.16);
        const h = 2 + this.shown[i] * (height - 3);
        ctx.beginPath();
        ctx.roundRect(i * pitch + 1.5, (height - h) / 2, pitch - 3, h, 1);
        ctx.fill();
      }
    };
    requestAnimationFrame(draw);
  }

  state(state: State): void {
    document.documentElement.style.setProperty("--signal", colors[state]);
  }
  spectrum(bands: number[]): void {
    if (bands.length === 32) {
      this.target.set(bands);
      this.last = performance.now();
    }
  }
}
