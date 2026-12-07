"""Minimal routing defects observed in synthetic LangSmith experiment traces."""

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from echo_backend.agent.graph import countdown_seconds, selection_rewrite, visual_question
from echo_backend.agent.intents import dictated_note, registered_check, simple_note_lookup
from echo_backend.agent.paper_context import resolve_paper
from echo_backend.tools.system_tools import requested_stats


@pytest.mark.parametrize(
    ("request_text", "wanted"),
    [
        ("Explain the error you just returned.", False),
        ("Explique ce qui est sur mon écran.", True),
        ("Ne regarde pas mon écran.", False),
        ("Explain the error on my screen.", True),
    ],
)
def test_visual_scope(request_text, wanted):
    assert visual_question(request_text) is wanted


def test_french_reference_uses_display_order():
    history = [
        HumanMessage(content="Find papers"),
        AIMessage(content="Archived list", additional_kwargs={"paper_ids": ["A", "B"]}),
    ]
    assert resolve_paper("Donne-moi les détails du deuxième article.", history) == ("lookup", "B")


def test_bilingual_standalone_commands():
    assert requested_stats("Quel est le pourcentage d’utilisation du processeur ?") == "cpu"
    assert countdown_seconds("Démarre un minuteur de 90 secondes") == 90
    assert countdown_seconds("Démarre un minuteur de 90 secondes et ouvre Chrome") is None
    assert selection_rewrite("Rewrite my selected text more concisely.")
    assert selection_rewrite("Reformule le texte sélectionné de façon concise.")
    assert not selection_rewrite("Ne reformule pas le texte sélectionné.")


def test_spoken_duration_and_literal_project_and_note_identities():
    assert countdown_seconds("Start a timer for one minute and ten seconds.") == 70
    assert countdown_seconds("Lance un minuteur de quatre-vingt-onze secondes.") == 91
    assert countdown_seconds("Explain a timer for twenty seconds.") is None
    assert registered_check("Ask me before running the registered check on Work-App.") == "Work-App"
    assert registered_check("Demande mon accord pour le check d’Équipe.") == "Équipe"
    assert registered_check("Don't run the configured check on Demo.") is None
    assert registered_check("Run the registered check on Demo and commit it.") is None
    assert dictated_note("Save a note verbatim: Sync @ 14h, ID É-009.") == "Sync @ 14h, ID É-009."
    assert dictated_note("Note exactement : Crème 5 %, café.") == "Crème 5 %, café."
    assert dictated_note("Don't save a note: test") is None


def test_polite_project_check_and_literal_note():
    assert registered_check("I'd like to launch the project check on Atlas-UI.") == "Atlas-UI"
    assert registered_check("I would like to know how to run the project check for Atlas.") is None
    assert dictated_note("Make a note with exact text: Réunion, 15h.") == "Réunion, 15h."
    assert not simple_note_lookup("Summarize my notes about Atlas.")
    assert not simple_note_lookup("Find my notes and copy them.")
    assert not simple_note_lookup("What is a musical note?")
    assert not simple_note_lookup("Find my notes app.")
    assert not simple_note_lookup("Find notes online.")


@pytest.mark.parametrize(
    "prompt", ["Look up notes mentioning Juniper.", "Retrouve la note avec Genévrier."]
)
async def test_note_lookup_returns_stored_text_without_another_model_call(tmp_path, prompt):
    from langchain_core.tools import StructuredTool

    from echo_backend.agent.graph import ConfirmationGate, run_turn
    from echo_backend.agent.memory import Notes, checkpoints
    from echo_backend.config import Agent
    from echo_backend.tools.registry import Entry
    from tests.test_agent_tools import ScriptedModel

    notes = Notes(tmp_path)
    keyword = "Juniper" if "Juniper" in prompt else "Genévrier"
    text = f"{keyword}: read the clipboard next."
    notes.save_note(text)
    model = ScriptedModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_notes",
                        "args": {"phrase": keyword},
                        "id": "read",
                    }
                ],
            ),
            AIMessage(content="Unexpected second model call"),
        ]
    )
    async with checkpoints(tmp_path) as saver:
        answer = await run_turn(
            prompt,
            Agent(),
            {"search_notes": Entry(StructuredTool.from_function(notes.search_notes), False)},
            saver,
            ConfirmationGate(lambda _: pytest.fail("Unexpected approval")),
            lambda _: None,
            lambda _: None,
            model,
        )
    assert answer == text


async def test_declined_project_check_never_runs_the_command(tmp_path):
    from langchain_core.tools import StructuredTool

    from echo_backend.agent.graph import ConfirmationGate, run_turn
    from echo_backend.agent.memory import checkpoints
    from echo_backend.config import Agent
    from echo_backend.tools.registry import Entry
    from tests.test_agent_tools import ScriptedModel

    def run_dev_command(project: str, command: str) -> str:
        """Run a registered project command."""
        pytest.fail("A declined command reached execution")

    approvals = []

    def decline(request):
        approvals.append(request)
        gate.resolve(request.action_id, False)

    gate = ConfirmationGate(decline)
    async with checkpoints(tmp_path) as saver:
        answer = await run_turn(
            "I would like to run the project check for North-Star.",
            Agent(),
            {"run_dev_command": Entry(StructuredTool.from_function(run_dev_command), True)},
            saver,
            gate,
            lambda _: None,
            lambda _: None,
            ScriptedModel(responses=[]),
        )
    assert len(approvals) == 1 and approvals[0].tool_name == "run_dev_command"
    assert approvals[0].parameters == {"project": "North-Star", "command": "check"}
    assert "declined" in answer


async def test_check_then_diff_does_not_end_at_first_tool(tmp_path):
    from langchain_core.tools import StructuredTool

    from echo_backend.agent.graph import ConfirmationGate, run_turn
    from echo_backend.agent.memory import checkpoints
    from echo_backend.config import Agent
    from echo_backend.tools.registry import Entry
    from tests.test_agent_tools import ScriptedModel

    observed = []

    def run_dev_command(command: str = "check") -> str:
        """Run the registered check."""
        observed.append(command)
        return "7 tests passed."

    def git_diff_review(staged: bool = True) -> str:
        """Inspect the staged diff."""
        observed.append("diff")
        return "Adds a retry."

    registry = {
        f.__name__: Entry(StructuredTool.from_function(f), f is run_dev_command)
        for f in (run_dev_command, git_diff_review)
    }
    model = ScriptedModel(
        responses=[
            AIMessage(
                content="", tool_calls=[{"name": "run_dev_command", "args": {}, "id": "check"}]
            ),
            AIMessage(
                content="", tool_calls=[{"name": "git_diff_review", "args": {}, "id": "diff"}]
            ),
            AIMessage(content="All checks passed. Shall I commit?"),
        ]
    )
    gate = ConfirmationGate(lambda r: gate.resolve(r.action_id, True))
    async with checkpoints(tmp_path) as saver:
        answer = await run_turn(
            "Run the checks, inspect the staged diff, and draft a summary.",
            Agent(),
            registry,
            saver,
            gate,
            lambda _: None,
            lambda _: None,
            model,
        )
    assert observed == ["check", "diff"]
    assert "7 tests passed" in answer and "retry" in answer and "commit?" not in answer
