"""Bounded, ordered steps for explicit compound desktop requests."""

import re
from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class Step:
    instruction: str
    tools: frozenset[str]
    supported: bool = True
    # A saved routine step names its exact tool call; only the tool name is checked here.
    exact: bool = False

    def accepts(self, name: str, args: Mapping[str, object]) -> bool:
        if name not in self.tools:
            return False
        if self.exact:
            return True
        if name == "project_task":
            if _CHECKS.search(self.instruction):
                return args.get("action") == "check"
            return args.get("action") == "restore"
        if name == "window_layout":
            return args.get("action") in {"restore", "arrange", "save"}
        if name == "window_control":
            return args.get("action") in {"minimize", "focus"}
        if name == "run_dev_command":
            return args.get("command", "check") == "check"
        if name == "git_diff_review" and re.search(r"staged|index", self.instruction, re.I):
            return args.get("staged", True) is True
        return True


_CHECKS = re.compile(r"\b(?:checks?|tests?|vérifications?)\b", re.I)
_TOOLS = (
    (
        r"(?:run|exécute|lance)\b.*\b(?:checks?|tests?|vérifications?)\b",
        ("run_dev_command", "project_task"),
    ),
    (r"(?:open|restore|set up|reopen|ouvre|restaure)\b.*\b(?:project|projet)\b", ("project_task",)),
    (
        r"(?:restore|arrange|save|tile|restaure|enregistre)\b.*\b(?:layout|windows|disposition|"
        r"fenêtres)\b",
        ("window_layout",),
    ),
    (r"(?:minimi[sz]e|focus|réduis)\b.*\b(?:window|fenêtre|\w+)\b", ("window_control",)),
    (r"(?:remind me|set a reminder|rappelle-moi|crée un rappel)\b", ("set_reminder",)),
    (r"(?:copy|copie)\b.*\b(?:clipboard|presse-papiers)\b", ("write_clipboard",)),
    (r"(?:prepare|get ready for|prépare)\b.*\b(?:meeting|réunion)\b", ("prepare_meeting",)),
    (
        r"(?:mute|unmute|pause|resume|coupe|baisse|monte|turn (?:up|down))\b.*"
        r"\b(?:sound|audio|music|volume|playback|son|musique)\b",
        ("media_control",),
    ),
    (r"(?:inspect|review|inspecte|examine)\b.*\b(?:diff|patch)\b", ("git_diff_review",)),
    (r"(?:set|start|démarre|lance)\b.*\b(?:timer|minuteur)\b", ("set_timer",)),
    (r"(?:check|show|read|affiche|vérifie)\b.*\b(?:cpu|gpu|ram|processeur)\b", ("system_stats",)),
    (r"(?:open|ouvre)\b.*\b(?:chrome|browser|navigateur)\b", ("open_chrome",)),
    (r"(?:find|locate|trouve|cherche)\b.*\b(?:files?|fichiers?|pdf)\b", ("find_files",)),
)
_OUTPUT = re.compile(r"^(?:draft|summari[sz]e|résume|rédige|tell me|explain|explique)\b", re.I)
_SPLIT = re.compile(
    r"(?:,\s*(?:(?:and|then|et|puis)\s+)*|\s+(?:and then|then|and|et puis|puis|et)\s+)"
    r"(?=(?:run|exécute|lance|inspect|review|inspecte|examine|set|start|démarre|check|"
    r"show|read|affiche|vérifie|open|ouvre|find|locate|trouve|cherche|draft|summari[sz]e|"
    r"résume|rédige|tell me|explain|explique|send|email|save|delete|rename|move|create|"
    r"envoie|enregistre|supprime|renomme|déplace|crée|restore|reopen|arrange|tile|mute|unmute|"
    r"pause|minimi[sz]e|focus|remind me|copy|prepare|get ready|turn (?:up|down)|restaure|"
    r"réduis|rappelle-moi|copie|prépare|coupe|baisse|monte)\b)",
    re.I,
)


def requested_steps(prompt: str) -> tuple[Step, ...]:
    clauses = _SPLIT.split(prompt.strip().removeprefix("Please ").removeprefix("please "))
    if len(clauses) < 2:
        return ()
    steps: list[Step] = []
    for clause in clauses:
        names = next((names for pattern, names in _TOOLS if re.match(pattern, clause, re.I)), ())
        if not steps and not names:
            return ()  # E.g. conjunctions inside dictated note content.
        steps.append(Step(clause, frozenset(names), bool(names or _OUTPUT.match(clause))))
    return tuple(steps)
