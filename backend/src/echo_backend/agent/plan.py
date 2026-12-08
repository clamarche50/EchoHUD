"""Plan cards: a compound request is proposed as one validated list of tool calls.

The model proposes one call per requested step. Every call is validated against the
registry before anything is shown: the tool must belong to its step, its arguments must
match the tool schema and the per-call safety policy must not block it. One blocked step
fails the whole plan. The user then approves all steps, removes some, or asks to approve
them one at a time; every executed step that has an inverse joins the turn's undo batch.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from langchain_core.messages import ToolCall
from pydantic import BaseModel, ValidationError

from echo_backend.agent.obligations import Step
from echo_backend.protocol import PlanStep
from echo_backend.tools.policy import Risk
from echo_backend.tools.registry import Entry

MAX_PLAN_STEPS = 8


@dataclass(frozen=True)
class PlannedCall:
    index: int
    instruction: str
    call: ToolCall
    summary: str
    risk: Risk
    undoable: bool


def check_call(step: Step, call: ToolCall, registry: Mapping[str, Entry]) -> str | None:
    """Why a proposed call is invalid, or None when it may be shown in a plan."""
    entry = registry.get(call["name"])
    if entry is None:
        return f"{call['name']} is not an available tool"
    if not step.accepts(call["name"], call["args"]):
        return f"{call['name']} does not perform “{step.instruction}”"
    schema = entry.tool.args_schema
    if isinstance(schema, type) and issubclass(schema, BaseModel):
        try:
            schema.model_validate(call["args"])
        except ValidationError as exc:
            field = ".".join(str(p) for p in exc.errors()[0]["loc"]) or "arguments"
            return f"{call['name']} has an invalid {field}"
    return None


def describe_args(args: Mapping[str, Any]) -> str:
    shown = [
        f"{k}={v}" if len(str(v)) <= 40 else f"{k}={str(v)[:37]}…"
        for k, v in args.items()
        if v not in ("", None, [], {})
    ]
    return ", ".join(shown)


def step_line(planned: PlannedCall) -> str:
    flags = []
    if planned.risk == Risk.CONFIRM:
        flags.append("needs approval")
    if planned.risk == Risk.CONFIRM and not planned.undoable:
        flags.append("not undoable")
    suffix = f" ({', '.join(flags)})" if flags else ""
    return f"{planned.index + 1}. {planned.summary}{suffix}"


def plan_summary(planned: list[PlannedCall]) -> str:
    return "Plan:\n" + "\n".join(step_line(p) for p in planned)


def plan_steps(planned: list[PlannedCall]) -> list[PlanStep]:
    return [
        PlanStep(
            index=p.index,
            tool=p.call["name"],
            summary=p.summary[:300],
            risk="confirm" if p.risk == Risk.CONFIRM else "safe",
            undoable=p.undoable,
        )
        for p in planned
    ]
