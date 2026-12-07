"""Per-call risk classification for the local tool registry."""

import re
from collections.abc import Mapping
from enum import StrEnum


class Risk(StrEnum):
    SAFE = "safe"
    CONFIRM = "confirm"
    BLOCKED = "blocked"


SENSITIVE = re.compile(
    r"(?:^|[/\\\s])(?:\.env(?:\.[^/\\\s]*)?|\.ssh|\.aws|\.gnupg|\.kube|\.netrc|"
    r"id_(?:rsa|ed25519)|calendar_clients\.json|(?:etc[/\\])?shadow|client_secret[^/\\]*|"
    r"credentials(?:\.\w+)?|[^/\\\s]+\.(?:pem|pfx|key))"
    r"(?=$|[/\\\s])",
    re.I,
)
GIT_EXCLUSIONS = [
    f":(exclude,glob,icase)**/{pattern}"
    for pattern in (
        ".env*",
        "*.pem",
        "*.pfx",
        "*.key",
        "id_rsa*",
        "id_ed25519*",
        "credentials*",
        "client_secret*",
        "calendar_clients.json",
        ".netrc",
        ".ssh/**",
        ".aws/**",
        ".gnupg/**",
        ".kube/**",
    )
]
DESTRUCTIVE = re.compile(
    r"(?:^|[;&|\s])(?:rm\s+(?:-[\w]+\s+)+/(?:\*|\s|$)|mkfs(?:\.\w+)?\b|"
    r"format(?:\.com)?\s+[a-z]:|diskpart\b|diskutil\s+erase\w*|"
    r"dd\s+.*of=/dev/|remove-item\b[^;\n]*[a-z]:\\(?:\s|$))",
    re.I,
)


def check_command(argv: list[str]) -> None:
    command = " ".join(argv)
    if DESTRUCTIVE.search(command) or any(SENSITIVE.search(item) for item in argv):
        raise ValueError("Blocked destructive or credential-access command.")


def call_risk(name: str, args: Mapping[str, object], confirm: bool) -> Risk:
    if name == "open_chrome" and args.get("url", "") == "":
        return Risk.SAFE
    if name == "work_bookmark" and args.get("action") == "resume":
        return Risk.CONFIRM
    if name in {"window_layout", "project_task"} and args.get("action") == "list":
        return Risk.SAFE
    if (
        name
        in {
            "run_script",
            "run_dev_command",
            "search_codebase",
            "git_inspect",
            "git_diff_review",
            "find_files",
            "capture_screen_context",
            "project_task",
        }
        or confirm
    ):
        text = " ".join(str(v) for v in args.values())
        if DESTRUCTIVE.search(text) or SENSITIVE.search(text):
            return Risk.BLOCKED
    return Risk.CONFIRM if confirm else Risk.SAFE
