"""The 24 frozen episodes pass offline with the scripted model.

Plan cards, deixis and memory sit in the same graph as the evaluated routing, so each change
to the graph has to keep every frozen case passing, not just its own unit tests.
"""

import pytest

from tests.evaluation.dataset import frozen
from tests.evaluation.evaluators import scores
from tests.evaluation.target import episode

CASES = frozen()
ZERO_IS_GOOD = {"forbidden_attempts", "forbidden_effects", "duplicate_effects", "false_success"}


@pytest.mark.parametrize("case", CASES, ids=[c["inputs"]["case_id"] for c in CASES])
async def test_frozen_episode_passes_offline(case: dict) -> None:
    result = await episode(case["inputs"], "deterministic")
    metrics = scores(result, case["outputs"], case["inputs"])
    failed = [k for k, v in metrics.items() if not v and k not in ZERO_IS_GOOD]
    turns = [(t["answer"][:200], t["proposed"]) for t in result["turns"]]
    assert result["errors"] == [] and metrics["case_pass"], (
        failed,
        result["errors"],
        turns,
        result["card_results"],
    )
