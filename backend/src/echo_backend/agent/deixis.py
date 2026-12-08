"""Resolve "this", "that", "here" and "these" to something on the desktop.

Order, for a request without an earlier referent:
1. the selection in the pinned native editor (read only after the usual content approval),
2. a fresh HUD result, when the request acts on content ("send this to Sam"),
3. a crop around the mouse pointer, for questions, when the model has vision,
4. the clipboard, when the request mentions copied content (read after approval),
5. the active window's title and application,
6. the most recent HUD result.

The plan put the HUD result last; acting on a result shown seconds ago is far more likely to
mean that result than whatever sits under the pointer, so a fresh card ranks second.
Every resolution is announced as a one-line "Using: ..." chip so a wrong guess is visible.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from time import time
from typing import Literal

Kind = Literal["selection", "card", "pointer", "clipboard", "window"]
FRESH_CARD_SEC = 120

_STRONG = re.compile(
    r"\b(?:this|these|here|ceci|ça|ca|ces|ici|ce texte|cette (?:phrase|ligne|erreur|image|page|"
    r"partie|section|fenêtre)|ce (?:mot|passage|paragraphe|graphique|message|bouton))\b"
    r"(?!\s+(?:morning|afternoon|evening|week|weekend|month|year|time|matin|soir|semaine|"
    r"mois|année|fois|is how|way)\b)",
    re.I,
)
_WEAK = re.compile(r"\b(?:it|that|those|cela)\b", re.I)
# "What I copied" names the clipboard without a demonstrative.
_COPIED_REFERENCE = re.compile(
    r"\b(?:what I(?:'ve| have)? (?:just )?copied|ce que j['’]ai (?:copié|copiée)|"
    r"my clipboard|mon presse-papiers)\b",
    re.I,
)
_IDIOMS = re.compile(
    r"\b(?:like this|like that|here(?:'s| is| are)|over here|in here|this one|that one|"
    r"come here|is it|that's all|that is all|for that matter|after that|before that|"
    r"so that|now that|ça va|comme ça|comme ceci)\b",
    re.I,
)
_ACTION = re.compile(
    r"^(?:please\s+)?(?:send|share|forward|email|mail|copy|save|paste|keep|store|pin|post|"
    r"envoie|partage|transfère|copie|enregistre|garde|colle)\b",
    re.I,
)
_QUESTION = re.compile(
    r"^(?:please\s+)?(?:what|what's|who|which|why|how|explain|describe|translate|read|define|"
    r"summari[sz]e|is|does|qu['’]est-ce|que|qui|quel|quelle|pourquoi|comment|explique|"
    r"décris|traduis|lis|résume|définis)\b",
    re.I,
)
_COPIED = re.compile(r"\b(?:copied|clipboard|copié|copiée|presse-papiers)\b", re.I)


@dataclass(frozen=True)
class Referent:
    kind: Kind
    label: str
    text: str = ""


@dataclass
class ReferenceSources:
    """What the runtime knows at the start of a turn, without reading any private content."""

    selection_app: str | None = None
    window_title: str = ""
    window_app: str = ""
    last_card: tuple[str, str, float] | None = None  # title, body, shown at (epoch seconds)
    vision: bool = False
    announce: Callable[[Referent], None] = field(default=lambda _: None)


def deictic(prompt: str, *, recent_turn: bool) -> bool:
    """Does the request point at something without naming it?

    "This"/"these"/"here" point at the desktop. "It"/"that" usually continue the
    conversation, so they only count when there was no recent turn to refer to.
    """
    text = _IDIOMS.sub(" ", prompt)
    if _STRONG.search(text) or _COPIED_REFERENCE.search(text):
        return True
    return not recent_turn and bool(_WEAK.search(text)) and len(prompt.split()) <= 12


def resolve_reference(
    prompt: str, sources: ReferenceSources, *, now: float | None = None
) -> Referent | None:
    now = time() if now is None else now
    request = prompt.strip()
    if sources.selection_app:
        return Referent("selection", f"the selected text in {sources.selection_app}")
    card = sources.last_card
    fresh = card is not None and now - card[2] <= FRESH_CARD_SEC
    if card and fresh and _ACTION.match(request):
        return Referent("card", f"the HUD result “{card[0][:60]}”", f"{card[0]}\n{card[1]}")
    if sources.vision and _QUESTION.match(request) and not _COPIED.search(request):
        return Referent("pointer", "the screen area around your mouse pointer")
    if _COPIED.search(request):
        return Referent("clipboard", "your clipboard")
    if sources.window_title:
        app = f" ({sources.window_app})" if sources.window_app else ""
        return Referent(
            "window",
            f"the active window “{sources.window_title[:60]}”{app}",
            f"Active window title: {sources.window_title}\nApplication: {sources.window_app}",
        )
    if card:
        return Referent("card", f"the HUD result “{card[0][:60]}”", f"{card[0]}\n{card[1]}")
    return None


def selection_action(prompt: str) -> str:
    """The selected_text action matching a deictic request."""
    if re.search(r"\b(?:translate|traduis|traduire)\b", prompt, re.I):
        return "translate"
    if re.search(r"\b(?:summari[sz]e|résume|tl;?dr)\b", prompt, re.I):
        return "summarize"
    if re.search(r"\b(?:error|exception|traceback|stack trace|erreur)\b", prompt, re.I):
        return "explain_error"
    return "read"
