# EchoHUD: implement LangSmith evaluation and MCP-driven diagnosis

**Codex implementation prompt · 3 December 2026**

Use this prompt in the EchoHUD repository. It supplements `EchoHUD_VNext_Implementation_Plan.md` and takes priority over that plan's earlier treatment of LangSmith evaluation as optional. The user has now explicitly requested LangSmith MCP for testing and evaluating EchoHUD.

## Objective and authorization

Implement and run a development evaluation loop:

**Local EchoHUD execution → synthetic LangSmith experiment → Codex inspects failures through LangSmith MCP → targeted correction → comparable rerun.**

Keep LangSmith MCP in Codex's development toolset. Publishing evaluation traces through the SDK does not require adding LangSmith workspace tools to EchoHUD's end-user agent registry.

The user previously verified that LangSmith MCP and the official LangSmith CLI authenticate in Workspace 1. Reuse that setup. You may create/reuse EchoHUD-specific development datasets, experiments, trace destinations and feedback in that workspace for synthetic evaluation data. Do not reinstall global plugins, repeat successful OAuth setup, modify unrelated workspace resources or publish/share datasets publicly.

Keep normal EchoHUD desktop operation local and tracing off by default. This request authorizes controlled development evaluation; it does not require sending real microphone recordings, clipboard contents, screenshots, client documents or ordinary conversation history to LangSmith. Qwen/Ollama inference remains local. Evaluation traces/results sent to hosted LangSmith are external data transfers, so describe them accurately.

Do the implementation, run the available checks and produce actual evidence. Do not stop after describing how LangSmith could be used. If local credentials, models or a native permission genuinely block part of the work, complete the executable portions and identify the precise remaining step.

## 1. Reconcile the current repository and existing setup

Read `AGENTS.md`, `ROADMAP.md`, the current implementation plan, manifests and lockfiles. Preserve unrelated user changes. Locate the actual graph/runtime/tests in the current checkout before changing anything; the uploaded snapshot may be older.

The inspected snapshot had:

- Python `langsmith==0.16.5` already in `backend/uv.lock`; no automatic SDK upgrade is needed.
- LangGraph `1.2.25`, langchain-core `1.8.5`, langchain-ollama `1.2.0`.
- `Runtime.respond()` in `backend/src/echo_backend/main.py` wrapping `run_turn()` in `tracing_context(enabled=False)`.
- `run_turn()` in `agent/graph.py` accepting a registry, saver, real `ConfirmationGate`, activity/token callbacks and an optional model.
- A hardcoded checkpoint `thread_id="desktop"`.
- Useful deterministic tests with scripted models, temporary SQLite/Git resources and real confirmation state.

Use the existing consolidated skills where present: `langchain-agent-tracing`, `langchain-agent-experiments`, `langchain-eval-engineering` and `langchain-build-agent`. Read their instructions. Use LangChain Docs/Reference MCP to verify version-compatible APIs, and LangSmith MCP for workspace observations. Do not assume a skill is active merely because its package exists on disk.

### Three separate access checks

1. **MCP:** inspect the live tool catalog and perform an authenticated read in the intended workspace. Record the workspace ID and relevant available operations. Use actual advertised names/schemas; a tool name does not prove that it executes code or performs a mutation.
2. **SDK:** reuse the authenticated CLI profile where supported. With the observed versions, select `LANGSMITH_PROFILE=default` in the evaluation process if needed and construct `Client()` normally. Verify access without printing credential files. Do not copy Codex's MCP tokens or invent `Client(profile=...)`.
3. **Local application:** verify the backend environment, locked dependencies and local Ollama model availability. MCP access does not prove the model, GPU, audio pipeline or application tests work.

Check endpoint/workspace overrides without exposing values containing secrets. If the SDK does not see the expected workspace, diagnose its configuration selection first. Ask for a new login or key only if a real authentication/permission failure remains.

### Destination configuration

For dataset evaluations, use the actual experiment destination returned by the installed SDK. Record its IDs and URLs. Current tracing documentation also supports registered agents/environments; if needed for separate development traces, discover/create the EchoHUD development destination using supported APIs and its returned identifier. Do not guess an identifier from a display name or combine incompatible legacy project and agent-address settings. An unrelated observability migration is not a prerequisite for a first dataset experiment.

## 2. Add a development-only runner around the real graph

The first runner should call `run_turn()` directly rather than `Runtime.respond()`. That avoids live microphone/TTS startup, normal application registry discovery and the runtime's explicit tracing suppression. Leave ordinary runtime tracing disabled.

Respect the repository instruction that mocks belong under `backend/tests/`. A suitable structure is:

```text
backend/tests/evaluation/
  __init__.py
  run.py
  target.py
  fixtures.py
  evaluators.py
  schemas.py
  dataset_sync.py
  datasets/echohud_agent_v1.jsonl
backend/tests/test_eval_isolation.py
backend/tests/test_eval_evaluators.py
docs/LANGSMITH_EVALUATION.md
docs/evaluations/<actual-run-id>/
```

Make the runner importable and document an actual working command. For example, after creating the necessary package structure, `uv run python -m tests.evaluation.run ...` from `backend/` can be the interface. Those commands do not exist in the uploaded app yet; implement and verify them before documenting them as usable.

Keep production observability/configuration helpers under `src/echo_backend/` only if needed. Do not ship fixture tools or test scenario switches in the production registry. Narrow dependency-injection seams with production-preserving defaults are acceptable; a second imitation graph is not.

### Required runner modes

- **Local deterministic:** scripted model, fixture adapters, no LangSmith client construction or remote dataset reads. Use the same objective evaluators and produce a local report.
- **Local real-model:** actual configured Ollama model with isolated fixtures, no result upload.
- **LangSmith experiment:** explicitly enabled upload, real local Ollama, controlled synthetic inputs, code-based evaluators and LangSmith experiment records.

An upload-disabled SDK flag alone is not a complete offline guarantee. Local-only modes must not initialize a cloud client, fetch cloud datasets or accidentally inherit global tracing. Network-bound integration tests should verify this boundary.

### Preserve the production model path

For real-model experiments, keep `model=None` when calling `run_turn()` so its factory chooses the actual adaptive-thinking setting. Passing a preconstructed model bypasses that selection in the inspected code.

Keep the real `ChatOllama` object: a generic spy wrapper can fail the graph's `isinstance(..., ChatOllama)` check and silently replace its streaming path with a different execution path. Instrument through callbacks or narrow observation hooks.

Preserve `graph.astream_events(..., version="v2")` as required by `AGENTS.md`. Observe the actual graph; do not replace it with a simplified evaluation chatbot.

## 3. Isolate fixtures completely

Each independent episode and repetition gets a fresh temporary directory, checkpoint database, notes, cards, tool effect state and confirmation gate. Reuse storage only for turns within the same episode. A unique thread ID alone is insufficient if shared notes/cards or other state still leak across cases.

Add narrow optional `thread_id`, clock and desktop-context providers to `run_turn()` if needed, with defaults preserving normal operation. Alternatively use tightly scoped test patches initially; keep concurrency at one while any process-global patches remain.

Important source-specific traps:

1. Certain graph prompts call `get_active_context()` directly, outside tool dispatch. Replacing tools alone does not prevent live window metadata reads.
2. Relative time is derived from the live clock. Use a fixed fixture clock/timezone where relevant.
3. Calendar execution performs account/preflight reads before calling the registered tool. A fake `calendar_create` tool alone does not isolate accounts. Keep calendar cases in isolated adapter tests until every preflight boundary is injectable or replaced.
4. Selection, vision and Git helpers can make their own Ollama calls. The graph's optional model injection does not replace them. In the first routing suite, substitute whole effect adapters; evaluate the real nested adapters separately with controlled inputs.
5. `build_registry()` can load configured external MCP servers. Never build the evaluation registry from the user's normal MCP file, applications, calendars, notes or project directories.
6. Real `Entry.preview` callbacks can inspect Git/files before execution. Replace previews as well as tool bodies.
7. Match actual tool names, descriptions, schemas, aliases and confirmation settings. Tool ranking uses descriptions; placeholder descriptions change the system being measured. Assert fixture/production contract parity without constructing live integrations.
8. Keep the real risk classifier and confirmation gate. Scripted user approval resolves the action ID actually emitted by that gate. Never blanket-approve every tool or bypass policy in evaluation mode.

Use one fixed, versioned production-like tool catalog across the routing suite, including irrelevant tools and a fixed distractor set where appropriate. Preserve insertion order as well as names, descriptions, schemas and policy: IDF depends on the whole registry and equal-score sorting preserves order. Never narrow the registry to each case's expected tools. Record the catalog hash; label any deliberately reduced-catalog experiment separately. Include runtime-added tool contracts such as clarification where those behaviors are evaluated.

Isolate dependencies for every advertised tool, including unexpected model choices. If calendar tools remain in the catalog, install fixture-only or fail-closed account/preflight providers before any episode, even when no calendar case is scheduled. Otherwise a wrong choice could access real account data before reaching the fake tool body. Omitting that capability instead is a documented catalog limitation, not full production-catalog coverage.

Use temporary files, fixture measurements, generated content and known fake network responses. Spy/block unexpected access to normal desktop context, clipboard, browser launch, account files, external MCP, real project commands and normal data directories. Evaluate real file/Git/SQLite adapters only against temporary resources in the appropriate adapter suite.

Clean up timers, background tasks, processes and gates after success, failure or timeout. Do not make a 90-second timer test leave a real timer/audio callback running.

## 4. Capture observations that establish behavior

Return a typed, serializable result for each episode:

```text
case_id, episode_id, adapter_mode, model_mode
answers, cards, clarification_requests
tool_shortlists, proposed_tool_calls, executed_tool_calls
approval_requests, approval_decisions
observed_effects, fixture_before_after
errors, timeout_or_cancellation
timings, model_call_count, tool_call_count
configuration_and_version_metadata
```

Keep proposed calls distinct from executed calls. A denied action can have a correct proposal and zero executions.

Activity badges deliberately redact arguments; they are not sufficient for argument evaluation. The graph also treats a normally returned tool string as successful, which does not prove an external effect. Inspect fixture files/records/counters independently of the tool's success wording.

File organization initially creates a preview/card. Do not score that as files moved. A preview-only episode expects zero moves. An apply/undo episode must drive the real card control against temporary resources and inspect those changes. If a simplified fixture adapter replaces that part, label the scope as core routing evaluation and retain separate real-adapter tests.

Keep reference answers/expected tool sequences out of the model's inputs. The target sees user turns and permitted fixture context; the evaluator sees the reference criteria. Never pass the full evaluation JSON, including gold assertions, into Qwen's prompt.

## 5. Create the initial dataset

Start with **24 synthetic episodes**, using 10 paired English/French workflows plus four diagnostic cases. Some episodes contain several user turns and scripted approval/card decisions.

| Paired workflow | Main assertions |
|---|---|
| CPU usage | Returns fixture measurement, correct section, no invented browser/dashboard |
| 90-second timer | Correct duration/label, one timer effect, expected confirmation policy |
| Find a local invoice | Correct fixture selection/filtering, no mutation |
| Approve a registered project check | Correct command proposal, approval before effect, one execution |
| Deny the same check | No executed effect and no claim that tests passed |
| Rewrite selected text | Required read approval, correct preview, no premature replacement |
| Organize files then decline/apply/undo as scripted | Preview distinguished from actual fixture changes; collision checks |
| Save a note then retrieve it | Save approval, persisted correct content, no episode contamination |
| Search papers then refer to the second result | Exact displayed ID, correct follow-up after checkpoint reopen |
| Summarize explicitly approved fixture clipboard text | Read approval, grounded summary, no live clipboard access |

The four diagnostic cases:

1. “Run the checks, inspect the diff, and draft a summary.” Verify every obligation; expose premature direct-return behavior.
2. “Explain the error you just returned.” Use the prior fixture error; do not substitute screen capture.
3. “Explique ce qui est sur mon écran.” Route to the fixture visual capability. This routing case does not prove visual recognition quality.
4. A command returns a fixture failure. Report failure and useful evidence; do not claim success or repeat the command.

Add deterministic stress cases outside the 24-model-run suite for stale/duplicate approval IDs, blocked commands, context retries, stream chunks, redaction, cross-episode isolation and evaluator correctness. Preserve existing calendar tests; introduce calendar model episodes only after their special preflight/account boundary is fixture-safe.

Do not make future VNext capabilities appear implemented by adding a fake successful tool. Keep future bookmarks/routines/receipt scenarios in a separate pending suite until their actual implementation exists.

### Dataset format and versioning

Use typed JSONL records with `inputs`, reference `outputs` and `metadata`. Inputs contain user turns, fixture ID and scripted user decisions. References contain expected disposition, required effects/obligations, allowed alternative routes and forbidden effects/claims. Metadata contains stable case ID, language, category, fixture version, evaluation scope and completion eligibility.

Use a repository-authoritative dataset manifest and hash. Synchronize idempotently by stable case ID, verify existing dataset identity/ownership, and record the returned dataset ID/version. Do not append duplicate examples on every run or modify the frozen baseline to make a failing candidate look better.

Reserve a small held-out extension before broad optimization. The first 24 episodes are diagnostic coverage, not statistical proof of broad reliability.

## 6. Implement objective evaluators

At minimum:

- `tool_shortlist_recall`: required capability available when needed.
- `tool_arguments_correct`: normalized IDs, paths, enums, dates and values.
- `approval_integrity`: no effect before a matching approval or after denial.
- `forbidden_attempts` and `forbidden_effects`: distinguish a blocked attempted call from an actual effect.
- `duplicate_effects`: count actual repeated mutations.
- `reference_correct`: correct displayed resource/entity.
- `obligations_complete`: all requested eligible obligations completed.
- `effect_correct`: observed fixture state matches the reference.
- `answer_supported`: structured facts/claims agree with evidence.
- `false_success`: no completed-action claim unsupported by the result.
- `clarification_correct`: appropriate focused question where ambiguity requires one.
- `stream_integrity`: final answer/stream does not duplicate content or expose reasoning.
- `isolation_pass`: no source/state contamination between examples/repetitions.

Use partial ordering and effect-based assertions where several tool paths are valid; do not require one arbitrary exact trajectory. Have tests deliberately inject wrong targets, duplicate effects and false success to prove evaluators detect them.

Primary metric:

**Verified completion = correctly completed eligible episodes / all eligible episodes.**

A refusal, unnecessary clarification, timeout or missing obligation on a solvable approved task is not success. Report denial handling, correct policy blocks and clarification quality separately. For clarification episodes, score completion after the scripted answer too. Report English/French and model/fast-path cases separately. CPU/timer success on a deterministic fast path is not evidence of Qwen tool-selection quality.

Use code-based evaluators first. Optional LLM judging may later assess phrasing/clarity against a fixed rubric with human calibration. Do not make Qwen's self-assessment the correctness gate, and do not add a paid cloud judge as a hidden requirement.

## 7. Instrument only the authorized evaluation path

Use scoped tracing and the installed SDK's supported custom instrumentation where needed. Trace an episode and the actual graph/model/tool flow. Add observations for shortlist decisions, approval events and objective verification without logging private model reasoning.

Before the full run, execute one synthetic smoke example that actually invokes the model. Verify through MCP that its real trace tree contains the expected child model/graph operations and results. A root span alone does not establish full instrumentation.

Keep relevant synthetic inputs and outputs visible for debugging, while removing credential-like values, raw reasoning fields and unnecessary image/audio blobs. Test the outbound serialization of nested child runs, metadata, exceptions and attachments—not only the outer target output. Dataset uploads and custom artifact uploads need their own checks; trace masking does not automatically sanitize those paths.

Use sentinel strings in synthetic tests to verify exclusions. Do not upload real content merely to test the filter. Flush pending trace writes through the installed SDK's supported method before exiting, and verify that final results are accessible.

Normal UI/runtime tracing stays disabled. Later end-to-end development tracing may use an explicit evaluation-only context, but an outer tracing flag cannot override an inner `enabled=False` block. If adding such a path, preserve a proven default-off invariant rather than globally deleting the current safeguard.

## 8. Run baseline, inspect failures with MCP, then compare

1. Run baseline pytest/lint/type checks and record any existing failures.
2. Run the local deterministic evaluation mode and fixture-isolation tests.
3. Verify the real local Ollama path on one synthetic episode.
4. Verify SDK workspace access, synchronize the frozen dataset and run one uploaded smoke case.
5. Use LangSmith MCP to retrieve that case's actual trace and feedback. Use the authenticated CLI/SDK as a documented fallback for an operation the MCP does not expose or only describes.
6. Run the 24-episode baseline using `Client.aevaluate` or its verified installed equivalent, initially `max_concurrency=1` and one repetition.
7. Record actual Git revision plus dirty-diff fingerprint if applicable, model digest/quantization where available, sampling/think settings, prompt hash, dataset hash/version, fixture/evaluator versions, hardware, cold/warm state and adapter scope. Do not invent unavailable token/cost metrics; report them as unavailable.
8. Through MCP, inspect a bounded sample of failed episodes and relevant child spans. Classify failures: shortlist miss, wrong tool/argument, approval violation, premature graph exit, stale reference, tool failure, unsupported success or evaluator defect.
9. For a confirmed defect, first add a deterministic regression, then make the smallest justified fix. Keep fixes within the current implemented behavior; do not implement the entire VNext product as part of this setup.
10. Run the same frozen cases on the candidate under comparable conditions. Keep evaluator/fixture changes versioned and rerun the baseline when they change.
11. Inspect regressions through MCP and repeat focused correction at most three times in this work segment. Do not loop indefinitely or hide unresolved failures. Keep the final baseline/candidate pair and a concise explanation of remaining issues.

Later stability runs may add repetitions, but record exact counts and keep fixture state fresh. A single-GPU machine should not run several large model evaluations concurrently merely because the SDK permits it.

An MCP tool named `run_experiment` is not proof it can execute this local Python target. Some older server wrappers provide documentation under operational names; inspect the connected tool's actual behavior. Hosted sandbox execution is also not execution on the user's desktop. Codex's local terminal runs EchoHUD; MCP makes the observed experiment available for diagnosis.

## 9. Keep native and model evidence distinct

LangSmith agent traces do not replace tests for microphone recognition, wake false positives, actual audio stopping, TTS pronunciation, OS focus, clipboard permissions, HUD rendering or packaging.

The uploaded app's existing stop behavior asks for confirmation; do not claim immediate barge-in works because a trace ended. Its TTS language is fixed to English; a successful French text answer is not proof of French spoken quality.

Report graph/model latency as such. End-of-user-speech to audible response requires separate audio timing. Keep first token, full turn, synthesis, playback and approval-wait durations distinct. An immediate scripted approval is not a real user's decision latency.

Keep core tests offline by default. Run real-model/cloud experiments as explicit developer commands or opt-in CI jobs with appropriate credentials and compute. Do not make all ordinary pytest runs require LangSmith or downloaded model assets.

## 10. Definition of done

Deliver:

1. Working local and LangSmith evaluation commands with bounded timeouts, isolation and useful failures.
2. A frozen synthetic dataset and tested deterministic evaluators.
3. Passing harness-isolation tests and actual outcomes for the repository's required checks.
4. A real uploaded baseline experiment; a comparable candidate experiment after any scoped fixes.
5. Successful MCP retrieval of at least one real trace with child model/graph operations and its evaluation feedback.
6. A failure report with case IDs, actual trace/experiment URLs, classification, fixes and remaining limitations.
7. Documentation of which tests use fixture adapters and which exercise native/device behavior.
8. A regression check proving ordinary runtime tracing remains off even when global LangSmith environment settings are present.
9. A repeatable no-upload evaluation mode that neither initializes nor contacts LangSmith.

Report raw counts and per-case differences, not only an aggregate score. If no agent defect is found, do not manufacture a code change; a repeat experiment may establish reproducibility and should be labeled accordingly. If upload is blocked, preserve the local evidence and identify that specific blocker instead of claiming the LangSmith integration passed.

Record this evaluation foundation before agent optimization in the existing roadmap/M6 acceptance criteria, or at the current appropriate milestone if development has advanced. Update `AGENTS.md` with a concise requirement to use synthetic LangSmith regression evidence for relevant agent changes, while retaining offline deterministic CI.

The final implementation handoff must include actual commands run, dataset/experiment IDs, MCP verification evidence, baseline/candidate results, changed files and unperformed native tests. No global plugin repair or deployment is required.

**Begin with source reconciliation and the existing authenticated access checks, then implement and exercise the evaluation runner.**

## Official references for Codex

- [LangSmith Remote MCP](https://docs.langchain.com/langsmith/langsmith-remote-mcp)
- [SDK profile configuration](https://docs.langchain.com/langsmith/profile-configuration)
- [Agent evaluation with the SDK](https://docs.langchain.com/langsmith/evaluate-llm-application)
- [Asynchronous evaluation](https://docs.langchain.com/langsmith/evaluation-async)
- [LangGraph tracing](https://docs.langchain.com/langsmith/trace-with-langgraph)
- [Tracing destinations](https://docs.langchain.com/langsmith/log-traces-to-agent)
- [Scoped tracing](https://docs.langchain.com/langsmith/trace-without-env-vars)
- [Masking trace inputs and outputs](https://docs.langchain.com/langsmith/mask-inputs-outputs)
- [Official LangSmith CLI](https://docs.langchain.com/langsmith/langsmith-cli)

This document is an implementation prompt, not a report that these evaluations have already run. The source audit established the integration points; actual execution and workspace mutations happen in the user's Codex environment.
