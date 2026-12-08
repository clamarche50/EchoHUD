"""Run from backend with python -m tests.evaluation.run --help."""

import argparse
import asyncio
import hashlib
import json
import os
import platform
import subprocess
from contextlib import closing
from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
from langsmith import Client, get_current_run_tree, tracing_context

from echo_backend.config import DEFAULT_LLM_MODEL, Agent

from .dataset import RELEASE_SHA, RESERVED_SHA, SHA, WORKSPACE, frozen, release_sequences, sync
from .evaluators import feedback, scores
from .target import episode, safe


def git(*args):
    return subprocess.check_output(["git", *args], stderr=subprocess.DEVNULL)


def provenance(mode, embeddings=False):
    root = Path(git("rev-parse", "--show-toplevel").decode().strip())
    diff = hashlib.sha256(
        git("-C", str(root), "diff", "HEAD", "--binary", "--", ".", ":(exclude)docs/evaluations")
    )
    for raw in git(
        "-C",
        str(root),
        "ls-files",
        "--others",
        "--exclude-standard",
        "-z",
        "--",
        ".",
        ":(exclude)docs/evaluations",
    ).split(b"\0"):
        if raw:
            path = root / raw.decode()
            diff.update(raw + path.read_bytes())
    model_info = {}
    if mode != "deterministic":
        with httpx.Client(base_url="http://127.0.0.1:11434", timeout=5, trust_env=False) as ollama:
            models = ollama.get("/api/tags").raise_for_status().json()["models"]
            model = next(m for m in models if m["name"] == DEFAULT_LLM_MODEL)
            loaded = ollama.get("/api/ps").raise_for_status().json()["models"]
            model_info = {
                "digest": model["digest"],
                "quantization": model["details"]["quantization_level"],
                "warm_at_start": any(m["name"] == model["name"] for m in loaded),
            }
            if embeddings:
                name = Agent().embedding_model
                found = next(m for m in models if m["name"].split(":")[0] == name)
                model_info["embedding"] = {"name": found["name"], "digest": found["digest"]}
    return {
        "model_info": model_info,
        "fixture_version": "studio-1.1",
        "evaluator_version": "objective-1.2",
        "platform": platform.system(),
        "machine": platform.machine(),
        "git": git("rev-parse", "HEAD").decode().strip(),
        "checkout_sha256": diff.hexdigest(),
        "graph_sha256": hashlib.sha256(
            (root / "backend/src/echo_backend/agent/graph.py").read_bytes()
        ).hexdigest(),
        "dataset_sha256": SHA,
        "versions": {
            k: version(k) for k in ["langsmith", "langgraph", "langchain-core", "langchain-ollama"]
        },
        "model": DEFAULT_LLM_MODEL,
        "tool_routing": "idf+embeddings" if embeddings else "idf",
        "temperature": 0.3,
        "adaptive_thinking": True,
        "repetitions": 1,
        "concurrency": 1,
    }


async def run(args):
    if args.release and (args.mode != "ollama" or args.reserved):
        raise ValueError("Release utterances use local-only Ollama evaluation.")
    if args.mode == "experiment" and (args.reserved or args.repetitions != 1):
        raise ValueError("Hosted comparisons use the frozen base manifest and one repetition.")
    rows = release_sequences() if args.release else frozen(reserved=args.reserved)
    selected = [r for r in rows if not args.case or r["inputs"]["case_id"] == args.case]
    if not selected:
        raise ValueError("Unknown case")
    metadata = provenance(args.mode, args.embeddings)
    metadata.update(
        repetitions=args.repetitions,
        dataset_sha256=RELEASE_SHA if args.release else RESERVED_SHA if args.reserved else SHA,
    )
    report = {"mode": args.mode, "metadata": metadata, "rows": []}
    report_id = str(uuid4())
    if args.mode == "experiment":
        os.environ.setdefault("LANGSMITH_PROFILE", "default")
        with (
            closing(
                Client(
                    workspace_id=WORKSPACE,
                    hide_metadata=True,
                    omit_traced_runtime_info=True,
                    hide_inputs=safe,
                    hide_outputs=safe,
                )
            ) as client,
            patch("langsmith.env.get_git_info", return_value={}),
        ):
            # The SDK otherwise adds Git author name/email and remote URL to experiment metadata.
            ds, version_at, examples = sync(client, rows)
            ids = {r["inputs"]["case_id"] for r in selected}

            async def target(inputs):
                return await episode(
                    inputs, "ollama", parent=get_current_run_tree(), embeddings=args.embeddings
                )

            results = await client.aevaluate(
                target,
                data=[e for e in examples if e.inputs["case_id"] in ids],
                evaluators=[feedback],
                metadata=metadata,
                experiment_prefix="EchoHUD-" + args.label,
                max_concurrency=1,
                num_repetitions=1,
                disable_evaluator_tracing=True,
            )
            report_id = str(results.experiment_id)
            report.update(
                dataset_id=str(ds.id),
                dataset_version=str(version_at),
                experiment_id=report_id,
                experiment=results.experiment_name,
                workspace_id=WORKSPACE,
            )
            async for item in results:
                run, ex = item["run"], item["example"]
                if run.error or not run.outputs:
                    raise RuntimeError(f"Target failed: {run.id}")
                metrics = {v.key: v.score for v in item["evaluation_results"]["results"]}
                report["rows"].append(
                    {
                        "id": ex.inputs["case_id"],
                        "trace": str(run.id),
                        "metrics": metrics,
                        "result": run.outputs,
                    }
                )
            client.flush()
    else:
        with tracing_context(enabled=False, parent=False):
            for r in selected * args.repetitions:
                value = await episode(r["inputs"], args.mode, embeddings=args.embeddings)
                report["rows"].append(
                    {
                        "id": value["case_id"],
                        "language": r["metadata"]["language"],
                        "metrics": scores(value, r["outputs"], r["inputs"]),
                        "result": value,
                    }
                )
    directory = args.output / report_id
    directory.mkdir(parents=True, exist_ok=False)
    (directory / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8"
    )
    print(directory, [(r["id"], r["metrics"].get("case_pass")) for r in report["rows"]], flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--mode", required=True, choices=["deterministic", "ollama", "experiment"])
    cli.add_argument("--case")
    cli.add_argument(
        "--release",
        action="store_true",
        help="Run 100 frozen local EN/FR/mixed utterance sequences",
    )
    cli.add_argument("--reserved", action="store_true", help="Run the separate local holdout suite")
    cli.add_argument("--repetitions", type=int, choices=range(1, 11), default=1)
    cli.add_argument("--label", default="development")
    cli.add_argument(
        "--embeddings",
        action="store_true",
        help="Route tools with local embeddings (embedding_model) as well as keywords",
    )
    cli.add_argument("--output", type=Path, default=Path("../docs/evaluations"))
    asyncio.run(run(cli.parse_args()))
