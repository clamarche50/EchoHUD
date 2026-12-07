"""Verified identities in the order in which a tool displayed them."""

import re
from collections.abc import Sequence
from typing import TypedDict

from langchain_core.messages import AIMessage, BaseMessage

from echo_backend.agent.paper_context import recent_turns


class Resource(TypedDict):
    kind: str
    title: str
    target: str
    card_id: str


class DisplayedList(str):
    resources: list[Resource]
    revision: str

    def __new__(
        cls, revision: str, resources: list[Resource], *, heading: str = ""
    ) -> "DisplayedList":
        body = "\n".join(f"{i}. {item['target']}" for i, item in enumerate(resources, 1))
        if heading and body:
            body = heading + "\n" + body
        result = super().__new__(cls, body or "No files matched those clues.")
        result.resources = resources
        result.revision = revision
        return result


_RANKS = (
    ("first", "premier", "première"),
    ("second", "deuxième"),
    ("third", "troisième"),
    ("fourth", "quatrième"),
    ("fifth", "cinquième"),
)
_ORDINAL = re.compile(
    r"\b(first|second|third|fourth|fifth|premier|première|deuxième|troisième|quatrième|cinquième)"
    r"(?:\s+(one|file|fichier|résultat|result))?(?=\s*(?:[.!?]|$))|#([1-9]\d?)\s*[.!?]*$",
    re.I,
)


def displayed_reference(prompt: str, history: Sequence[BaseMessage]) -> str | None:
    text = prompt.strip()
    match = _ORDINAL.search(text)
    if not match or re.search(
        r"\b(?:paper|article|arxiv|instead|not|pas|instead of)\b", prompt, re.I
    ):
        return None
    if not re.fullmatch(
        r"(?:(?:please )?(?:which (?:one )?(?:was|is)|what (?:was|is)|open|show(?: me)?|"
        r"tell me (?:more )?about|give me details (?:about|on)|I meant|ouvre|affiche|"
        r"montre(?:-moi)?|quel (?:est|était))\s+)?(?:(?:the|le|la|result|file|fichier)\s+)?",
        text[: match.start()],
        re.I,
    ):
        return None
    rank = (
        int(match[3])
        if match[3]
        else next(i for i, words in enumerate(_RANKS, 1) if match[1].casefold() in words)
    )
    # An ordinal refers to the last displayed result, never to a different task or an
    # earlier list hidden behind a newer answer. Paper references use their existing resolver.
    latest = next(recent_turns(history), [])
    answer = next((m for m in latest if isinstance(m, AIMessage) and not m.tool_calls), None)
    if answer and "paper_ids" in answer.additional_kwargs:
        return None
    elements = answer.additional_kwargs.get("resources") if answer else None
    if not isinstance(elements, list) or not 1 <= rank <= len(elements):
        return "Which displayed item did you mean? Please give its name or repeat the search."
    resource = elements[rank - 1]
    if not isinstance(resource, dict) or resource.get("kind") != "file":
        return "Which file did you mean? Please give its name."
    reply = f"Result {rank} in that search was {resource['target']}."
    if re.search(r"\b(open|show|ouvre|affiche)\b", prompt, re.I):
        reply += " Use its HUD card to open it, or run a fresh search if the preview expired."
    return reply
