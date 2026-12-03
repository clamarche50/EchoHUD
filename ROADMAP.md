# ROADMAP.md — Autonomous Implementation Plan

## Milestone 1: Backend Foundation, Config & Real-Time Audio FFT Core
- [x] **Deliverables:**
  1. Finalize `backend/pyproject.toml` with dependencies: `fastapi`, `uvicorn[standard]`, `websockets`, `pydantic>=2.7`, `pydantic-settings`, `pyyaml`, `platformdirs`, `numpy`, `sounddevice`, `openwakeword`, `torch`, `silero-vad`, and dev dependencies `pytest`, `pytest-asyncio`, `ruff`, `mypy`.
  2. Implement `backend/src/echo_backend/config.py` loading YAML config from `platformdirs.user_config_dir("echohud") / "config.yaml"` with safe defaults.
  3. Implement `backend/src/echo_backend/protocol.py` defining typed Pydantic WebSocket messages:
     - `StateEvent`: `state` (`IDLE` | `LISTENING` | `THINKING` | `TOOL_CALL` | `SPEAKING` | `CONFIRMATION` | `ERROR`), `detail: str | None`
     - `SpectrumEvent`: `source` (`mic` | `tts`), `bands: list[float]` (32 normalized floats `0.0..1.0`), `rms: float`
     - `TranscriptEvent`: `role` (`user` | `assistant`), `text: str`, `is_final: bool`
     - `ControlCommand` (client -> server): `action` (`toggle_mute` | `trigger_listen` | `interrupt` | `confirm_action` | `update_config`), `payload: dict[str, Any]`
  4. Implement `backend/src/echo_backend/audio/capture.py` capturing `16000 Hz` mono `float32` frames (`512` samples / `32ms`), computing a 32-band logarithmic FFT spectrum (`20 Hz` – `8000 Hz`) + RMS energy, and publishing to subscribers.
  5. Implement `backend/src/echo_backend/audio/vad_wake.py` combining `openwakeword` and `silero-vad` with configurable wake-word model name, threshold, and silence hangover duration (`1.2s` default). Include barge-in detection when speech energy exceeds threshold during `SPEAKING`.
  6. Wire `backend/src/echo_backend/main.py` with FastAPI `/health` and `/ws` endpoints broadcasting `StateEvent` and `SpectrumEvent` at up to `60 Hz`.
- [x] **Acceptance Criteria:**
  - `cd backend && uv run ruff check . && uv run mypy src` exits `0`.
  - `cd backend && uv run pytest tests/test_protocol.py tests/test_audio_fft.py` exits `0` (verifying 32-band FFT normalization on synthetic sine waves and WebSocket serialization).

## Milestone 2: Local Speech Pipeline (STT + Streaming TTS)
- [x] **Deliverables:**
  1. Implement `backend/src/echo_backend/speech/stt.py` using `faster-whisper`. Auto-select `cuda` (`float16`) when `torch.cuda.is_available()`, else `cpu` (`int8`). Transcribe utterance buffers asynchronously via `asyncio.to_thread`.
  2. Implement `backend/src/echo_backend/speech/tts.py` using `kokoro-onnx` (auto-downloading default model/voices to `platformdirs.user_cache_dir("echohud")` on first run if missing).
  3. Add sentence-boundary streaming chunker (`[.!?]\s+`) so TTS synthesizes and plays sentence-by-sentence while the LLM streams tokens.
  4. Feed TTS output PCM chunks through the same 32-band FFT analyzer (`source="tts"`) so the HUD spectrum reacts to assistant speech, and support immediate buffer cancellation on barge-in.
- [x] **Acceptance Criteria:**
  - `cd backend && uv run ruff check . && uv run mypy src` exits `0`.
  - Unit tests verify sentence chunking and immediate playback cancellation (`interrupt()`) without deadlocks.

## Milestone 3: Minimalistic Tauri v2 HUD, Spectrum & Live Agent Ticker
- [x] **Deliverables:**
  1. Configure `frontend/src-tauri/tauri.conf.json` and `frontend/src-tauri/src/main.rs` for a frameless, transparent, always-on-top floating pill window (`380x118px`), bottom-center screen placement, and system tray menu (`Listen Now`, `Mute/Unmute`, `Settings`, `Quit`).
  2. Implement `frontend/src/ws_client.ts` with auto-reconnecting WebSocket client (`ws://127.0.0.1:8765/ws`) and typed handlers for `state`, `activity`, `spectrum`, `transcript`, and `confirmation`.
  3. Implement `frontend/src/visualizer.ts` using HTML5 `<canvas>` (`requestAnimationFrame` @ 60fps) rendering 32 smooth frequency bars + state color transitions (`IDLE`, `LISTENING`, `THINKING`, `TOOL_CALL`, `SPEAKING`, `CONFIRMATION`).
  4. Implement a sleek **Live LangGraph Activity Ticker** (`frontend/src/activity_ticker.ts` + CSS animations) inside the HUD pill beneath the spectrum:
     - Displays an animated status spinner/pulse dot + monospace/clean label (e.g., `Thinking...`, `Executing cmd: build.ps1...`, `Analyzing...`) with smooth vertical slide transitions when steps update.
     - Displays elapsed step duration (`e.g., 420ms`) on completion and allows clicking the pill to expand a compact 5-step execution trace drawer.
  5. Add a collapsible compact Settings modal (`frontend/src/main.ts`) allowing runtime updates to wake-word threshold, Ollama model name, and mute toggle via `ControlCommand`.
- [x] **Acceptance Criteria:**
  - `cd frontend && npm run build` compiles with zero TypeScript or Vite bundling errors.

## Milestone 4: LangGraph Agent, Event Streamer & MCP Tool Ecosystem
- [x] **Deliverables:**
  1. Implement `backend/src/echo_backend/agent/memory.py` with SQLite conversation checkpointing (`langgraph-checkpoint-sqlite`) and a local markdown/SQLite FTS5 note store for voice knowledge capture.
  2. Implement `backend/src/echo_backend/tools/system_tools.py`: clipboard read/write (`pyperclip`), GPU/VRAM telemetry (`pynvml` with safe CPU fallback), active window title, and background countdown timers with voice alert callbacks.
  3. Implement `backend/src/echo_backend/tools/dev_tools.py`: read-only Git status/diff inspector, arXiv API paper search & abstract summarizer, and sandboxed background shell/script runner (`.ps1`, `.sh`, `.py`, with `requires_confirmation=True` for mutating commands).
  4. Implement `backend/src/echo_backend/tools/calendar_tools.py`: local `.ics` / CalDAV event reader and creator.
  5. Implement `backend/src/echo_backend/tools/registry.py` loading built-in tools plus external MCP servers defined in `mcp_servers.json` via `langchain-mcp-adapters`.
  6. Implement `backend/src/echo_backend/agent/graph.py` using `langgraph` (`StateGraph`) + `langchain-ollama` (`ChatOllama`) driven by `astream_events(..., version="v2")`:
     - Map `on_chat_model_start`, `on_tool_start`, `on_tool_end`, and `on_chain_start` into human-readable `ActivityEvent` labels (`Thinking...`, `Executing cmd: ...`, `Analyzing ...`, `Synthesizing...`) with per-step `elapsed_ms` timing.
     - Stream response tokens to TTS and enforce the `CONFIRMATION` gate before executing `requires_confirmation=True` tools.
- [x] **Acceptance Criteria:**
  - `cd backend && uv run ruff check . && uv run mypy src && uv run pytest` exits `0`.
  - `tests/test_agent_tools.py` verifies `astream_events` label formatting (including `.ps1` script execution labels), tool registration, GPU telemetry fallback, and confirmation gating.

## Milestone 5: Cross-Platform Packaging, Installers & Open-Source Polish
- [x] **Deliverables:**
  1. Complete `scripts/install.ps1` (Windows) and `scripts/install.sh` (Linux/macOS) to verify `uv`, `node`, and `ollama`, pull default LLM (`qwen3.5:9b`), copy `config.example.yaml`, and install dependencies.
  2. Write comprehensive `README.md` with architecture diagram, hardware requirements, quickstart commands, custom `.onnx` wake-word guide, and MCP server configuration examples.
  3. Add `.github/workflows/ci.yml` running `ruff`, `mypy`, `pytest`, and frontend `npm run build` across `ubuntu-latest`, `windows-latest`, and `macos-latest`.
- [x] **Acceptance Criteria:**
  - Full test suite and linters pass cleanly; repository is ready for public GitHub release.
