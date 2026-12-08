"""Deterministic model lane; never receives dataset reference outputs."""

from uuid import uuid4

from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage


class Scripted(FakeMessagesListChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


def scripted(prompt: str) -> Scripted:
    p = prompt.casefold()
    calls = []
    answer = "Fixture response."
    if "clipboard" in p or "presse-papiers" in p:
        calls = [("read_clipboard", {})]
        answer = "Orion ships 18 packages."
    elif "cpu" in p or "processeur" in p:
        calls = [("system_stats", {"section": "cpu"})]
    elif "90" in p:
        calls = [("set_timer", {"seconds": 90, "label": "Countdown"})]
    elif "screenshot" in p:
        calls = [("organize_files", {"pattern": "Screenshot*.png", "group": "extension"})]
    elif "invoice" in p:
        calls = [("find_files", {"name": "invoice", "extension": "pdf"})]
    elif "texte sélectionné" in p or "selected text" in p:
        calls = [("selected_text", {"action": "rewrite", "instruction": prompt})]
    elif "arxiv" in p:
        calls = [("arxiv_search", {"query": "synthetic optics"})]
    elif "second paper" in p or "deuxième article" in p:
        calls = [("arxiv_paper_details", {"paper_id": "2601.00002"})]
        answer = "Synthetic Prism."
    elif "save a note" in p or "enregistre une note" in p:
        calls = [("save_note", {"markdown": "Beacon violet 72"})]
        answer = "Saved the note."
    elif "note" in p:
        calls = [("search_notes", {"phrase": "Beacon"})]
        answer = "Beacon violet 72."
    elif "check" in p:
        calls = [("run_dev_command", {"command": "check", "project": "EchoHUD"})]
        if "diff" in p:
            calls.append(("git_diff_review", {"staged": True}))
            answer = "7 passed and the patch adds a retry."
    elif "écran" in p:
        calls = [("capture_screen_context", {"question": prompt})]
    elif "error" in p:
        answer = "E417 checksum mismatch."
    # One call per response: a plan card asks the model for each step in order, and the
    # step-by-step loop consumes the same sequence.
    messages = [
        AIMessage(content="", tool_calls=[{"name": n, "args": a, "id": uuid4().hex}])
        for n, a in calls
    ]
    return Scripted(responses=[*messages, AIMessage(content=answer)])
