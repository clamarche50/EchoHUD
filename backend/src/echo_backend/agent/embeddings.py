"""Local text embeddings through Ollama, with a lexical fallback when no model is installed.

Embedded text (notes, facts, Recall titles) is private, so requests only go to a loopback
Ollama server. Failures put the embedder in a five-minute cooldown, so a missing model costs
one quick refused request instead of slowing every turn.
"""

from __future__ import annotations

import math
import re
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from time import monotonic

import httpx
import numpy as np
from numpy.typing import NDArray

from echo_backend.agent.models import endpoint
from echo_backend.config import Agent

Vector = NDArray[np.float32]
STOP = frozenset(
    re.findall(
        r"\w+",
        "the a an of to in for with my me i is are was be can you this that it and or on at by "
        "le la les un une des de du et ou en au aux mon ma mes je tu est",
    )
)


def words(text: str) -> list[str]:
    return [w for w in re.findall(r"[^\W_]+", text.casefold()) if w not in STOP]


def lexical_scores(query: str, documents: Mapping[str, str]) -> dict[str, float]:
    """BM25-style relevance in [0, 1] for when no embedding model is available."""
    terms = set(words(query))
    if not terms or not documents:
        return dict.fromkeys(documents, 0.0)
    bags = {key: words(text) for key, text in documents.items()}
    average = sum(len(b) for b in bags.values()) / len(bags) or 1.0
    df = {t: sum(t in set(b) for b in bags.values()) for t in terms}
    raw: dict[str, float] = {}
    for key, bag in bags.items():
        score = 0.0
        for term in terms:
            tf = bag.count(term)
            if tf:
                idf = math.log1p((len(bags) - df[term] + 0.5) / (df[term] + 0.5))
                score += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * len(bag) / average))
        raw[key] = score
    top = max(raw.values())
    return {k: v / top if top else 0.0 for k, v in raw.items()}


class Embedder:
    def __init__(self, settings: Agent, *, cache_size: int = 4096) -> None:
        self.settings = settings
        self.cache: OrderedDict[tuple[str, str], Vector] = OrderedDict()
        self.cache_size = cache_size
        self.retry_at = 0.0

    @property
    def model(self) -> str:
        return self.settings.embedding_model

    async def embed(self, texts: Sequence[str]) -> NDArray[np.float32] | None:
        """Unit-length rows, one per text, or None when embeddings are unavailable."""
        if not self.model or not texts or monotonic() < self.retry_at:
            return None
        missing = list(dict.fromkeys(t for t in texts if (self.model, t) not in self.cache))
        if missing:
            try:
                base = endpoint(self.settings, private_content=True)
                async with httpx.AsyncClient(timeout=20, trust_env=False) as client:
                    response = await client.post(
                        base + "/api/embed",
                        json={"model": self.model, "input": [t[:4000] for t in missing]},
                    )
                    rows = response.raise_for_status().json()["embeddings"]
                if len(rows) != len(missing):
                    raise ValueError("Embedding count mismatch")
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                self.retry_at = monotonic() + 300
                return None
            for text, row in zip(missing, rows, strict=True):
                vector = np.asarray(row, dtype=np.float32)
                norm = float(np.linalg.norm(vector))
                self.cache[(self.model, text)] = (vector / norm if norm else vector).astype(
                    np.float32
                )
                if len(self.cache) > self.cache_size:
                    self.cache.popitem(last=False)
        for text in texts:
            self.cache.move_to_end((self.model, text))
        return np.stack([self.cache[(self.model, t)] for t in texts])

    async def similarities(self, query: str, documents: Mapping[str, str]) -> dict[str, float]:
        """Cosine similarity per document key; empty when embeddings are unavailable."""
        keys = list(documents)
        vectors = await self.embed([query, *(documents[k] for k in keys)])
        if vectors is None:
            return {}
        scores = vectors[1:] @ vectors[0]
        return {k: float(s) for k, s in zip(keys, scores, strict=True)}

    async def relevance(self, query: str, documents: Mapping[str, str]) -> dict[str, float]:
        """Semantic similarity when available, otherwise lexical relevance."""
        return await self.similarities(query, documents) or lexical_scores(query, documents)
