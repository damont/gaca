"""HTTP layer for the person's profile (known activity, VIP senders).

The app reads and writes all of it. An agent token may read it and add one known-activity entry, and
nothing else (utils/tokens.py): it cannot delete entries or change the VIP list.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status

from ..models.profile import KnownActivity
from ..models.user import UserDoc
from ..schemas.profile import KnownActivityIn, ProfileOut, ProfileUpdate
from ..services import profile as profile_service
from ..utils.auth import Caller, get_caller, get_current_user

router = APIRouter(prefix="/profile", tags=["profile"])


@router.get("", response_model=ProfileOut)
async def get_profile(user: UserDoc = Depends(get_current_user)):
    """Known activity and VIP senders (empty until someone adds some)."""
    return profile_service.get(user)


@router.put("", response_model=ProfileOut)
async def put_profile(body: ProfileUpdate, user: UserDoc = Depends(get_current_user)):
    """Change the VIP list. App only: an agent token is refused (403), on purpose."""
    return await profile_service.update(user, body)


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
