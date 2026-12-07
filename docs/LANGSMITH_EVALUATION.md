# EchoHUD development evaluation

Run the benchmark from `backend/` in its locked uv environment. Ordinary pytest and desktop sessions do not require LangSmith. Only the explicit experiment command sends synthetic examples, results, feedback and selected child spans to hosted LangSmith. Model inference stays on the local Ollama service.

```powershell
uv run --no-sync python -m tests.evaluation.run --mode deterministic
uv run --no-sync python -m tests.evaluation.run --mode ollama --case clipboard-en
uv run --no-sync python -m tests.evaluation.run --mode experiment --label candidate
```

Omit `--case` for the full suite. Set `--output` to choose the local report directory. Reports are UTF-8 JSON under the run ID. The two local modes load the checked-in manifest with tracing disabled and do not construct a LangSmith client. Real-model modes expect `qwen3.5:9b` at the local default Ollama endpoint. The hosted mode uses the SDK with the existing CLI profile, selecting `default` when no profile is specified. It verifies the US endpoint, pins the Workspace 1 ID and checks the private dataset's description and stable example IDs before reuse.

## What runs

Each episode executes EchoHUD's real LangGraph against a new temporary directory, unique thread, fixture store and confirmation gate. Multi-turn episodes reopen SQLite checkpoints between turns. The deterministic lane substitutes scripted model messages. Real-model runs leave the model argument unset so EchoHUD constructs ChatOllama, selects its thinking mode, and uses the production streaming implementation. The clock is fixed at 2026-12-03 15:00 UTC. The experiment runs serially with one repetition and a 100-second execution timeout per graph turn.

The registry uses the names, argument schemas, descriptions, policy and registration order of the built-in tools, plus clarification. External MCP tools and both calendar tools are outside the catalog. The tests replace the direct desktop-context read, calendar preflight, tool bodies, and previews. Even an unexpected choice cannot run a real command or inspect a real clipboard through these adapters. Unknown fixture operations fail closed.

File finding and organization use the real file/card adapters in a temporary Downloads folder, including a destination collision. Scripted card choices exercise cancel, apply and undo. Notes use the real SQLite store. CPU, timers, project checks, Git, paper search, clipboard and screen contents are synthetic. The selection fixture records a rewrite preview. It does not replace text in another application. The approved check and the equivalent project-check route both use a recorded fixture exit code.

The graph's v2 events supply real model, node and tool boundaries. Only selected fields are projected into LangSmith child spans. The runner does not upload raw callback payloads, private reasoning, images, microphone data or attachments. The episode output contains the shortlist, proposed and executed calls, approvals, ordered card results, before/after state, errors, timings and available model usage. Tool schemas, fixture/evaluator versions, graph hash, checkout fingerprint, model digest and dataset version are recorded locally or on the experiment. Scripted approvals are immediate.

## Corpus and scoring

The authoritative corpus is [the frozen JSONL](../backend/tests/evaluation/datasets/echohud_agent_v1.jsonl). Its 24 episodes include ten paired English/French workflows and four diagnostic cases. Only inputs reach the target. The evaluator reads references separately and checks the emitted answers and observed fixture effects. A changed manifest hash or conflicting remote example stops synchronization. Two [reserved cases](../backend/tests/evaluation/datasets/reserved.jsonl) are excluded from sync, tuning and reported scores.

Verified completion uses the 22 solvable episodes as its denominator. The two denial episodes are reported separately. Tool availability, proposal arguments, actual executions, approval matching, forbidden attempts, forbidden effects, duplicate effects, displayed identity, outstanding obligations, expected facts, unsupported success language, clarification and stream consistency are separate signals. A denied tool can have a proposal and zero executions. A full case pass requires the expected fixture state and appropriate answer. A dedicated offline stress test also requires an out-of-range paper question to be clarified before completing the corrected request.

The answer checks recognize fixture facts and known failure/success language. They do not verify every inference or translation in free-form prose. Model-assisted and zero-model cases are reported separately. One repetition on this diagnostic dataset does not establish general reliability. First emitted text and total graph-turn timings exclude STT, speech synthesis, device playback and human decision time.

See the [matched baseline/candidate report](evaluations/d860682f-0c42-49e0-9a3b-2f385950cbbe/comparison.md) for actual commands, IDs, case-level changes, MCP evidence and native checks.
