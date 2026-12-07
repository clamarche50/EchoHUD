# AGENTS.md — Engineering Contract for EchoHUD

## Project Mission
Build **EchoHUD**, an open-source, 100% local, cross-platform (Windows, Linux, macOS) AI desktop voice assistant featuring a minimalistic always-on-top audio spectrum HUD, configurable wake-word detection, local STT/TTS, and a LangGraph + MCP tool-calling agent.

## Non-Negotiable Architecture Rules
1. **Strict Process Separation:**
   - `/backend`: Python 3.11+ managed strictly via `uv`. Runs FastAPI + WebSocket server (`ws://127.0.0.1:8765/ws`), audio I/O, local ML models, and LangGraph.
   - `/frontend`: Tauri v2 + TypeScript + HTML5 Canvas (zero heavy UI frameworks; keep bundle minimal and 60fps).
   - Communication between `/backend` and `/frontend` MUST strictly adhere to the JSON schema defined in `backend/src/echo_backend/protocol.py` and mirrored in `frontend/src/ws_client.ts`.
2. **100% Local & Cross-Platform Compatibility:**
   - Never hardcode OS-specific paths (`C:\...` or `/home/...`). Always use `platformdirs` and `pathlib.Path`.
   - Auto-detect compute hardware (`cuda` -> `mps` -> `cpu`) with graceful fallbacks.
   - Never require cloud API keys to boot or run core voice/LLM loops.
3. **Code Quality & Typing:**
   - Python: Full type annotations (`mypy --strict` compatible), Pydantic v2 for configs and WebSocket payloads, async-first (`asyncio`), formatted/linted with `ruff`.
   - TypeScript: `strict: true` in `tsconfig.json`, no `any` types.
4. **Safety & Confirmation Gate:**
   - Any tool marked `requires_confirmation=True` (e.g., destructive shell commands, file deletions, external mutations) MUST pause graph execution and emit a `CONFIRMATION_REQUEST` event over WebSocket until approved via voice (`"yes"` / `"confirm"`) or UI click.

## Environment & Tooling Commands
- Install/sync backend dependencies: `cd backend && uv sync --dev`
- Run backend lint & typecheck: `cd backend && uv run ruff check . && uv run mypy src`
- Run backend unit tests: `cd backend && uv run pytest`
- Install frontend dependencies: `cd frontend && npm install`
- Typecheck & build frontend: `cd frontend && npm run build`

## Execution Protocol for Autonomous Runs
1. Read `ROADMAP.md` and identify the lowest-numbered incomplete milestone (`[ ]`).
2. Implement all deliverables for that milestone cleanly without leaving `TODO` stubs or placeholder pass blocks.
3. Run all verification commands listed in that milestone's **Acceptance Criteria**.
4. Fix any lint, type, or test failures before marking the milestone `[x]` in `ROADMAP.md`.
5. Never mock away broken core logic in production modules; mocks belong strictly inside `backend/tests/`.

## Real-Time LangGraph Execution Telemetry:
- The agent runner MUST use `graph.astream_events(..., version="v2")` and emit structured `ActivityEvent` updates over WebSocket for every graph node and tool transition (`Thinking...`, `Executing cmd: <script>...`, `Analyzing...`, `Synthesizing...`).
- Tool argument previews in `ActivityEvent.step.label` MUST be truncated to 48 characters and strip sensitive environment secrets.

## Agentic AI Development Protocol

### Documentation

- Use langchain-docs MCP for framework architecture,
  implementation patterns, and official tutorials.
- Use langchain-reference MCP to verify exact API
  signatures, parameters, classes, and return types.
- Use Context7 for other libraries and dependencies.
- Verify compatibility with installed package versions.
- Do not invent framework APIs or use deprecated
  interfaces without explicit justification.

### Architecture

- Prefer deterministic code when reasoning is unnecessary.
- Use LangGraph for stateful, multi-step agent workflows.
- Define explicit, typed state schemas.
- Implement checkpointing where persistence is required.
- Implement human-in-the-loop approval for sensitive actions.
- Enforce execution limits, retries, and cost budgets.
- Design nodes and tools to be independently testable.

### Observability

- Use LangSmith for execution tracing when authorized.
- Track model calls, tool calls, latency, errors, and cost.
- Use LangSmith MCP to investigate failed executions.
- Never transmit secrets or unauthorized client data
  to external observability services.

### Evaluation

- Establish evaluation datasets before optimizing agents.
- Test individual nodes and complete workflows.
- Evaluate correctness, tool selection, groundedness,
  latency, and token consumption.
- Implement regression tests for discovered failures.
- Do not declare implementation complete solely because
  the agent produces a plausible response.

### Development Loop

1. Retrieve relevant official documentation.
2. Design or review the architecture.
3. Implement the smallest testable change.
4. Execute unit and integration tests.
5. Inspect available runtime traces.
6. Diagnose and correct failures.
7. Run regression evaluations.
8. Document implementation decisions and limitations.

For agent routing, approval, grounding or streaming changes, keep deterministic CI offline and compare
the fixed synthetic cases before and after the change. For authorized hosted runs, inspect failed
episodes and their child runs with LangSmith MCP. Record dataset version, experiment IDs, and
fixture versus native coverage. See `docs/LANGSMITH_EVALUATION.md`.
