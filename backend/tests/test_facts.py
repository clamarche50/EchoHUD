from pathlib import Path

import pytest

from echo_backend.agent.facts import (
    FactLedger,
    explicit_fact,
    forget_request,
    noticed_fact,
    recall_request,
)


@pytest.mark.parametrize(
    ("prompt", "fact"),
    [
        ("Remember that Sam is my manager, sam@acme.com", "Sam is my manager, sam@acme.com"),
        ("remember: Website uses pnpm.", "Website uses pnpm"),
        ("Souviens-toi que je préfère les itinéraires à pied", "je préfère les itinéraires à pied"),
        ("Remember to buy milk", None),  # A reminder, not a fact.
    ],
)
def test_explicit_facts(prompt: str, fact: str | None) -> None:
    assert explicit_fact(prompt) == fact


@pytest.mark.parametrize(
    ("prompt", "fact"),
    [
        ("Send this to Sam, Sam is my manager", "Sam is my manager"),
        ("I prefer walking directions. Get me to the station", "I prefer walking directions"),
        ("The website uses pnpm and can you run the build", "The website uses pnpm"),
        ("Is Sam my manager?", None),
        ("Open the calendar", None),
    ],
)
def test_noticed_facts(prompt: str, fact: str | None) -> None:
    assert noticed_fact(prompt) == fact


def test_forget_and_recall_requests() -> None:
    assert forget_request("Forget that Sam is my manager") == "Sam is my manager"
    assert forget_request("forget it") is None
    assert recall_request("What do you remember about me?") == ""
    assert recall_request("what do you know about Sam") == "Sam"
    assert recall_request("What do you know about Rust lifetimes in general?") is not None


async def test_ledger_round_trip_and_relevance(tmp_path: Path) -> None:
    ledger = FactLedger(tmp_path / "memory.db")
    sam = ledger.add("Sam is my manager, sam@acme.com", "Remember that ...")
    ledger.add("Website uses pnpm")
    with pytest.raises(ValueError, match="already"):
        ledger.add("website uses PNPM")
    assert await ledger.relevant("send the report to Sam") == ["Sam is my manager, sam@acme.com"]
    assert await ledger.relevant("what is the weather") == []
    ledger.edit(sam.fact_id, "Sam is my manager, sam@example.org")
    assert ledger.facts()[0].text == "Sam is my manager, sam@example.org"
    removed = await ledger.forget("Sam is my manager")
    assert [f.text for f in removed] == ["Sam is my manager, sam@example.org"]
    assert [f.text for f in ledger.facts()] == ["Website uses pnpm"]
    ledger.forget_all()
    assert ledger.facts() == []
