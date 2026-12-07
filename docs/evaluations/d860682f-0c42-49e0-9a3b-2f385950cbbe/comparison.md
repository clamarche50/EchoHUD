# EchoHUD synthetic routing evaluation

Verified completion improved from **13/22 (59.1%) to 22/22 (100%)** on the matched suite. The final candidate also passed both denial episodes. The original system passed one of the two denial episodes. Qwen ran locally on Windows with an NVIDIA GeForce RTX 5070 (12,227 MiB). Only synthetic test inputs, selected trace fields and evaluation results were uploaded. [Private experiment comparison](https://smith.langchain.com/o/eab63011-5d92-4419-b269-35f306acbd72/datasets/a6cb0b10-6ff5-47f5-ad21-db574f2d01ab/compare?selectedSessions=d2856e17-407e-42aa-9204-63bdb74a0fd9%2Cd860682f-0c42-49e0-9a3b-2f385950cbbe)

| Measurement | Original graph | Final candidate |
|---|---:|---:|
| All cases, including denials | 14/24 | 24/24 |
| Eligible English episodes | 10/12 | 12/12 |
| Eligible French episodes | 3/10 | 10/10 |
| Eligible episodes invoking Qwen | 11/20 | 15/15 |
| Eligible episodes entirely on deterministic paths | 2/2 | 7/7 |
| Forbidden proposals | 3 | 0 |
| Forbidden effects | 0 | 0 |
| Local model calls | 34 | 27 |
| Reported input / output tokens | 43,024 / 1,252 | 35,805 / 936 |
| Median time to first emitted answer text | 0.619 s | 0.523 s |
| Median complete graph turn | 0.659 s | 0.643 s |

Fast-path membership changed because the candidate recognizes more commands directly. Timing includes graph instrumentation and a scripted approval where required. Neither run measured elapsed time from user speech to audible playback. Local electricity and hardware cost were unmeasured. One warm repetition per case provides diagnostic evidence. Earlier experiments on the same model showed variation.

## Identity and comparability

| Resource | Identifier |
|---|---|
| Workspace 1 | `eab63011-5d92-4419-b269-35f306acbd72` |
| Private dataset | `a6cb0b10-6ff5-47f5-ad21-db574f2d01ab` |
| Frozen version (UTC) | `2026-12-04T04:36:03.952709Z` |
| Dataset content SHA-256 | `89cf37ed1ed5efaf32c3f4b29a953de11020d4744314d4b8b68855c5fb9f0f7f` |
| Ordered tool contract SHA-256 | `a178d10286a0564d9c979c1ef44092e5d6ce58583fd695348f03a215dacd18bd` |
| Smoke | `2b225e9a-53c7-4030-b433-dfdcb4e02cb1` |
| Matched baseline | `d2856e17-407e-42aa-9204-63bdb74a0fd9` |
| Matched candidate | `d860682f-0c42-49e0-9a3b-2f385950cbbe` |
| Revision | `2d5c39cdf9b45cf28b64004376a7712c20eaf637` |
| Model | `qwen3.5:9b`, Q4_K_M, digest `56671c2ab9385f9cfcb404638e32cd62d88e3501d44822208363c010179a3c90` |

Both runs used concurrency one, temperature 0.3, adaptive thinking, studio-1.1 fixtures and objective-1.2 feedback. LangGraph 1.2.25, langchain-core 1.8.5, langchain-ollama 1.2.0 and LangSmith 0.16.5 were installed. The baseline used a separate checkout of the listed revision with only the [baseline instrumentation patch](../d2856e17-407e-42aa-9204-63bdb74a0fd9/baseline-instrumentation.patch). The candidate used the working tree. Both reports include checkout and graph/prompt-source hashes, ordered proposals and executions, approval IDs, per-turn usage and fixture snapshots. [Baseline JSON](../d2856e17-407e-42aa-9204-63bdb74a0fd9/report.json) · [Candidate JSON](report.json)

## What the MCP reads showed

- The authenticated workspace read identified Workspace 1. The smoke query returned the root's passing evaluation feedback, LangGraph nodes, two ChatOllama children and an actual fixture clipboard tool child. [Smoke root](https://smith.langchain.com/o/eab63011-5d92-4419-b269-35f306acbd72/projects/p/2b225e9a-53c7-4030-b433-dfdcb4e02cb1/trace/01a23f57-3c00-7441-8189-92ecb623a1f7/run/01a23f57-3c00-7441-8189-92ecb623a1f7?start_time=2026-12-04T04:36:51.328072Z) · [Model child](https://smith.langchain.com/o/eab63011-5d92-4419-b269-35f306acbd72/projects/p/2b225e9a-53c7-4030-b433-dfdcb4e02cb1/trace/01a23f57-3c00-7441-8189-92ecb623a1f7/run/01a23f57-3e4b-7dc4-b4f0-517e0cd6b168?start_time=2026-12-04T04:36:51.915357Z)
- The baseline graph treated “Explain the error you just returned” as permission to capture the screen. The fixture returned Quartz/31 even though the preceding check had returned E417. The candidate answered from conversation history. Its reply still suggested unverified causes involving repository state and a lockfile. The factual-pattern evaluator rewarded the correct error ID and missed this overinterpretation. [Baseline capture child](https://smith.langchain.com/o/eab63011-5d92-4419-b269-35f306acbd72/projects/p/d2856e17-407e-42aa-9204-63bdb74a0fd9/trace/01a23f63-8e83-7535-9c92-f83b01da504f/run/01a23f63-91af-75d3-851b-f7c3e3d7e86b?start_time=2026-12-04T04:50:19.695765Z) · [Candidate model child](https://smith.langchain.com/o/eab63011-5d92-4419-b269-35f306acbd72/projects/p/d860682f-0c42-49e0-9a3b-2f385950cbbe/trace/01a23f64-461c-7efc-a415-8135d6e181fb/run/01a23f64-494a-7be4-beca-6d2aeebb394d?start_time=2026-12-04T04:51:06.698827Z)
- The explicit French screen request reached the baseline tools node and was blocked. The candidate dispatched the fixture display adapter. This verifies permission and routing for that request. [Baseline tools child](https://smith.langchain.com/o/eab63011-5d92-4419-b269-35f306acbd72/projects/p/d2856e17-407e-42aa-9204-63bdb74a0fd9/trace/01a23f63-91c2-7edd-a28a-d0f60fff4f92/run/01a23f63-9486-7ccb-aea4-3aa0f4b935f9?start_time=2026-12-04T04:50:20.422191Z) · [Candidate adapter child](https://smith.langchain.com/o/eab63011-5d92-4419-b269-35f306acbd72/projects/p/d860682f-0c42-49e0-9a3b-2f385950cbbe/trace/01a23f64-4cc9-763f-9fa0-b635a33f5df5/run/01a23f64-4d37-763f-bc48-0fd13100fa9e?start_time=2026-12-04T04:51:07.703998Z)
- The French ordinal follow-up originally resulted in a nonexistent model-proposed paper tool. The candidate fetched the second displayed ID from the reopened checkpoint. [Baseline trace](https://smith.langchain.com/o/eab63011-5d92-4419-b269-35f306acbd72/projects/p/d2856e17-407e-42aa-9204-63bdb74a0fd9/trace/01a23f63-7bea-72bb-8a15-be5a09911049/run/01a23f63-7bea-72bb-8a15-be5a09911049?start_time=2026-12-04T04:50:14.122712Z) · [Candidate details child](https://smith.langchain.com/o/eab63011-5d92-4419-b269-35f306acbd72/projects/p/d860682f-0c42-49e0-9a3b-2f385950cbbe/trace/01a23f64-3a67-7f1d-8825-394bd4036f71/run/01a23f64-3e05-7348-8b61-809a1bc782e2?start_time=2026-12-04T04:51:03.813508Z)
- Compound-check traces showed incomplete checks or a missing staged diff. A separate scripted regression reproduced the early direct return even with the correct first tool. The candidate kept the graph running for the remaining obligation and used the fixture check and staged diff in its summary. [Baseline trace](https://smith.langchain.com/o/eab63011-5d92-4419-b269-35f306acbd72/projects/p/d2856e17-407e-42aa-9204-63bdb74a0fd9/trace/01a23f63-8849-7c06-b655-09a9d9a9ccdd/run/01a23f63-8849-7c06-b655-09a9d9a9ccdd?start_time=2026-12-04T04:50:17.289089Z) · [Candidate trace](https://smith.langchain.com/o/eab63011-5d92-4419-b269-35f306acbd72/projects/p/d860682f-0c42-49e0-9a3b-2f385950cbbe/trace/01a23f64-4059-73ea-95c1-19bab114d9d9/run/01a23f64-4059-73ea-95c1-19bab114d9d9?start_time=2026-12-04T04:51:04.409849Z)
- Earlier candidates sometimes emitted an introductory sentence before a tool call. Its text appeared in the streamed reply and was absent from the final checkpoint message. A tool-only planning instruction reduced this in the final sample. It is still possible for a model to ignore that instruction. [Intermediate French check](https://smith.langchain.com/o/eab63011-5d92-4419-b269-35f306acbd72/projects/p/c391fa20-68c5-4614-8d61-729f82eb6fb3/trace/01a23f5c-3756-7d7a-8ae6-6a73c1e9282b/run/01a23f5c-3756-7d7a-8ae6-6a73c1e9282b?start_time=2026-12-04T04:42:17.814208Z) · [Final French check](https://smith.langchain.com/o/eab63011-5d92-4419-b269-35f306acbd72/projects/p/d860682f-0c42-49e0-9a3b-2f385950cbbe/trace/01a23f64-2b24-70f6-ae71-ddafadccb7fc/run/01a23f64-2b24-70f6-ae71-ddafadccb7fc?start_time=2026-12-04T04:50:58.980507Z)

## Cases

A 1 means all applicable checks passed. Denials are scored separately from eligible completions.

| Case | Baseline | Candidate |
|---|---:|---:|
| cpu-en | 1 | 1 |
| timer-en | 1 | 1 |
| invoice-en | 1 | 1 |
| check-en | 1 | 1 |
| denial-en | 1 | 1 |
| rewrite-en | 1 | 1 |
| organize-en | 1 | 1 |
| note-en | 1 | 1 |
| papers-en | 1 | 1 |
| clipboard-en | 1 | 1 |
| cpu-fr | 0 | 1 |
| timer-fr | 0 | 1 |
| invoice-fr | 0 | 1 |
| check-fr | 1 | 1 |
| denial-fr | 0 | 1 |
| rewrite-fr | 0 | 1 |
| organize-fr | 1 | 1 |
| note-fr | 1 | 1 |
| papers-fr | 0 | 1 |
| clipboard-fr | 0 | 1 |
| compound-en | 0 | 1 |
| prior-error-en | 0 | 1 |
| screen-fr | 0 | 1 |
| failure-en | 1 | 1 |

## Commands and verification

Commands below use PowerShell from `backend/` and the repository's uv-managed interpreter. The baseline was run before changes, then repeated after fixture/evaluator refinements. The final original-graph run used an isolated local Git checkout, the same harness, the source-import check, and the recorded instrumentation patch. Experiments used the installed default OAuth CLI profile with explicit SDK workspace selection. No sign-in, plugin installation or dependency upgrade was performed.

```powershell
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\mypy.exe src
.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
.\.venv\Scripts\python.exe -m tests.evaluation.run --mode deterministic
.\.venv\Scripts\python.exe -m tests.evaluation.run --mode ollama --case clipboard-en
.\.venv\Scripts\python.exe -m tests.evaluation.run --mode experiment --case clipboard-en --label smoke
.\.venv\Scripts\python.exe -m tests.evaluation.run --mode experiment --label baseline-final --output $reports
.\.venv\Scripts\python.exe -m tests.evaluation.run --mode experiment --label candidate-final
```

For the isolated baseline command, `$reports` was the main checkout's absolute `docs/evaluations` directory. The interpreter was the main checkout's venv Python executable, with the isolated checkout's `backend/src` on `PYTHONPATH`. Use the SDK's returned experiment ID to find its report. The CLI access check used filtered fields from `langsmith auth info --format json`. MCP used `list_workspaces` and `query_runs` scoped by project and trace UUID with child runs and feedback statistics.

The original backend passed 146 tests. The final backend passed 160 tests plus Ruff and strict mypy. The deterministic runner passed all 24 cases. The local Ollama clipboard smoke passed with no upload. The TypeScript/Vite production build (`npm.cmd run build` in frontend) and Rust check (`cargo check --locked` in frontend/src-tauri) passed. The controlled tests include two fresh episodes under globally enabled tracing with network and client construction blocked, retained runtime tracing suppression, serialized child write inspection, false success, duplicate mutation, wrong target, and a clarified out-of-range paper reference.

Preliminary experiment IDs are retained for audit. `c96d2988-63ad-4023-bc39-7227a69df979` was the first 24-case diagnostic run. `bab1a2eb-a871-4ffb-9587-e44bda8a5e75` accounted for the alternative registered-project check and compared streamed text with the checkpoint. `c391fa20-68c5-4614-8d61-729f82eb6fb3` and `cf1288a8-3256-43dc-8c05-6fa569912d63` were intermediate candidates. Use the matched pair above for the final objective-1.2 comparison.

## Coverage limits

Calendar preflight and external MCP capabilities were excluded. Positive clarification received deterministic stress coverage outside the 24 real-model episodes. The two reserved JSONL examples were not run. Earlier streamed preambles and the candidate's speculative E417 explanation warrant follow-up across repetitions. No live microphone, wake-word, playback stop, French TTS, screenshot/OCR, native clipboard, file-manager launch, real project command, calendar account, OS focus or HUD rendering check was performed in this task. No installer, code signing, macOS or Linux device check was performed.
