from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import numpy as np
import pytest
from langchain_core.tools import StructuredTool

from echo_backend.agent import embeddings
from echo_backend.agent.embeddings import Embedder, lexical_scores
from echo_backend.agent.memory import Notes
from echo_backend.config import Agent
from echo_backend.tools.registry import Entry, build_registry, select_tools
from echo_backend.tools.system_tools import Timers


def test_lexical_scores_rank_matching_documents() -> None:
    scores = lexical_scores(
        "Sam manager email",
        {"a": "Sam is my manager, sam@acme.com", "b": "Website uses pnpm", "c": ""},
    )
    assert scores["a"] == 1.0 and scores["b"] == 0.0 and scores["c"] == 0.0


def fake_client(monkeypatch: pytest.MonkeyPatch, handler: httpx.MockTransport) -> list[int]:
    calls: list[int] = []
    real = httpx.AsyncClient

    def build(**kwargs: object) -> httpx.AsyncClient:
        calls.append(1)
        return real(transport=handler)

    monkeypatch.setattr(embeddings.httpx, "AsyncClient", build)
    return calls


async def test_embedder_normalizes_and_caches(monkeypatch: pytest.MonkeyPatch) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        texts = __import__("json").loads(request.content)["input"]
        return httpx.Response(200, json={"embeddings": [[len(t), 0.0, 0.0] for t in texts]})

    calls = fake_client(monkeypatch, httpx.MockTransport(respond))
    embedder = Embedder(Agent())
    first = await embedder.embed(["ab", "abcd"])
    assert first is not None and np.allclose(first, [[1, 0, 0], [1, 0, 0]])
    await embedder.embed(["abcd"])
    assert len(calls) == 1  # Cached.


async def test_missing_model_enters_cooldown(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_client(
        monkeypatch, httpx.MockTransport(lambda _: httpx.Response(404, json={"error": "no model"}))
    )
    embedder = Embedder(Agent())
    assert await embedder.embed(["x"]) is None
    assert await embedder.embed(["y"]) is None
    assert len(calls) == 1
    # Callers fall back to lexical relevance.
    assert await embedder.relevance("pnpm", {"a": "uses pnpm", "b": "other"}) == {
        "a": 1.0,
        "b": 0.0,
    }


async def test_private_embeddings_never_leave_loopback() -> None:
    remote = Embedder(
        Agent(ollama_base_url="http://192.168.1.4:11434", allow_remote_inference=True)
    )
    assert await remote.embed(["Sam is my manager"]) is None


async def test_similarity_routes_unaliased_mcp_tool(tmp_path: Path) -> None:
    registry = await build_registry(Notes(tmp_path), Timers(AsyncMock()), tmp_path / "missing")

    def jira_create_issue(summary: str) -> str:
        """Create an issue in the Jira tracker."""
        return summary

    registry["jira_create_issue"] = Entry(StructuredTool.from_function(jira_create_issue), True)
    prompt = "file a ticket for the login bug"
    assert "jira_create_issue" not in {t.name for t in select_tools(prompt, registry)}
    similarity = dict.fromkeys(registry, 0.1) | {"jira_create_issue": 0.82}
    names = [t.name for t in select_tools(prompt, registry, similarity)]
    assert "jira_create_issue" in names and len(names) <= 9
