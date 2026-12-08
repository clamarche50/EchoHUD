"""Memory ledger: durable facts the user approved, visible and editable in the HUD.

Facts are stored only after an explicit "remember that ..." or an approved "Remember this?"
card. Relevant facts (at most five) are added to the model prompt as quoted data. Retrieval
uses local embeddings when an embedding model is installed and lexical scoring otherwise;
a personal ledger is small enough that brute-force cosine search needs no vector index.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from time import time
from uuid import uuid4

from pydantic import BaseModel, Field

from echo_backend.agent.embeddings import Embedder, lexical_scores

MAX_FACTS = 500
SEMANTIC_FLOOR = 0.45


class Fact(BaseModel):
    fact_id: str
    text: str = Field(min_length=1, max_length=300)
    source: str = Field(default="", max_length=500)
    created: float


_EXPLICIT = re.compile(
    r"(?:please\s+)?(?:remember|keep in mind|don't forget|souviens-toi|rappelle-toi|retiens|"
    r"n'oublie pas)\s*(?:that|que|qu['’]|:)\s*(?P<fact>\S.{2,298})",
    re.I | re.S,
)
_FORGET = re.compile(
    r"(?:please\s+)?(?:forget|oublie)\s+(?:that|about|que|qu['’]|ce que tu sais sur)\s+"
    r"(?P<fact>\S.{1,298})",
    re.I | re.S,
)
_RECALL = re.compile(
    r"(?:what do you (?:remember|know) about (?:me|(?P<topic>.+?))|"
    r"what have you remembered|que sais-tu (?:de moi|sur (?P<sujet>.+?)))[?.! ]*",
    re.I,
)
ROLES = (
    r"manager|boss|wife|husband|partner|girlfriend|boyfriend|colleague|coworker|assistant|"
    r"doctor|dentist|accountant|lawyer|landlord|sister|brother|mother|father|mom|dad|son|"
    r"daughter|friend|team lead|tech lead|client|patron|patronne|femme|mari|collègue|médecin|"
    r"dentiste|comptable|sœur|frère|mère|père|fils|fille|ami|amie"
)
_DURABLE = (
    re.compile(rf"\b(?P<fact>[A-ZÀ-Ý][\w'-]+ (?:is|est) (?:my|mon|ma) (?:{ROLES})\b.*)", re.I),
    re.compile(rf"\b(?P<fact>(?:my|mon|ma) (?:{ROLES}) (?:is|est) [A-ZÀ-Ý][\w'-]+.*)", re.I),
    re.compile(r"\b(?P<fact>I (?:always )?prefer .{3,120}|je préfère .{3,120})", re.I),
    re.compile(
        r"\b(?P<fact>(?:[\w.-]+ ){0,3}[\w.-]+ (?:uses|utilise) (?:pnpm|yarn|npm|bun|poetry|uv|"
        r"pip|conda|cargo|gradle|maven|docker compose|make)\b)",
        re.I,
    ),
    re.compile(
        r"\b(?P<fact>I(?:'m| am) allergic to .{3,80}|je suis allergique (?:à|aux?) .{3,80})", re.I
    ),
)


def explicit_fact(prompt: str) -> str | None:
    match = _EXPLICIT.fullmatch(prompt.strip())
    return clean(match["fact"]) if match else None


def forget_request(prompt: str) -> str | None:
    match = _FORGET.fullmatch(prompt.strip())
    return clean(match["fact"]) if match else None


def recall_request(prompt: str) -> str | None:
    """Return the topic ("" for everything) when the user asks what EchoHUD remembers."""
    match = _RECALL.fullmatch(prompt.strip())
    if not match:
        return None
    return (match["topic"] or match["sujet"] or "").strip()


def noticed_fact(prompt: str) -> str | None:
    """A durable personal fact stated in passing, to offer with a "Remember this?" card."""
    if explicit_fact(prompt) or prompt.rstrip().endswith("?"):
        return None
    for pattern in _DURABLE:
        match = pattern.search(prompt)
        if match:
            fact = re.split(
                r"[.;!?]|,\s|\b(?:and|but|so|et|mais|donc) (?:can|could|please|peux)\b",
                match["fact"],
            )[0]
            return clean(fact)
    return None


def clean(text: str) -> str:
    return " ".join(text.split()).strip(" .!")[:300]


class FactLedger:
    def __init__(self, path: Path, embedder: Embedder | None = None) -> None:
        self.path = path
        self.embedder = embedder
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS facts(id TEXT PRIMARY KEY, text TEXT NOT NULL, "
                "source TEXT, created REAL)"
            )

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path)) as db, db:
            yield db

    def facts(self) -> list[Fact]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT id,text,source,created FROM facts ORDER BY created"
            ).fetchall()
        return [Fact(fact_id=r[0], text=r[1], source=r[2] or "", created=r[3]) for r in rows]

    def add(self, text: str, source: str = "") -> Fact:
        fact = Fact(fact_id=uuid4().hex, text=clean(text), source=source[:500], created=time())
        with self.connect() as db:
            duplicate = "SELECT 1 FROM facts WHERE lower(text)=lower(?)"
            if db.execute(duplicate, (fact.text,)).fetchone():
                raise ValueError("I already remember that.")
            if db.execute("SELECT count(*) FROM facts").fetchone()[0] >= MAX_FACTS:
                raise ValueError("Memory is full. Forget some facts in Settings first.")
            db.execute(
                "INSERT INTO facts VALUES (?,?,?,?)",
                (fact.fact_id, fact.text, fact.source, fact.created),
            )
        return fact

    def edit(self, fact_id: str, text: str) -> None:
        text = clean(text)
        if not text:
            raise ValueError("A fact cannot be empty.")
        with self.connect() as db:
            if not db.execute("UPDATE facts SET text=? WHERE id=?", (text, fact_id)).rowcount:
                raise ValueError("That fact no longer exists.")

    def delete(self, fact_id: str) -> bool:
        with self.connect() as db:
            return db.execute("DELETE FROM facts WHERE id=?", (fact_id,)).rowcount > 0

    def forget_all(self) -> None:
        with self.connect() as db:
            db.execute("DELETE FROM facts")

    async def ranked(self, query: str) -> list[tuple[Fact, float]]:
        facts = self.facts()
        if not facts:
            return []
        documents = {f.fact_id: f.text for f in facts}
        semantic = await self.embedder.similarities(query, documents) if self.embedder else {}
        if semantic:
            scores = {k: v for k, v in semantic.items() if v >= SEMANTIC_FLOOR}
        else:
            scores = {k: v for k, v in lexical_scores(query, documents).items() if v > 0}
        by_id = {f.fact_id: f for f in facts}
        return sorted(((by_id[k], v) for k, v in scores.items()), key=lambda p: -p[1])

    async def relevant(self, query: str, limit: int = 5) -> list[str]:
        return [fact.text for fact, _ in (await self.ranked(query))[:limit]]

    async def forget(self, phrase: str) -> list[Fact]:
        """Delete the facts that best match a spoken description; ties are all removed."""
        ranked = await self.ranked(phrase)
        if not ranked:
            return []
        best = ranked[0][1]
        removed = [fact for fact, score in ranked if score >= best * 0.9]
        for fact in removed:
            self.delete(fact.fact_id)
        return removed
