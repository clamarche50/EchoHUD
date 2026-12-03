import asyncio
import json
import os
import re
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime, timedelta
from pathlib import PureWindowsPath
from time import monotonic
from typing import Any, Literal
from uuid import uuid4

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import Runnable, RunnableConfig
from langchain_core.tools import BaseTool
from langchain_ollama import ChatOllama
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, MessagesState, StateGraph
from ollama import ResponseError
from tzlocal import get_localzone

from echo_backend import calendar_accounts
from echo_backend.agent.paper_context import CONTEXT_TURNS, paper_list, resolve_paper
from echo_backend.config import Agent
from echo_backend.protocol import ActivityEvent, ActivityStep, ConfirmationEvent
from echo_backend.tools import calendar_tools
from echo_backend.tools.arxiv import SearchUnavailable
from echo_backend.tools.registry import Entry

SECRET = re.compile(r"key|secret|token|passw|credential|authorization|cookie", re.I)


class ContextWindowExceeded(Exception):
    """The current request exceeds the model's context even with history reduced."""


def redact(value: str) -> str:
    for key, secret in os.environ.items():
        if SECRET.search(key) and secret:
            value = value.replace(secret, "[redacted]")
    return re.sub(r"(?i)(bearer\s+|(?:token|key|password|secret)=)[^\s,]+", "[redacted]", value)


def safe_args(args: Mapping[str, Any]) -> str:
    def clean(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: "[redacted]" if SECRET.search(k) else clean(v) for k, v in value.items()}
        if isinstance(value, list):
            return [clean(item) for item in value]
        return redact(value) if isinstance(value, str) else value

    return json.dumps(clean(args), ensure_ascii=False)


def tool_label(name: str, args: Mapping[str, Any]) -> str:
    if name == "run_script":
        filename = PureWindowsPath(str(args.get("script", ""))).name
        return redact("Executing cmd: " + filename)[:45] + "..."
    return redact("Executing " + name)[:45] + "..."


class ConfirmationGate:
    def __init__(self, notify: Callable[[ConfirmationEvent], None]) -> None:
        self.notify = notify
        self.pending: ConfirmationEvent | None = None
        self.answer: asyncio.Future[bool] | None = None

    async def ask(self, tool: str, args: Mapping[str, Any], *, summary: str | None = None) -> bool:
        if self.pending:
            raise RuntimeError("Another confirmation is pending")
        request = ConfirmationEvent(
            action_id=uuid4().hex, tool_name=tool, summary=summary or f"{tool} {safe_args(args)}"
        )
        self.pending = request
        self.answer = asyncio.get_running_loop().create_future()
        try:
            self.notify(request)
            async with asyncio.timeout(90):
                return await self.answer
        except TimeoutError:
            return False
        finally:
            self.pending = None
            self.answer = None

    def resolve(self, action_id: str, approved: bool) -> bool:
        if (
            self.pending
            and self.pending.action_id == action_id
            and self.answer
            and not self.answer.done()
        ):
            self.answer.set_result(approved)
            return True
        return False


class ActivityStream:
    def __init__(self, publish: Callable[[ActivityEvent], None]) -> None:
        self.publish = publish
        self.active: dict[str, tuple[float, str, str]] = {}

    def handle(self, event: Mapping[str, Any]) -> None:
        kind = event["event"]
        name, run = event["name"], str(event["run_id"])
        node = event.get("metadata", {}).get("langgraph_node", "")
        if kind == "on_tool_start":
            label = tool_label(name, event["data"].get("input", {}))
        elif kind == "on_chat_model_start":
            label = "Synthesizing..." if node == "synthesize" else "Thinking..."
        elif kind == "on_chain_start" and name in ("agent", "tools", "synthesize"):
            label = {
                "agent": "Thinking...",
                "tools": "Analyzing...",
                "synthesize": "Synthesizing...",
            }[name]
        elif run in self.active and kind.endswith(("_end", "_error")):
            self.finish(run, "error" if kind.endswith("_error") else "done")
            return
        else:
            return
        self.active[run] = (monotonic(), node or name, label)
        self.publish(ActivityEvent(step=ActivityStep(step_id=run, node=node or name, label=label)))

    def finish(self, run: str, status: Literal["done", "error"]) -> None:
        start, node, label = self.active.pop(run)
        self.publish(
            ActivityEvent(
                step=ActivityStep(
                    step_id=run,
                    node=node,
                    label=label,
                    status=status,
                    elapsed_ms=round((monotonic() - start) * 1000),
                )
            )
        )


def ollama(config: Agent) -> BaseChatModel:
    return ChatOllama(
        reasoning=False,
        model=config.llm_model,
        base_url=config.ollama_base_url,
        temperature=config.temperature,
    )


def prompt_window(messages: Sequence[BaseMessage], limit: int) -> list[BaseMessage]:
    """Fit recent complete turns into the model prompt without altering the checkpoint."""
    turns: list[list[BaseMessage]] = []
    for message in messages:
        if isinstance(message, HumanMessage):
            turns.append([])
        if turns:
            turns[-1].append(message)
    if not turns:
        return []

    def cost(turn: list[BaseMessage]) -> int:
        return sum(
            40
            + len(str(m.content))
            + (len(json.dumps(m.tool_calls, ensure_ascii=False)) if isinstance(m, AIMessage) else 0)
            for m in turn
        )

    current = turns.pop()
    remaining = limit - cost(current)
    if remaining < 0:
        # Keep the question and the latest tool exchange, including all sibling results.
        last_call = next(
            (
                i
                for i in range(len(current) - 1, 0, -1)
                if isinstance(current[i], AIMessage) and getattr(current[i], "tool_calls", [])
            ),
            len(current),
        )
        current = [current[0], *current[last_call:]]
        share = max(128, limit // len(current) - 100)
        return [
            m.model_copy(update={"content": m.content[:share] + " […]"})
            if isinstance(m, ToolMessage) and isinstance(m.content, str) and len(m.content) > share
            else m
            for m in current
        ]
    for turn in reversed(turns[-CONTEXT_TURNS:]):
        if cost(turn) > remaining:
            # Tool payloads can dwarf the answer the user actually heard.
            answer = turn[-1]
            if not (
                isinstance(answer, AIMessage)
                and not answer.tool_calls
                and any(isinstance(m, ToolMessage) for m in turn)
            ):
                break
            share = (remaining - 100) // 2
            if share < 64:
                break
            turn = [
                HumanMessage(content=str(turn[0].content)[:share]),
                AIMessage(content=answer.text[:share]),
            ]
        remaining -= cost(turn)
        current = turn + current
    return current


def countdown_seconds(prompt: str) -> int | None:
    """Recognize a standalone timer command; leave compound requests to the planner."""
    words = ["one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]
    duration = (
        r"(\d{1,5}|" + "|".join(words) + r")[\s-]*(seconds?|secs?|minutes?|mins?|hours?|hrs?)"
    )
    noun = r"(?:countdown(?: timer)?|timer)"
    command = re.sub(
        r"^(?:please )?(?:start|set)(?: up)? (?:a |an |the )?",
        "",
        prompt.lower().strip().rstrip(".!?"),
    )
    for pattern in (noun + r" (?:for |of )?" + duration, duration + " " + noun):
        match = re.fullmatch(pattern, command)
        if match:
            amount, unit = match.groups()
            count = int(amount) if amount.isdigit() else words.index(amount) + 1
            seconds = count * {"s": 1, "m": 60, "h": 3600}[unit[0]]
            if 1 <= seconds <= 86400:
                return seconds
    return None


def calendar_date_issue(prompt: str, args: Mapping[str, Any], today: date) -> str | None:
    days = re.findall(r"\b(day after tomorrow|tomorrow|today)\b", prompt.casefold())
    if len(days) != 1:
        return None
    expected = today + timedelta(days={"today": 0, "tomorrow": 1, "day after tomorrow": 2}[days[0]])
    try:
        start = datetime.fromisoformat(str(args.get("start")))
    except ValueError:
        start = None
    if start is None or start.tzinfo is None or start.astimezone().date() != expected:
        return f"No event was saved. For {days[0]}, retry with local date {expected.isoformat()}."
    return None


def local_meeting_range(prompt: str, today: date) -> tuple[datetime, datetime] | None:
    # Only infer a local range for the common, unqualified relative-day phrasing.
    if not re.search(r"\b(teams|google meet)\b", prompt, re.I):
        return None
    clock = r"(1[0-2]|0?[1-9])(?::([0-5]\d))?\s*(am|pm)"
    match = re.search(
        rf"\b(today|tomorrow|day after tomorrow)\s+from\s+{clock}\s+to\s+{clock}"
        r"(?=\s*(?:[.!?]?$|(?:and\s+)?invite\b))",
        prompt,
        re.I,
    )
    if not match or re.search(
        r"\b(?:time\s*zone|time in|time|UTC|GMT|[ECMP][SD]T)\b", prompt, re.I
    ):
        return None
    day, h1, m1, a1, h2, m2, a2 = match.groups()
    target = today + timedelta(
        days={"today": 0, "tomorrow": 1, "day after tomorrow": 2}[day.lower()]
    )

    def stamp(h: str, m: str | None, period: str) -> datetime:
        return datetime(
            target.year,
            target.month,
            target.day,
            int(h) % 12 + 12 * (period.lower() == "pm"),
            int(m or 0),
            tzinfo=get_localzone(),
        )

    begin, finish = stamp(h1, m1, a1), stamp(h2, m2, a2)
    return (begin, finish) if begin < finish else None


def selection_rewrite(prompt: str) -> bool:
    request = prompt.strip().casefold().rstrip(".!?")
    return bool(
        re.fullmatch(
            r"(?:(?:hey[,]? )?jarvis[,]? )?(?:(?:can|could|would) you )?(?:please )?"
            r"(?:make|rewrite|rephrase|edit|polish) "
            r"(?:(?:the|my|this|that) (?:selected|highlighted) (?:text|paragraph|passage|sentence)"
            r"|(?:the |my )?selection|(?:this|that) (?:text|paragraph|passage|sentence))"
            r"(?: (?:sound |feel |read |a (?:little|bit) |more |to be |to sound )*"
            r"(?:friendly|friendlier|professional|polite|clearer|shorter|concise|formal|casual))?"
            r"(?:,? please)?",
            request,
        )
    )


async def run_turn(
    prompt: str,
    settings: Agent,
    registry: dict[str, Entry],
    saver: AsyncSqliteSaver,
    gate: ConfirmationGate,
    activity: Callable[[ActivityEvent], None],
    token: Callable[[str], None],
    model: BaseChatModel | None = None,
) -> str:
    llm = model or ollama(settings)
    tools: Sequence[BaseTool] = [entry.tool for entry in registry.values()]
    seconds = countdown_seconds(prompt) if "set_timer" in registry else None
    now = datetime.now().astimezone()
    calendar_context = (
        f" The user's local time is {now.isoformat(timespec='minutes')} ({now.tzname()})."
        " Resolve relative calendar dates from this time. Report the saved date, time,"
        " and destination from the tool result. Only claim a write after a successful tool call."
        " Use calendar_create with meeting=teams or google_meet for video meetings. If the"
        " platform is unclear, ask which one. Use only invitee addresses supplied by the user;"
        " ask for missing addresses if guests are named. Never invent an address or join link."
    )
    local_range = local_meeting_range(prompt, now.date())
    if local_range:
        begin, finish = local_range
        calendar_context += (
            f" For this request use start={begin.isoformat()} and end={finish.isoformat()}"
            " unless the user explicitly specified a different time zone."
        )

    async def invoke(
        runnable: Runnable[Any, BaseMessage],
        system: SystemMessage,
        state: MessagesState,
        config: RunnableConfig,
    ) -> BaseMessage:
        # Token counts vary by language, loaded model and installed tool schemas. If Ollama
        # rejects the estimate, shrink the prompt before retrying the model (never the tools).
        previous_window: list[BaseMessage] | None = None
        for limit in (6500, 3000, 1000):
            window = prompt_window(state["messages"], limit)
            if previous_window == window:
                continue
            previous_window = window
            try:
                return await runnable.ainvoke([system, *window], config)
            except ResponseError as exc:
                if exc.status_code != 400 or "context length" not in exc.error.lower():
                    raise
        raise ContextWindowExceeded

    async def agent(state: MessagesState, config: RunnableConfig) -> dict[str, list[BaseMessage]]:
        if followup is not None:
            action, value = followup
            if action == "clarify":
                parts.append(value)
                token(value)
                return {"messages": [AIMessage(content=value)]}
            call = AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "open_chrome" if action == "open" else "arxiv_paper_details",
                        "args": {
                            "url": "https://arxiv.org/abs/" + value,
                            "new_window": "new window" in prompt.casefold(),
                        }
                        if action == "open"
                        else {"paper_id": value},
                        "id": uuid4().hex,
                    }
                ],
            )
            return {"messages": [call]}
        rewrite = "selected_text" in registry and selection_rewrite(prompt)
        if seconds is not None or rewrite:
            call = AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "selected_text" if rewrite else "set_timer",
                        "args": {"action": "rewrite", "instruction": prompt}
                        if rewrite
                        else {"seconds": seconds, "label": "Countdown"},
                        "id": uuid4().hex,
                    }
                ],
            )
            return {"messages": [call]}
        system = SystemMessage(
            content=settings.system_prompt
            + calendar_context
            + " For current conditions and forecasts use weather_forecast; leave unspecified"
            " location and time empty. Use destination-local dates and times. Use open_chrome"
            " for requests to launch Chrome or visit a website."
            + " For requests about highlighted text in an app, call selected_text. "
            "Use the clipboard only when the user requests clipboard content."
        )
        message = await invoke(llm.bind_tools(tools), system, state, config)
        if not isinstance(message, AIMessage) or not (message.tool_calls or message.text):
            return {"messages": []}
        if not message.tool_calls:
            parts.append(message.text)
            token(message.text)
        return {"messages": [message]}

    def route(state: MessagesState) -> Literal["tools", "synthesize", "__end__"]:
        last = state["messages"][-1]
        if isinstance(last, AIMessage):
            return "tools" if last.tool_calls else "__end__"
        return "synthesize"

    async def execute(state: MessagesState, config: RunnableConfig) -> dict[str, list[BaseMessage]]:
        last = state["messages"][-1]
        assert isinstance(last, AIMessage)
        results: list[BaseMessage] = []
        for call in last.tool_calls:
            entry = registry.get(call["name"])
            args = call["args"]
            outcome: Literal["success", "failed", "denied", "uncertain"] = "failed"
            approval_summary = (
                "Search arXiv for papers. If arXiv is unavailable, send the topic to DataCite.\n"
                + safe_args(args)
                if call["name"] == "arxiv_search"
                else None
            )
            if call["name"] == "weather_forecast":
                locator = (
                    "Resolve the location with Open-Meteo."
                    if args.get("location")
                    else "Estimate this device's location from its public IP with ipwho.is."
                )
                approval_summary = (
                    f"{locator} Send coordinates to Open-Meteo for the forecast, or to "
                    f"MET Norway if Open-Meteo is rate-limited.\n{safe_args(args)}"
                )
            if call["name"] == "arxiv_paper_details":
                approval_summary = (
                    "Fetch the paper's abstract and authors from arXiv.\n" + safe_args(args)
                )
            if entry and entry.preview:
                preview = entry.preview(args)
                if preview:
                    approval_summary = redact(preview)
            if entry is None:
                result = "Unknown tool."
            elif call["name"] == "calendar_create" and (
                issue := calendar_date_issue(prompt, args, now.date())
            ):
                result = issue
            elif call["name"] == "calendar_create":
                try:
                    if (
                        args.get("meeting")
                        and local_range
                        and calendar_tools.event_times(args.get("start", ""), args.get("end", ""))
                        != local_range
                    ):
                        raise calendar_tools.CalendarWriteError(
                            "The proposed meeting time differs from the requested local time. "
                            "Please confirm the date, start, end and time zone."
                        )
                    destinations = calendar_accounts.accounts()
                    summary = calendar_tools.preview(**args, accounts=destinations)
                    if await gate.ask(call["name"], args, summary=summary):
                        context = calendar_tools.approved_accounts.set(destinations)
                        try:
                            result = str(await entry.tool.ainvoke(args, config=config))
                            outcome = "success"
                        finally:
                            calendar_tools.approved_accounts.reset(context)
                    else:
                        outcome = "denied"
                        result = "Calendar request declined or expired. No event was added."
                except calendar_tools.UnconfirmedWrite as exc:
                    outcome = "uncertain"
                    result = str(exc)
                except calendar_tools.CalendarWriteError as exc:
                    result = str(exc)
                except (TypeError, ValueError):
                    result = "Invalid appointment. Check the title, dates, and times."
                except Exception:
                    outcome = "uncertain"
                    result = "Calendar save unconfirmed. Check the calendar before retrying."
            elif entry.requires_confirmation and not await gate.ask(
                call["name"], args, summary=approval_summary
            ):
                result = "User declined or confirmation expired."
                outcome = "denied"
            else:
                try:
                    value = await entry.tool.ainvoke(args, config=config)
                    result = str(value)[:16000]
                    outcome = "success"
                except SearchUnavailable as exc:
                    result = str(exc)
                except (ValueError, OSError, TimeoutError) as exc:
                    detail = redact(str(exc))[:500] or type(exc).__name__
                    result = f"Could not complete {call['name']}: {detail}"
                except Exception as exc:
                    result = f"Tool failed ({type(exc).__name__})."
            results.append(
                ToolMessage(
                    content=result,
                    name=call["name"],
                    tool_call_id=call["id"] or uuid4().hex,
                    status="success" if outcome == "success" else "error",
                    additional_kwargs={"outcome": outcome},
                )
            )
        return {"messages": results}

    def direct_reply(state: MessagesState) -> bool:
        last = state["messages"][-1]
        if isinstance(last, ToolMessage) and last.name in {
            "selected_text",
            "open_chrome",
            "weather_forecast",
            "organize_files",
            "undo_file_organization",
            "set_reminder",
            "list_reminders",
            "prepare_meeting",
            "project_task",
            "find_files",
            "window_layout",
        }:
            caller = state["messages"][-2]
            if isinstance(caller, AIMessage) and len(caller.tool_calls) == 1:
                return True
        if (
            isinstance(last, ToolMessage)
            and last.name in {"arxiv_search", "arxiv_paper_details"}
            and (last.status == "error" or last.name == "arxiv_search" or followup is not None)
        ):
            caller = state["messages"][-2]
            return isinstance(caller, AIMessage) and len(caller.tool_calls) == 1
        return seconds is not None or (
            isinstance(last, ToolMessage)
            and last.name == "calendar_create"
            and not str(last.content).startswith("No event was saved. For ")
        )

    async def synthesize(
        state: MessagesState, config: RunnableConfig
    ) -> dict[str, list[BaseMessage]]:
        if direct_reply(state):
            last = state["messages"][-1]
            reply = str(last.content)
            answer = AIMessage(content=reply)
            if isinstance(last, ToolMessage) and last.name == "arxiv_search":
                reply, ids = paper_list(reply)
                answer = AIMessage(content=reply, additional_kwargs={"paper_ids": ids})
            parts.append(reply)
            token(reply)
            return {"messages": [answer]}
        result = await invoke(
            llm, SystemMessage(content=settings.system_prompt + calendar_context), state, config
        )
        return {"messages": [result]}

    builder = StateGraph(MessagesState)
    builder.add_node("agent", agent)
    builder.add_node("tools", execute)
    builder.add_node("synthesize", synthesize)
    builder.add_edge(START, "agent")
    builder.add_conditional_edges("agent", route)

    def after_tools(state: MessagesState) -> Literal["synthesize", "agent"]:
        if direct_reply(state):
            return "synthesize"
        return "agent"

    builder.add_conditional_edges("tools", after_tools)
    builder.add_edge("synthesize", END)
    graph = builder.compile(checkpointer=saver)
    config: RunnableConfig = {"configurable": {"thread_id": "desktop"}, "recursion_limit": 16}
    telemetry = ActivityStream(activity)
    parts: list[str] = []
    # Close unmatched calls from a previously interrupted turn without replaying their side effects.
    previous = await graph.aget_state(config)
    history = previous.values.get("messages", [])
    followup = resolve_paper(prompt, history) if "arxiv_paper_details" in registry else None
    replies: set[str] = set()
    repair: list[ToolMessage] = []
    for message in reversed(history):
        if isinstance(message, ToolMessage):
            replies.add(message.tool_call_id)
        elif isinstance(message, AIMessage):
            repair.extend(
                ToolMessage(
                    content="Turn interrupted. Outcome unknown.",
                    status="error",
                    tool_call_id=c["id"],
                )
                for c in message.tool_calls
                if c["id"] and c["id"] not in replies
            )
            break
        else:
            break
    inputs: MessagesState = {"messages": [*repair, HumanMessage(content=prompt)]}
    try:
        async for event in graph.astream_events(inputs, config, version="v2"):
            telemetry.handle(event)
            if event.get("metadata", {}).get("langgraph_node") != "synthesize":
                continue
            if event["event"] == "on_chat_model_stream":
                chunk = event["data"]["chunk"].content
                if isinstance(chunk, str) and chunk:
                    parts.append(chunk)
                    token(chunk)
            elif event["event"] == "on_chat_model_end" and not parts:
                final = event["data"]["output"].content
                if isinstance(final, str):
                    parts.append(final)
                    token(final)
    except ContextWindowExceeded:
        reply = "This request exceeds the model's context window. Please shorten the request."
        parts.append(reply)
        token(reply)
    finally:
        for run in list(telemetry.active):
            telemetry.finish(run, "error")
    return "".join(parts)
