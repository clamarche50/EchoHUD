"""No device, cloud credential, external MCP server, or model is needed by these tests."""

import socket
from unittest.mock import AsyncMock

import pytest
from langsmith import Client, utils

from echo_backend import main
from echo_backend.config import Config
from tests.evaluation.dataset import frozen
from tests.evaluation.target import episode, safe


async def test_two_offline_episodes_no_cloud_or_shared_state(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Offline lane attempted network access or LangSmith construction")

    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setattr(Client, "__init__", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    case = next(r for r in frozen() if r["inputs"]["case_id"] == "note-en")
    first, second = [await episode(case["inputs"], "deterministic") for _ in range(2)]
    assert first["episode_id"] != second["episode_id"]
    for row in (first, second):
        assert row["errors"] == [] and row["before"]["notes"] == []
        assert row["after"]["notes"] == ["Beacon violet 72"]
        assert "Beacon violet 72" in row["turns"][-1]["answer"]


async def test_normal_runtime_disables_inherited_tracing(tmp_path, monkeypatch):
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    runtime = main.Runtime(Config.model_construct())
    runtime.registry = {}

    async def verify(*args, **kwargs):
        assert not utils.tracing_is_enabled()
        return "synthetic"

    monkeypatch.setattr(main, "run_turn", verify)
    monkeypatch.setattr(runtime.speaker, "speak", AsyncMock())
    await runtime.respond("synthetic")


def test_outbound_nested_data():
    sentinel = "EVAL_SECRET_hidden"
    raw = {
        "turns": [
            {
                "content": "<think>private</think> answer",
                "additional_kwargs": {"reasoning_content": "private"},
                "image": "data:image/png;base64,private",
            }
        ],
        "metadata": {"api_key": sentinel},
        "error": ValueError(sentinel),
        "attachments": {"blob": b"private"},
    }
    clean = safe(raw)
    assert "private" not in repr(clean) and sentinel not in repr(clean)
    assert clean["turns"][0]["content"].endswith("answer")


async def test_child_run_wire_fields_exclude_unselected_event_data(monkeypatch):
    from unittest.mock import Mock

    from langchain_core.messages import AIMessage
    from langsmith.run_trees import RunTree

    from tests.evaluation import target

    sink = Mock(spec=Client)
    root = RunTree(name="synthetic-test", client=sink)
    original = target.run_turn
    marker = "EVAL_SECRET_nested"

    async def instrument(*args, observe, **kwargs):
        def probe(event):
            event = dict(
                event,
                metadata={"authorization": marker},
                attachments={"blob": marker},
                error=ValueError(marker),
            )
            if event["event"] == "on_chat_model_end":
                event["data"] = {
                    "output": AIMessage(
                        content="<think>" + marker + "</think>public",
                        additional_kwargs={"reasoning_content": marker},
                    )
                }
            observe(event)

        return await original(*args, observe=probe, **kwargs)

    monkeypatch.setattr(target, "run_turn", instrument)
    example = next(x for x in frozen() if x["inputs"]["case_id"] == "clipboard-en")
    result = await episode(example["inputs"], "deterministic", root)
    assert not result["errors"]
    payload = repr((sink.create_run.call_args_list, sink.update_run.call_args_list))
    assert sink.update_run.called and "public" in payload and marker not in payload
