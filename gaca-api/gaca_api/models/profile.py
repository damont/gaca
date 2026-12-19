"""What GACA knows about the person it works for: the small, stable facts every skill can read.

One per user, stored inside the user's own document (`UserDoc.profile`), like the heartbeat settings, so
there is no table and a user saved before this existed simply reads back an empty profile.

  * known activity: things that are normal for this person and should not be treated as news or as a risk
    ("trades I place myself on Robinhood", "Chase scheduled payments"). Each is a plain sentence the model
    reads, and may also carry a sender and/or subject text that the heartbeat's pre-run can match without
    waking the model at all.
  * important people: those whose mail always deserves a look. Nobody curates this by hand: the agent adds
    and removes them as it learns who matters (people the person writes to, replies to, invites), with a
    reason, and the person can read and correct the list at any time.

The app writes the profile; an agent may read it, ADD a known-activity entry, and add or remove important
people (utils/tokens.py). Adding "this is normal" can only make GACA quieter about something the person has
already seen; an important person only marks mail as worth a look, never deletes or hides anything. The owner
can see and delete every entry, and every entry says who added it.
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from .base import new_id, utcnow

MAX_KNOWN = 100
MAX_PEOPLE = 100


def _clean(value: str | None) -> str | None:
    value = " ".join((value or "").split())
    return value or None


class KnownActivity(BaseModel):
    id: str = Field(default_factory=new_id)
    # What is normal, in plain words, for the model to read.
    text: str = Field(min_length=1, max_length=300)
    # Optional exact-ish matches the heartbeat's pre-run can apply to new mail without a model: a piece of
    # the sender ("robinhood.com") and/or of the subject. With both, both must match. With neither the entry
    # is guidance for the model only.
    sender: str | None = Field(default=None, max_length=200)
    subject_contains: str | None = Field(default=None, max_length=200)
    added_at: datetime = Field(default_factory=utcnow)
    # Who added it, for the person's own review: "app" (them) or "agent" (their agent, at their request).
    added_by: Literal["app", "agent"] = "app"

    @field_validator("text")
    @classmethod
    def _text(cls, value: str) -> str:
        cleaned = _clean(value)
        if cleaned is None:
            raise ValueError("text must not be blank")
        return cleaned

    @field_validator("sender", "subject_contains")
    @classmethod
    def _match(cls, value: str | None) -> str | None:
        cleaned = _clean(value)
        return cleaned.lower() if cleaned else None


class ImportantPerson(BaseModel):
    id: str = Field(default_factory=new_id)
    # A piece of the sender as it appears in mail: an address ("mom@example.com") or a name. Lowercased.
    sender: str = Field(min_length=1, max_length=200)
    # Why the agent (or the person) thinks they matter, in a few words: "you reply within the hour",
    # "on your calendar invites", "you told me".
    reason: str = Field(default="", max_length=200)
    added_at: datetime = Field(default_factory=utcnow)
    added_by: Literal["app", "agent"] = "agent"

    @field_validator("sender")
    @classmethod
    def _sender(cls, value: str) -> str:
        cleaned = _clean(value)
        if cleaned is None:
            raise ValueError("sender must not be blank")
        return cleaned.lower()

    @field_validator("reason")
    @classmethod
    def _reason(cls, value: str) -> str:
        return _clean(value) or ""


class PersonProfile(BaseModel):
    known_activity: list[KnownActivity] = Field(default_factory=list, max_length=MAX_KNOWN)
    important_people: list[ImportantPerson] = Field(default_factory=list, max_length=MAX_PEOPLE)
