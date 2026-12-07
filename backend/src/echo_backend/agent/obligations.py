"""Bounded, ordered steps for explicit compound desktop requests."""

import re
from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class Step:
    instruction: str
    tools: frozenset[str]
    supported: bool = True

    def accepts(self, name: str, args: Mapping[str, object]) -> bool:
        if name not in self.tools:
            return False
        if name == "project_task":
            return args.get("action") == "check"
        if name == "run_dev_command":
            return args.get("command", "check") == "check"
        if name == "git_diff_review" and re.search(r"staged|index", self.instruction, re.I):
            return args.get("staged", True) is True
        return True


_TOOLS = (
    (
        r"(?:run|exécute|lance)\b.*\b(?:checks?|tests?|vérifications?)\b",
        ("run_dev_command", "project_task"),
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
    r"envoie|enregistre|supprime|renomme|déplace|crée)\b)",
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
