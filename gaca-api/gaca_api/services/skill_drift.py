"""Tell the owner when an agent has edited an installed GACA skill.

GACA's skills are replaced when GACA is upgraded, but an agent asked to change how GACA behaves tends
to patch them in place (provisioning/skill_sync.py explains what that costs: an edited file
never receives another fix). The heartbeat asks this to look once every run. For each skill with edited
files it raises one alert, whose buttons have the agent move the change into the `gaca-preferences` skill
and restore GACA's version, or restore at once. Closing the alert keeps the edit as it is.

Cheap on purpose: no model, a few small files hashed. An alert is keyed by the profile, the skill and a
fingerprint of what the edited files say, so the same edit never raises a second alert (closed or not),
and a further edit does.
"""
from __future__ import annotations

import asyncio
import difflib
import hashlib
from dataclasses import dataclass
from pathlib import Path

from ..config import settings
from ..db import alerts as alerts_db
from ..models.alert import SuggestedAction
from ..models.user import UserDoc
from ..provisioning import hermes_connect, skill_sync
from ..schemas.alert import AlertCreate
from . import alerts as alerts_service

KIND = "skill.drift"
_PROMPT_DIFF_MAX = 12_000
_BODY_LINES = 3


@dataclass
class Drift:
    profile: str
    skill: str
    edits: list[skill_sync.Edit]

    @property
    def fingerprint(self) -> str:
        digest = hashlib.sha256()
        for edit in sorted(self.edits, key=lambda e: e.relative):
            digest.update(edit.relative.encode() + b"\0" + edit.local + b"\0")
        return digest.hexdigest()[:12]

    @property
    def dedupe_key(self) -> str:
        return f"skill-drift:{self.profile}:{self.skill}:{self.fingerprint}"


def _lines(data: bytes) -> list[str]:
    return data.decode("utf-8", "replace").splitlines()


def diff_text(drift: Drift) -> str:
    out: list[str] = []
    for edit in drift.edits:
        out.extend(difflib.unified_diff(_lines(edit.upstream), _lines(edit.local), f"GACA/{edit.relative}",
                                        f"installed/{edit.relative}", lineterm="", n=1))
    return "\n".join(out)


def find(home: Path, source: Path | None = None) -> list[Drift]:
    """Every (profile, skill) with files edited since GACA installed them. Blocking: reads files."""
    source = source or skill_sync.default_source()
    found: list[Drift] = []
    for profile, env_path in hermes_connect.profile_env_paths(home).items():
        try:
            edited = skill_sync.edits(source, env_path.parent / "skills", default_profile=profile == "default")
        except (skill_sync.SkillSyncError, OSError):
            continue  # a profile we cannot read safely is not something to alert about every half hour
        by_skill: dict[str, list[skill_sync.Edit]] = {}
        for edit in edited:
            by_skill.setdefault(edit.relative.split("/", 1)[0], []).append(edit)
        found.extend(Drift(profile, skill, edits) for skill, edits in sorted(by_skill.items()))
    return found


def _counts(drift: Drift) -> tuple[int, int]:
    added = removed = 0
    for line in diff_text(drift).splitlines():
        if line.startswith("+") and not line.startswith("+++"):
            added += 1
        elif line.startswith("-") and not line.startswith("---"):
            removed += 1
    return added, removed


def _crew(user: UserDoc, profile: str) -> str | None:
    names = [m.name for m in user.crew]
    if profile in names:
        return profile
    if "default" in names:
        return "default"
    return user.default_crew or (names[0] if names else None)


def _actions(drift: Drift, diff: str) -> list[SuggestedAction]:
    shown = diff if len(diff) <= _PROMPT_DIFF_MAX else diff[:_PROMPT_DIFF_MAX] + "\n… (cut: the full edited file is kept by the restore step)"
    cmd = f"gaca-api skills restore {drift.skill} --profile {drift.profile}"
    where = f'the GACA skill "{drift.skill}" in Hermes profile "{drift.profile}"'
    move = (
        f"Use the gaca-preferences skill. {where.capitalize()} was edited after GACA installed it, so GACA upgrades no "
        f"longer reach it. This is exactly what changed (a diff from GACA's version to the installed one):\n\n{shown}\n\n"
        "Do these in order. 1) Turn each change into a short, plain-language preference line under the heading "
        f"`## {drift.skill}` in the gaca-preferences skill (replace \"(nothing yet)\" if it is still there; keep any lines "
        "already there). Write what I want, not the wording of the edit. 2) If a change cannot be said as a preference "
        "(a new command, a changed API call, new script behaviour), do not force it: list it for me as something that "
        f"needs a change to GACA itself. 3) Only once the preference lines are saved, run `{cmd}` (the command is usually "
        "~/.local/bin/gaca-api): it puts GACA's version back and keeps a copy of the edited file. If saving the "
        "preferences failed, do not restore. 4) Reply in a few lines: the preferences you saved, anything that needs a "
        "change to GACA, and where the copy was kept. Do not edit any file in a gaca skill folder yourself."
    )
    restore = (
        f"Run `{cmd}` (the command is usually ~/.local/bin/gaca-api). It puts GACA's version of {where} back and keeps a "
        "copy of the edited file. Do not edit any skill yourself. Reply in a line or two saying what was restored and "
        "where the copy was kept."
    )
    return [
        SuggestedAction(label="Move my changes to preferences", kind="skill.drift.move", prompt=move,
                        params={"profile": drift.profile, "skill": drift.skill}),
        SuggestedAction(label="Restore GACA's version", kind="skill.drift.restore", prompt=restore,
                        params={"profile": drift.profile, "skill": drift.skill}),
    ]


def build_alert(user: UserDoc, drift: Drift) -> AlertCreate:
    added, removed = _counts(drift)
    diff = diff_text(drift)
    files = len(drift.edits)
    first_added = [line[1:].strip() for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++") and line[1:].strip()]
    quoted = "".join(f"\n• {text[:140]}{'…' if len(text) > 140 else ''}" for text in first_added[:_BODY_LINES])
    body = (
        f"An agent edited {files} file{'s' if files != 1 else ''} of the GACA skill {drift.skill} (+{added} −{removed} lines). "
        "GACA upgrades no longer reach an edited file, so it will fall behind." + (f"\n\nWhat it added:{quoted}" if quoted else "") +
        "\n\nMove the change into your preferences (it keeps the intent, GACA keeps the skill), or restore GACA's version. "
        "Close this alert to keep it as it is."
    )
    return AlertCreate(
        kind=KIND,
        severity="info",
        title=f"An agent changed the GACA skill {drift.skill}",
        body=body,
        data={"profile": drift.profile, "skill": drift.skill, "files": [e.relative for e in drift.edits],
              "fingerprint": drift.fingerprint, "added": added, "removed": removed},
        dedupe_key=drift.dedupe_key,
        suggested_actions=_actions(drift, diff),
        source="gaca-api",
        crew=_crew(user, drift.profile),
    )


async def check(user: UserDoc) -> dict:
    """Look for edited skills and raise an alert for each one not already raised. Idempotent."""
    if settings.agent_access != "local":
        return {"checked": False, "edited": 0, "raised": 0}
    home = Path(settings.hermes_home).expanduser()
    if not home.is_dir():
        return {"checked": False, "edited": 0, "raised": 0}
    found = await asyncio.to_thread(find, home)
    raised = 0
    for drift in found:
        if await alerts_db.find_by_dedupe_key(user.id, drift.dedupe_key) is not None:
            continue  # raised before (open or closed): a closed one means "keep it as it is"
        await alerts_service.create(user.id, build_alert(user, drift))
        raised += 1
    return {"checked": True, "edited": len(found), "raised": raised}
