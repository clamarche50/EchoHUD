"""Fixed synthetic cases for the requests EchoHUD answers without the model.

Undo, memory and routine commands are intercepted before the agent, so a false trigger would
silently replace an ordinary request. Each table pairs requests that must trigger with near
misses that must reach the model unchanged.
"""

import pytest

from echo_backend.agent.deixis import ReferenceSources, deictic, resolve_reference
from echo_backend.agent.facts import explicit_fact, forget_request, noticed_fact, recall_request
from echo_backend.companion import APPROVALS, DENIALS, spoken_answer
from echo_backend.tools.undo import undo_request
from echo_backend.voice_routines import forget_request as forget_routine
from echo_backend.voice_routines import save_request as save_routine


@pytest.mark.parametrize(
    ("prompt", "wanted"),
    [
        ("Undo that.", True),
        ("Undo everything you just did", True),
        ("Revert the last change", True),
        ("Annule ça", True),
        ("How do I undo a git commit?", False),
        ("Explain how revert works in Git", False),
        ("Annule la réunion de demain", False),
        ("Don't undo that", False),
    ],
)
def test_undo_intent(prompt: str, wanted: bool) -> None:
    assert undo_request(prompt) is wanted


@pytest.mark.parametrize(
    ("prompt", "kind", "value"),
    [
        ("Remember that my dentist is Dr. Roy", "remember", "my dentist is Dr. Roy"),
        ("Souviens-toi que je préfère le thé", "remember", "je préfère le thé"),
        ("Forget that my dentist is Dr. Roy", "forget", "my dentist is Dr. Roy"),
        ("What do you remember about me?", "recall", ""),
        ("What do you know about Project Falcon?", "recall", "Project Falcon"),
        ("Do you remember the meeting time?", None, None),
        ("Remind me to call Sam at 3", None, None),
        ("Forget it, open Chrome instead", None, None),
    ],
)
def test_memory_intents(prompt: str, kind: str | None, value: str | None) -> None:
    found = {
        "remember": explicit_fact(prompt),
        "forget": forget_request(prompt),
        "recall": recall_request(prompt),
    }
    hits = {k: v for k, v in found.items() if v is not None}
    assert hits == ({} if kind is None else {kind: value})


@pytest.mark.parametrize(
    ("prompt", "fact"),
    [
        ("Dana is my manager. Send her the report.", "Dana is my manager"),
        ("I prefer dark mode in every app", "I prefer dark mode in every app"),
        ("The web repo uses pnpm, run the tests", "The web repo uses pnpm"),
        ("Is Dana my manager?", None),
        ("Remember that Dana is my manager", None),  # Explicit: stored directly, no card.
        ("Open the manager dashboard", None),
    ],
)
def test_suggested_facts(prompt: str, fact: str | None) -> None:
    assert noticed_fact(prompt) == fact


@pytest.mark.parametrize(
    ("prompt", "save", "forget"),
    [
        ("Save that as Start my day", "Start my day", None),
        ("Enregistre ça comme routine Démarrage", "Démarrage", None),
        ("Delete the routine Start my day", None, "Start my day"),
        ("Save the file as report.pdf", None, None),
        ("Save this document", None, None),
    ],
)
def test_routine_intents(prompt: str, save: str | None, forget: str | None) -> None:
    assert (save_routine(prompt), forget_routine(prompt)) == (save, forget)


@pytest.mark.parametrize(
    ("spoken", "approves", "denies"),
    [
        ("Yes, confirm.", True, False),
        ("Oui, je confirme.", True, False),
        ("Cancel!", False, True),
        ("Yes but change the title", False, False),
        ("Confirm the meeting with Sam?", False, False),
    ],
)
def test_spoken_confirmation(spoken: str, approves: bool, denies: bool) -> None:
    answer = spoken_answer(spoken)
    assert (answer in APPROVALS, answer in DENIALS) == (approves, denies)


@pytest.mark.parametrize(
    ("prompt", "recent", "sources", "kind"),
    [
        ("Translate this", False, ReferenceSources(selection_app="Notepad.exe"), "selection"),
        (
            "Summarize this",
            False,
            ReferenceSources(window_title="Q3 plan.docx - Word", window_app="WINWORD.EXE"),
            "window",
        ),
        ("Explain what's this error", True, ReferenceSources(vision=True), "pointer"),
        ("Translate what I copied", False, ReferenceSources(), "clipboard"),
        ("Explain that", True, ReferenceSources(window_title="x"), None),  # Continues the chat.
    ],
)
def test_this_awareness(
    prompt: str, recent: bool, sources: ReferenceSources, kind: str | None
) -> None:
    referent = resolve_reference(prompt, sources) if deictic(prompt, recent_turn=recent) else None
    assert (referent.kind if referent else None) == kind
