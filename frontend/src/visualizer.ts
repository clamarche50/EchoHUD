import type { Phase, State } from "./ws_client";

export const runtimePhase: Record<State, DisplayPhase> = {
  IDLE: "idle", LISTENING: "listening", THINKING: "thinking", TOOL_CALL: "tool_call",
  SPEAKING: "responding", CONFIRMATION: "confirmation", ERROR: "tool_error",
};
export type DisplayPhase = Phase | "confirmation" | "offline";

const palette: Record<DisplayPhase, [string, string]> = {
  idle: ["#577982", "#8fabb3"], listening: ["#34d399", "#d1fae5"],
  thinking: ["#a855f7", "#93dfff"], responding: ["#38bdf8", "#818cf8"],
  tool_call: ["#59cde8", "#b3edfb"], tool_progress: ["#59cde8", "#b3edfb"],
  tool_done: ["#34d399", "#aff5d2"], tool_error: ["#ef8886", "#ffccd0"],
  confirmation: ["#ebb976", "#f9dfa8"], offline: ["#58666b", "#91a0a4"],
};

export class Visualizer {
  private mode: DisplayPhase = "idle";
  private readonly target = new Float32Array(32);
  private readonly envelope = new Float32Array(32);
  private readonly peak = new Float32Array(32);
  private readonly hold = new Float64Array(32);
  private readonly motion = matchMedia("(prefers-reduced-motion: reduce)");
  private received = -Infinity;
  private rms = 0;

  constructor(private canvas: HTMLCanvasElement) {
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    let width = 0, height = 0, last = 0, next = 0;
    let gradient: CanvasGradient | undefined, color = "";
    new ResizeObserver(([entry]) => {
      width = entry.contentRect.width;
      height = entry.contentRect.height;
      gradient = undefined;
    }).observe(canvas);
    const draw = (now: number) => {
      requestAnimationFrame(draw);
      if (now < next || !width || !height) return;
      const active = this.mode === "responding" || this.mode === "listening";
      const interval = 1000 / (this.motion.matches ? 15 : active || this.mode === "thinking" ? 60 : 24);
      next = now + interval - Math.min((now - next) % interval, interval / 2);
      const dt = Math.min(100, now - last);
      last = now;
      const dpr = window.devicePixelRatio || 1;
      const w = Math.round(width * dpr), h = Math.round(height * dpr);
      if (canvas.width !== w || canvas.height !== h) {
        canvas.width = w;
        canvas.height = h;
        gradient = undefined;
      }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, width, height);
      if (!gradient || color !== this.mode) {
        color = this.mode;
        gradient = ctx.createLinearGradient(0, 0, width, 0);
        const [edge, center] = palette[this.mode];
        gradient.addColorStop(0, edge);
        gradient.addColorStop(0.5, center);
        gradient.addColorStop(1, edge);
      }
      const t = this.motion.matches ? 0 : now / 1000;
      const live = active && now - this.received < 190;
      const gain = Math.min(1, Math.sqrt(this.rms) * 3.6);
      const pitch = width / 63;
      ctx.fillStyle = gradient;
      ctx.shadowColor = palette[this.mode][0];
      ctx.shadowBlur = active || this.mode === "thinking" ? 3 * dpr : 0;
      ctx.beginPath();
      for (let i = 0; i < 32; i++) {
        const value = live ? this.target[i] * gain : 0;
        const tau = value > this.envelope[i] ? 32 : 125;
        this.envelope[i] += (value - this.envelope[i]) * (1 - Math.exp(-dt / tau));
        if (this.envelope[i] >= this.peak[i]) {
          this.peak[i] = this.envelope[i];
          this.hold[i] = now + 75;
        } else if (now > this.hold[i]) {
          this.peak[i] *= Math.exp(-dt / 190);
        }
        const x = i / 32, taper = Math.cos(x * Math.PI / 2) ** 1.45;
        const harmonic = (1 + Math.sin(x * 11 - t * 3)) / 2;
        const ambient = this.mode === "thinking" ? 0.13 + 0.27 * harmonic
          : 0.014 + 0.025 * (1 + Math.sin(t * 2.1 - x * 4)) / 2;
        const amp = Math.max(ambient, 0.8 * this.envelope[i] + 0.2 * this.peak[i]);
        const barHeight = 1 + (height - 6) * taper * Math.min(1, amp);
        const barWidth = Math.min(pitch * 0.64, barHeight + 1);
        const top = (height - barHeight) / 2;
        ctx.roundRect(width / 2 + i * pitch - barWidth / 2, top, barWidth, barHeight, barWidth / 2);
        if (i) ctx.roundRect(width / 2 - i * pitch - barWidth / 2, top, barWidth, barHeight, barWidth / 2);
      }
      ctx.fill();
    };
    requestAnimationFrame(draw);
  }

  phase(mode: DisplayPhase): void {
    if (this.mode !== mode) {
      this.mode = mode;
      this.received = -Infinity;
      this.target.fill(0);
    }
    this.canvas.closest<HTMLElement>(".pill")?.style.setProperty("--signal", palette[mode][0]);
  }

  spectrum(source: "mic" | "tts", bands: number[], rms: number): void {
    if ((source === "tts" && this.mode !== "responding") ||
        (source === "mic" && this.mode !== "listening")) return;
    this.target.set(bands);
    this.rms = rms;
    this.received = performance.now();
  }
}
