"""What GACA knows about the person it works for: the small, stable facts every skill can read.

One per user, stored inside the user's own document (`UserDoc.profile`), like the heartbeat settings, so
there is no table and a user saved before this existed simply reads back an empty profile.

  * known activity: things that are normal for this person and should not be treated as news or as a risk
    ("trades I place myself on Robinhood", "Chase scheduled payments"). Each is a plain sentence the model
    reads, and may also carry a sender and/or subject text that the heartbeat's pre-run can match without
    waking the model at all.
  * VIP senders: people whose mail always deserves a look.

The app writes the profile; an agent may only read it and ADD a known-activity entry (utils/tokens.py). That
is deliberate: adding "this is normal" can only make GACA quieter about something the person has already
seen, never louder, and the owner can see and delete every entry in the app.
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from .base import new_id, utcnow

MAX_KNOWN = 100
MAX_VIPS = 50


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


class PersonProfile(BaseModel):
    known_activity: list[KnownActivity] = Field(default_factory=list, max_length=MAX_KNOWN)
    vip_senders: list[str] = Field(default_factory=list, max_length=MAX_VIPS)

    @field_validator("vip_senders")
    @classmethod
    def _vips(cls, values: list[str]) -> list[str]:
        seen: list[str] = []
        for value in values:
            cleaned = _clean(value)
            if cleaned and cleaned.lower() not in (v.lower() for v in seen):
                seen.append(cleaned[:200])
        return seen
