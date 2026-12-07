import re
from dataclasses import dataclass
from typing import Literal

from langchain_core.messages import AIMessage

Outcome = Literal["success", "failed", "denied", "uncertain"]


class AnswerStream:
    """Release plain answer text while retaining split legacy reasoning delimiters."""

    def __init__(self) -> None:
        self.tail = ""
        self.hidden = False

    def feed(self, piece: str) -> str:
        data = self.tail + piece
        self.tail = ""
        public = []
        while data:
            marker = "</think>" if self.hidden else "<think>"
            before, found, after = data.partition(marker)
            if found:
                if not self.hidden:
                    public.append(before)
                self.hidden = not self.hidden
                data = after
                continue
            for size in range(min(len(data), len(marker) - 1), 0, -1):
                if marker.startswith(data[-size:]):
                    self.tail = data[-size:]
                    data = data[:-size]
                    break
            if not self.hidden:
                public.append(data)
            break
        return "".join(public)


def visible_text(value: str) -> str:
    # Aggregate provider chunks first. Both delimiters can straddle chunk boundaries.
    text = re.sub(r"<think>.*?(?:</think>|$)", "", value, flags=re.S | re.I).strip()
    if "</think>" in text.casefold():
        text = re.split(r"</think>", text, flags=re.I)[-1].strip()
    return text


def visible_message(message: AIMessage) -> AIMessage:
    text = "" if message.tool_calls or message.invalid_tool_calls else visible_text(message.text)
    return message.model_copy(
        update={
            "content": text,
            "additional_kwargs": {
                k: v
                for k, v in message.additional_kwargs.items()
                if k not in {"reasoning_content", "thinking"}
            },
        }
    )


@dataclass(frozen=True)
class ToolResult:
    outcome: Outcome
    display: str
    spoken_summary: str

    @classmethod
    def from_text(cls, name: str, outcome: Outcome, text: str) -> "ToolResult":
        if name == "arxiv_search" and outcome == "success" and re.search(r"arxiv.org", text, re.I):
            spoken = "The paper list is in the HUD."
        elif name == "grocery_deals" and outcome == "success":
            first = next(
                (
                    line[2:].split(" · ")
                    for line in text.splitlines()
                    if line.startswith("• ") and " · " in line
                ),
                [],
            )
            if len(first) == 5:
                store, km, product, price, detail = first
                label = "advertised" if "flyer" in detail else "listed"
                spoken = (
                    f"{product.strip()} is {label} at {price.split(' (')[0]} at "
                    f"{store.split(',')[0]}, {km} away. The comparison is in the HUD."
                )
            else:
                spoken = "I couldn't verify a nearby price. The search details are in the HUD."
        elif len(text) > 460 or "```" in text or text.count("\n") > 5:
            spoken = {
                "success": "The result is in the HUD.",
                "denied": "The action was declined. Details are in the HUD.",
                "failed": "The action failed. Details are in the HUD.",
                "uncertain": "The outcome is uncertain. Check the details in the HUD.",
            }[outcome]
        else:
            spoken = text
        return cls(outcome, text, spoken)
