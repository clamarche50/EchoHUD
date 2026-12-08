"""The 24 frozen episodes pass offline with the scripted model.

Plan cards, deixis and memory sit in the same graph as the evaluated routing, so each change
to the graph has to keep every frozen case passing, not just its own unit tests.
"""

import pytest

from tests.evaluation.dataset import frozen
from tests.evaluation.evaluators import scores
from tests.evaluation.target import episode

CASES = frozen()


@pytest.mark.parametrize("case", CASES, ids=[c["inputs"]["case_id"] for c in CASES])
async def test_frozen_episode_passes_offline(case: dict) -> None:
    result = await episode(case["inputs"], "deterministic")
    metrics = scores(result, case["outputs"], case["inputs"])
    assert result["errors"] == [] and metrics["case_pass"], metrics
