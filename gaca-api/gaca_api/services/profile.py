"""The person's profile: known activity and VIP senders. No FastAPI, no HTTP."""
from __future__ import annotations

from ..db import users as users_db
from ..models.profile import MAX_KNOWN, KnownActivity, PersonProfile
from ..models.user import UserDoc
from ..schemas.profile import KnownActivityIn, ProfileUpdate
from .exceptions import InvalidRequest, NotFound


def get(user: UserDoc) -> PersonProfile:
    return user.profile


async def _save(user: UserDoc, profile: PersonProfile) -> PersonProfile:
    await users_db.replace(user.model_copy(update={"profile": profile}))
    return profile


async def update(user: UserDoc, body: ProfileUpdate) -> PersonProfile:
    changes = {name: value for name, value in body.model_dump().items() if name in body.model_fields_set and value is not None}
    return await _save(user, PersonProfile.model_validate({**user.profile.model_dump(), **changes}))


async def add_known_activity(user: UserDoc, body: KnownActivityIn, *, added_by: str) -> tuple[KnownActivity, bool]:
    """Add one entry, or return the one already there that says the same thing (`created` False)."""
    entry = KnownActivity(text=body.text, sender=body.sender, subject_contains=body.subject_contains, added_by=added_by)
    key = (entry.text.lower(), entry.sender, entry.subject_contains)
    for existing in user.profile.known_activity:
        if (existing.text.lower(), existing.sender, existing.subject_contains) == key:
            return existing, False
    if len(user.profile.known_activity) >= MAX_KNOWN:
        raise InvalidRequest(f"known activity is full ({MAX_KNOWN} entries): remove some in the app first")
    await _save(user, user.profile.model_copy(update={"known_activity": [*user.profile.known_activity, entry]}))
    return entry, True


async def remove_known_activity(user: UserDoc, entry_id: str) -> None:
    kept = [e for e in user.profile.known_activity if e.id != entry_id]
    if len(kept) == len(user.profile.known_activity):
        raise NotFound("known activity", entry_id)
    await _save(user, user.profile.model_copy(update={"known_activity": kept}))
