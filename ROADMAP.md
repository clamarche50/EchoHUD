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
  1. Complete `scripts/install.ps1` (Windows) and `scripts/install.sh` (Linux/macOS) to verify `uv`, `node`, and `ollama`, pull default LLM (`qwen3.5:2b`), copy `config.example.yaml`, and install dependencies.
  2. Write comprehensive `README.md` with architecture diagram, hardware requirements, quickstart commands, custom `.onnx` wake-word guide, and MCP server configuration examples.
  3. Add `.github/workflows/ci.yml` running `ruff`, `mypy`, `pytest`, and frontend `npm run build` across `ubuntu-latest`, `windows-latest`, and `macos-latest`.
- [x] **Acceptance Criteria:**
  - Full test suite and linters pass cleanly; repository is ready for public GitHub release.

## Milestone 6 — Evaluation foundation and reliable conversation

- [x] Establish offline deterministic, isolated local Ollama, and opt-in synthetic LangSmith modes before agent optimization.
- [x] Freeze 24 bilingual and diagnostic episodes, verify approval and effect assertions, and compare a baseline with a candidate on the same dataset version.
- [x] Inspect real child traces and add deterministic regressions for confirmed routing and premature-return defects. See [the evaluation report](docs/evaluations/d860682f-0c42-49e0-9a3b-2f385950cbbe/comparison.md).
- [ ] Validate broader conversation reliability with held-out episodes, repetitions and native desktop checks. The held-out repetitions and automated Windows checks are recorded in the implementation log. The live room voice walkthrough is pending.

### Reliable conversation and compound execution
- [x] Scripted-model integration completes “run checks, inspect diff, draft a summary” or explicitly reports the blocked obligation.
- [x] Simple media/timer requests retain their fast path.
- [x] Stop audio works during speech without asking permission; cancelling a task is separately visible.
- [x] Old-generation tokens/spectra cannot reanimate a cancelled response.
- [x] A legacy client remains connected while a new client uses negotiated audio controls.
- [x] A physical Listen/PTT request wins a controlled race at an uncommitted mutation boundary, and late approval cannot execute a superseded proposal.
- [x] “Explain the error you just returned” uses the recorded error; an explicit French screen request reaches the visual capability path.
- [x] Tool-call streaming and context retries do not duplicate text or replay mutations.
- [x] A synthetic baseline and candidate/repeat experiment are accessible through the existing LangSmith MCP connection, with actual results and limits recorded; normal runtime tracing remains off. Follow the accompanying evaluation prompt for fixture isolation and authentication.

## Milestone 7 — Durable task context, references and protocol revisions
- [x] Two tasks with identical filenames/people do not mix references.
- [x] “The second one” resolves against the displayed list revision or asks a precise question.
- [x] Focus changes during transcription cannot redirect a selected-text operation.
- [x] Spies verify no selected-text read, clipboard read or copy keystroke occurs before its existing content approval; denial captures no content. Selection changes within the same window are covered as well as window switches.
- [x] Reconnect restores current cards; backend restart restores drafts/read-only context and expires mutation controls pending fresh preview. Durable continuation of previously approved effects is a separate M9 guarantee.
- [x] Old/new client-server compatibility is covered in both directions.
- [x] Burst progress and spectrum events cannot grow client queues without bound.
- [x] An original-client stale card click cannot execute a revised proposal. Unsent draft text survives disconnect, server snapshot refresh and tombstone conflicts.
- [x] Coalesced transient events do not cause resync loops; mutations concurrent with snapshot construction arrive once after its durable high-water mark.

## Milestone 8 — Work bookmarks and change-aware resumption
- [x] A bookmark survives backend restart and resumes its correct thread.
- [x] Changed/missing files and changed project branch/tree are visible before actions use stale context.
- [x] A failed app launch does not become “workspace restored.”
- [x] A native acceptance walkthrough uses ordinary selected files outside a registered development project.
- [x] No silent checkout, unsaved-buffer replacement or inferred browser-session recovery occurs.
- [x] User can edit/delete a bookmark and remove its explicitly stored content.

## Milestone 9 — Action receipts, recovery and background jobs
- [x] Duplicate delivery and graph replay produce no duplicate mutation in covered adapters.
- [x] Crash injection before/after a side effect yields verified recovery or outcome-unknown, never a fabricated success.
- [x] Changed files, selection or Git index/HEAD invalidate stale approval.
- [x] “Undo the rename” targets its original resource and refuses to overwrite intervening edits.
- [x] Cancelling job A does not cancel unrelated job B or current speech.
- [x] Subprocess descendants are cleaned up on supported platforms; unknown detached effects remain visible. Finished children are swept and surviving detached processes are named in the receipt; verified on Windows 11 and in CI run 48123395583 on Ubuntu, Windows and macOS.
- [x] Restart/PID-reuse fixtures prove the supervisor never kills or adopts a process using an old PID alone.
- [x] A prior check is only described as current if its recorded inputs/environment still match.

## Milestone 10 — Document evidence and alternative drafts
- [x] Protected dates/amounts/links survive accepted fixture transformations; violations block adoption or require an explicit revised constraint.
- [x] Comparison notes cite concrete sources; unsupported interpretation stays “needs review.”
- [x] A scanned/unreadable PDF is not reported as missing a requirement simply because extraction returned no text.
- [x] Draft A/B start from the same source revision and remain independently selectable.
- [x] An output pack contains exactly the selected files with verified hashes/manifests; original files remain intact.
- [x] A malicious document cannot trigger tool execution or grant permissions.

## Milestone 11 — Reusable routines with rehearsals
- [x] A routine has no arbitrary generated code execution path.
- [x] A changed tool schema, scope or target invalidates stale approval/rehearsal assumptions.
- [x] Failed prerequisites stop dependent steps; successful steps are not repeated on resume.
- [x] The user sees concrete per-run targets and the existing tool confirmation policy remains effective.
- [x] At least three useful local routines pass their fixture cases and a native demonstration.

## Milestone 12 — Conditional follow-through, corrections and bilingual polish
- [x] Watches do not keep running outside their scope/expiry and report downtime honestly.
- [x] A condition may propose a write but cannot bypass its approval.
- [x] A scoped alias never changes an unrelated project or broadens permissions.
- [x] English/French confirmations, corrections, referents and spoken responses are tested separately.
- [ ] Self-echo/room-noise tests do not silently cancel actions; push-to-talk remains a supported fallback.

## Milestone 13 — Platform capabilities, integration and release gates
- [ ] All claimed platform capabilities have native evidence; unsupported ones have tested fallback messaging.
- [x] Permission denial, headless mode and absent apps/models do not break unrelated core functionality. `tests/test_degraded_modes.py` covers a refused microphone, a session without a window library, a stopped model server, a missing model and a missing application, with specific messages; it passes on Windows and Linux.
- [x] A provisioned Windows core completes synthetic STT, real local inference and TTS with off-machine Python socket connections blocked and tracing off. Other platforms still need native verification.
- [x] Package relocation smoke, frontend/Rust checks and backend tests pass in the documented CI matrix: checks run 47859495593 (Ubuntu, Windows and macOS at `628ee9e`) and the installer run 47731999204 with relocated-backend imports (NSIS, DMG and DEB at `4335ddd`). Uncommitted work must pass the same matrix after it is pushed.
- [x] Handoff export includes only selected scope and never silently sends context to a third party.

## Milestone 14 — Next-generation assistant (desktop awareness, undo, memory, routines)
- [x] **Deliverables:** event bus with change-driven probes (`watchers/`), universal undo journal (`tools/undo.py`, `tools/reversals.py`), hybrid IDF + embedding tool routing (`agent/embeddings.py`), “this” resolution (`agent/deixis.py`), plan cards (`agent/plan.py`), owner voice lock and follow-up listening (`audio/speaker_id.py`, `audio/vad_wake.py`), memory ledger (`agent/facts.py`), Desktop Recall (`recall.py`), Moments (`moments.py`), voice routines (`voice_routines.py`), runtime wiring (`companion.py`, `main.py`) and the HUD Privacy & Memory panel.
- [x] “Undo that” reverses the last request's journaled actions newest-first after an approval card, and stops at the first failed inverse with an explanation.
- [x] A compound request or routine is one plan card: steps can be removed or approved one at a time, blocked steps refuse the whole plan, and no step bypasses its own confirmation policy.
- [x] “This” resolves to selection → fresh HUD card → pointer area → clipboard → active window, and the HUD shows what was used; window and card text reach the model as untrusted data.
- [x] Only explicit “remember that …” stores a fact; suggested facts need a click; at most five relevant facts are injected, labelled as data.
- [x] Recall is off by default, encrypted with a keyring-held key, skips private/password windows, expires rows and is fully deleted (key included) from the Privacy tab.
- [x] Moments are cards only, at most three an hour, with “Less like this” persisted.
- [x] Routines are data (no generated code), validated against the live registry, always shown as a plan card and never approved by a trigger.
- [x] With voice lock on, a non-owner “yes” cannot approve (anyone can cancel); a rejected approval falls back to the HUD button.
- [x] Pause everything stops every background probe, follow-up listening, Recall, Moments and routine triggers.
- [x] Backend lint, strict mypy and tests, frontend tests and production build, and `cargo check` pass.
- [ ] In-room owner-lock and follow-up listening checks with real speakers and room echo.
- [x] Background CPU stays below 2% with Recall and Moments on (native measurement on Windows, macOS and Linux). Measured with every probe subscribed: Windows 11 desktop 0.37% of one core over 300 s; CI run 48123395583 over 120 s on macOS 26 arm64 0.58%, Windows Server 2025 0.43% and Ubuntu 0.47%. The first macOS measurement (15.6%) found a once-a-second AppleScript probe, now replaced by Quartz calls. CI runners have no user activity, so focus changes were rare there.
- [x] Hosted routing evaluation with `embeddinggemma` installed, compared against the keyword-only baseline: hosted 24/24 vs 23/24, local release sequences 99/100 vs 96/100. Tool routing stays keyword-only by default (`agent.embedding_routing`); see the implementation log.

Windows process containment, synthetic bilingual playback, local model inference, the built HUD and selected-file workflows have fixture evidence. Physical room audio and native macOS/Linux checks remain open. The operating-system matrix and remaining user release gates are tracked in [the release report](docs/evaluations/VNEXT_RELEASE.md).

See [the VNext plan](EchoHUD_VNext_Implementation_Plan.md) for deliverables, test groups and release gates.
