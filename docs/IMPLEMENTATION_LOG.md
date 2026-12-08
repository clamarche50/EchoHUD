# EchoHUD VNext implementation log

## December 4, 2026 UTC · M6 conversation and foreground control

The original foundation used dataset `a6cb0b10-6ff5-47f5-ad21-db574f2d01ab`, frozen version `2026-12-04T04:36:03.952709Z`, in Workspace 1. All comparisons below use that dataset and one serial repetition. Inference ran on the local Qwen 3.5 9B Q4_K_M model on the RTX 5070. The [foundation report](evaluations/d860682f-0c42-49e0-9a3b-2f385950cbbe/comparison.md) records the full model digest, dependencies, synthetic adapter boundaries and original experiment pair. Ordinary runtime and offline tests keep tracing disabled.

| Version | Eligible completion | Denials | Median graph turn | Median first displayed text |
|---|---:|---:|---:|---:|
| Original baseline, d2856e17-407e-42aa-9204-63bdb74a0fd9 | 13/22 | 1/2 | 659 ms | 619 ms |
| Incoming foundation, d860682f-0c42-49e0-9a3b-2f385950cbbe | 22/22 | 2/2 | 643 ms | 523 ms |
| First M6, 7f8ae72d-49f2-4677-b377-d26f11d7736f | 22/22 | 2/2 | 682 ms | 676 ms |
| M6 repeat, 92927c82-defa-47f5-b127-6444e0007749 | 21/22 | 2/2 | 739 ms | 734 ms |
| M6 receipt summaries, 3d661a9e-41af-4fc7-b3a9-60d675bad0bd | 22/22 | 2/2 | 542 ms | 536 ms |

The repeat dropped the check count from its spoken summary. MCP showed the correct count in the tool child, followed by a model child that said only that all checks passed. A scripted regression reproduced the omission before the fix. Plain compound recaps now assemble the returned evidence. [Failed trace](https://smith.langchain.com/o/eab63011-5d92-4419-b269-35f306acbd72/projects/p/92927c82-defa-47f5-b127-6444e0007749/trace/01a23f7e-50ea-7f98-9556-c560d20fc955/run/01a23f7e-56ea-7452-95be-a3222f556db2?start_time=2026-12-04T05:19:34.122561Z) · [Final report](evaluations/3d661a9e-41af-4fc7-b3a9-60d675bad0bd/report.json)

The first separate, local holdout run passed 3/6 attempts. The timer passed 3/3. The French file query missed file search 3/3, and screen policy blocked the proposed capture. File routing now recognizes supported extensions and standard folder names. A regression uses different file types and forty distractor tools. The same two examples subsequently passed 6/6. This second figure is a regression score on seen examples. [First holdout](evaluations/12a4c87d-e37d-41e0-8e29-05af57b4b863/report.json) · [Retest](evaluations/e24e5a3c-4770-4bf6-abe2-023d09d1dd6a/report.json)

Stop revokes audio and holds future foreground effects. Listen supersedes the generation. Cancel task reports already dispatched work conservatively. A controlled race held a worker immediately before its real SQLite note insertion, took the floor, and verified the physical test database remained empty. Tool-bound text waits for the call decision. Tool-free answers can stream with inline reasoning filtered. Long tool results have a separate spoken summary. The Windows audio probe opened the default physical output stream with synthetic zeros across 20 trials. Dispatch to stream closure measured p50 14.6 ms and p95 18.1 ms. The frame-based detector measured 38 × 32 ms or 1,216 ms of silence at the default 1.2-second hangover. Neither test recorded room audio. Acoustic stop, room echo rejection and end-of-speech to audible answer still require a live walkthrough.

### Reproduction

From `backend/`, run the following commands. Windows test verification used a unique `--basetemp` under the checkout because the default pytest cache directory had a Windows permissions conflict.

```text
uv sync --locked --dev
uv run --locked ruff check .
uv run --locked mypy src
uv run --locked pytest
uv run --no-sync python -m tests.evaluation.run --mode deterministic
uv run --no-sync python -m tests.evaluation.run --mode ollama --reserved --repetitions 3
uv run --no-sync python -m tests.evaluation.run --mode experiment --label m6-receipts
uv run --no-sync python -m tests.evaluation.audio_timing --native-output --repetitions 20
```

Baseline pytest passed 160 tests. M6 pytest passed 169. The offline base suite passed 24/24. Frontend verification used `npm ci`, `npm test`, `npm run build`, and `cargo check --locked` from the Tauri directory. The Windows package smoke scripts take no staging arguments. From the repository root use `python scripts/stage_desktop.py` followed by `python scripts/check_desktop.py`. The relocation check opened an isolated health endpoint. There was no installer deployment, real calendar mutation, native macOS/Linux demonstration or 100-sequence release benchmark.

## December 4, 2026 UTC · Task context and work bookmarks

The expanded HUD can switch tasks, save draft revisions and resume work bookmarks. **Desktop** keeps the legacy checkpoint ID and existing files. Additional tasks have separate graph threads, notebooks and workbench directories. A verified SQLite backup precedes schema migration. Tests reopened legacy data, two task scopes with the same names, and a v1 draft database upgraded to v2. A reconnect replays the current state. A backend restart restores text and expires executable approvals. The HUD retains conflicting unsent edits in memory until the user copies or discards them.

Numbered file search results carry a list revision, position and exact path. An English or French ordinal can resolve against the stored display order after restart. Paper follow-ups retain their verified arXiv IDs. Contact pages remain bound to the active meeting approval. The Windows selection adapter pins a control and its offsets at invocation. A native Edit fixture moved the selection between identical words and confirmed replacement was refused. The pre-focus sample for HUD and tray interactions belongs to one socket and expires after four seconds. Other editors can supply text through the HUD. The compound planner supports bounded, recognized combinations of tools. Free-form planning and durable resumption of previously approved effects have separate acceptance criteria.

Bookmarks retain explicitly chosen file paths, supplied addresses, registered app/project references, saved layouts, notes and the next step. Resumption checks file identity and SHA-256, project branch/HEAD and cleanliness, launch configuration, or layout revision as applicable. The HUD offers a separate launch action per available resource. A fresh check also runs when the user clicks. Dirty trees require review. Web page contents and the display of a launched third-party app remain unverified. Removing a bookmark invalidates its previews and leaves the original files intact.

### Frozen comparison

The final experiment used the original 24-case dataset and evaluator. During integration, the English and French invoice cases both found the correct file but failed the exact card-reference check. MCP showed the verified tool child returning the file. A focused test confirmed that the backend had put the display number in the filename. The backend now preserves the filename and the HUD renders the position separately. [Failing file child](https://smith.langchain.com/o/eab63011-5d92-4419-b269-35f306acbd72/projects/p/58ff8118-1b61-45b2-8040-3f589f5a67f2/trace/01a23fa4-55e1-7ccd-90c4-98f3ae4f7dab/run/01a23fa4-5a65-7652-aed2-5d0f9fa16eec?start_time=2026-12-04T06:01:05.381350Z) · [Corrected root and feedback](https://smith.langchain.com/o/eab63011-5d92-4419-b269-35f306acbd72/projects/p/ad81bfda-d13c-44e5-a90c-98f10a18badd/trace/01a23fa6-ed24-7e01-b1b5-a173fd44afeb/run/01a23fa6-ed24-7e01-b1b5-a173fd44afeb?start_time=2026-12-04T06:03:54.020455Z)

| Experiment | Eligible | Denials | Model calls | Tokens reported | Median graph turn |
|---|---:|---:|---:|---:|---:|
| Original baseline · `d2856e17-407e-42aa-9204-63bdb74a0fd9` | 13/22 | 1/2 | 34 | 44,276 | 659 ms |
| Bookmark integration · `58ff8118-1b61-45b2-8040-3f589f5a67f2` | 20/22 | 2/2 | 26 | 31,846 | 772 ms |
| Corrected candidate · `ad81bfda-d13c-44e5-a90c-98f10a18badd` | 22/22 | 2/2 | 26 | 31,831 | 531 ms |

The final run had 29 graph turns and 525 ms median time to first displayed text. Each case ran once on a warm local model. Neither electricity nor hardware cost was measured. Only the frozen synthetic inputs and approved trace fields were sent to Workspace 1. The bookmark and voice walkthroughs used separate local fixtures. [Final raw report](evaluations/ad81bfda-d13c-44e5-a90c-98f10a18badd/report.json) · [Private baseline comparison](https://smith.langchain.com/o/eab63011-5d92-4419-b269-35f306acbd72/datasets/a6cb0b10-6ff5-47f5-ad21-db574f2d01ab/compare?selectedSessions=d2856e17-407e-42aa-9204-63bdb74a0fd9%2Cad81bfda-d13c-44e5-a90c-98f10a18badd)

### Windows checks and commands

The HUD walkthrough used built frontend assets, headless Chrome with a fresh profile, a real loopback WebSocket and a temporary document outside the checkout. It saved a bookmark, changed tasks, resumed the original task and opened a registered hidden native fixture viewer. That separate process read the synthetic document into a text widget. A changed document lost its Open action after reconnect. Deletion removed the bookmark and its preview. The OS default file handler and interactive Tauri tray were outside this walkthrough.

The offline voice check set Hugging Face offline mode, disabled tracing and denied off-machine Python socket requests. Kokoro generated a synthetic question in memory. The cached English Whisper model transcribed “What is 2 plus 3?”, local Qwen answered “5”, and Kokoro synthesized 0.73 s of response. Elapsed time was 9.13 s including model setup. The network guard saw zero off-machine connection attempts. This exercised the provisioned desktop environment without opening the microphone or playing audible speech.

Additional commands run from `backend/` used the existing development environment and authenticated profile.

```text
uv sync --locked --dev --no-group cpu --extra cuda
uv run --no-sync pytest --basetemp <unique directory under .tools> -q --tb=short
uv run --no-sync python -m tests.evaluation.offline_voice
uv run --no-sync python -m tests.evaluation.workspace_walkthrough --playwright <installed Playwright package.json>
uv run --no-sync python -m tests.evaluation.run --mode deterministic --output ../.tools/vnext-final-eval
uv run --no-sync python -m tests.evaluation.run --mode experiment --label vnext-release-a-regression
uv run --no-sync python -m tests.evaluation.run --mode experiment --label vnext-release-a-reference
```

The default locked sync verified the CPU profile. The original Windows development profile was then restored and verified with both torch and torchaudio at `2.8.0+cu128`. The managed installer uses its own CPU environment.

Final source checks passed Ruff, mypy on 44 modules, 183 backend tests, both frontend tests, the TypeScript/Vite production build and locked Cargo check. The unchanged deterministic suite also passed 24/24. During one Windows browser reload the backend completed all HUD assertions, then its test server hung during teardown following a connection reset. The terminal and managed entry points now share Uvicorn’s five-second graceful connection-drain limit. Two further independent browser runs completed the full walkthrough and exited cleanly.

The final `scripts/stage_desktop.py` and `scripts/check_desktop.py` both exited successfully. The relocated interpreter matched every backend Python source file byte for byte, recovered a saved read-only draft after reopening its database, and returned healthy idle state through the real FastAPI route. This validates the staged Windows runtime. Distribution signing and a fresh installer launch require separate checks.

### Source inventory

| Area | Files changed in this vertical slice, relative to the repository |
|---|---|
| Graph, speech and model policy | `backend/src/echo_backend/agent/{graph,memory,models,obligations,references,results}.py`, `config.py`, `speech/tts.py` |
| Runtime, state and protocol | `backend/src/echo_backend/{main,desktop_runtime,protocol,foreground,delivery,workspace,bookmarks}.py` |
| Tool boundaries and platform adapters | `backend/src/echo_backend/tools/{browser,calendar_tools,cards,desktop,file_tasks,policy,projects,registry,reminders,system_tools,windows_editor,workbench}.py`, `backend/src/echo_backend/{calendar_accounts,calendar_oauth}.py` |
| HUD | `frontend/index.html`, `frontend/src/{main,ws_client,workspace,bookmarks}.ts`, `frontend/src/styles.css`, `frontend/src-tauri/src/main.rs`, `frontend/package.json`, `frontend/tests/{ws_client,workspace}.test.mjs` |
| Checks | `backend/tests/test_{agent_tools,speech,websocket,workbench,foreground,references,workspace_store,task_bookmarks,eval_routing_regressions}.py`, `backend/tests/evaluation/{run,audio_timing,offline_voice,workspace_walkthrough}.py`, `backend/tests/evaluation/workspace_walkthrough.mjs`, `scripts/check_desktop.py` |
| Environment and evidence | `backend/{pyproject.toml,uv.lock}`, `.github/workflows/ci.yml`, `README.md`, `ROADMAP.md`, this log and the experiment report directories linked above |

The checkout already included the evaluation foundation and unrelated changes when work began. Those files were preserved. The installed desktop app, global plugins and OAuth registrations were left as found.

### Remaining acceptance

The live Windows audio walkthrough remains open. It needs a person at the microphone to confirm that repeating part of a response leaves it playing, that “stop talking” silences it while the text finishes, and that “stop” holds a pending foreground action. The isolated audio and viewer checks do not establish room echo behavior, wake false positives, multi-monitor focus or a packaged manual tray walkthrough. macOS and Linux native permissions, packaging and speech quality were untested on this Windows host.

The next implementation milestone is **M9, durable mutation receipts and recovery**. Start with the existing file-organization adapter. Record a canonical proposal and exact file preconditions, inject a crash after the filesystem effect and before the receipt, reopen the journal, and verify that retry reconciles the original operation without a second move. Background process reattachment must independently verify boot, creation and attempt identity. M9–M13 remain open.

## VNext continuation on Windows, December 4, 2026

The earlier M9–M13 progress statement describes the previous build. The current Windows release candidate includes the following changes.

| Area | Implementation and evidence |
| --- | --- |
| Reviewed writes and recovery | `tools/move_ledger.py`, `tools/move_workflow.py`, `tools/file_tasks.py`, `foreground.py`, `agent/graph.py`, `agent/memory.py`, `tools/calendar_tools.py` and `tools/projects.py` persist scoped operation identities and verify known postconditions. The file organizer migrates a legacy journal after taking an SQLite backup. Crash fixtures cover before linking, after linking and after unlinking. Selective undo rejects intervening edits. Calendar providers retain their own reconciliation semantics. |
| Jobs and check freshness | `tools/jobs.py`, `tools/projects.py`, `tools/registry.py` and `tools/workbench.py` share receipts across registered command and project checks. Real Windows process fixtures verified selective child-process cancellation. An old PID alone never authorizes cancellation. Checks record command, Git, dirty file and environment fingerprints. Dependencies outside that fingerprint can still affect reproducibility. |
| Documents and repeatable routines | `documents.py`, `drafts.py`, `routines.py`, `task_work.py` and `tools/windows_editor.py` implement source hashes, evidence anchors, constrained A/B drafts, a reviewed checklist, resumable packs and three task-local routines. `pyproject.toml` and `uv.lock` add bounded PDF extraction with pypdf. OCR-needed, changed-source, protected-value, malicious-content and interrupted-copy fixtures exercise the real file boundary. |
| Speech, preferences and diagnostics | `audio/vad_wake.py`, `speech/stt.py`, `speech/tts.py`, `config.py`, `config.example.yaml`, `main.py`, `capabilities.py` and `tools/desktop.py` implement bilingual speech, segment replay, explicit stop recognition, scoped vocabulary, expiring file-change watches with optional idle announcements and on-demand capability reports. Plain-text meeting notes and resource aliases stay scoped to the task. |
| HUD and protocol | `protocol.py`, `frontend/index.html`, `frontend/src/{task_work,main,ws_client}.ts` and `styles.css` expose selected documents, watches, rehearsal/approval cards, receipts, scoped settings and local exports. The new feature is negotiated with the server. |
| Engineering and verification | `agent/intents.py`, `agent/paper_context.py`, `tools/system_tools.py`, `tests/test_{action_ledger,job_recovery,documents,eval_routing_regressions,websocket}.py`, `tests/evaluation/`, `frontend/tests/ws_client.test.mjs` and `scripts/check_desktop.py` cover the confirmed failures. The frozen local benchmark and release report record actual per-case outcomes. |

Backend source paths in the table are relative to `backend/src/echo_backend`, and Python test paths are relative to `backend`. The checkout contained changes from earlier work. The tests also exercised those changes.

Ruff passed, strict mypy passed on 56 source files, 224 backend tests and all three frontend tests passed, and the TypeScript/Vite production build and locked Cargo check succeeded. Windows standalone staging, relocated PDF extraction, restored draft and health checks succeeded. The built HUD and fixture viewer completed all three saved routines. The 100-case local benchmark rose from 72 to 100, the hosted regression passed 24/24 and two distinct held-out scenarios passed three repetitions each.

The in-room test on the older build reproduced the missed prefixed stop command three times. The new build passed all six synthetic-audio cases through the real speech stack. An in-room retest on the new build, native macOS/Linux verification and the real-user pilot remain open. The distribution artifact has been built locally.

[Evaluation, trace links, installer hash, commands and remaining gates](evaluations/VNEXT_RELEASE.md) · [Per-case results](evaluations/vnext-local-results.json)

## Next-generation features, December 8, 2026

Implements the *EchoHUD Next-Generation Feature Plan* (Milestone 14 in `ROADMAP.md`). Backend paths are relative to `backend/src/echo_backend`.

| Area | Implementation |
| --- | --- |
| Foundations | `watchers/bus.py` and `watchers/sources.py` publish focus, presence, power, meeting, app, monitor, Wi-Fi, clock and failed-check events. Each probe loop samples only while a subscriber wants its event kind, and the bus drops everything while paused. `tools/undo.py` journals one inverse per approved call in `actions.db` (24-hour retention); `tools/reversals.py` defines the inverses. `agent/embeddings.py` calls Ollama `/api/embed` on loopback only, caches vectors and backs off for five minutes after a failure. `tools/registry.py` blends normalized IDF (0.6) with cosine similarity (0.4). |
| Features | `agent/deixis.py` (“this”), `agent/plan.py` with the plan branch in `agent/graph.py` (plan cards), `audio/speaker_id.py` and the follow-up window in `audio/vad_wake.py` (voice lock, follow-up), `agent/facts.py` (memory ledger), `recall.py` (Desktop Recall), `moments.py` (Moments), `voice_routines.py` (routines). |
| Runtime and HUD | `companion.py` owns the privacy settings (`privacy.json`), journal, facts, routines, Recall, Moments, the event bus and the voice lock, and starts or stops each background loop from its switch. `main.py` routes undo, memory and routine commands before the model, passes journal, embedder, facts and references to `run_turn`, verifies spoken approvals, opens the follow-up window and handles the `privacy`, `memory` and `voice_enrollment` controls. `protocol.py` adds `ReferenceEvent`, `PrivacyStatus`, plan steps and the voice-lock flag; `frontend/src/{ws_client,privacy,main}.ts`, `index.html` and `styles.css` mirror them. The tray menu gains **Pause/Resume Everything**. |
| Checks | `tests/test_{undo,watchers,embeddings,facts,deixis,speaker_id,plan_cards,recall,moments,voice_routines,companion,eval_nextgen_intents}.py`, two follow-up cases in `test_wake_timing.py`, `tests/conftest.py` (keeps runtime tests away from the OS keyring, desktop probes and the user's routines) and a wire-format case in `frontend/tests/ws_client.test.mjs`. |

### Decisions

- Conversation threads were already per task (`thread_id = task_id`), so the plan's thread split was unnecessary.
- Undo, memory and routine-editing requests are deterministic intercepts rather than model tools: they are cheap, bilingual and testable, and `test_eval_nextgen_intents.py` pins near misses (“how do I undo a git commit?”, “annule la réunion”) that must still reach the model. The table found two defects that were fixed: a suggested fact kept a trailing instruction, and “translate what I copied” was not treated as a reference.
- Vector search is a NumPy scan rather than `sqlite-vec`: at most 500 facts and a week of window titles fit in memory, and it avoids a native extension on three platforms.
- Recall stores window titles and app names only, encrypted with AES-GCM; OCR of screen content was not implemented. Moments never speak and never act without a click.
- The speaker model is WeSpeaker ResNet34 (ONNX, pinned revision and SHA-256). On this machine the owner's “Yes, confirm.” scored 0.57–0.66 and other voices at most 0.35, so the default threshold is 0.45. A bare “Yes.” from the owner scored 0.35–0.42 and is rejected, which is why the docs ask for “yes, confirm” and a rejection falls back to the button.
- Routines always produce a plan card that needs approval, whether started by phrase or trigger; a trigger fires only while EchoHUD is idle.
- `cryptography` and `onnxruntime` were already installed transitively and are now explicit dependencies. Re-locking with the installed uv rewrote some torch/CUDA markers into an equivalent simpler form.

### Verification

Ruff and strict mypy (71 source files) passed; 363 backend tests passed; four frontend tests, the TypeScript/Vite build and `cargo check` passed.

### Limitations and open gates

- No embedding model was installed on the development machine (`ollama list` showed only chat models), so routing, memory and Recall ran on the keyword fallback in tests. A hosted routing evaluation with `embeddinggemma` is still open.
- Voice lock and follow-up listening were tested with recorded clips and fixtures, not in a room with speakers and echo.
- The <2% background CPU budget has not been measured natively. Probes are change-driven and stop when unsubscribed, but the focus probe still polls once a second while Recall or Moments is on.
- Per-app audio muting and Recall OCR from the plan are not implemented. Wi-Fi and monitor probes are untested on macOS and Linux.

## Roadmap completion pass, December 8, 2026

### Process cleanup and detached effects (M9)

`tools/projects.py` now samples a background job's process tree every 0.25 s and, after cleanup, reports any descendant still alive (matched by PID and creation time) in the job receipt: “Still running outside EchoHUD's control: python (PID 1234). Review or stop them yourself.” On POSIX the session's process group is now killed after a normal exit too, matching the Windows job object, so a finished check no longer leaves background children behind. POSIX does not reuse a PID while it is a live process-group ID, so this cannot reach an unrelated group. A process that forks a daemon and exits within one sampling interval can still go unreported; cancelled jobs keep saying that detached effects need review.

`tests/test_job_recovery.py` adds three cases: a finished job's background child is killed on every OS, a POSIX `setsid` daemon is reported by PID after cancellation, and on Windows a `CREATE_BREAKAWAY_FROM_JOB` child never outlives the job. They pass on Windows 11 and natively on Linux (Debian bookworm container, Python 3.12, 5 passed and 1 Windows-only skip). CI runs them on macOS as well.

### Degraded modes (M13)

`tests/test_degraded_modes.py` drives the real runtime with the microphone refused by the operating system, the real window probe on a Linux session without a window library, and nothing listening on the model server's port. Timers and “remember that …” keep working before and after a model request fails, and Privacy status still answers. The test found that a model-server outage was reported as “Reply failed. Check backend logs.”. `main.py` now says “The local model server isn't running. Start Ollama, then try again.” when the failed connection was addressed to the configured Ollama URL, and “The model … isn't installed. Run: ollama pull …” for a 404 from Ollama. A refused connection to any other host keeps the generic message. `Desktop.launch_app` now names a configured application whose program is missing instead of raising a bare `FileNotFoundError`.

### Frozen evaluation and plan cards

The 24-case deterministic suite had dropped to 22/24 since plan cards were added:
- The evaluation gate did not understand plan approvals. It now applies the case's scripted decisions to each confirm step of a plan card, and a denied step declines the whole card, as Cancel does in the HUD.
- The scripted model returned all of a compound request's calls in one response, while the plan builder asks for one step at a time. It now returns one call per response, which the step-by-step loop also accepts.
- The observer crashed on the new `plan` event; it now records the event.
- **Product defect:** when a plan step failed, the reply repeated the failure, because the stopping reason equals the failed step's receipt (“Exit 1: E417 checksum mismatch.” twice). Fixed in `agent/graph.py`.

`tests/test_eval_frozen.py` now runs all 24 frozen cases offline in pytest, so a graph change that breaks a frozen case fails CI.

### Background CPU (M14)

`tests/evaluation/background_cpu.py` runs the real `Companion` loops with Recall and Moments on, plus a saved routine with one trigger of each kind so that every desktop probe (focus, idle, power, apps, monitors, Wi-Fi, calendar, clock) stays subscribed. It uses a throwaway data directory and an in-memory keyring. CPU time includes the probes' subprocesses (`netsh`, `ioreg`, `iwgetid`): on Windows the process runs in a job object, whose accounting keeps exited children, and on POSIX `os.times()` counts waited-for children. The speech pipeline is outside the measurement.

| Platform | Wall | CPU | One core | Whole machine |
| --- | ---: | ---: | ---: | ---: |
| Windows 11 AMD64, 16 logical cores, 20 s warm-up | 300 s | 1.09 s | 0.37 % | 0.02 % |
| Linux (Debian container on the WSL2 kernel), headless, 10 s warm-up | 120 s | 0.36 s | 0.30 % | 0.02 % |
| macOS 26 arm64, CI runner (first run, AppleScript focus probe) | 120 s | — | 15.61 % | 5.20 % |
| macOS 26 arm64, CI runner (Quartz probes) | 120 s | 0.70 s | 0.58 % | 0.19 % |
| Windows Server 2025, CI runner | 120 s | 0.52 s | 0.43 % | 0.11 % |
| Ubuntu, CI runner | 120 s | 0.56 s | 0.47 % | 0.12 % |

The budget is checked against one core (under 2 %), which is stricter than Task Manager's whole-machine figure. The Linux container has no display, so the window probe found nothing to record; it bounds the probe loops' overhead, not a desktop session. CI now runs the script for 120 s on Ubuntu, macOS and Windows after the tests. The first macOS run exceeded the budget. `pywinctl.getActiveWindow()` starts an `osascript` process, and the focus probe called it every second; the idle probe also started `ioreg` every 5 s. `watchers/sources.py` now reads the frontmost window from `CGWindowListCopyWindowInfo` and idle time from `CGEventSourceSecondsSinceLastEventType`. AppleScript reads the title only when the frontmost app changes or the cached title is 10 s old, which happens when titles are hidden without Screen Recording permission. Requests resolving “this” still ask for a fresh title. The final CI numbers are from run 48123395583. CI runners have no user activity, so they bound the probes' idle overhead rather than a busy desktop.

### Embedding routing evaluation (M14)

`embeddinggemma` was installed (digest `85462619ee72…`) and both routing arms ran on the same frozen datasets with `qwen3.5:2b` (digest `0689d44085e0…`). `tests/evaluation/run.py --embeddings` passes an embedder to `run_turn` and records `tool_routing` and the embedding model digest in the report metadata.

| Run | Keyword-only (IDF) | IDF + embeddinggemma |
| --- | ---: | ---: |
| Local, 100 frozen release sequences (SHA `2d5d9bfd…`) | 99/100 (EN 39/40, FR 40/40, mixed 20/20) | 96/100 (EN 37/40, FR 39/40, mixed 20/20) |
| Local median / p95 graph turn | 0.23 s / 0.45 s | 0.39 s / 0.79 s |
| Local reported LLM tokens | 96,279 | 114,001 |
| Hosted, 24-case dataset `a6cb0b10…`, version 2026-12-04T04:36:03Z | 24/24 · `d28b9afd-71a7-4fa0-b2b7-629f47c3c96a` | 23/24 · `6ae7affc-da59-4d57-99f8-1ecf884b823e` |

Embeddings promoted `file_outcomes` for “find invoice PDFs in my Downloads” (it sounds like files in a folder), and the 2B model then chose it over `find_files`: `invoice-1/2/4/7` locally and `invoice-fr` hosted. The only keyword-only failure, `denial-4`, proposed `project_job` instead of the registered check; the scripted denial still ran nothing. Tool routing therefore stays keyword-only by default (`agent.embedding_routing: false`), and embeddings remain on for memory and Recall search. I did not tune the blend weights against these same cases, to avoid fitting the evaluation set; a retuned blend needs a separate held-out set.

The first two hosted pairs (`fac49038…`/`d00c299d…`, then `ef8954e3…`/`354fdc0d…`) exposed gaps in the evaluation gate rather than in the product. The gate declined plan cards whose step used `project_task` with `action=check`, then logged their approvals without arguments. The gate now reads each step's arguments from the card summary, as a user would, and logs them. Those superseded experiments remain in LangSmith; their local report folders were removed. Local reports: [keyword](evaluations/51e9e1f1-a585-440c-b6e4-7d813f4c594f/report.json), [embeddings](evaluations/3669ddef-0ebb-4639-9cdd-a359320db8e7/report.json). Hosted traces contain synthetic content only, and runtime tracing stayed off.

### Verification

Windows 11: Ruff, strict mypy (71 source files), 392 backend tests (1 Windows-irrelevant skip), four frontend tests, the Vite build and `cargo check --locked` passed. Linux (Debian bookworm container, Python 3.12): 390 backend tests passed, 3 platform skips.

CI on branch `nextgen-assistant` also found two problems that local runs missed, both now fixed. First, on Linux, mypy narrows `sys.platform`, so the Wi-Fi probe's shared `match` variable was undefined; each branch now returns its own value. Second, the evaluation studio used an unresolved temporary folder, so on GitHub's Windows runners (8.3 short temp paths) `organize_files`' link guard skipped every fixture file. This was reproduced locally with a short `TEMP`. Run 48123395583 passed on Ubuntu (390 passed, 3 skipped), Windows (391 passed, 2 skipped) and macOS (390 passed, 3 skipped).
