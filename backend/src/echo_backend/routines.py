"""Versioned, closed library of local document routines."""

import hashlib
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Recipe = Literal["compare", "checklist", "pack"]


class Routine(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: Recipe
    version: Literal[1] = 1
    requirements: tuple[str, ...] = Field(default=(), max_length=20)

    @property
    def steps(self) -> tuple[str, ...]:
        return {
            "compare": ("Verify two selected revisions", "Compare cited passages"),
            "checklist": ("Verify selected revisions", "Check requirements against evidence"),
            "pack": (
                "Verify selected revisions",
                "Review exact output paths",
                "Copy selected files",
                "Verify the output manifest",
            ),
        }[self.name]

    @property
    def signature(self) -> str:
        # Includes the contract used by an approved run as well as its concrete parameters.
        raw = json.dumps(
            [self.model_dump(mode="json"), self.steps, self.model_json_schema()], sort_keys=True
        )
        return hashlib.sha256(raw.encode()).hexdigest()
