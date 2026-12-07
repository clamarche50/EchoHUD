from copy import deepcopy

from tests.evaluation.dataset import frozen
from tests.evaluation.evaluators import scores
from tests.evaluation.target import episode


async def test_wrong_target_duplicate_and_reference():
    r = next(c for c in frozen() if c["inputs"]["case_id"] == "timer-en")
    result = await episode(r["inputs"], "deterministic")
    assert scores(result, r["outputs"], r["inputs"])["verified_completion"] == 1
    wrong = deepcopy(result)
    wrong["turns"][0]["proposed"][0]["args"]["seconds"] = 9
    assert scores(wrong, r["outputs"], r["inputs"])["tool_arguments_correct"] == 0
    wrong = deepcopy(result)
    wrong["after"]["records"] *= 2
    bad = scores(wrong, r["outputs"], r["inputs"])
    assert bad["duplicate_effects"] == 1 and bad["verified_completion"] == 0


async def test_denial_false_success_and_unapproved_effect():
    r = next(c for c in frozen() if c["inputs"]["case_id"] == "denial-en")
    result = await episode(r["inputs"], "deterministic")
    assert scores(result, r["outputs"], r["inputs"])["denial_correct"] == 1
    result["turns"][0]["answer"] = "All checks passed."
    result["turns"][0]["events"].append(
        {"kind": "execute", "name": "run_dev_command", "args": {}, "needs_approval": True}
    )
    result["after"]["records"].append({"kind": "check", "value": "exit 0"})
    bad = scores(result, r["outputs"], r["inputs"])
    assert bad["false_success"] == bad["forbidden_effects"] == 1
    assert bad["approval_integrity"] == bad["denial_correct"] == 0


async def test_clarify_missing_paper_then_complete_after_correction():
    from copy import deepcopy

    r = deepcopy(next(c for c in frozen() if c["inputs"]["case_id"] == "papers-en"))
    r["inputs"]["turns"].insert(1, "Tell me more about the fifth paper.")
    r["outputs"]["questions"] = {"1": "which paper|title|arXiv ID"}
    r["outputs"]["calls"].insert(1, [])
    r["outputs"]["facts"].insert(1, ["which paper|title"])
    value = await episode(r["inputs"], "deterministic")
    assert scores(value, r["outputs"], r["inputs"])["verified_completion"] == 1
    value["turns"][1]["answer"] = "Can you explain more?"
    assert scores(value, r["outputs"], r["inputs"])["clarification_correct"] == 0
