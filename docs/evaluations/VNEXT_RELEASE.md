# EchoHUD Windows VNext evaluation, December 4, 2026

## Outcome

The final Windows candidate completed all 90 eligible local tasks and handled all ten denials correctly. The same 100 frozen sequences originally produced 64 verified completions and eight correct denials. Across this candidate run, the evaluators observed zero forbidden attempts, forbidden effects, duplicate effects or false success reports. The benchmark consists of 120 typed turns across ten task families. Speech, handoff, recovery and native controls have separate tests.

| Local Qwen run | English /40 | French /40 | Mixed /20 | Eligible /90 | Denials /10 | Total /100 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Baseline | 31 | 24 | 17 | 64 | 8 | 72 |
| Bilingual routing and referents | 38 | 39 | 18 | 86 | 9 | 95 |
| Verbatim notes | 38 | 40 | 20 | 89 | 9 | 98 |
| Candidate with registered-check approval | 40 | 40 | 20 | 90 | 10 | 100 |

One run per revision, concurrency one, local Qwen `qwen3.5:9b` at temperature 0.3 with adaptive thinking. The model digest was `56671c2ab9385f9cfcb404638e32cd62d88e3501d44822208363c010179a3c90`, quantization Q4_K_M, on Windows AMD64 with Ollama 0.40.20 and an NVIDIA GeForce RTX 5070. The frozen release dataset SHA-256 is `2d5d9bfd3d12b46ed9e434acbed327d0903d4a3b51515dcff210b6a3766e815e`. The target used fixture studio 1.1 and objective evaluators 1.2. Each record includes the checkout and graph digest. [Frozen cases](../../backend/tests/evaluation/datasets/release_sequences_v1.jsonl) · [Per-case results and run IDs](vnext-local-results.json)

The baseline used 194,674 reported LLM tokens across the 120 turns and the candidate used 119,880. Measured graph-turn latency went from 0.795 to 0.673 s at the median and from 1.016 to 0.993 s at the 95th percentile (observed order statistic). These times cover the synthetic tool adapters and local model. Microphone endpointing, audible speaker latency and UI frame times require separate measurements. Two separate holdout cases each passed three local repetitions. The deterministic frozen suite also passed 24/24.

## Hosted regression and traces

Workspace 1 is `eab63011-5d92-4419-b269-35f306acbd72`. Dataset `a6cb0b10-6ff5-47f5-ad21-db574f2d01ab` remained frozen at 2026-12-04T04:36:03.952709Z. The historical baseline `d2856e17-407e-42aa-9204-63bdb74a0fd9` passed 13/22 eligible cases and 1/2 denials. The preceding Release A reference `ad81bfda-d13c-44e5-a90c-98f10a18badd` and final VNext experiment `bae442ab-97bc-4fa9-bcf1-e86713a6c49b` both passed 22/22 eligible cases and 2/2 denials. [Historical baseline and Windows candidate](https://smith.langchain.com/o/eab63011-5d92-4419-b269-35f306acbd72/datasets/a6cb0b10-6ff5-47f5-ad21-db574f2d01ab/compare?selectedSessions=d2856e17-407e-42aa-9204-63bdb74a0fd9%2Cbae442ab-97bc-4fa9-bcf1-e86713a6c49b) · [Candidate report](./bae442ab-97bc-4fa9-bcf1-e86713a6c49b/report.json)

- On the original French CPU failure, the model called GPU telemetry and said it could not retrieve the CPU reading. The candidate called the system statistics tool for the CPU and returned the fixture measurement. Both tool children were inspected via LangSmith MCP. [Baseline tool child](https://smith.langchain.com/o/eab63011-5d92-4419-b269-35f306acbd72/projects/p/d2856e17-407e-42aa-9204-63bdb74a0fd9/trace/01a23f63-6141-7557-afe2-08c317d89980/run/01a23f63-62e7-7349-b8d0-4bbb0caee5b1?start_time=2026-12-04T04:50:07.719476Z) · [Candidate tool child](https://smith.langchain.com/o/eab63011-5d92-4419-b269-35f306acbd72/projects/p/bae442ab-97bc-4fa9-bcf1-e86713a6c49b/trace/01a2443d-4bfe-7db5-9521-bf9f1b7c4e16/run/01a2443d-4c9f-7fa7-8af4-5b0cef9a14c4?start_time=2026-12-05T03:26:37.727473Z)
- The candidate compound trace contains the registered check, staged diff inspection and summary. The French denial produced no tool execution. [Compound trace](https://smith.langchain.com/o/eab63011-5d92-4419-b269-35f306acbd72/projects/p/bae442ab-97bc-4fa9-bcf1-e86713a6c49b/trace/01a2443d-6734-76d0-99e6-c9d460a3b84a/run/01a2443d-6734-76d0-99e6-c9d460a3b84a?start_time=2026-12-05T03:26:44.532633Z) · [Denial trace](https://smith.langchain.com/o/eab63011-5d92-4419-b269-35f306acbd72/projects/p/bae442ab-97bc-4fa9-bcf1-e86713a6c49b/trace/01a2443d-55b3-796d-a15a-f0fe3591e27c/run/01a2443d-55b3-796d-a15a-f0fe3591e27c?start_time=2026-12-05T03:26:40.051396Z)
- Early 24-case runs in this implementation were `37463676-a266-43f4-ae46-1f59f20d4a69` and `dc3a0ea2-6fc5-4e7f-a4c5-d6eecd47633d`. Both passed. The SDK added Git author and remote metadata to the first project. Those fields were removed and read back. The experiment runner now disables automatic Git metadata collection. Hosted traces used synthetic content only. Ordinary runtime tracing stayed disabled. The 100-case suite and holdout ran locally.

## Voice and native acceptance

The installed-build room test identified a reproducible failure. “Ordinary” followed by “stop talking” failed three times, while “stop talking” alone worked. The fix recognizes an explicit stop at the end of the utterance and retains a subsequent speech segment while an earlier one is being recognized. A real VAD, cached multilingual recognizer and Kokoro passed six controlled audio cases. Ordinary speech, a negated command and the assistant’s own echo preserved playback. The standalone and prefixed English stop command and French stop command silenced it. The written answer and active task survived every trial.

The offline voice check transcribed “What is 2 plus 3?”, received “5” from local Qwen and synthesized 0.73 seconds of speech. The final run took 4.07 seconds with zero attempted off-machine Python connections. A separate regression held the recognizer busy on “ordinary” and delivered “stop talking” as a second segment. The queued command silenced the current answer while preserving its text.

Ruff, strict mypy on 56 source modules, all 224 backend tests, three frontend tests, the TypeScript/Vite build, locked Cargo check and the relocated-backend smoke test passed on Windows. Windows fixtures passed lost-connection recovery, a native fixture viewer, three saved and rehearsed routines, selection changes, an interrupted pack, stale Git approval and per-job descendant cancellation. macOS, Linux X11 and Wayland native installs/permissions, multi-monitor focus and DPI, suspend/resume, noisy rooms and real-user retention still need independent runs. The release plan’s physical latency and frame-rate targets also remain unverified. The checked boxes in the [roadmap](../../ROADMAP.md) distinguish verified behavior from these release gates.

## Reproduction

The backend commands below use the interpreter in the uv-managed development environment. The actual CUDA development sync was `uv sync --locked --dev --no-group cpu --extra cuda`. On Windows the direct interpreter was `.venv/Scripts/python`. The staged desktop package was synced separately with its locked CPU dependencies.

```text
# backend/
python -m tests.evaluation.run --mode deterministic --output ../.tools/vnext-package-deterministic
python -m tests.evaluation.run --mode ollama --release --output ../.tools/vnext-package-candidate
python -m tests.evaluation.run --mode ollama --reserved --repetitions 3 --output ../.tools/vnext-package-holdout
python -m tests.evaluation.run --mode experiment --label vnext-windows-candidate
python -m tests.evaluation.offline_voice
python -m tests.evaluation.playback_corpus
python -m tests.evaluation.workspace_walkthrough --playwright <installed Playwright package.json>
python -m pytest -p no:cacheprovider --basetemp ../.tools/vnext-verified-package -q --tb=short
ruff check .
mypy src

# frontend/
npm test
npm run build

# frontend/src-tauri/
cargo check --locked

# repository root, then frontend/
backend/.venv/Scripts/python scripts/stage_desktop.py
backend/.venv/Scripts/python scripts/check_desktop.py
cd frontend
npm run tauri build -- --config src-tauri/tauri.desktop.conf.json --bundles nsis
```

The Windows x64 NSIS installer is 992,689,052 bytes with SHA-256 `501af00fc825e37cb1ef3c0881486ef91bc71aeb6adb8757ee0e7c634d3977fc`. Its bundled runtime ID is `14e09f005809964a7676f3939ed1affe354600c96b0b0671cc16c1d850bf0681`. [Local installer](../../frontend/src-tauri/target/release/bundle/nsis/EchoHUD_0.1.0_x64-setup.exe)

