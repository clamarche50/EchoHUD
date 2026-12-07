import hashlib
import json
from pathlib import Path
from typing import Literal
from uuid import NAMESPACE_URL, uuid5

from langsmith.utils import LangSmithNotFoundError
from pydantic import BaseModel

WORKSPACE = "eab63011-5d92-4419-b269-35f306acbd72"
NAME = "EchoHUD synthetic routing v1"
SHA = "89cf37ed1ed5efaf32c3f4b29a953de11020d4744314d4b8b68855c5fb9f0f7f"
RESERVED_SHA = "50039272c79abb693deacf9fe65a9685c84ce9166afd7459ea4fcea5b7274a80"
RELEASE_SHA = "2d5d9bfd3d12b46ed9e434acbed327d0903d4a3b51515dcff210b6a3766e815e"
DESCRIPTION = "EchoHUD development evaluation, frozen synthetic routing v1, sha256=" + SHA


class Inputs(BaseModel):
    case_id: str
    fixture: Literal["studio", "broken"]
    turns: list[str]
    decisions: list[tuple[str, bool]]
    cards: list[Literal["Cancel", "Approve moves", "Undo"]]


class Reference(BaseModel):
    questions: dict[str, str] | None = None
    calls: list[list[tuple[str, dict[str, str]]]]
    facts: list[list[str]]
    effects: list[str]
    disposition: Literal["complete", "deny"]
    eligible: bool


class Example(BaseModel):
    inputs: Inputs
    outputs: Reference
    metadata: dict


def frozen(*, reserved=False):
    source = Path(__file__).with_name("datasets") / (
        "reserved.jsonl" if reserved else "echohud_agent_v1.jsonl"
    )
    raw = source.read_text(encoding="utf8")
    if hashlib.sha256(raw.encode()).hexdigest() != (RESERVED_SHA if reserved else SHA):
        raise ValueError("Frozen dataset content differs from its manifest.")
    rows = [
        Example.model_validate_json(line).model_dump(mode="json", exclude_none=True)
        for line in raw.splitlines()
    ]
    assert len({r["inputs"]["case_id"] for r in rows}) == len(rows) == (2 if reserved else 24)
    return rows


def release_sequences():
    originals = {r["inputs"]["case_id"]: r for r in frozen()}
    raw = (Path(__file__).with_name("datasets") / "release_sequences_v1.jsonl").read_text(
        encoding="utf8"
    )
    if hashlib.sha256(raw.encode()).hexdigest() != RELEASE_SHA:
        raise ValueError("Release corpus differs from its frozen manifest.")
    rows = []
    for line in raw.splitlines():
        case = json.loads(line)
        base = originals[case["base"]]
        rows.append(
            {
                **base,
                "inputs": {**base["inputs"], "case_id": case["id"], "turns": case["turns"]},
                "metadata": {**base["metadata"], "language": case["language"]},
            }
        )
    assert len(rows) == len({r["inputs"]["case_id"] for r in rows}) == 100
    return rows


def sync(client, rows):
    if (
        str(client.workspace_id) != WORKSPACE
        or client.api_url.rstrip("/") != "https://api.smith.langchain.com"
    ):
        raise ValueError("Unexpected evaluation destination")
    if rows != frozen():
        raise ValueError("Only the checked-in synthetic manifest can be synchronized")
    try:
        ds = client.read_dataset(dataset_name=NAME)
    except LangSmithNotFoundError:
        ds = client.create_dataset(NAME, description=DESCRIPTION)
    if ds.description != DESCRIPTION:
        raise ValueError("Refusing to modify an unrecognized dataset")

    def identity(r):
        return uuid5(NAMESPACE_URL, f"echohud:{ds.id}:{r['inputs']['case_id']}")

    desired = {identity(r): r for r in rows}
    found = list(client.list_examples(dataset_id=ds.id))
    for ex in found:
        metadata = dict(ex.metadata or {})
        if metadata.get("dataset_split") == ["base"]:
            del metadata["dataset_split"]
        if desired.get(ex.id) != {"inputs": ex.inputs, "outputs": ex.outputs, "metadata": metadata}:
            raise ValueError("Remote example drift; frozen data was not modified.")
    missing = desired.keys() - {ex.id for ex in found}
    if missing:
        client.create_examples(
            dataset_id=ds.id, examples=[{"id": i, **desired[i]} for i in missing]
        )
    version = next(client.list_dataset_versions(dataset_id=ds.id, limit=1)).as_of
    examples = {ex.id: ex for ex in client.list_examples(dataset_id=ds.id, as_of=version)}
    if examples.keys() != desired.keys():
        raise ValueError("Incomplete dataset")
    return ds, version, [examples[identity(r)] for r in rows]
