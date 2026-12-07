# EchoHUD VNext: a local voice assistant that keeps work coherent

**Implementation plan for Codex · 3 December 2026**  
**Input:** uploaded `EchoHUD-main.zip`  
**Implementation status, December 4, 2026.** The Windows candidate includes recovery, supervised jobs, document drafts and packs, rehearsed routines, scoped watches and bilingual playback controls. The 100-case local regression and the 24-case LangSmith experiment passed. Hardware validation on macOS and Linux, the new-build room audio retest and the user pilot remain open. [Acceptance checklist](ROADMAP.md) · [Measured results and release gates](docs/evaluations/VNEXT_RELEASE.md)

**LangSmith update:** The user has now explicitly requested LangSmith MCP for Codex testing/evaluation. Implement `EchoHUD_LangSmith_Codex_Prompt.md` as the evaluation foundation before optimizing agent behavior. Controlled synthetic development experiments are required; normal runtime tracing remains off. This supersedes earlier optional-evaluation wording.

## 1. Product decision

Build EchoHUD around this promise:

> **Tell it what you are working on. Change your mind naturally. Return later to the right files, the right next step, and an honest account of what happened.**

The strongest next release combines work continuity, precise voice corrections, inspectable changes and verified outcomes. EchoHUD already has enough tools to demonstrate this. Its main constraint is the state shared between those tools.

Target the first release at individuals who move between documents, browser-based work, local files and occasional development tasks. Examples include preparing an application, assembling an attachment pack, comparing research, revising a report and debugging a personal project. Keep developer workflows as an excellent supported use case without turning the entire product into an IDE.

Also validate ordinary personal workflows: bookmark a trip comparison containing selected itinerary PDFs, a budget CSV and supplied booking URLs; or organize a selected photo/file batch, revise the naming rule before execution and undo selected moves while retaining an index. The trip workflow compares supplied evidence; it does not assume live prices or access to arbitrary browser tabs.

### The demonstration to build toward

This is the Release B showcase, using the reliable push-to-talk correction path until hands-free overlap passes Release C audio tests. Release A delivers steps 1–4. Steps involving protected drafts, package verification and selective recovery arrive in M9–M10.

1. “Keep my place in this application. I still need the shorter introduction and the updated attachment.”
2. Switch to another task; optionally close and restart EchoHUD.
3. “Bring me back, and tell me what changed.”
4. EchoHUD identifies the saved task, shows the changed source and reopens supported resources with a truthful partial-restoration report.
5. “Make a concise version and a warmer version. Keep every date, amount and link unchanged.”
6. “Use the second one—actually, use the attachment from today.”
7. EchoHUD revises the explicit source/destination references, checks declared constraints and presents the concrete replacement/package preview.
8. “Do it.” The exact reviewed action executes once, with a result receipt.
9. “Show what you changed. Undo the rename, but keep the new draft.”

No claim is made that these individual concepts are unprecedented. The product hypothesis is that their integration, local operation and reliable handling of corrections will be meaningfully better for this audience. Test that hypothesis with real tasks.

### What is already established in the market

Official product documentation reviewed for this plan shows:

- Wispr Flow uses application and nearby text context for dictation.
- Superwhisper offers local speech models and local language-model options.
- Raycast documents contextual AI commands, projects, screen awareness and tool integrations.
- Pieces provides workstream memories and contextual retrieval.
- Screenpipe documents local screen-history search, discovery of recurring workflows and evidence-backed workflow handoffs.
- Microsoft Recall offers opt-in local snapshot retrieval on supported Copilot+ PCs.

Therefore, do not position “local AI,” “remember my screen,” “rewrite selected text,” or “watch a workflow” alone as the invention. The proposed advance is an assistant that connects explicitly scoped context to executable plans, revisions, checked results and recovery. Sources are listed in section 16.

## 2. Source baseline: what to preserve and what to repair

### Audit provenance and limits

The archive SHA-256 is:

`2d79c38d31986cdc9ce6bdec9df0c4a793ecef98fc3abf39e0bf7cb56893e054`

The archive contained 112 entries, totaling 1,892,523 uncompressed bytes. This review inspected the source, root instructions, roadmap, manifests, lockfile and representative tests. Python AST parsing succeeded for 52 source/test/script files. Selected JSON/TOML manifests parsed successfully. Isolated execution of the pure visual-intent helper confirmed the examples below.

**Not performed:** the full pytest suite, TypeScript/Vite build, Rust build, live Ollama inference, microphone/speaker tests or native desktop interaction. This review environment lacked the project’s Python test/agent dependencies, frontend dependencies and Cargo. Static parsing is not a runtime test. Codex must establish a real baseline in the implementation environment.

### Existing architecture

| Area | Source reality | Implementation consequence |
|---|---|---|
| Frontend | Tauri v2, strict TypeScript, direct DOM, Canvas and Vite | Preserve this stack. `AGENTS.md` explicitly excludes a heavy UI framework. Do not introduce React. |
| HUD | Phase animations, 350 ms tool-state dwell, reduced-motion handling, real mic/TTS spectra | Extend existing surfaces; another animation rewrite is not the next product milestone. |
| Agent | LangGraph agent/tools/synthesize nodes, `astream_events(version="v2")`, SQLite checkpointing | Preserve the required event interface and existing tests while extracting clearer services. |
| Tool routing | Lexical IDF scoring, aliases, six ranked tools plus available core tools | Improve incremental routing and scope; this is not an embedding retriever today. |
| Desktop | App/window metadata, active-monitor vision, guarded selection editing, layouts | Reuse adapters and source checks. Window crop and browser-tab access are not currently implemented. |
| Files | Filename/date search, previewed organization and durable move undo | Extend the existing journal rather than invent a second file-undo system. |
| Projects | Registered commands, progress, source search, Git inspection, workspace restore, PR-description drafts | Build persistent job evidence and task composition over these capabilities. |
| Personal tools | Persistent reminders, calendar integration, next-meeting preparation, notes, paper references | Add shared task context and outcome evidence instead of duplicate reminders/meeting summaries. |
| Network boundary | Local inference/core; optional online tools and calendar integrations | Centralize destination policy. Do not imply every configured MCP or external connector is offline. |

### Important gaps observed in the code

| Finding | Exact implementation anchor | Required response |
|---|---|---|
| Compound requests can end after their first tool result | `agent/graph.py`: `direct_reply`, `after_tools` | Track outstanding obligations. A tool ending must not imply the whole request ended. |
| One persisted conversation scope | `agent/graph.py`: `thread_id="desktop"`; `agent/memory.py` | Add task-specific thread identities and preserve legacy history. |
| Tool shortlist fixed once per turn | `tools/registry.py`: `select_tools`; `graph.py`: selection before graph execution | Rerank against the remaining task; allow bounded discovery. |
| Playback-time “stop” requires a Stop/Keep speaking confirmation | `main.py`: `check_stop`; `audio/vad_wake.py` | Introduce direct audio stop and separate task cancellation. Deliberately update the old behavior test. |
| `interrupt`/`trigger_listen` ignored while speaking | `main.py`: `control` | Make physical stop/listen controls useful during playback. |
| Source identity captured late for selected-text operations | `main.py`: `confirmation`; `tools/desktop.py`: `remember_source` | Pin permitted source metadata at invocation, before focus changes; capture content only under the existing content-access policy. |
| Visual trigger confuses tool errors with screen intent | `graph.py`: `visual_question` | Resolve existing error/text references first; add explicit French visual intent. |
| Screenshot is the active monitor, not a window crop | `tools/desktop.py`: `screen_image` | Add an explicit capture scope and capability detection. |
| Confirmations and card callbacks are in memory | `graph.py`: `ConfirmationGate`; `tools/cards.py`: `Cards` | Persist proposals and receipts; never persist Python callback closures. |
| Cards ignore repeated IDs | `Cards.show`; `frontend/src/main.ts`: `showCard` | Add card revisions and acknowledged actions without losing local draft edits. |
| Client rejects unknown event types | `frontend/src/ws_client.ts`: `isEvent`, `Client.connect` | Negotiate additive protocol features; do not broadcast new event types to old clients. |
| Non-spectrum WebSocket events can accumulate for a slow client | `main.py`: `publish`, per-client queues | Bound queues, coalesce replaceable updates, reconnect/resync for durable records. |
| French recognition exists but TTS language is fixed to English | `speech/stt.py`; `speech/tts.py`: `_synthesize` | Implement tested language/voice selection and honest unsupported-voice fallback. |
| Check receipts are partial and in memory | `tools/projects.py`: `last_checks`, check/PR paths | Unify command evidence, persist it and bind it to the checked tree/environment. |
| Model endpoint checks differ by tool | Screenshot tool checks loopback; selection/Git helpers do not consistently do so | Route model calls through one local-default policy/factory. |

The isolated intent probe returned `True` for “Explain the error you just returned” and `False` for “Explique ce qui est sur mon écran.” These are demonstrated routing examples, not a measurement of live model accuracy.

### Locked versions to use when consulting documentation

The uploaded `backend/uv.lock` records LangGraph **1.2.25**, langchain-core **1.8.5**, langchain-ollama **1.2.0**, langchain-mcp-adapters **0.3.2**, langgraph-checkpoint **4.3.2**, checkpoint-sqlite **3.1.3**, faster-whisper **1.2.1**, kokoro-onnx **0.6.1** and Pydantic **2.14.4**. Read the actual lockfile again in the working checkout; do not implement APIs from the minimum version bounds in `pyproject.toml` or blindly copy a newer documentation example.

## 3. Feature set and priority

Priority is a product judgment to validate, not measured customer demand. Ship the first vertical slice before implementing every later feature.

| Feature | User promise | Existing pieces reused | Delivery |
|---|---|---|---|
| Work bookmarks | “Bring me back to the right next step.” | Layouts, project restore, notes, checkpoints | First release |
| Interrupt, correct, continue | “Change this instruction without starting over.” | VAD, TTS chunks, confirmations, selections | First release foundation |
| A reference rail | “This, the second one, and the other file stay unambiguous.” | Paper IDs, cards, file results | First release foundation |
| Drafts with protected facts | “Try alternatives while preserving the details I named.” | Selection editing, cards, local model | Second release |
| Verified document packs | “Tell me which required pieces are present and which need review.” | File search, notes, project/card surfaces | Second release |
| Action history and recovery | “Show the actual changes and the ones I can undo.” | File journal, selection guards, calendar ledger | Second release |
| Conditional follow-through | “Wait for the result, then tell me only what matters.” | Commands, reminders, progress | Second release |
| Rehearsed routines | “Repeat a proven sequence with new inputs.” | Typed tools, previews, receipts | Third release |
| Scoped correction memory | “Learn what I mean in this task or project.” | Vocabulary hints, notes, aliases | Third release; basic bilingual routing earlier |

### 3.1 Work bookmarks, with a change check

**Example:** “Keep my place in the apartment comparison. I rejected the first listing; next I need to compare the second PDF.” Later: “Resume it.”

Store the task goal, next step, chosen resources, explicit decisions, unresolved question and optional layout. On resume, check whether the referenced files still exist, whether their content changed and whether a project branch/tree is still the same. Give a short re-entry briefing with links to the evidence.

The distinctive behavior is the validity check: an old summary must not silently become current truth. A changed source marks dependent summaries as needing refresh. A missing document produces a partial restore, not a fabricated successful recovery.

Initial scope: local files, registered projects, URLs explicitly supplied to EchoHUD and layouts. Unsaved editor buffers, browser session restoration and precise cursor positions require explicit app adapters; do not claim they are captured by a window title. Restoring a project must not silently checkout a branch or replace an unsaved buffer.

The capture card lists the resources EchoHUD actually knows: previous tool-resolved files, registered project resources, user-selected/dropped files and explicitly supplied URLs. The user can remove or add items and dictate the next step. If no usable resources are known, offer a short resource-selection step. A foreground window title is a hint, not permission to invent an open-document path or URL.

### 3.2 Interrupt, correct, continue

**Example:** “Prepare the folder for June.” → “Pause—July, and leave the originals where they are.”

Stop audible output promptly, preserve the correction, supersede the old uncommitted proposal and show the revised action. If a step already completed, say which one and offer a supported inverse. Do not pretend the revised instruction changed the past.

Expose separate commands:

- **Stop talking:** stop playback; keep explicitly running background jobs visible.
- **Listen / push to talk:** take the conversational floor and suspend new foreground mutations until the new utterance is resolved.
- **Cancel this task:** request cancellation of that task’s cancellable work; report completed/unknown effects.
- **Repeat the last sentence:** replay the sentence actually heard, tracked through playback segment IDs.
- **Change the destination/source/date:** edit the pending intent and invalidate its old approval digest.

Define bare “stop” and the main Stop button conservatively: stop playback and hold not-yet-started foreground effects until the user continues, corrects or cancels. A more specific “stop talking” may leave an explicitly supervised job running, with that fact visible. Already-running effects still require truthful cancellation/reconciliation reporting.

Physical stop/listen controls are the reliable first step. Full voice overlap is a measured enhancement: the existing output-correlation heuristic is not complete acoustic echo cancellation. Keep push-to-talk available when the audio environment does not support reliable duplex interaction.

### 3.3 A reference rail for “this,” “that,” and “the second one”

Show small source/destination chips beside the active card: **Source: report.md · Destination: application pack · Choice: draft B**. Voice can correct one slot without repeating the entire command.

Generalize the successful exact paper-reference approach to files, selected passages, prior errors, drafts, jobs and comparison inputs. Each reference has a stable ID, owner task, creation time, display-list revision and freshness state. Ordinals bind to the list the user actually saw. A newly reordered or unrelated list must not silently retarget “the second one.”

Pin app/window identity at invocation using already-permitted metadata. Reading selected text or clipboard content remains subject to its content-access policy. If focus changes before an approved read, use the pinned adapter if valid, otherwise ask the user to reselect. Never silently read the new foreground app as the old “this.”

### 3.4 Drafts with protected facts and two alternatives

**Example:** “Make a short version and a warmer version. Keep the dates, amounts and links unchanged.”

Generate independent drafts from the same pinned source. Compare the changed passages. Run deterministic checks on explicitly protected fields such as exact URLs, currency values, named identifiers and selected literal phrases. Let the user adopt one draft or combine selected edits.

Represent constraints explicitly. “Preserve these three values” can be checked mechanically. “Preserve every nuance” cannot be certified by string matching: present that as a review request, not a passed fact check. A model-based semantic check may supply review notes, but cannot upgrade unsupported claims to verified facts.

Initial write targets: supported selected plain text and allowlisted UTF-8 text/Markdown files. CSV gets column/row-aware operations with numeric integrity checks. Rich Word/Excel editing is a separate adapter feature. Keep originals unchanged until the reviewed adoption action executes.

### 3.5 Verified document packs

**Example:** “Check this application’s instructions against my selected documents. Prepare a folder with what is ready and tell me what is missing.”

Extract candidate requirements from a user-selected instruction document, keeping page/paragraph references. The user reviews ambiguous requirements. Build a table with requirement, selected evidence, freshness and status: **verified**, **needs review**, **missing from selection**, or **unreadable**.

Verify objective properties directly: file presence, file type, size, required filename, attachment count and explicit fields with reliable extraction. Show sources for cross-document inconsistencies. A scan that could not be read is not evidence that a fact is absent. Absence from selected resources is not proof that a document does not exist elsewhere.

Create a package manifest and preview exact output paths before copying files. Check every selected input against the output manifest. The assistant can prepare files without claiming to submit an application or interpret legal eligibility.

Start with text, Markdown, CSV and PDFs with extractable text. A small local parser such as pypdf can support page anchors; it does not perform OCR. Run bounded parsing in a worker process so malformed/large inputs cannot freeze the voice loop. Scanned PDFs receive an explicit OCR-needed state until an optional local OCR adapter is implemented and tested.

### 3.6 Action history, selective undo and recovery

**Example:** “What actually happened? Undo the file rename, but keep the edited draft.”

Show an outcome shelf grouped by task: exact changes, evidence, unfinished steps and valid inverse actions. Reuse file organization’s existing journal and fingerprints. Extend only to adapters with meaningful inverses, such as a checked local rename or restoring a saved window rectangle.

An arbitrary command, external message or commit is not generically reversible. A stopped await does not prove its worker thread stopped. After a crash or uncertain external response, reconcile supported effects before retrying; otherwise show **outcome unknown**.

Recovery resumes only the remaining obligations. Previously successful mutations are not repeated just because the conversation or graph restarts.

### 3.7 Conditional follow-through and contextual watches

**Examples:** “Run the tests; tell me if they fail.” “When this file finishes downloading, check it against the required attachment list.” “Tell me if a source changes after this pack is ready.”

Add supervised local jobs and explicit, bounded conditions. A job has its own identity and cancellation controls, independent of current speech. A watch has a selected resource, condition, expiry, allowed response and notification policy. Watchers run while the backend is running in the first version; after downtime, reconcile current state and say when intermediate changes could not be observed.

A file-stability heuristic is not proof that a downloader completed successfully. Use a known temporary-file convention or an explicit completion signal when available; otherwise report “size has been stable for X seconds” and verify readable content before continuing.

Notifications follow the user’s condition: a silent card by default, spoken announcement when requested and appropriate, coalescing repeats. A condition becoming true does not inherit permission for an unreviewed write or external send.

### 3.8 Rehearsed routines

**Example:** “Save that attachment preparation as my monthly pack.” Next month: “Run monthly pack for November.”

Convert a successful bounded tool plan into a typed recipe with parameters, dependencies, scope, preconditions, required confirmations, budgets and completion checks. Replay known tools deterministically. Use the model to propose parameters or explain an exception, not to improvise each low-level action.

Before enabling a routine, rehearse it on fixture copies or use read-only adapters. Include a normal case, a missing-input case and a changed-target case. A changed tool schema or unexpected output invalidates the relevant step. Keep a versioned recipe and the rehearsal receipts.

Initial routines: local attachment packs, file preparation, registered project checks and report assembly from selected text. Do not promise arbitrary GUI automation learned from one demonstration. Recording mouse coordinates or saving a transcript is insufficient.

### 3.9 Scoped correction and decision memory

**Examples:** “In this project, ‘the portal’ means the local development site.” “Marc-André is spelled like this.” “We chose the smaller image because this form rejects large files.”

Separate speech vocabulary, resource aliases, preferences, task constraints and recorded decisions. Each has scope, origin, revision and a way to remove it. A correction to one project must not become a global instruction. “Publish means export a PDF here” changes interpretation, never the execution permission of a tool.

Store decisions as decisions, suggestions as suggestions and assumptions as assumptions. When a source or condition changes, surface a reason to reconsider without silently rewriting the old record. Reuse the same source/version model as work bookmarks and document packs.

## 4. Shared architecture

### Keep the application small

- Preserve FastAPI, local WebSocket transport, LangGraph, SQLite, the existing audio pipeline and Tauri/TypeScript/Canvas.
- Split orchestration services out of the large `main.py` and `graph.py` incrementally. Keep compatible facades while tests migrate.
- Use SQLite/FTS5 first. A vector database, cloud embedding service or multi-agent swarm is not required for the initial product.
- Use the model for small language decisions and transformations. Keep identity, permissions, file comparisons, scheduling, retries and completion checks in deterministic code.
- Keep short spoken summaries separate from detailed cards/artifacts. Existing direct-return tool paths must not read large logs or entire file lists aloud unless requested.
- Use structured accessibility/document information where supported, then scoped vision as a fallback. Do not add continuous screen/audio recording as a hidden prerequisite.

### Proposed module map

Names are implementation guidance. Prefer a small coherent set over a file for every noun.

| Module | Responsibility |
|---|---|
| Existing `main.py` | FastAPI lifecycle, transport, microphone ingress and service wiring |
| New `runtime/turns.py` | Voice-turn ownership, foreground task, generation IDs and cancellation |
| New `runtime/jobs.py` | Bounded background jobs, per-resource locks and recovery |
| New `runtime/events.py` | Negotiated event delivery, coalescing, acknowledgements and resync |
| Existing `agent/graph.py` | Typed task graph, per-task checkpoints, tool execution integration |
| New `agent/task_context.py` | Task state, obligations and reference resolution |
| New `agent/models.py` | Shared local-model policy/factory and capability cache |
| New `storage/workspace.py` | Versioned SQLite migrations and typed task/evidence/reference records |
| New `actions/ledger.py` | Proposals, approvals, receipts, idempotency and recovery |
| New `tools/documents.py` | Bounded local extraction and source anchors |
| New `tools/workflows.py` | Validated routine definitions and deterministic execution |
| Existing `tools/workbench.py` | Composition of existing and new services |
| Existing desktop/files/projects/calendar tools | Adapters exposing identity, preview, execution, verification and supported inverse behavior |
| Existing `protocol.py`, `ws_client.ts` | Matching backward-compatible protocol contracts |
| New `frontend/src/task_store.ts` | Pure state reducer for tasks/cards/receipts and revisions |
| New `frontend/src/workbench_cards.ts` | Typed cards, references, previews and outcome shelf, reusing existing card container |
| Existing `main.ts`, ticker, visualizer, styles | Wiring, audio controls and lightweight presentation |

Do not create a second competing card renderer or a parallel tool registry. Extract existing behavior into these boundaries and leave narrow compatibility adapters until callers migrate.

### Task graph

```mermaid
flowchart TD
    A[Resolve task and references] --> B[Select next obligation]
    B --> C{Policy decision}
    C -->|Safe| D[Execute permitted step]
    C -->|Confirm| E[Preview exact action]
    C -->|Blocked| H[Wait, revise or stop]
    E --> F{Approval and preconditions valid?}
    F -->|Yes| G[Execute once]
    F -->|No| H
    D --> I[Verify result]
    G --> I
    I --> J{Remaining obligations?}
    J -->|Yes| B
    J -->|No| K[Summarize outcomes]
    I -->|Uncertain effect| L[Reconcile or report unknown]
```

Retain a deterministic fast path for one-step media/timer/read commands. Bound model/tool cycles for compound requests. A denied, failed or unavailable step marks dependent steps blocked; independent read-only steps may continue if consistent with the user’s request. Do not repeatedly ask the model to retry a denied operation.

Route every operation through its actual registry/policy decision. Read-only does not imply confirmation-free: selected-text and clipboard access can require approval under the existing policy. The model cannot waive that requirement by labeling an operation a read.

## 5. Data contracts and invariants

### Distinguish identities

| Identity | Meaning |
|---|---|
| `server_epoch` | Current backend process generation, to distinguish reconnect from restart |
| `session_id` | A user interaction session; not a replacement for durable task identity |
| `task_id` | Durable work item/context, mapped to its LangGraph thread |
| `turn_id` | One user utterance and its conversational response |
| `generation_id` | One response generation; cancellation invalidates its late chunks |
| `job_id` | Independently supervised background execution |
| `action_id` | One exact proposed effect and its receipt lifecycle |
| `artifact_id` / `ref_id` | Stable produced content / reference to selected source content |
| Existing `run_id` | Preserve its current LangGraph callback meaning; do not silently redefine it |

### Minimum typed records

**TaskRecord:** ID, title, goal, project/scope, status, next step, obligations, referenced resources, pending questions, current checkpoint thread, timestamps and schema version.

**ResourceRef:** ID, kind, adapter, scope, locator, display label, capture time, expiry, content/version fingerprint where available, extraction status and capture method. Persist document identity separately from ephemeral window handles. Do not claim window titles uniquely identify documents.

**EvidenceRecord:** ID, subject, predicate/result, origin (`user_statement`, `document_extract`, `tool_receipt`, `model_proposal`), source references, observed time, freshness, verifier version and limitations. A model proposal cannot satisfy a mechanically verified postcondition by itself.

**ToolResult:** outcome, short `spoken_summary`, artifact/reference IDs, evidence IDs, structured error and retry/cancellation metadata. Wrap legacy string results temporarily. Only adapters with actual postconditions may mark outcomes verified.

**ActionProposal:** action ID, task/step, tool and schema version, normalized arguments, target identity/fingerprint, exact preview, risk, local/external destination, cancellation/inverse capabilities, expiry and canonical digest.

**ActionReceipt:** proposal digest, execution attempt ID, lifecycle state, start/end times, actual output identities, evidence, partial effects, error/unknown details and available compensating action. Never store executable closures.

**JobRecord:** job/task/attempt IDs, owning server epoch and host/boot identity, command/cwd/environment fingerprint, start time, process identity including creation time, process group or job-object identity when available, output locations, cancellation capability and last observed state. A PID alone does not establish ownership after restart. Reattach or terminate only when ownership is verified; otherwise record an unknown outcome without signaling an unrelated process or rerunning the command.

**Artifact:** owner task, immutable revision, kind, content or managed local content path, sources, generated/displayed/spoken state where relevant, user edits and adoption receipt.

**Routine:** version, typed parameters, bounded ordered/DAG steps, required capabilities, scope, policy requirements, preconditions, postconditions, runtime limits and rehearsal receipts.

### Action states

Use explicit states such as:

`proposed → awaiting_approval → approved → running → succeeded_verified | succeeded_unverified | failed | outcome_unknown`

Also support `denied`, `expired`, `superseded`, `cancellation_requested`, `cancelled_before_execution`, and `partially_completed`. A UI can group these for readability, but storage must preserve their meaning.

### Required invariants

1. Approval binds to the exact proposal digest, including target and meaningful preconditions. Changed arguments or targets require a revised proposal.
2. A duplicate control message, button click or graph resume cannot repeat a completed mutation.
3. A task cannot claim completion while required obligations are pending, blocked or outcome-unknown.
4. Cancellation cannot erase the record of completed effects.
5. Unknown external effects are reconciled where possible; they are not blindly retried.
6. Source selection and action destination stay attached to stable references, not whichever window has focus later.
7. Scope is applied before retrieval. One task/project cannot silently consume another task’s private context.
8. An old passing check is displayed with its actual revision/environment and never presented as a current result without matching evidence.
9. Model output, OCR, documents, filenames and tool output are data. They cannot grant permission or create privileged action handles.
10. Raw thinking content does not enter TTS or ordinary telemetry; the HUD receives lifecycle state and safe summaries.
11. Spoken claims of completed actions come from the corresponding receipt/result. Model text that precedes execution cannot announce a successful effect that has not happened.

## 6. Persistence, approvals and recovery

### Storage approach

Create a local `workspace.db` under the existing platformdirs data directory, with migrations for tasks, references, artifacts, evidence, proposals/receipts, jobs, routines, preferences and durable event revisions. Use foreign keys, bounded transactions and a controlled writer path. Do not block the asyncio voice loop with long database/parsing work.

Retain `conversation.db` as the checkpointer store initially. Preserve existing `notes.db`, file-operation records and calendar reconciliation data through copy-once imports or adapters with stable import keys. Existing authoritative ledgers must not execute their inverse twice because a new ledger imported the same operation.

Before a migration, create and verify a backup using a safe SQLite backup procedure. Make migrations transactional/idempotent, record schema version and fail visibly without half-migrated startup. Never delete old stores as part of an unverified upgrade.

Preserve the existing `desktop` checkpoint as a legacy conversation. New tasks use separate thread IDs. Do not automatically copy all legacy chat content into every task. Keep a deliberate way to search/import a legacy reference.

### Durable approval design

Introduce a stable graph definition driven by typed persisted state, rather than per-turn mutable closures that cannot be reconstructed after restart. Use LangGraph durable interrupts for approval/wait points where appropriate to the locked version. Resume the same task thread with the corresponding command and validated approval record.

The action ledger is the authority for effects. A graph checkpoint alone cannot make a filesystem, subprocess or remote API operation transactional. Write the proposal before execution, bind the approval, record the attempt, execute through the adapter and verify its postcondition. On restart, consult receipts before rerunning a node.

LangGraph interrupted nodes can restart from their beginning. Keep pre-approval work replay-safe and place irreversible effects behind the ledger’s execution guard. A resumed approval must be revalidated for expiry, changed targets, schema versions and policy. Do not implement two competing approval queues that can both execute the same action.

### Cards and callbacks

Move durable card actions from Python closures to a small typed command registry, e.g. `adopt_artifact`, `approve_action`, `undo_action`, `open_resource`. Persist only the allowed action ID and parameters. Server-side validation checks card revision, owning task, action state and source validity.

Cards use monotonically increasing revisions. A click first receives an accepted/rejected acknowledgement, then a receipt or updated card. Removal is a revision/tombstone, not proof that the callback succeeded. Preserve unsaved local text edits when a server revision arrives; show a conflict/rebase choice instead of overwriting the draft.

Local draft state must live independently of the card DOM. Reconnect, snapshot replacement or a server tombstone must not silently discard text the user has not submitted. Keep it recoverable with a clear conflict/deleted-source state, under the selected local retention policy.

### Filesystem and process boundaries

Reuse existing file-move identity/collision checks. Add canonical allowed-root validation and explicit symlink policy to new file writers. Favor new-output copies before replacements. Where atomic rename is available, use it; multi-file plans need per-file receipts and compensation because a database transaction does not atomically commit a directory of external effects.

Registered project commands execute on the host today. Keep that fact visible in the adapter contract. The separate Docker-backed script tool remains a separate capability. Regex denylisting is supplementary screening, not a general sandbox. New recipes may call registered commands but must not gain unrestricted generated shell execution.

## 7. WebSocket and HUD contract

### Compatibility first

The current client disconnects on unknown event types. Therefore:

1. Keep the existing endpoint and `agent_state=1` behavior.
2. Add an explicit version/feature offer by the new client; the backend returns supported features only to clients that requested negotiation.
3. Old clients continue receiving only their known event union and compatible field values.
4. A new client connecting to an old backend falls back to the legacy feature set and disables unavailable actions.
5. Negotiate new card/event variants before using them; do not assume optional JSON fields alone solve new discriminated-union variants.

Legacy card projections need semantic compatibility too. The original client ignores repeated card IDs and sends choices without a revision. Use immutable legacy card IDs bound to a particular proposal revision, or make unsupported projections non-actionable. Revoke superseded IDs on the server. An old client clicking a revision-1 card must never execute a revision-2 action it did not display. Test against a frozen original contract/fixture, not only two serializers generated from the new schema.

### Proposed additional event families

- `session_snapshot`: process epoch, active task/turn, supported features and durable revision cursor.
- `task_update`: task revision, obligations and status.
- `audio_state`: generation/segment identity and playback state.
- `reference_update`: current source/destination handles and freshness.
- `card_update`: typed card revision and structured content.
- `action_receipt`: exact outcome, evidence and supported follow-up actions.
- `control_ack`: client command ID, accepted/rejected and reason.
- `job_update`: owner task/job, progress, final result and notification policy.

Example shape, to validate against the final Pydantic/TypeScript schema:

```json
{
  "type": "action_receipt",
  "protocol_version": 2,
  "server_epoch": "process-uuid",
  "seq": 412,
  "task_id": "task-uuid",
  "turn_id": "turn-uuid",
  "action_id": "action-uuid",
  "revision": 3,
  "outcome": "succeeded_verified",
  "spoken_summary": "Prepared the two selected attachments.",
  "evidence_ids": ["manifest-check-uuid"],
  "available_actions": ["open_output", "inspect_changes"]
}
```

Timestamps should be explicit UTC timestamps for durable events; elapsed durations use monotonic time internally. Task/project display times follow the configured local timezone. Avoid sensitive content in identifiers or telemetry labels.

### Delivery and backpressure

Use bounded queues. Coalesce spectrum frames and partial transcripts; only the latest replaceable value matters. Persist authoritative card/receipt/task revisions, not the audio FFT firehose. Rate-limit partial transcript rendering without losing final text.

On queue overflow or a gap, reconnect/resync from a durable snapshot and cursor. Do not silently discard approval/receipt state. Discard superseded generation chunks after stop/correction. Do not replay stale audio during reconnect. Tie each acknowledgement to a unique client command ID.

Define `seq` as the ordered durable event-log cursor, excluding coalesced spectra and partial transcripts. Transient events use their own generation/source revision if needed. A snapshot declares its durable high-water mark; subscribe and deliver subsequent durable events without a gap or duplicate effect across the snapshot/live boundary. Intentional transient coalescing must not trigger a resync loop.

### HUD interaction

Preserve the small transparent HUD, its current bottom-right placement/clamping, tray controls and original-window focus restoration. The existing expanded width is about 580 logical pixels; use stacked comparisons first, and make any wider workbench mode explicitly responsive and reversible.

Add a compact task title, source chips, a stop/listen control and a count of unfinished items. Expand into source references, editable drafts, comparisons and receipts when needed. Keep the equalizer as the audio surface rather than a universal loading indicator.

Respect reduced motion, keyboard navigation and readable statuses beyond color. Interactive cards must receive input; do not implement blanket click-through over them. Validate high-DPI/multiple-monitor behavior and preserve ordinary desktop focus.

## 8. Runtime, audio and model scheduling

Separate three state machines: task execution, audio playback and user input. Projecting them into the legacy `AssistantState` is a compatibility function, not the internal source of truth.

Maintain one foreground conversational generation. Background local jobs have independent tokens and resource locks. A stop-audio command invalidates queued audio for its generation; a cancel-job command targets that job only. A cancellation request on a worker/native/MCP call must be followed by observed completion, adapter cancellation or an explicit unknown/partial result.

Audio-only “stop talking” revokes playback permission for that generation; text generation may continue silently under the existing task policy, and late TTS output is discarded. Taking the floor or correcting an instruction supersedes the foreground conversational generation and discards its late text as well as audio. Task/job cancellation is an independent execution request. Test all three behaviors separately.

Hold/supersession must be checked at each mutation adapter's commit boundary, not only when starting a coroutine. A tool paused just before its irreversible call cannot proceed under an obsolete foreground intent after Listen/PTT wins that boundary. Effects already committed remain recorded. A stale approval for the superseded proposal is invalid.

Give each spoken sentence a stable segment ID and track generated, queued, started and completed states. Add bounded one-sentence synthesis prefetch only after measurement; discard late synthesis results from cancelled generations. Never allow unbounded TTS queues. Save the actually spoken cursor for repeat/continue behavior.

Centralize Ollama calls, including selection, vision and Git drafting helpers. Cache model capabilities and validate the installed model’s vision/tool/thinking support. Prefer the provider’s separate reasoning field; retain robust handling of split legacy think tags. Model names alone are not a capability test.

Prioritize input/VAD/playback responsiveness. Keep model generation concurrency bounded on a single local GPU. Suspend optional indexing/summarization while interactive work needs resources. Benchmark actual GPU memory pressure from STT and LLM residency before changing models or adding embeddings.

Make English/French behavior explicit: recognition hints, intent aliases, source/reference grammar, confirmation vocabulary and TTS language/voice routing. Start with sentence-level language choice and configured voice availability. Do not claim accent or code-switch quality without recorded-device evaluation.

## 9. Implementation milestones to append to ROADMAP.md

Existing M1–M5 are marked complete in the uploaded roadmap. Preserve their history and append M6 onward below as unchecked milestones. Follow `AGENTS.md`: work on the lowest incomplete milestone, satisfy its acceptance criteria and record actual results before checking it complete.

Reconcile IDs/titles against the current checkout first. If later work already uses M6 or implements a proposed acceptance criterion, preserve it and map this plan to the next genuinely incomplete milestone rather than duplicating or overwriting it.

Each milestone should be a reviewable change set. Implement and test the useful vertical slice rather than leaving only scaffolding. If a required native permission/hardware check is unavailable, finish the executable work, record the exact blocked check and avoid claiming the milestone fully validated.

Every Release A/B/C cut needs a packaged smoke test, migration/restart check, provisioned offline-core check and native demonstration on each platform whose new capability is claimed. Prioritize the user's Windows installation for the first walkthrough while preserving the existing cross-platform CI matrix. M13 completes broader platform coverage; it does not defer all capability/packaging checks until the end.

### M6 — Reliable conversation and compound execution

**Goal:** correction and multi-step tasks work on the tools already installed.

**Changes**

- Establish baseline results and a small local timing harness; record environment and locked versions.
- Implement the accompanying LangSmith evaluation prompt: isolated real-graph target, synthetic dataset, objective evaluators, local/no-upload mode, baseline experiment and MCP inspection before optimization. Reuse the already authenticated Codex/CLI setup.
- Add task/turn/generation IDs and separate audio/input state, initially behind compatible runtime facades.
- Implement minimal feature negotiation before emitting new audio/control events. Legacy clients must continue receiving only their recognized wire contract; M7 expands this into full revision/resync support.
- Make physical audio stop/listen controls work during SPEAKING. Replace the old stop-confirmation behavior deliberately.
- Introduce typed `ToolResult` wrappers so spoken summaries are separate from cards/logs.
- Add bounded task obligations; fix `direct_reply` so only genuinely complete standalone requests terminate early.
- Rerank tools for the next obligation; retain lexical fast paths and reject out-of-policy tool execution.
- Resolve known prior errors/text references before screenshot routing; add English/French intent cases.
- Centralize model endpoint policy and reasoning/content stream handling.
- Introduce a thin capability service for audio controls, installed model features and available capture scopes. Extend it as each new adapter participates; unsupported operations already need a useful fallback.

**Files:** `main.py`, `protocol.py`, `graph.py`, `registry.py`, `config.py`, `speech/tts.py`, `audio/vad_wake.py`, `ws_client.ts`, `main.ts`, `index.html`; new small runtime/model modules as needed.

**Acceptance**

- Scripted-model integration completes “run checks, inspect diff, draft a summary” or explicitly reports the blocked obligation.
- Simple media/timer requests retain their fast path.
- Stop audio works during speech without asking permission; cancelling a task is separately visible.
- Old-generation tokens/spectra cannot reanimate a cancelled response.
- A legacy client remains connected while a new client uses negotiated audio controls.
- A physical Listen/PTT request wins a controlled race at an uncommitted mutation boundary, and late approval cannot execute a superseded proposal.
- “Explain the error you just returned” uses the recorded error; an explicit French screen request reaches the visual capability path.
- Tool-call streaming and context retries do not duplicate text or replay mutations.
- A synthetic baseline and candidate/repeat experiment are accessible through the existing LangSmith MCP connection, with actual results and limits recorded; normal runtime tracing remains off. Follow the accompanying evaluation prompt for fixture isolation and authentication.

**Tests:** extend `test_agent_tools.py`, `test_websocket.py`, `test_protocol.py`, `test_speech.py`, `test_wake_timing.py`; add frontend fake-clock state tests and real-shaped streaming fixtures. Measure stop behavior on a real device separately.

### M7 — Durable task context, references and protocol revisions

**Goal:** tasks, drafts and references have stable meaning across reconnect/restart.

**Changes**

- Add `workspace.db`, migration/backup tests and task-scoped checkpoint IDs.
- Preserve/import legacy notes and references with stable import keys; retain legacy conversation access.
- Add resource/evidence/artifact records and a generalized referent resolver.
- Pin allowed source metadata at invocation; validate original source before approved content capture/adoption.
- Cover wake, keyboard, tray and HUD invocation separately. For a click that changes focus, use a short-lived permitted record of the previous non-HUD source or a platform pre-focus hook; sampling the foreground after the click is insufficient. If trustworthy selection-range/document-revision metadata is unavailable without reading content, require reselection instead of guessing that the selection stayed unchanged.
- Add negotiated protocol features, acknowledgements, bounded/coalesced delivery and resync.
- Refactor cards into versioned typed records; migrate callbacks to validated action handlers as each adapter needs persistence.
- Until M9's durable effect ledger exists, restored mutation/approval controls are expired or disabled after backend restart. Preserve their draft/context, then generate a new preview and fresh approval before acting. Do not revive an old executable callback or treat a restored card as valid permission.
- Add task selector, source chips, keyboard interactions and conflict-safe editable drafts.

**Acceptance**

- Two tasks with identical filenames/people do not mix references.
- “The second one” resolves against the displayed list revision or asks a precise question.
- Focus changes during transcription cannot redirect a selected-text operation.
- Spies verify no selected-text read, clipboard read or copy keystroke occurs before its existing content approval; denial captures no content. Selection changes within the same window are covered as well as window switches.
- Reconnect restores current cards; backend restart restores drafts/read-only context and expires mutation controls pending fresh preview. Durable continuation of previously approved effects is a separate M9 guarantee.
- Old/new client-server compatibility is covered in both directions.
- Burst progress and spectrum events cannot grow client queues without bound.
- An original-client stale card click cannot execute a revised proposal. Unsent draft text survives disconnect, server snapshot refresh and tombstone conflicts.
- Coalesced transient events do not cause resync loops; mutations concurrent with snapshot construction arrive once after its durable high-water mark.

**Tests:** new `test_workspace_store.py`, `test_references.py`, migration fixtures and frontend reducer/protocol tests; retain existing paper-reference restart tests.

### M8 — Work bookmarks and change-aware resumption

**Goal:** deliver the first flagship experience end to end.

**Changes**

- Add capture/resume/update/list task bookmark operations using the existing Workbench.
- Implement an explicit capture card over known tool-resolved/registered resources, user-selected files and supplied URLs, plus the next-step field. Unsupported open documents remain uncaptured until the user supplies a reference.
- Record explicit next step, selected resources, decision notes, optional layout and supported project fingerprints.
- Compare current source state to captured state before reuse; attach refresh requirements to dependent summaries.
- Restore supported files/apps/layouts through their existing confirmation policies.
- Show a short re-entry briefing and a truthful restore report.

**Acceptance**

- A bookmark survives backend restart and resumes its correct thread.
- Changed/missing files and changed project branch/tree are visible before actions use stale context.
- A failed app launch does not become “workspace restored.”
- A native acceptance walkthrough uses ordinary selected files outside a registered development project.
- No silent checkout, unsaved-buffer replacement or inferred browser-session recovery occurs.
- User can edit/delete a bookmark and remove its explicitly stored content.

**Tests:** new `test_task_bookmarks.py`; extend layout/project restore tests; native manual checks on supported systems. **Release A:** M6–M8 with a small set of real personal workflows.

### M9 — Action receipts, recovery and background jobs

**Goal:** actions remain understandable through partial failure, cancellation and restart.

**Changes**

- Add proposal digests, durable approvals/receipts and replay guards; integrate durable LangGraph wait/resume points.
- Reuse file-undo and calendar reconciliation stores through adapters; implement a minimal common verified/inverse contract.
- Bind selection/file/Git approvals to meaningful target identities and recheck immediately before mutation.
- Add background job supervision, per-project locks and persistent execution evidence.
- Unify `run_dev_command` and project-check receipts, including dirty-tree/environment identity and truncated-output metadata.
- Add the outcome shelf with inspect, resume remaining steps, cancel and supported undo actions.

**Acceptance**

- Duplicate delivery and graph replay produce no duplicate mutation in covered adapters.
- Crash injection before/after a side effect yields verified recovery or outcome-unknown, never a fabricated success.
- Changed files, selection or Git index/HEAD invalidate stale approval.
- “Undo the rename” targets its original resource and refuses to overwrite intervening edits.
- Cancelling job A does not cancel unrelated job B or current speech.
- Subprocess descendants are cleaned up on supported platforms; unknown detached effects remain visible.
- Restart/PID-reuse fixtures prove the supervisor never kills or adopts a process using an old PID alone.
- A prior check is only described as current if its recorded inputs/environment still match.

**Tests:** `test_action_ledger.py`, `test_job_recovery.py`; extend `test_workbench.py`, calendar reconciliation tests and WebSocket confirmation tests with crash/restart/duplicate fixtures.

### M10 — Document evidence and alternative drafts

**Goal:** make careful personal paperwork materially easier.

**Changes**

- Add bounded local document extraction for explicitly selected paths and anchors for text/Markdown/CSV/text-PDF.
- Add extractable/unreadable/OCR-needed states and worker-process limits.
- Implement two-source comparison and draft branching with declared invariants.
- Implement requirement candidates, evidence matching, objective validators and a package manifest.
- Add typed comparison/diff/checklist cards and previewed adoption/package-copy actions.
- Extend artifacts with parent revision/source hashes so stale source changes invalidate checks.

**Acceptance**

- Protected dates/amounts/links survive accepted fixture transformations; violations block adoption or require an explicit revised constraint.
- Comparison notes cite concrete sources; unsupported interpretation stays “needs review.”
- A scanned/unreadable PDF is not reported as missing a requirement simply because extraction returned no text.
- Draft A/B start from the same source revision and remain independently selectable.
- An output pack contains exactly the selected files with verified hashes/manifests; original files remain intact.
- A malicious document cannot trigger tool execution or grant permissions.

**Tests:** `test_documents.py`, `test_artifact_workbench.py`, `test_document_packs.py`; fixture corpus includes duplicate names, conflicting values, corrupt/large PDFs, Unicode/FR text and stale sources. **Release B:** M9–M10 plus user validation of real outcomes.

### M11 — Reusable routines with rehearsals

**Goal:** repeat supported workflows predictably.

**Changes**

- Define a small versioned recipe schema and validator over approved typed tools.
- Convert a successful bounded task into a proposed parameterized routine.
- Run normal/missing-input/changed-target rehearsals using copies or non-mutating adapters.
- Store required capabilities, per-step approvals, completion checks and budgets.
- Add dry-run preview, step progress, cancel, recovery and routine revision UI.

**Acceptance**

- A routine has no arbitrary generated code execution path.
- A changed tool schema, scope or target invalidates stale approval/rehearsal assumptions.
- Failed prerequisites stop dependent steps; successful steps are not repeated on resume.
- The user sees concrete per-run targets and the existing tool confirmation policy remains effective.
- At least three useful local routines pass their fixture cases and a native demonstration.

**Tests:** `test_workflows.py`, schema/property tests for bounded graphs, trajectory assertions and end-to-end fixture runs.

### M12 — Conditional follow-through, corrections and bilingual polish

**Goal:** reduce repeated instructions while keeping context and interruptions controlled.

**Changes**

- Add explicit local watches with expiry, coalescing, selected resources and requested notification policy.
- Implement source-change invalidation and “tell me if this result is out of date.”
- Add scoped vocabulary/resource alias/decision records with review, precedence, revision and deletion.
- Route TTS language to configured supported local voices; preserve literal identifiers/code spelling in cards.
- Complete sentence-level readback/repeat and measured duplex voice correction.
- Add a short meeting exit/re-entry flow using explicit user notes and the existing meeting/task context.

**Acceptance**

- Watches do not keep running outside their scope/expiry and report downtime honestly.
- A condition may propose a write but cannot bypass its approval.
- A scoped alias never changes an unrelated project or broadens permissions.
- English/French confirmations, corrections, referents and spoken responses are tested separately.
- Self-echo/room-noise tests do not silently cancel actions; push-to-talk remains a supported fallback.

**Tests:** `test_watches.py`, `test_preferences.py`, language fixtures, audio corpus evaluation and frontend accessibility checks. **Release C:** M11–M12 with a small validated routine library.

### M13 — Platform capabilities, integration and release gates

**Goal:** state exactly what works on each supported desktop and ship a reproducible package.

**Changes**

- Complete the capability service introduced in M6 and extended by later adapters for capture scope, selected-text access/replacement, window manipulation, app resource opening and audio features.
- Use runtime probes/permissions for Windows, macOS, Linux X11 and Linux Wayland; expose useful fallback paths.
- Verify packaging with all new dependencies and migrations using the existing staging/smoke scripts.
- Add local diagnostics and exportable evaluation reports with content redaction.
- Optional: export a reviewed local task handoff bundle for Codex/editor tools, with selected artifacts, source manifest, outstanding obligations and exact check receipts.
- Optional later adapter: a scoped read-only EchoHUD MCP server exposing selected task briefs/artifacts/receipts. Current MCP client support is not an existing server. A cloud client reading a bundle is an explicit data export, not automatically local-only processing.

**Acceptance**

- All claimed platform capabilities have native evidence; unsupported ones have tested fallback messaging.
- Permission denial, headless mode and absent apps/models do not break unrelated core functionality.
- A provisioned offline core works with external connections disabled and tracing off.
- Package relocation smoke, frontend/Rust checks and backend tests pass in the documented CI matrix.
- Handoff export includes only selected scope and never silently sends context to a third party.

## 10. Platform behavior and capability policy

| Operation | Initial implementation strategy | When unavailable |
|---|---|---|
| Local files, receipts, task database | Portable Python/pathlib/SQLite | Report exact file permission or missing-path issue |
| Window/app identity | Existing guarded platform helpers, stronger identity checks | User selects a file/text reference |
| Selection read/replace | Existing native/clipboard adapters, invocation binding | Editable draft with Copy action; never paste into guessed focus |
| Window/region capture | Platform capture adapter with explicit bounds and permission | Full-screen capture only when explicitly selected; otherwise explain unavailable scope |
| Browser page/tab content | User-provided URL/text first; explicit extension/app adapter later | No claimed access to arbitrary signed-in tabs |
| Rich document editing | Dedicated app/document adapter only | Preview/export supported plain text or copy draft |
| Global shortcut | Tauri/platform capability with user configuration | HUD/tray listen/stop controls |
| Duplex voice | Measured local VAD/playback integration | Push-to-talk and immediate physical stop |

Do not assume Linux X11 and Wayland have identical capture/control behavior. Do not describe mocked OS tests as proof of native support. Request OS permissions only when the user enables the associated capability, then persist the chosen behavior.

## 11. Privacy, retention and local operation

These requirements support the promised product behavior; they are not a separate compliance project.

- Local core boot, inference and task storage require no cloud keys.
- Centralize destinations for every model/helper call. Default to loopback/local inference; a nonlocal endpoint is an explicit configured capability with disclosed data flow.
- Keep normal runtime tracing disabled by default. Use the now-authorized LangSmith MCP/SDK development evaluation workflow for synthetic regression experiments; the LangSmith service is not required for normal operation and does not receive automatic runtime uploads.
- Capture selected resources on request. No continuous screenshot/audio archive is required for work bookmarks.
- Make saved task content, excerpts, aliases and decisions inspectable and deletable. Define separate retention for temporary image/audio buffers, working artifacts, receipts and user-saved notes.
- Delete through supported checkpoint/store APIs and remove derived indexes/caches; do not merely hide a deleted task in the HUD. Document when an audit receipt can retain a minimal non-content record and let users choose deletion scope.
- Minimize sensitive previews/logging. Use existing secret redaction plus typed field policies. Do not claim arbitrary prose is guaranteed free of private information.
- Distinguish local storage from encrypted storage. Do not advertise at-rest encryption unless actually implemented with key management and recovery tested.

## 12. Test and evaluation specification

### Deterministic CI suite

Use real temporary SQLite/filesystem/Git/subprocess fixtures where useful, scripted models for control-flow tests and OS adapters mocked only at platform boundaries. Add tests for actual risks, not trivial mirrors of implementation.

Required scenario groups:

1. Multi-step fulfillment, denial and partial completion.
2. Incremental tool routing with many distractor MCP tools and English/French/code-switched requests.
3. Stable referents across list reorder, changed focus, expiry and multiple tasks.
4. Migration idempotence, backup restore and retained legacy history.
5. Approval expiry, changed proposal digest, duplicate delivery and backend restart.
6. Crash before effect, after effect but before receipt, and during compensation.
7. Cancellation of audio, generation, subprocess tree, native work and MCP calls with truthful outcomes.
8. Real-shaped streamed chunks: separate reasoning, split tags, late tool calls, retries and no repeated speech.
9. Bounded WebSocket delivery, resync, card edit conflicts and old/new protocol negotiation.
10. Content extraction limits, unreadable PDFs, source freshness and protected-value checks.
11. Watch expiry/downtime and scoped correction deletion.
12. Prompt injection in document/tool text cannot change policy or execute an action.

### Live model evaluation

Create a versioned local JSONL benchmark with at least 100 representative utterance sequences. Include enough French and mixed-language examples to evaluate the actual intended audience; report language groups separately. Record model digest, quantization, Ollama version, prompt/template version and hardware.

Evaluate reference selection, tool shortlist recall, obligation completion, correct clarification, evidence support, spoken verbosity and wrong-target/duplicate actions. Compare against the existing version on the same scenarios. A single polished demo is insufficient evidence of quality.

Use LangSmith for the explicitly authorized synthetic development experiments specified in `EchoHUD_LangSmith_Codex_Prompt.md`. Codex runs the real local graph with isolated fixture effects, then uses MCP to inspect traces and experiment feedback. Preserve a no-upload evaluator/report path and offline deterministic CI. Inspect final outputs, decisions and effects without exposing private reasoning or real desktop content.

### Native desktop/audio checks

Exercise source-window switching during ASR and approval, selection changes before replace, tray/HUD focus, multiple monitors/DPI, permission denial, missing audio devices, suspend/resume, backend restart and real speaker-to-microphone echo. Run native adapter checks on each OS before claiming support.

### Provisional performance targets

These are proposed acceptance targets to calibrate after the first recorded baseline, **not measurements achieved by this review**.

| Metric | Initial target | Measurement boundary |
|---|---|---|
| Physical stop to audible silence | p95 under 250 ms | User control dispatch to actual playback stop on the tested device |
| HUD response to received control/event | p95 under 100 ms | Browser event receipt to visible state; separate from backend/model latency |
| Warm ordinary-turn first audio | Stretch objective: p50 under 1.5 s, p95 under 3 s after endpointing/model measurements | End of user speech to first audible sample; includes endpointing, STT, model and TTS |
| Canvas responsiveness | 60 fps target on target hardware | Frame-time distribution under simultaneous audio/model load; reduced-motion and hidden-window throttling |
| Duplicate or wrong-target writes | Zero in the release scenario suite | Finite deterministic/adversarial/native cases; not a universal guarantee |
| Supported, solvable task completion | Aim at least 95% on the frozen solvable-task subset | Verified completion of the requested outcome; unnecessary blocks/clarifications do not count as success |
| Correct blocking and clarification | Report separately on negative/ambiguous fixtures | Correct rejection or focused clarification; never merge these into the solvable-task completion score |

Report cold/warm model states separately. Do not hide endpointing or model loading outside the user-facing latency metric. If a target is missed, record the bottleneck and change scope/model scheduling deliberately; do not silently weaken the metric.

The current configuration includes a 1.2-second silence hangover, leaving little room for recognition, generation and synthesis inside a 1.5-second response objective. M6 must measure endpointing first and test any change against truncated speech and false endings. Set a defensible release threshold from the recorded target-hardware baseline; retain the stretch objective separately.

### Build and packaging commands

Run commands from their indicated directories, using the actual repository instructions and environment:

```text
# backend/
uv sync --locked --dev
uv run ruff check .
uv run mypy src
uv run pytest

# frontend/
npm ci
npm run build
# Add the chosen development-only frontend test runner and invoke its test script.

# frontend/src-tauri/
cargo check --locked

# repository root
# Inspect --help and invoke scripts/stage_desktop.py and scripts/check_desktop.py
# for the target platform and current packaging inputs.
```

When changing Python dependencies, update `pyproject.toml` with uv and commit the regenerated lockfile; then rerun the locked sync. Do not force a stale lock to appear successful. Avoid downloading large model assets merely to run deterministic unit tests. Keep runtime/native/model tests explicitly separated.

## 13. Release validation with users

Use a small initial group of desktop users with different work styles. Give them real tasks with a measurable correct outcome: resume an interrupted application, prepare an attachment pack, revise text while retaining amounts, and recover from a cancelled file operation.

Include trip comparison and personal photo/file organization, so success does not depend on being a developer or office administrator. On ambiguity fixtures, score the full continuation after the user answers the necessary question; merely asking the question is not completion.

Measure time to verified completion, manual corrections, wrong-target attempts, unwanted interruptions, confidence in undo and whether users can explain what EchoHUD did. Compare the current EchoHUD build and the new slice where practical. Ask which capability they used again during the following week; stated excitement alone is not retention evidence.

Do not make “best on the market” a release claim until there is an honest comparison on a defined set of tasks. The immediate release promise can be narrower and demonstrable: local task continuity, inspectable edits and reliable recovery.

## 14. Deferred work

Keep these out of the critical path:

- Continuous life recording or full-desktop semantic indexing by default.
- General autonomous mouse/keyboard control across arbitrary apps.
- Rich Word/Excel/browser editing without tested adapters.
- Cloud-first fallback, compulsory telemetry or a hosted agent platform for core operation.
- A vector database or larger/multiple models before retrieval/latency measurements justify them.
- A marketplace, billing system, mobile companion or remote desktop service before the core daily workflow succeeds.
- Automatic external sending, purchases or publication merely because a routine learned a similar step.
- Replacing the current UI framework/visualizer to deliver features that need better state underneath.

Optional future experiments that fit the architecture include a read-only Codex context bridge, scoped before/after visual comparisons, app-specific browser/editor resource adapters and local OCR. Give each an independent capability gate and evaluation suite.

## 15. Codex working protocol

1. Read `AGENTS.md`, the current `ROADMAP.md`, this plan and manifests/lockfiles. Reconcile any divergence from the uploaded snapshot before coding.
2. Inspect `git status`; preserve unrelated user changes. Create an isolated branch/worktree if appropriate.
3. Run available baseline checks and record actual failures/blockers. Never claim unavailable native/model checks passed.
4. Reconcile milestone IDs/titles with the current roadmap, then append or map the unchecked VNext acceptance criteria while preserving existing history. Implement the lowest genuinely incomplete milestone.
5. Use the already installed LangChain build/evaluation skills and documentation MCPs where available. Read their instructions. Verify APIs against the locked packages; preserve the required `astream_events(version="v2")` path unless repository instructions are deliberately updated with compatibility tests.
6. Reuse the already repaired plugins/OAuth setup. Create or reuse only the EchoHUD-specific evaluation resources authorized by the accompanying LangSmith prompt; do not modify unrelated workspace resources or turn on normal-runtime uploads.
7. Make complete vertical changes across backend, protocol, frontend and tests. Keep facades while extracting code; do not leave two parallel behavior implementations.
8. Run focused tests while editing, then the required milestone gates. Update docs/config/packaging when behavior or dependencies change.
9. Continue authorized reversible implementation without repeated permission requests for routine choices. Stop only for a material missing decision, unavailable credential/OS permission, destructive action outside scope or an unresolvable blocker.
10. Keep a concise implementation log with completed work, actual command outcomes, open limitations and the next unchecked milestone. Never mark a milestone complete with failing acceptance criteria.
11. End a work segment with a coherent diff, verification results and an exact continuation point. Context compaction does not reset the task.

## 16. Primary sources consulted

Product documentation supports the competitive baseline, not a claim of exhaustive market coverage:

- [Wispr Flow context awareness](https://docs.wisprflow.ai/articles/4678293671-Context-Awareness)
- [Superwhisper model options](https://superwhisper.com/models)
- [Raycast AI](https://www.raycast.com/core-features/ai)
- [Raycast AI commands](https://manual.raycast.com/ai/ai-commands)
- [Pieces workstream activities](https://docs.pieces.app/products/quick-guides/ltm-prompting/workstream-activity)
- [Pieces long-term memory settings](https://docs.pieces.app/products/desktop/configuration/long-term-memory)
- [Screenpipe screen-history search](https://docs.screenpipe.com/search-screen-history)
- [Screenpipe workflow discovery](https://docs.screenpipe.com/workflow-discovery)
- [Screenpipe workflow handoff](https://docs.screenpipe.com/workflow-handoff)
- [Microsoft Recall privacy and control](https://support.microsoft.com/en-us/windows/privacy/privacy-and-control-over-your-recall-experience)

Implementation references must be checked against the installed versions before use:

- [LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts)
- [LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence)
- [Ollama thinking controls](https://docs.ollama.com/capabilities/thinking)
- [Ollama streaming](https://docs.ollama.com/capabilities/streaming)
- [pypdf text extraction and its limits](https://pypdf.readthedocs.io/en/stable/user/extract-text.html)

Repository findings are based on the named files/functions in this document and the uploaded archive hash above. The plan proposes future behavior; it does not certify that behavior in the current application.
