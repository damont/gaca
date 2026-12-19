"""HTTP layer for the person's profile (known activity, important people).

The app reads and writes all of it. An agent token may read it, add one known-activity entry, and add or
remove important people (utils/tokens.py): it cannot delete known-activity entries.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status

from ..models.profile import ImportantPerson, KnownActivity
from ..models.user import UserDoc
from ..schemas.profile import KnownActivityIn, ImportantPersonIn, ProfileOut
from ..services import profile as profile_service
from ..utils.auth import Caller, get_caller, get_current_user

router = APIRouter(prefix="/profile", tags=["profile"])


@router.get("", response_model=ProfileOut)
async def get_profile(user: UserDoc = Depends(get_current_user)):
    """Known activity and important people (empty until someone adds some)."""
    return profile_service.get(user)


@router.post("/known-activity", response_model=KnownActivity)
async def add_known_activity(body: KnownActivityIn, response: Response, caller: Caller = Depends(get_caller)):
    """Say that something is normal for this person. `sender` and `subject_contains` (optional) let the
    heartbeat skip matching new mail without waking the model; leave both out for guidance the model
    reads. Answers 201, or 200 with the entry already there if it says the same thing."""
    entry, created = await profile_service.add_known_activity(
        caller.user, body, added_by="agent" if caller.is_agent else "app")
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return entry


@router.delete("/known-activity/{entry_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_known_activity(entry_id: str, user: UserDoc = Depends(get_current_user)):
    """Delete one entry. App only."""
    await profile_service.remove_known_activity(user, entry_id)


@router.post("/people", response_model=ImportantPerson)
async def add_person(body: ImportantPersonIn, response: Response, caller: Caller = Depends(get_caller)):
    """Say that mail from this sender always deserves a look, with a short reason. Nobody has to curate this:
    the agent keeps it as it learns who matters. Answers 201, or 200 with the entry already there."""
    person, created = await profile_service.add_person(caller.user, body, added_by="agent" if caller.is_agent else "app")
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return person


@router.delete("/people/{person_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_person(person_id: str, user: UserDoc = Depends(get_current_user)):
    """Stop treating this sender as important."""
    await profile_service.remove_person(user, person_id)
