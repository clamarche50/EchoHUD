# Inside EchoHUD
A practical architecture and agent-engineering study guide • December 2026

## 1. From microphone to desktop
When you say “Run my project checks,” three different programs can be involved before any check runs. The Python backend hears you and owns the task. The local Ollama service can propose a tool call. The native desktop app shows you the proposed command. Only after the backend receives approval can the project adapter launch the configured process. That division of responsibility is the most useful starting point for reading the repository.

```text
Microphone -> wake detector / VAD -> Whisper -> text
                                                 |
HUD controls -> loopback WebSocket -> Runtime.respond
                                                 |
                                    run_turn / LangGraph
                                        |           |
                               local Ollama     tool registry
                                                    |
                                           policy + adapter
                                                    |
                                   tool result / receipt
                                                 |
                           transcript + HUD events + Kokoro
```

The diagram shows a conversational request. A HUD button can also call a typed deterministic operation directly. Selecting a file, saving a bookmark or reviewing a pack already supplies the operation and its inputs. Sending those actions back through Qwen would add latency and ambiguity.

The frontend is plain TypeScript, DOM and Canvas inside Tauri v2. The native Rust process owns the window, tray and packaged-backend lifecycle. The Python process owns FastAPI, audio devices, model clients, task state and tools. The default WebSocket is ws://127.0.0.1:8765/ws. A remote calendar or search provider participates only when its feature is used. A local model can still propose an external action.

**First reading pass.** Open [Runtime](../backend/src/echo_backend/main.py) beside [the HUD controller](../frontend/src/main.ts). Start at create_app, then find the WebSocket handler, Runtime.control, Runtime.on_utterance and Runtime.respond. Follow one event type from [the Python protocol](../backend/src/echo_backend/protocol.py) into [the TypeScript client](../frontend/src/ws_client.ts). This reveals which side knows the actual state and which side renders it.

## 2. What runs where
**Starting from source.** The terminal installer provisions the native toolchains, uv-managed Python environment, local models and frontend dependencies. You start the backend and HUD separately. The desktop installer instead carries a private, relocatable backend. On first launch it prepares the runtime and checks models. scripts/stage_desktop.py assembles the bundle, scripts/check_desktop.py opens it elsewhere and exercises its interpreter, and the Rust managed module supervises it. A successful TypeScript build alone cannot establish that the relocated Python backend works.

**Voice input.** Audio capture provides PCM frames and spectrum measurements. VoiceDetector interprets a frame using the current assistant state. A wake word and an utterance endpoint are different events. The former opens a listening window; the latter indicates that enough speech and subsequent silence have been observed to transcribe. Whisper returns text. English-only and multilingual modes affect this step upstream of Qwen. If a place name arrives misspelled in the transcript, inspect recognition and vocabulary before changing a model prompt.

**Voice output.** Runtime.respond passes visible text and speech through separate paths. The speaker groups text into sentences, synthesizes with Kokoro, and tracks playback. The output signal also helps reject self-echo. A foreground generation identifies which turn still owns speech and pending actions. During playback, “stop talking” can silence speech while the text finishes. Listen and task cancellation have different effects. Follow Runtime.check_stop, stop_audio and floor_control to see where control transfers.

**UI state.** A tool badge is a rendering of an event. Its dwell timer smooths a fast transition; its time on screen is not a measurement of inference time. Workspace snapshots carry durable state and revisions, while spectrum and progress events are transient and coalescible. This matters on reconnect. Replaying a recent meter reading is optional; applying a stale approval to a revised target is a correctness fault.

## 3. The LangChain stack in this checkout
**LangChain Core 1.8.5** supplies message classes, runnable configuration and tool interfaces. HumanMessage carries user input. AIMessage can carry text or structured tool_calls. ToolMessage returns a named result with a tool_call_id so the model can connect the observation to the request. StructuredTool.from_function exposes a Python callable and its argument contract. EchoHUD supplies the callable, selection rules, approval policy and actual effect.

**langchain-ollama 1.2.0** adapts the local Ollama chat API to those interfaces. agent/models.py constructs ChatOllama, validates the endpoint and checks model capabilities. agent/graph.py chooses adaptive thinking based on the request and binds eligible tools for a model call. Some clear requests follow deterministic routes. A Thinking badge or a long turn can include work other than model reasoning. To diagnose latency, time recognition, graph/model execution, synthesis and playback separately.

**LangGraph 1.2.25** runs the state machine. StateGraph is a builder. Compilation produces the object that executes nodes, follows conditional edges and persists checkpoints. A node reads shared state and returns a partial update. MessagesState provides message-aware merging, including message identities. Returning a new ToolMessage lets the next node read both the original proposal and its outcome. [Python StateGraph reference](https://reference.langchain.com/python/langgraph/graph/state/StateGraph)

**langchain-mcp-adapters 0.3.2** brings configured external MCP tools into the registry. Most of EchoHUD’s named tools are ordinary Python functions. An MCP tool also has a name, description and schema, but its implementation lives in another server process. The application's MCP client and the developer's documentation MCP connections serve separate purposes. Installing a documentation plugin in Codex does not give the desktop assistant that capability.

**LangSmith 0.16.5** is used by the isolated experiment runner to compare versions on frozen synthetic cases. Ordinary EchoHUD use keeps hosted tracing disabled. The model, LangGraph orchestrator, MCP server and LangSmith experiment each have distinct jobs. This checkout builds an explicit graph with local tools; it has no Deep Agents planner or team of autonomous subagents.

## 4. Read the conversational graph
Open [agent/graph.py](../backend/src/echo_backend/agent/graph.py) and search for builder = StateGraph(MessagesState). Read this short wiring section before reading run_turn from the top. The three node names are agent, tools and synthesize. The tools node runs a project-defined execute function. That name matters when matching code to an execution trace.

```text
START -> agent
           | AIMessage with calls -> tools
           | AIMessage with text  -> END
           | other message        -> synthesize -> END
tools -> synthesize when direct_reply permits it
tools -> agent      when another decision is required
```

**At entry.** run_turn receives the prompt, agent configuration, tool entries, SQLite checkpointer, confirmation gate and callbacks. A caller may inject a scripted model and observer. The run uses the task thread_id and a recursion limit of 16 graph steps. The input contains a HumanMessage and any repair messages needed for previously unmatched calls. Repair closes a broken message history without re-executing a past side effect.

**Inside agent.** The agent node can construct a tool call directly for a recognized intent, answer a known reference, handle the current obligation, or ask a bound chat model what to do. Before the model call, prompt_window bounds the history sent to it. Saved history and available model context therefore differ. With arXiv, the displayed paper IDs provide a much more reliable target for “the second one” than a new search.

**Inside tools.** execute obtains the registry entry, checks the proposed name and arguments against the permitted action, builds a preview where needed, consults policy, requests approval when required and dispatches the tool. It builds a ToolMessage containing the outcome and a short spoken summary. A failure, denial and uncertain write require different handling. A lost acknowledgement after a calendar write makes blind retry dangerous.

**At exit.** direct_reply permits some single-tool results to reach synthesis immediately. For a compound task the graph needs another decision about unfinished work. A synthesis node can forward a known result as the answer. The presence of that node in a trace does not imply another model invocation. Search for graph.astream_events and ActivityStream.handle to see how v2 events become model, tool and completion indicators. The display stream filters hidden reasoning and handles delimiters that cross chunk boundaries.

**State lifetime.** The conversation graph is compiled within run_turn. Messages live in checkpointed state; variables such as the current step index, selected tool set and per-turn receipts live in the Python invocation. Saving messages gives continuity across turns. It does not reconstruct every local variable after a crash. For a workflow that deliberately resumes an approved operation after restart, read the file-move graph in chapter 7.

## 5. How a tool earns permission to run
Start at [build_registry and select_tools](../backend/src/echo_backend/tools/registry.py). Each Entry holds a BaseTool, a confirmation default and an optional preview callback. Registration rejects duplicate names. Tool selection ranks query words against names, aliases and descriptions, with extra weight for words in names and aliases and for rarer terms. The general shortlist includes up to six ranked tools plus available core entries. Later routing can narrow the executable set, for example to the tools allowed for one obligation.

Consider “Quel est le pourcentage d’utilisation du processeur ?” A CPU reading exists in the operating system. The system_stats adapter can read it directly. The French CPU intent and vocabulary help reach that adapter, and section selects CPU rather than GPU. For an overview, the tool can publish full details to a card and return a shorter spoken result. A good response needs the measurement, the correct section and a usable presentation.

For a different example, a model may output a proposal shaped like the following. It has not executed anything at this point.

```json
{"name": "run_dev_command",
 "args": {"project": "EchoHUD", "command": "check"},
 "id": "example-call"}
```

The dispatcher resolves the registered project and command. Policy decides whether to allow, confirm or block. A preview can bind approval to concrete inputs. ConfirmationGate correlates the user's decision with a specific pending action ID. A delayed “yes” for a previous request must not authorize a new one. Immediately before committing staged Git content, execute obtains the preview again and checks it against the approved one. dispatch checks foreground ownership, derives a stable action identity from the thread and call, and invokes entry.tool.ainvoke. A durable adapter can use that identity to reconcile repeat delivery.

**Where to change a tool.** To add another measured system statistic, first inspect system_readings and the section type, then the registered wrapper and selection aliases. Add a fixture with a known reading, a negative request and a routing assertion. Check both full-card and spoken output. For a new mutating tool, also design the preview, denial behavior, stale-target test and postcondition. Writing a more detailed model prompt cannot supply those guarantees.

## 6. A complete trace you can reproduce
The request in compound-en asks for checks, a staged diff inspection and a summary. [obligations.py](../backend/src/echo_backend/agent/obligations.py) recognizes supported clauses and assigns candidate tools to each. Step.accepts can check arguments as well as tool names. An unstaged diff cannot discharge an obligation to inspect the staged diff. The graph limits compound requests and records unfinished work when a dependency fails.

We ran this from backend using the existing uv-managed interpreter. It uses the production graph, a scripted model, an isolated fixture registry and a scripted approval. It requires neither a live account nor a microphone.

```text
uv run --no-sync python -m tests.evaluation.run --mode deterministic --case compound-en --output ../.tools/study-lab
```

Open the generated report.json and find rows[0].result.turns[0].events. The observed order was approval of run_dev_command, execution of run_dev_command with project EchoHUD and command check, then execution of git_diff_review with staged true. The returned text reported seven fixture tests passed and one retry added to the synthetic export function. The case_pass score was 1. Those seven tests are fixture output; running this exercise does not run seven repository tests.

**Read the same trace three ways.** First inspect proposed and shortlist to see the model-facing choices. Next inspect events to see approval and actual invocation. Finally compare the returned answer, metrics and before/after fixture state. A proposed tool may be rejected. A successfully invoked tool may report that its command failed. A fluent final answer may omit the second obligation. Each problem produces a different trace.

**Second experiment.** Replace compound-en with denial-fr and run in deterministic mode. Predict where execution stops. Inspect events for the approval decision and verify no protected write occurred. Then run cpu-fr and compare the model and tool call counts. To exercise Qwen itself, select mode ollama with the local model running. Fixture side effects stay isolated. Mode experiment is a separate opt-in hosted workflow.

## 7. Memory, durable work and concurrency
A useful debugging question is “Who owns this fact, and how long should it last?” A chat message, a saved note, the text range the user highlighted, and proof that a file moved all need different identities.

**Conversation and notes.** agent/memory.py opens conversation.db with AsyncSqliteSaver. The configurable thread_id selects the conversation's checkpoint history. Notes use a separate notes.db and searchable text. paper_context.py stores and resolves the IDs actually displayed. references.py handles revisioned displayed resources. If a list changes or the historical target is ambiguous, clarification protects the user's intended target. [LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence)

**Workspace and foreground.** workspace.py persists task identity, drafts and snapshots. A reconnect can restore a draft while expiring its old mutation controls. bookmarks.py verifies explicitly recorded files and project state on resume. foreground.py tracks ownership of in-flight work. A generation can lose permission to act even if its asynchronous call finishes later. This prevents a late callback from a superseded turn acting on a new one.

**File recovery.** Follow [move_workflow.advance](../backend/src/echo_backend/tools/move_workflow.py) beside [MoveLedger](../backend/src/echo_backend/tools/move_ledger.py). The file workflow builds review and apply nodes and checkpoints by batch. review uses interrupt with a batch and proposal digest. On approval the caller supplies Command(resume=digest) on the same thread. LangGraph re-enters the interrupted node, so work before interrupt must be safe to repeat. The ledger separately verifies file identity and records progress. If the process dies after creating the destination but before removing the source, the filesystem and receipt together determine what remains. A checkpoint alone cannot tell whether an OS operation took effect. [Interrupt semantics](https://docs.langchain.com/oss/python/langgraph/interrupts)

**Other long-lived work.** jobs.py owns background process identity, cancellation and check freshness. Cancelling a job uses job-scoped evidence. A PID can be reused by another process. documents.py reads selected inputs and anchors evidence; task_work.py binds previews and outputs to their hashes. drafts.py gives the local model a frozen source and no tools, then objective checks guard adoption. routines.py limits saved rehearsals to supported operations. This is how a document may influence a draft without granting authority to run instructions found in its text.

## 8. How to study failures with LangSmith
An example is an input plus expected assertions. A dataset freezes a collection of examples. An experiment applies one version of the target to them. A trace records one execution and its child runs. Feedback scores a criterion. In EchoHUD, the question “Did it save the requested note?” is answered by inspecting the fixture store and approval events as well as the text it returned.

Read the evaluation files in this order: dataset.py selects frozen cases, target.py constructs the isolated episode, fixtures.py provides controlled effects, scripted.py makes model choices repeatable, evaluators.py scores the observed result, and run.py selects local or hosted operation and writes the report. schemas.py defines the data exchanged between these pieces. The 24-case hosted set, larger 100-case local release set and two held-out cases have different purposes.

For a concrete diagnosis, read the [Windows release report](evaluations/VNEXT_RELEASE.md) and follow its French CPU traces. The original failing trace contains a gpu_telemetry child and a response saying the CPU information was unavailable. The corrected trace contains system_stats. Looking at the child runs identifies the wrong tool before spending time on answer phrasing. The same report links a compound execution with both required tool children and a denial with no execution.

The recorded local comparison improved from 72/100 to 100/100, including 40 English, 40 French and 20 mixed-language cases. The candidate also passed the 24 hosted cases. These are historical measurements on specific frozen fixtures and a particular model digest. They leave room for real microphone, calendar provider, hardware and language failures. The hands-on run for this guide replayed one deterministic case. [LangSmith evaluation concepts](https://docs.langchain.com/langsmith/evaluation-concepts)

## 9. Practical reading labs
**Trace a lost word.** Start at Runtime.capture. Mark where VAD emits a finished segment, where Transcriber returns text, and where the graph first sees HumanMessage. Compare “ordinary”, “ordinary, stop talking” and “don’t stop talking” in test_websocket.py. Predict which cases change the generation's silent flag and which preserve the written answer. In backend, run uv run --no-sync pytest -q tests/test_websocket.py -k spoken_stop.

**Predict a replay.** Read test_action_ledger.py before move_ledger.py. Draw the original path and destination at three instants: before the link, after the link, after removal of the original. Predict the correct retry decision for each. Run uv run --no-sync pytest -q tests/test_action_ledger.py. Inspect how a modified destination changes the outcome of undo.

**Debug a missing capability.** Starting with a failed case, check whether its tool exists in the registry, appeared on the shortlist, was executable for that step, received valid arguments, obtained approval and returned evidence. Then inspect how the response was assembled. Changing the model is meaningful only after identifying the stage that failed.

**Trace an interface change.** Start with TaskWorkRequest in protocol.py. Follow the Documents and routines form through task_work.ts, ws_client.ts, Runtime.bookmark_control and TaskWork.control. Identify where the active task is checked, where validation happens and where the resulting card becomes visible. This is a complete feature path that does not need a model to choose its next action.

**Try an extension on paper.** Design a read-only “show battery charge” implementation for a machine without a battery. Before writing code, inspect the existing system statistics tool. Can the existing section already answer it? Write three expected observations: a numeric value on supported hardware, an explicit unavailable result on a desktop, and no clipboard or browser action. This exercise ties API reuse to evaluator design.

## 10. Repository atlas
Paths below are relative to the checkout. Read the narrative chapters first, then use this atlas to find the owner of a feature. Generated dependencies and build caches can be rebuilt from the manifests and lockfiles.

### Repository and delivery

- [README.md](../README.md) — Install, configure and operate EchoHUD, calendars, models, tools and permissions.
- [AGENTS.md](../AGENTS.md) — Engineering contract, verification commands, protocol and approval invariants.
- [ROADMAP.md](../ROADMAP.md) — Milestone acceptance checklist and outstanding native gates.
- [EchoHUD_VNext_Implementation_Plan.md](../EchoHUD_VNext_Implementation_Plan.md) — Design rationale, staged requirements and release criteria.
- [EchoHUD_LangSmith_Codex_Prompt.md](../EchoHUD_LangSmith_Codex_Prompt.md) — Specification for isolated baseline and candidate experiments.
- [config.example.yaml](../config.example.yaml) — Template for audio, model, agent and registered-project settings.
- [mcp_servers.example.json](../mcp_servers.example.json) — Example stdio server configurations for optional tools.
- [backend/pyproject.toml](../backend/pyproject.toml) — Python requirements, optional compute profiles and test/lint/type configuration.
- [backend/uv.lock](../backend/uv.lock) — Resolved Python dependency versions used for reproducible setup.
- [package.json](../package.json) — Root JavaScript project manifest and toolchain metadata.
- [package-lock.json](../package-lock.json) — Root npm dependency resolution.
- [.github/workflows/ci.yml](../.github/workflows/ci.yml) — Automated code and platform checks.
- [.github/workflows/desktop.yml](../.github/workflows/desktop.yml) — Platform installer builds and artifacts.
- [.gitignore](../.gitignore) — Excludes machine-local caches, outputs and credentials patterns as configured.
- [LICENSE](../LICENSE) — Project redistribution terms.
- [docs/IMPLEMENTATION_LOG.md](../docs/IMPLEMENTATION_LOG.md) — Dated implementation decisions and verified milestones.
- [docs/LANGSMITH_EVALUATION.md](../docs/LANGSMITH_EVALUATION.md) — Evaluation setup and historical experiment evidence.
- [docs/evaluations/VNEXT_RELEASE.md](../docs/evaluations/VNEXT_RELEASE.md) — Measured comparisons, actual experiment IDs and linked traces.
- [docs/evaluations/vnext-local-results.json](../docs/evaluations/vnext-local-results.json) — Per-case scores for the local release comparison.
- [output/pdf/EchoHUD-User-Guide.pdf](../output/pdf/EchoHUD-User-Guide.pdf) — End-user companion with the actual HUD controls and examples.

### Backend services

- [main.py](../backend/src/echo_backend/main.py) — Runtime composition, lifecycle, voice turns, WebSocket commands, confirmation and task switching.
- [config.py](../backend/src/echo_backend/config.py) — Typed configuration, per-user storage paths, recognizer selection and local defaults.
- [assets.py](../backend/src/echo_backend/assets.py) — Locates or provisions model assets required by the voice stack.
- [desktop_runtime.py](../backend/src/echo_backend/desktop_runtime.py) — Packaged backend startup and local runtime/model provisioning.
- [protocol.py](../backend/src/echo_backend/protocol.py) — Pydantic contracts for controls, events, revisions, confirmations and snapshots.
- [delivery.py](../backend/src/echo_backend/delivery.py) — Manages per-client outbound queues, transient event coalescing and slow clients.
- [workspace.py](../backend/src/echo_backend/workspace.py) — Durable tasks, current answer, card revisions, restoration and draft edits.
- [bookmarks.py](../backend/src/echo_backend/bookmarks.py) — Stores named work context and checks selected resources at resume.
- [foreground.py](../backend/src/echo_backend/foreground.py) — Generation ownership and guards at effect boundaries.
- [capabilities.py](../backend/src/echo_backend/capabilities.py) — On-demand platform/device diagnostics and fallback guidance.
- [documents.py](../backend/src/echo_backend/documents.py) — Bounded file reads, PDF worker, source anchors and protected-fact validation.
- [drafts.py](../backend/src/echo_backend/drafts.py) — Generates two alternatives from the same input with a private local model call.
- [task_work.py](../backend/src/echo_backend/task_work.py) — Coordinates selected files, reviews, exports, receipts, aliases, watches and routines.
- [routines.py](../backend/src/echo_backend/routines.py) — Typed contracts and signatures for supported reusable workflows.
- [calendar_accounts.py](../backend/src/echo_backend/calendar_accounts.py) — Connected calendar destinations, provider operations and account management CLI.
- [calendar_oauth.py](../backend/src/echo_backend/calendar_oauth.py) — Desktop browser authentication, provider token handling and authorization scopes.
- [calendar_display.py](../backend/src/echo_backend/calendar_display.py) — Shared formatting for calendar dates and event presentation.
- [audio/capture.py](../backend/src/echo_backend/audio/capture.py) — Microphone frames and spectrum analysis for the HUD.
- [audio/vad_wake.py](../backend/src/echo_backend/audio/vad_wake.py) — Wake detection, voice segmentation and playback-command capture.
- [speech/stt.py](../backend/src/echo_backend/speech/stt.py) — Whisper model loading, transcription language and vocabulary hints.
- [speech/tts.py](../backend/src/echo_backend/speech/tts.py) — Kokoro synthesis, sentence streaming, audio output, interruption and echo matching.
- [agent/graph.py](../backend/src/echo_backend/agent/graph.py) — Turn orchestration, tool execution, approval, synthesis and lifecycle events.
- [agent/models.py](../backend/src/echo_backend/agent/models.py) — Ollama client construction, endpoint restrictions and capability detection.
- [agent/intents.py](../backend/src/echo_backend/agent/intents.py) — Parsers for standalone bilingual timers, selected text, dictated notes and checks.
- [agent/obligations.py](../backend/src/echo_backend/agent/obligations.py) — Recognizes bounded compound clauses and validates the tool for each step.
- [agent/memory.py](../backend/src/echo_backend/agent/memory.py) — Conversation checkpointer plus local searchable notes and save identities.
- [agent/paper_context.py](../backend/src/echo_backend/agent/paper_context.py) — Resolves paper ordinals and titles to previously displayed arXiv identifiers.
- [agent/references.py](../backend/src/echo_backend/agent/references.py) — Carries displayed resources and list revisions for later references.
- [agent/results.py](../backend/src/echo_backend/agent/results.py) — Public token filtering, outcome types and compact spoken summaries.

### Tool implementations

- [registry.py](../backend/src/echo_backend/tools/registry.py) — Builds typed entries, ranks tools, detects duplicate names and loads enabled MCP servers.
- [policy.py](../backend/src/echo_backend/tools/policy.py) — Computes invocation risk from names and arguments; applies sensitive and destructive checks.
- [workbench.py](../backend/src/echo_backend/tools/workbench.py) — Wires task-specific cards, projects, documents, files, meetings and reminders.
- [cards.py](../backend/src/echo_backend/tools/cards.py) — Stores visible review cards and invokes the selected action callback.
- [system_tools.py](../backend/src/echo_backend/tools/system_tools.py) — Measures CPU/GPU, memory and other host stats; handles clipboard, window title and timers.
- [desktop.py](../backend/src/echo_backend/tools/desktop.py) — Captures foreground context, selected text and screens; controls windows, maps and native launches.
- [windows_editor.py](../backend/src/echo_backend/tools/windows_editor.py) — Windows-specific native text range capture and checked replacement.
- [browser.py](../backend/src/echo_backend/tools/browser.py) — Validates browser targets and launches Chrome.
- [arxiv.py](../backend/src/echo_backend/tools/arxiv.py) — Paper lookup/search integration and fallback handling.
- [dev_tools.py](../backend/src/echo_backend/tools/dev_tools.py) — Developer-facing Git, sandboxed script and paper-search tool entry points.
- [projects.py](../backend/src/echo_backend/tools/projects.py) — Registered project operations including checks, diffs, commits, jobs and PR drafts.
- [jobs.py](../backend/src/echo_backend/tools/jobs.py) — Subprocess supervision, project locks, cancellation, output capture and verification fingerprints.
- [file_tasks.py](../backend/src/echo_backend/tools/file_tasks.py) — Searches files and presents organization, recovery and undo choices.
- [move_ledger.py](../backend/src/echo_backend/tools/move_ledger.py) — SQLite proposals, file identity, reconciliation and inverse operations.
- [move_workflow.py](../backend/src/echo_backend/tools/move_workflow.py) — Checkpointed review/apply graph for one file-move batch.
- [reminders.py](../backend/src/echo_backend/tools/reminders.py) — Persists reminders and schedules due notifications.
- [meetings.py](../backend/src/echo_backend/tools/meetings.py) — Prepares context for the next timed calendar meeting.
- [calendar_tools.py](../backend/src/echo_backend/tools/calendar_tools.py) — Calendar tool operations and local ICS/CalDAV write handling.
- [weather.py](../backend/src/echo_backend/tools/weather.py) — Resolves places and time ranges, queries providers and formats weather with wind.
- [web_lookup.py](../backend/src/echo_backend/tools/web_lookup.py) — Retrieves web search evidence and exposes source-backed results.
- [groceries.py](../backend/src/echo_backend/tools/groceries.py) — Validates shopping requests, ranks comparable items and assembles local offers.
- [grocery_flyers.py](../backend/src/echo_backend/tools/grocery_flyers.py) — Looks up branch and flyer data for supported grocery providers.

### HUD and native shell

- [index.html](../frontend/index.html) — Accessible HUD elements, workspace forms, settings, approvals and guest picker.
- [src/main.ts](../frontend/src/main.ts) — Binds DOM controls, native events, WebSocket updates and rendering.
- [src/ws_client.ts](../frontend/src/ws_client.ts) — Wire types, runtime event checks, connection negotiation and reconnect.
- [src/activity_ticker.ts](../frontend/src/activity_ticker.ts) — Maps recent execution and state changes into compact, timed activity badges.
- [src/visualizer.ts](../frontend/src/visualizer.ts) — Draws the responsive spectrum on Canvas.
- [src/styles.css](../frontend/src/styles.css) — HUD layout, controls, visual states and animation rules.
- [src/workspace.ts](../frontend/src/workspace.ts) — Client reconciliation for task snapshots, card revisions and unsent edits.
- [src/bookmarks.ts](../frontend/src/bookmarks.ts) — Captures bookmark form input and handles resume/edit/delete acknowledgements.
- [src/task_work.ts](../frontend/src/task_work.ts) — Serializes document and routine controls into typed backend requests.
- [tests/ws_client.test.mjs](../frontend/tests/ws_client.test.mjs) — Protocol negotiation, validation and older-client compatibility cases.
- [tests/workspace.test.mjs](../frontend/tests/workspace.test.mjs) — Reconnect, revision conflicts and draft preservation.
- [package.json](../frontend/package.json) — Frontend scripts and dependencies.
- [package-lock.json](../frontend/package-lock.json) — Pinned frontend npm dependency tree.
- [tsconfig.json](../frontend/tsconfig.json) — TypeScript compiler checks.
- [vite.config.ts](../frontend/vite.config.ts) — Frontend bundler and development server settings.
- [src-tauri/src/main.rs](../frontend/src-tauri/src/main.rs) — Native window placement, tray controls and desktop event bridge.
- [src-tauri/src/managed.rs](../frontend/src-tauri/src/managed.rs) — Starts and manages the packaged local backend.
- [src-tauri/Cargo.toml](../frontend/src-tauri/Cargo.toml) — Rust crate dependencies, build options and features.
- [src-tauri/Cargo.lock](../frontend/src-tauri/Cargo.lock) — Exact Rust dependency resolution.
- [src-tauri/build.rs](../frontend/src-tauri/build.rs) — Tauri build-time setup.
- [src-tauri/tauri.conf.json](../frontend/src-tauri/tauri.conf.json) — Desktop application and window configuration.
- [src-tauri/tauri.desktop.conf.json](../frontend/src-tauri/tauri.desktop.conf.json) — Installer-specific resource and bundle overrides.
- [src-tauri/capabilities/hud.json](../frontend/src-tauri/capabilities/hud.json) — Native permissions granted to the HUD.
- [src-tauri/Info.plist](../frontend/src-tauri/Info.plist) — macOS application metadata and permission declarations.
- [src-tauri/icons/icon.png](../frontend/src-tauri/icons/icon.png) — Desktop icon artwork.
- [src-tauri/icons/icon.ico](../frontend/src-tauri/icons/icon.ico) — Windows icon resource.

### Setup and verification

- [install.ps1](../scripts/install.ps1) — Windows terminal installation entry point.
- [install.sh](../scripts/install.sh) — macOS/Linux terminal installation entry point.
- [setup.py](../scripts/setup.py) — Shared provisioning logic and HUD launcher.
- [stage_desktop.py](../scripts/stage_desktop.py) — Assembles private portable Python backend and writes its runtime identity.
- [check_desktop.py](../scripts/check_desktop.py) — Extracts a staged runtime and exercises it from a new location.
- [google_calendar.gs](../scripts/google_calendar.gs) — Optional legacy Google Apps Script calendar bridge.

### Evaluation laboratory

- [dataset.py](../backend/tests/evaluation/dataset.py) — Loads frozen datasets and manages explicitly authorized hosted dataset synchronization.
- [datasets/echohud_agent_v1.jsonl](../backend/tests/evaluation/datasets/echohud_agent_v1.jsonl) — Frozen bilingual and diagnostic foundation cases.
- [datasets/release_sequences_v1.jsonl](../backend/tests/evaluation/datasets/release_sequences_v1.jsonl) — One hundred English, French and mixed-language release sequences.
- [datasets/reserved.jsonl](../backend/tests/evaluation/datasets/reserved.jsonl) — Separate held-out cases.
- [target.py](../backend/tests/evaluation/target.py) — Constructs one isolated episode, records calls, approvals, outputs and state.
- [fixtures.py](../backend/tests/evaluation/fixtures.py) — Synthetic studio and controlled tool effects.
- [scripted.py](../backend/tests/evaluation/scripted.py) — Repeatable model behavior for deterministic graph tests.
- [schemas.py](../backend/tests/evaluation/schemas.py) — Evaluation record and data contracts.
- [evaluators.py](../backend/tests/evaluation/evaluators.py) — Objective checks for answer support, selected tools, authorization, effects and completion.
- [run.py](../backend/tests/evaluation/run.py) — CLI entry point, run provenance, mode selection, local reports and hosted experiments.
- [offline_voice.py](../backend/tests/evaluation/offline_voice.py) — Real cached STT, local inference and TTS with off-machine Python connections guarded.
- [playback_corpus.py](../backend/tests/evaluation/playback_corpus.py) — Controlled bilingual commands and echo through the real voice stack.
- [audio_timing.py](../backend/tests/evaluation/audio_timing.py) — Measures defined audio timing boundaries.
- [workspace_walkthrough.py](../backend/tests/evaluation/workspace_walkthrough.py) — Starts isolated backend, temporary documents and native viewer for a walkthrough.
- [workspace_walkthrough.mjs](../backend/tests/evaluation/workspace_walkthrough.mjs) — Drives the built frontend through task, document and routine scenarios.

### Regression tests

- [test_agent_tools.py](../backend/tests/test_agent_tools.py) — Graph tool calling, scripted model behavior, telemetry and confirmation.
- [test_action_ledger.py](../backend/tests/test_action_ledger.py) — Interruption points, migration, duplicate delivery and selective inverse.
- [test_arxiv.py](../backend/tests/test_arxiv.py) — Paper search and lookup behavior.
- [test_audio_fft.py](../backend/tests/test_audio_fft.py) — Audio spectrum analysis.
- [test_browser_weather.py](../backend/tests/test_browser_weather.py) — Chrome and forecast handling including provider failures.
- [test_calendar_browser.py](../backend/tests/test_calendar_browser.py) — Browser-based calendar integration and provider cases.
- [test_calendar_sync.py](../backend/tests/test_calendar_sync.py) — Calendar writes, reconciliation and linked destinations.
- [test_desktop_runtime.py](../backend/tests/test_desktop_runtime.py) — Packaged runtime initialization and model setup.
- [test_documents.py](../backend/tests/test_documents.py) — File evidence, draft constraints, routines, packs, watches and task isolation.
- [test_eval_evaluators.py](../backend/tests/test_eval_evaluators.py) — Positive and negative evaluator examples.
- [test_eval_isolation.py](../backend/tests/test_eval_isolation.py) — Isolation between synthetic fixtures and real user resources.
- [test_eval_routing_regressions.py](../backend/tests/test_eval_routing_regressions.py) — Concrete failures identified during agent evaluations.
- [test_foreground.py](../backend/tests/test_foreground.py) — Generation invalidation and pending effects.
- [test_groceries.py](../backend/tests/test_groceries.py) — Location, package comparison, sources and grocery results.
- [test_job_recovery.py](../backend/tests/test_job_recovery.py) — Process containment, restart identities and check freshness.
- [test_protocol.py](../backend/tests/test_protocol.py) — Wire message validation.
- [test_references.py](../backend/tests/test_references.py) — Displayed-list identities and stale or ambiguous references.
- [test_speech.py](../backend/tests/test_speech.py) — Recognition options, vocabulary, synthesis and playback.
- [test_task_bookmarks.py](../backend/tests/test_task_bookmarks.py) — Bookmark isolation, changes and resumption.
- [test_wake_timing.py](../backend/tests/test_wake_timing.py) — Wake window and voice activity timing.
- [test_websocket.py](../backend/tests/test_websocket.py) — Interactive confirmation, clarification, controls and transcript preservation.
- [test_workbench.py](../backend/tests/test_workbench.py) — Tool adapters, project and desktop behavior.
- [test_workspace_store.py](../backend/tests/test_workspace_store.py) — Persistence, revisions and restored workspace state.

Python __init__.py files mark package boundaries in the backend and test trees. Each docs/evaluations experiment directory holds recorded evidence from a particular run. The other PDFs in output/pdf are user-facing guides or earlier editions. node_modules, .venv, .tools, build targets and analysis caches contain installed or generated material. None is the authoritative implementation of an EchoHUD feature.
