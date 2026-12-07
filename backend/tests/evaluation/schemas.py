"""Serializable observations. Each episode starts with empty effects and a unique checkpoint."""

from typing import Any, TypedDict


class Snapshot(TypedDict):
    files: dict[str, str]
    notes: list[str]
    records: list[dict[str, Any]]


class Turn(TypedDict, total=False):
    answer: str
    proposed: list[dict]
    events: list[dict]
    shortlist: list[str]
    step_shortlists: list[list[str]]
    executable: list[str]
    cards: list[str]
    stream_ok: bool
    thinking: bool
    seconds: float
    first_token_s: float | None
    usage: list[dict[str, int]]


class Episode(TypedDict):
    case_id: str
    episode_id: str
    adapter_mode: str
    model_mode: str
    model_calls: int
    tool_calls: int
    catalog_hash: str
    turns: list[Turn]
    before: Snapshot
    after_preview: Snapshot
    after: Snapshot
    card_results: list[list]
    errors: list[str]
