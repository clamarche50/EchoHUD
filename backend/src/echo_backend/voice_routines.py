"""Teach-by-voice routines: "Save that as Start my day" turns recent tool calls into a routine.

A routine is data, never code: an ordered list of registry tool calls with optional
`{name=default}` parameters, stored in `routines.yaml` in the config folder. Running a routine
always goes through a plan card, so it gets the same validation, per-step safety policy,
approval and undo as a spoken compound request. Triggers (a phrase, a daily time, an app
starting, a monitor count, a Wi-Fi network) only propose the plan; they never approve it.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Literal

import yaml
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from pydantic import BaseModel, Field, ValidationError

from echo_backend.watchers.bus import (
    AppStarted,
    ClockTick,
    DesktopEvent,
    MonitorsChanged,
    NetworkJoined,
)

NOT_REPLAYABLE = frozenset(
    {
        "ask_clarification",
        "start_dictation",
        "capture_screen_context",
        "selected_text",
        "read_clipboard",
        "show_result",
        "recall_search",
        "work_bookmark",
    }
)
MAX_STEPS = 8
PARAMETER = re.compile(r"\{(\w{1,30})(?:=([^{}]{0,200}))?\}")


class RoutineStep(BaseModel):
    tool: str = Field(min_length=1, max_length=120)
    args: dict[str, Any] = Field(default_factory=dict)


class Trigger(BaseModel):
    kind: Literal["time", "app", "monitors", "wifi"]
    value: str = Field(min_length=1, max_length=120)


class VoiceRoutine(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    phrases: list[str] = Field(default_factory=list, max_length=5)
    steps: list[RoutineStep] = Field(min_length=1, max_length=MAX_STEPS)
    triggers: list[Trigger] = Field(default_factory=list, max_length=4)

    def parameters(self) -> dict[str, str]:
        found: dict[str, str] = {}
        for step in self.steps:
            for match in PARAMETER.finditer(json.dumps(step.args, ensure_ascii=False)):
                found.setdefault(match[1], match[2] or "")
        return found

    def calls(self, values: dict[str, str] | None = None) -> list[RoutineStep]:
        """Steps with parameters replaced by spoken values or their defaults."""
        chosen = {**self.parameters(), **(values or {})}

        def fill(value: Any) -> Any:
            if isinstance(value, str):
                whole = PARAMETER.fullmatch(value)
                if whole:
                    return chosen.get(whole[1], "")
                return PARAMETER.sub(lambda m: chosen.get(m[1], ""), value)
            if isinstance(value, list):
                return [fill(v) for v in value]
            if isinstance(value, dict):
                return {k: fill(v) for k, v in value.items()}
            return value

        return [RoutineStep(tool=s.tool, args=fill(s.args)) for s in self.steps]


class RoutineFile(BaseModel):
    routines: list[VoiceRoutine] = Field(default_factory=list, max_length=50)


_SAVE = re.compile(
    r"(?:please\s+)?(?:save|remember|store|enregistre|mémorise|garde)\s+"
    r"(?:that|this|it|what we (?:just )?did|ça|cela|ce qu['’]on (?:vient de faire|a fait))\s+"
    r"(?:as|like|comme|sous le nom)\s+(?:(?:a|the|la|une)\s+)?(?:routine\s+)?"
    r"[\"“«]?(?P<name>[^\"”»]{1,60}?)[\"”»]?[.!]*",
    re.I,
)
_FORGET = re.compile(
    r"(?:delete|remove|forget|supprime|oublie)\s+(?:the\s+|la\s+)?routine\s+"
    r"[\"“«]?(?P<name>[^\"”»]{1,60}?)[\"”»]?[.!]*",
    re.I,
)


def save_request(prompt: str) -> str | None:
    match = _SAVE.fullmatch(prompt.strip())
    return match["name"].strip() if match else None


def forget_request(prompt: str) -> str | None:
    match = _FORGET.fullmatch(prompt.strip())
    return match["name"].strip() if match else None


def normalize(text: str) -> str:
    return " ".join(re.findall(r"[\w']+", text.casefold()))


def recent_calls(history: Sequence[BaseMessage], registry: set[str]) -> list[RoutineStep]:
    """Successful replayable calls from the latest turns, oldest first.

    Walks back turn by turn and stops at the first turn without a successful call, so a
    routine is "what we just did", not everything in the conversation.
    """
    turns: list[list[BaseMessage]] = []
    for message in history:
        if isinstance(message, HumanMessage):
            turns.append([])
        if turns:
            turns[-1].append(message)
    collected: list[list[RoutineStep]] = []
    for turn in reversed(turns[-6:]):
        outcomes = {
            m.tool_call_id: m.additional_kwargs.get("outcome", m.status)
            for m in turn
            if isinstance(m, ToolMessage)
        }
        steps = [
            RoutineStep(tool=call["name"], args=dict(call["args"]))
            for m in turn
            if isinstance(m, AIMessage)
            for call in m.tool_calls
            if call["name"] in registry
            and call["name"] not in NOT_REPLAYABLE
            and outcomes.get(call["id"] or "") == "success"
        ]
        if not steps:
            break
        collected.insert(0, steps)
    flat = [step for steps in collected for step in steps]
    return flat[-MAX_STEPS:]


def draft(name: str, steps: list[RoutineStep]) -> str:
    """The editable card text the user reviews before saving."""
    lines = [
        f"Routine: {name}",
        f"Say: {name}",
        "When: ",
        "Steps:",
        *(
            f"{i}. {s.tool} {json.dumps(s.args, ensure_ascii=False)}"
            for i, s in enumerate(steps, 1)
        ),
        "",
        "Make a value a parameter with {name=default}, e.g. {project=Website}.",
        "When accepts: time 08:30, app Teams.exe, monitors 2 or wifi Office.",
    ]
    return "\n".join(lines)


def parse(text: str) -> VoiceRoutine:
    """Parse an edited draft. Raises ValueError with a message for the user."""
    fields: dict[str, Any] = {"phrases": [], "steps": [], "triggers": []}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("Make a value", "When accepts")):
            continue
        if line.lower().startswith("routine:"):
            fields["name"] = line.split(":", 1)[1].strip()
        elif line.lower().startswith("say:"):
            fields["phrases"] = [p.strip() for p in line.split(":", 1)[1].split("|") if p.strip()]
        elif line.lower().startswith("when:"):
            for part in filter(None, (p.strip() for p in line.split(":", 1)[1].split("|"))):
                kind, _, value = part.partition(" ")
                if kind not in {"time", "app", "monitors", "wifi"} or not value.strip():
                    raise ValueError(f"Unknown trigger “{part}”.")
                if kind == "time" and not re.fullmatch(
                    r"(?:[01]?\d|2[0-3]):[0-5]\d", value.strip()
                ):
                    raise ValueError("Write times as HH:MM, e.g. time 08:30.")
                fields["triggers"].append({"kind": kind, "value": value.strip()})
        elif match := re.fullmatch(r"\d+\.\s*([\w.-]+)\s*(\{.*\})?", line):
            try:
                args = json.loads(match[2]) if match[2] else {}
            except json.JSONDecodeError as exc:
                raise ValueError(f"Step “{line[:40]}” has invalid arguments.") from exc
            if not isinstance(args, dict):
                raise ValueError(f"Step “{line[:40]}” needs named arguments.")
            fields["steps"].append({"tool": match[1], "args": args})
        elif line.lower() != "steps:":
            raise ValueError(f"I don't understand the line “{line[:40]}”.")
    try:
        routine = VoiceRoutine.model_validate(fields)
    except ValidationError as exc:
        where = ".".join(str(p) for p in exc.errors()[0]["loc"])
        raise ValueError(f"Check the routine's {where or 'fields'}.") from exc
    if not routine.phrases:
        routine.phrases = [routine.name]
    return routine


class RoutineStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> list[VoiceRoutine]:
        if not self.path.is_file():
            return []
        data = yaml.safe_load(self.path.read_text(encoding="utf-8")) or {}
        return RoutineFile.model_validate(data).routines

    def save(self, routines: list[VoiceRoutine]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        body = yaml.safe_dump(
            RoutineFile(routines=routines).model_dump(mode="json"),
            sort_keys=False,
            allow_unicode=True,
        )
        with NamedTemporaryFile(
            "w", dir=self.path.parent, delete=False, encoding="utf-8", suffix=".tmp"
        ) as out:
            out.write("# EchoHUD voice routines. Every run is shown as a plan card first.\n")
            out.write(body)
        Path(out.name).replace(self.path)

    def put(self, routine: VoiceRoutine) -> None:
        others = [r for r in self.load() if normalize(r.name) != normalize(routine.name)]
        if len(others) >= 50:
            raise ValueError("Remove a routine before adding another.")
        self.save([*others, routine])

    def remove(self, name: str) -> bool:
        routines = self.load()
        kept = [r for r in routines if normalize(r.name) != normalize(name)]
        if len(kept) == len(routines):
            return False
        self.save(kept)
        return True

    def match_phrase(self, prompt: str) -> tuple[VoiceRoutine, dict[str, str]] | None:
        """A routine invoked by voice: its phrase, optionally prefixed by "run"/"lance" and
        followed by "with <parameter> <value>" pairs."""
        words = re.findall(r"[\w']+", prompt)
        lowered = [w.casefold() for w in words]
        fillers = {"please", "run", "do", "lance", "exécute", "fais"}
        offsets = [0]
        while offsets[-1] < len(lowered) and lowered[offsets[-1]] in fillers:
            offsets.append(offsets[-1] + 1)
        for routine in self.load():
            names = routine.parameters()
            for phrase in routine.phrases:
                key = normalize(phrase).split()
                for start in offsets:
                    end = start + len(key)
                    if lowered[start:end] != key:
                        continue
                    if end == len(lowered):
                        return routine, {}
                    if lowered[end] not in {"with", "avec"}:
                        continue
                    rest, values = words[end + 1 :], {}
                    for i, word in enumerate(rest[:-1]):
                        if word.casefold() in names:
                            value = []
                            for token in rest[i + 1 :]:
                                if token.casefold() in names or token.casefold() in {"and", "et"}:
                                    break
                                value.append(token)
                            values[word.casefold()] = " ".join(value)
                    return routine, values
        return None

    def triggered_by(self, event: DesktopEvent) -> list[VoiceRoutine]:
        matches = []
        for routine in self.load():
            for trigger in routine.triggers:
                value = trigger.value.casefold()
                if (
                    (
                        trigger.kind == "time"
                        and isinstance(event, ClockTick)
                        and f"{event.local:%H:%M}" == trigger.value.zfill(5)
                    )
                    or (
                        trigger.kind == "app"
                        and isinstance(event, AppStarted)
                        and event.app.casefold() == value
                    )
                    or (
                        trigger.kind == "monitors"
                        and isinstance(event, MonitorsChanged)
                        and str(event.count) == value
                    )
                    or (
                        trigger.kind == "wifi"
                        and isinstance(event, NetworkJoined)
                        and event.ssid.casefold() == value
                    )
                ):
                    matches.append(routine)
                    break
        return matches

    def trigger_kinds(self) -> set[type[DesktopEvent]]:
        kinds: dict[str, type[DesktopEvent]] = {
            "time": ClockTick,
            "app": AppStarted,
            "monitors": MonitorsChanged,
            "wifi": NetworkJoined,
        }
        return {kinds[t.kind] for r in self.load() for t in r.triggers}
