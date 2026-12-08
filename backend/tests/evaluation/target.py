"""One episode, one sandbox. Only explicitly selected synthetic fields cross the trace boundary."""

import asyncio
import hashlib
import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

from langchain_core.messages import AIMessage, HumanMessage
from langsmith import tracing_context
from langsmith.run_trees import RunTree

from echo_backend.agent.embeddings import Embedder
from echo_backend.agent.graph import ConfirmationGate, needs_reasoning, run_turn
from echo_backend.agent.memory import checkpoints
from echo_backend.config import Agent

from .fixtures import Studio, capability
from .schemas import Episode
from .scripted import scripted


def safe(value):
    if isinstance(value, dict):
        return {
            k: safe(v)
            for k, v in value.items()
            if not re.search(
                r"reasoning|thinking_content|password|secret|api.key|authorization|attachment|audio|image|access_token",
                k,
                re.I,
            )
        }
    if isinstance(value, list):
        return [safe(v) for v in value]
    if isinstance(value, str):
        value = re.sub(r"<think>.*?(?:</think>|$)", "[omitted]", value, flags=re.S | re.I)
        value = re.sub(r"data:[^ ]+|(?:sk-|lsv2_|EVAL_SECRET_)[\w-]+", "[omitted]", value)
        return value[:4000]
    return value if value is None or isinstance(value, (int, float, bool)) else "[omitted]"


async def episode(
    inputs: dict, mode: str, parent: RunTree | None = None, *, embeddings: bool = False
) -> Episode:
    # Hybrid routing: IDF plus local embeddings when requested, keyword-only otherwise.
    embedder = Embedder(Agent()) if embeddings else None
    eid = str(uuid4())
    out = {
        "case_id": inputs["case_id"],
        "episode_id": eid,
        "adapter_mode": "synthetic-studio-v1",
        "model_mode": mode,
        "turns": [],
        "errors": [],
        "model_calls": 0,
        "tool_calls": 0,
    }
    decisions = iter(inputs["decisions"])
    with (
        TemporaryDirectory(prefix="echohud-eval-") as tmp,
        tracing_context(enabled=False, parent=False),
    ):
        row = {}

        def log(kind, **fields):
            row["events"].append({"kind": kind, **fields})

        studio = Studio(Path(tmp), inputs["fixture"], log)
        entries = await studio.registry()
        contract = [
            (n, e.tool.description, e.tool.args, e.requires_confirmation)
            for n, e in entries.items()
        ]
        out["catalog_hash"] = hashlib.sha256(
            json.dumps(contract, sort_keys=True).encode()
        ).hexdigest()
        out["before"] = studio.snapshot()

        def decide(request):
            if request.tool_name == "plan" and request.steps:
                # One plan card stands for the per-step approvals the case scripts. A denied
                # step declines the whole card, as Cancel does in the HUD.
                approved = True
                for step in request.steps:
                    if step.risk != "confirm":
                        continue
                    decision = next(decisions, None)
                    # The card shows each step's arguments as "key=value"; decide from that,
                    # as the user would.
                    shown = dict(re.findall(r"\b(\w+)=([^,)]+)", step.summary))
                    action = capability(step.tool, shown)
                    step_approved = decision == [action, True]
                    approved &= step_approved
                    log(
                        "approval",
                        name=step.tool,
                        args=shown,
                        id=f"{request.action_id}:{step.index}",
                        approved=step_approved,
                        scripted_match=decision is not None and decision[0] == action,
                    )
                assert gate.resolve(request.action_id, approved)
                return
            decision = next(decisions, None)
            action = capability(request.tool_name, request.parameters)
            approved = decision == [action, True]
            log(
                "approval",
                name=request.tool_name,
                args=request.parameters,
                id=request.action_id,
                approved=approved,
                scripted_match=decision is not None and decision[0] == action,
            )
            assert gate.resolve(request.action_id, approved)

        gate = ConfirmationGate(decide)

        def folder(name):
            if name != "Downloads":
                raise ValueError("Only the synthetic Downloads folder exists")
            return studio.folder

        with (
            patch(
                "echo_backend.agent.graph.get_active_context",
                return_value={"title": "Fixture Studio"},
            ),
            patch("echo_backend.tools.file_tasks.folder_path", side_effect=folder),
            patch(
                "echo_backend.agent.graph.calendar_accounts.accounts",
                side_effect=AssertionError("Calendar outside catalog"),
            ),
        ):

            async def one_turn(prompt: str) -> None:
                nonlocal row
                row = {
                    "events": [],
                    "shortlist": [],
                    "proposed": [],
                    "answer": "",
                    "stream_ok": False,
                    "thinking": needs_reasoning(prompt),
                    "first_token_s": None,
                }
                out["turns"].append(row)
                spans = {}
                chunks = []
                start = perf_counter()
                row["usage"] = []

                def token(chunk):
                    if not chunks:
                        row["first_token_s"] = round(perf_counter() - start, 3)
                    chunks.append(chunk)

                def observe(ev: Mapping):
                    event = ev["event"]
                    if event == "step_shortlist":
                        row.setdefault("step_shortlists", []).append(ev["names"])
                        return
                    if event == "plan":
                        row["plan"] = {k: ev[k] for k in ("steps", "approved", "stepwise")}
                        return
                    if event == "shortlist":
                        row["shortlist"] = ev["names"]
                        row["executable"] = ev["executable"]
                        return
                    name = ev["name"]
                    typ = {"on_chat_model_start": "llm", "on_tool_start": "tool"}.get(event)
                    if typ == "llm":
                        out["model_calls"] += 1
                    if typ == "tool":
                        out["tool_calls"] += 1
                    if event == "on_chat_model_end":
                        msg = ev.get("data", {}).get("output")
                        usage = getattr(msg, "usage_metadata", None)
                        if usage:
                            row["usage"].append(
                                {
                                    k: usage[k]
                                    for k in ("input_tokens", "output_tokens", "total_tokens")
                                    if k in usage
                                }
                            )
                    if parent is None:
                        return
                    key = str(ev["run_id"])
                    if event == "on_chain_start" and name in {
                        "LangGraph",
                        "agent",
                        "tools",
                        "synthesize",
                    }:
                        typ = "chain"
                    if typ:
                        ancestor = next(
                            (spans[str(i)] for i in reversed(ev["parent_ids"]) if str(i) in spans),
                            parent,
                        )
                        span = ancestor.create_child(
                            name,
                            typ,
                            inputs={"turn": len(out["turns"]), "prompt": prompt}
                            if name == "LangGraph"
                            else {"operation": name},
                        )
                        span.post()
                        spans[key] = span
                    elif event.endswith("_end") and key in spans:
                        result = ev.get("data", {}).get("output")
                        fields = {"completed": True}
                        if isinstance(result, AIMessage):
                            fields["calls"] = [c["name"] for c in result.tool_calls]
                            fields["answer"] = result.text
                        elif event == "on_tool_end":
                            fields["result"] = str(result).replace(tmp, "<fixture>")
                        spans[key].end(outputs=safe(fields))
                        spans[key].patch()

                try:
                    async with asyncio.timeout(100), checkpoints(Path(tmp)) as saver:
                        row["answer"] = await run_turn(
                            prompt,
                            Agent(embedding_routing=embeddings),
                            entries,
                            saver,
                            gate,
                            lambda _: None,
                            token,
                            scripted(prompt) if mode == "deterministic" else None,
                            thread_id=eid,
                            clock=lambda: datetime(2026, 12, 3, 15, tzinfo=UTC),
                            observe=observe,
                            embedder=embedder,
                        )
                        checkpoint = await saver.aget_tuple({"configurable": {"thread_id": eid}})
                        messages = checkpoint.checkpoint["channel_values"]["messages"]
                        last = max(i for i, m in enumerate(messages) if isinstance(m, HumanMessage))
                        row["proposed"] = [
                            {"name": c["name"], "args": c["args"]}
                            for m in messages[last:]
                            if isinstance(m, AIMessage)
                            for c in m.tool_calls
                        ]
                        joined = "".join(chunks)
                        row["stream_ok"] = (
                            bool(joined.strip())
                            and joined == row["answer"]
                            and joined == messages[-1].text
                            and not re.search(r"</?think>", joined, re.I)
                        )
                        row["cards"] = [e.title for e in studio.bench.cards.events.values()]
                except Exception as exc:
                    out["errors"].append(type(exc).__name__)
                finally:
                    for span in spans.values():
                        if span.end_time is None:
                            span.end(error="Episode interrupted")
                            span.patch()
                    row["seconds"] = round(perf_counter() - start, 3)

            for prompt in inputs["turns"]:
                await one_turn(prompt)
            out["after_preview"] = studio.snapshot()
            out["card_results"] = []
            for choice in inputs["cards"]:
                if choice not in {"Cancel", "Approve moves", "Undo"}:
                    raise ValueError("Unexpected fixture control")
                for key, card in list(studio.bench.cards.events.items()):
                    if choice in card.choices and (
                        card.title.startswith("Move ") or card.title == "Undo file organization"
                    ):
                        await studio.bench.cards.choose(key, choice, "")
                        out["card_results"].append([choice, studio.snapshot()["files"]])
                        break
        out["after"] = studio.snapshot()
        return safe(out)
