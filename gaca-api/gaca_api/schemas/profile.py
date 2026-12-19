"""Request shapes for the person's profile."""
from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from ..models.profile import PersonProfile

ProfileOut = PersonProfile


class KnownActivityIn(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    sender: str | None = Field(default=None, max_length=200)
    subject_contains: str | None = Field(default=None, max_length=200)


class ImportantPersonIn(BaseModel):
    sender: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    reason: str = Field(default="", max_length=200)
