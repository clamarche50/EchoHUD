"""Resolve references to papers against the list actually presented in a recent turn."""

import re
from collections.abc import Iterator, Sequence

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

CONTEXT_TURNS = 8
PAPER_URL = re.compile(r"https?://arxiv\.org/abs/([\w.-]+(?:/[0-9]+)?(?:v\d+)?)", re.I)
ORDINAL = re.compile(
    r"\b(first|second|third|fourth|fifth)(?:\s+(?:one|paper|result|article)\b"
    r"|(?=\s*(?:[.?!,]|$|on the list|from the list)))"
    r"|(?:#|\bnumber\s+|\bpaper\s+|\bresult\s+)(one|two|three|four|five|\d{1,2})\b"
    r"|\b(\d{1,2})(?:st|nd|rd|th)\b"
    r"|\b(premier|deuxième|second|troisième|quatrième|cinquième)"
    r"(?:\s+(?:article|résultat)|(?=\s+de (?:la|cette) liste)|(?=[.!?,]|$))"
    r"|\bnuméro\s+(un|deux|trois|quatre|cinq|\d{1,2})\b",
    re.I,
)


def paper_list(result: str) -> tuple[str, list[str]]:
    """Number the same records the search tool returned and preserve their exact IDs."""
    ids = []
    blocks = result.split("\n\n")
    for i, block in enumerate(blocks):
        lines = block.splitlines()
        match = PAPER_URL.fullmatch(lines[1]) if len(lines) >= 2 else None
        if match:
            ids.append(match[1])
            blocks[i] = f"{len(ids)}. {block}"
    return "\n\n".join(blocks), ids


def recent_turns(history: Sequence[BaseMessage]) -> Iterator[list[BaseMessage]]:
    turn: list[BaseMessage] = []
    count = 0
    for message in reversed(history):
        if isinstance(message, HumanMessage):
            yield turn
            count += 1
            if count == CONTEXT_TURNS:
                return
            turn = []
        else:
            turn.append(message)


def legacy_ids(result: str, answer: str) -> list[str]:
    """Match an older numbered answer against its verified tool results in display order."""
    ids: list[str] = []
    entries = re.split(r"(?m)^\s*(\d+)[.)]\s+", answer)[1:]
    for number, entry in zip(entries[::2], entries[1::2], strict=True):
        if int(number) != len(ids) + 1:
            return []
        found = []
        for block in result.split("\n\n"):
            lines = block.splitlines()
            match = PAPER_URL.fullmatch(lines[1]) if len(lines) >= 2 else None
            if match and (lines[0].casefold() in entry.casefold() or lines[1] in entry):
                found.append(match[1])
        ids.append(found[0] if len(found) == 1 else "")
    return ids


def resolve_paper(prompt: str, history: Sequence[BaseMessage]) -> tuple[str, str] | None:
    """Return an exact lookup or clarification for a single research follow-up."""
    matches = list(ORDINAL.finditer(prompt))
    if len(matches) != 1 or re.search(r"\b(?:don't|not|instead of|pas|plutôt que)\b", prompt, re.I):
        return None
    if not re.search(
        r"detail|tell me|more about|pull up|look up|explain|summari[sz]e|\bopen\b|\bvisit\b|"
        r"previous list|last list|paper|article|abstract|author|first one|second one|third one|"
        r"détails|décris|explique|parle-moi|en savoir plus|résultat|cette liste",
        prompt,
        re.I,
    ):
        return None
    explicit = bool(re.search(r"\b(?:papers?|articles?|arxiv)\b", prompt, re.I))
    list_reference = bool(re.search(r"\b(?:previous|last) list\b", prompt, re.I))
    # Generic references need recent paper context. A newer non-paper list takes precedence.
    ids: list[str] = []
    for turn in recent_turns(history):
        answer = next((m for m in turn if isinstance(m, AIMessage) and not m.tool_calls), None)
        if answer and "paper_ids" in answer.additional_kwargs:
            ids = answer.additional_kwargs["paper_ids"]
            break
        search = next(
            (m for m in turn if isinstance(m, ToolMessage) and m.name == "arxiv_search"), None
        )
        if search:
            ids = legacy_ids(str(search.content), answer.text) if answer else []
            break
        if not explicit:
            if answer and re.search(r"(?m)^\s*1[.)] ", answer.text):
                return None
            if not list_reference and not any(
                isinstance(m, ToolMessage) and m.name == "arxiv_paper_details" for m in turn
            ):
                return None
    else:
        if not explicit:
            return None
    word = next(v for v in matches[0].groups() if v).lower()
    words = ("first", "second", "third", "fourth", "fifth")
    numbers = ("one", "two", "three", "four", "five")
    french = {"premier": 1, "deuxième": 2, "troisième": 3, "quatrième": 4, "cinquième": 5}
    rank = (french | {"un":1,"deux":2,"trois":3,"quatre":4,"cinq":5}).get(word)
    if rank is None:
        rank = (
            int(word) if word.isdigit() else (words if word in words else numbers).index(word) + 1
        )
    if 1 <= rank <= len(ids) and ids[rank - 1]:
        browser = re.search(
            r"\b(?:open|visit|launch|ouvre|visite)\b|\bin (?:google )?chrome\b", prompt, re.I
        )
        return ("open" if browser else "lookup"), ids[rank - 1]
    return "clarify", "Which paper did you mean? Please give me its title or arXiv ID."
