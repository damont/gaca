"""Put GACA's Hermes skills (the repo's `skills/` directory) into a Hermes skills folder.

Each Hermes profile has its own `skills/` directory, so every profile needs its own copy. They go
in a category folder of their own, `<profile>/skills/gaca/<skill>/…`, and nothing outside that
folder is ever touched.

Hermes agents are allowed to edit skills they find, so this never blindly overwrites. A manifest
records the hash of every file it wrote:
  * a file that is missing is written;
  * a file that still matches what was written last time is updated to the new version;
  * a file that has been changed since (by the agent or the user) is left alone and reported;
  * a file that no longer exists upstream is removed only if it is still unmodified.

Also run inside the sandboxed service when a crew member is created, so the source is read with the
same care as the target is written: regular files only, no symlinks, size limits, plain names.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

CATEGORY = "gaca"
LOCAL_CATEGORY = "gaca-local"  # the person's own, never written by sync(): see ensure_preferences
PREFERENCES = "gaca-preferences"
MANIFEST = ".gaca-managed.json"
_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
_PART = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
_MAX_FILE = 512 * 1024
_MAX_TOTAL = 4 * 1024 * 1024
_SKIP_DIRS = {"__pycache__"}
_SKIP_SUFFIXES = {".pyc", ".pyo"}

# Skills that belong to the default profile alone. The heartbeat is the person's own check-in (their
# mail, calendar and watch list) and its cron job is made on that profile only; another crew member's
# heartbeat would be a different job, written for what that member does, so it is not inherited.
DEFAULT_PROFILE_ONLY = frozenset({"gaca-heartbeat"})


class SkillSyncError(Exception):
    """The source or target is not something we will read from or write to."""


@dataclass
class SyncResult:
    written: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    unchanged: int = 0
    left_alone: list[str] = field(default_factory=list)  # changed since we wrote them

    @property
    def changed(self) -> bool:
        return bool(self.written or self.updated or self.removed)


def _preferences_text(skills: list[str]) -> str:
    sections = "\n\n".join(f"## {name}\n\n(nothing yet)" for name in skills)
    return f"""---
name: {PREFERENCES}
description: This person's own choices for how the GACA skills behave for them (what the heartbeat watches and skips, how the briefing is laid out, how loud alerts are, reminders habits). Load it whenever you use a gaca skill, and read the section for that skill first. When the person asks to change how GACA behaves, record the change here in plain words, not in the gaca skills themselves, which GACA replaces on upgrade.
license: MIT
metadata:
  author: GACA
---

# GACA preferences

This skill belongs to the person, not to GACA. GACA creates it once and never overwrites it. Edit it freely.

Keep each choice short and specific, with the reason when you know it. Put it under the heading of the skill it changes.
Remove a line when the person withdraws it. If a choice cannot be said in a sentence or two, it probably needs a change to
GACA itself, and the person should be told that instead.

{sections}
"""


def ensure_preferences(skills_dir: Path, source: Path | None = None) -> bool:
    """Create `<skills_dir>/gaca-local/gaca-preferences/SKILL.md` if it is not there yet; never touch
    it once it exists (it is the person's, and agents are meant to edit it). True if it was made."""
    names = sorted(rel.split("/", 1)[0] for rel in read_source(source or default_source()) if rel.endswith("/SKILL.md") and rel.count("/") == 1)
    _real_dir(skills_dir, create=False)
    folder = skills_dir / LOCAL_CATEGORY
    _real_dir(folder, create=True)
    folder = folder / PREFERENCES
    _real_dir(folder, create=True)
    target = folder / "SKILL.md"
    if os.path.lexists(target):
        return False
    _write_atomic(target, _preferences_text(names).encode(), 0o644)
    return True


def default_source() -> Path:
    """`skills/` next to the gaca-api directory in the repo this was installed from."""
    return Path(__file__).resolve().parents[3] / "skills"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_source(source: Path) -> dict[str, tuple[bytes, int]]:
    """`{"gaca-alerts/SKILL.md": (bytes, mode)}` for every file under `source`'s skill folders."""
    try:
        if source.is_symlink() or not source.is_dir():
            raise SkillSyncError(f"skills source {source} is not a directory")
    except OSError as error:
        raise SkillSyncError(f"cannot read skills source {source}: {error}") from None
    files: dict[str, tuple[bytes, int]] = {}
    total = 0
    for skill in sorted(source.iterdir()):
        if skill.is_symlink() or not skill.is_dir():
            continue  # a stray README next to the skills is not a skill
        if not _NAME.fullmatch(skill.name):
            raise SkillSyncError(f"not a valid skill name: {skill.name!r}")
        if not (skill / "SKILL.md").is_file():
            continue
        for current, dirs, names in os.walk(skill, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS)
            for name in sorted(names):
                path = Path(current) / name
                if path.suffix in _SKIP_SUFFIXES:
                    continue
                relative = path.relative_to(source)
                if not all(_PART.fullmatch(part) for part in relative.parts):
                    raise SkillSyncError(f"not a valid skill file name: {relative}")
                try:
                    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
                except OSError as error:
                    raise SkillSyncError(f"cannot read {relative}: {error}") from None
                try:
                    info = os.fstat(fd)
                    if not stat.S_ISREG(info.st_mode):
                        raise SkillSyncError(f"{relative} is not a regular file")
                    if info.st_size > _MAX_FILE:
                        raise SkillSyncError(f"{relative} is too large")
                    data = os.read(fd, _MAX_FILE + 1)
                finally:
                    os.close(fd)
                total += len(data)
                if total > _MAX_TOTAL:
                    raise SkillSyncError("the skills are too large")
                files[relative.as_posix()] = (data, 0o755 if info.st_mode & 0o100 else 0o644)
    return files


def _real_dir(path: Path, *, create: bool) -> None:
    """`path` must be a real directory (never a symlink); make it if allowed and absent."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        if not create:
            raise SkillSyncError(f"{path} does not exist") from None
        os.mkdir(path, 0o755)
        return
    if not stat.S_ISDIR(info.st_mode):
        raise SkillSyncError(f"{path} is not a real directory")


def _read_manifest(directory: Path) -> dict[str, str]:
    try:
        fd = os.open(directory / MANIFEST, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return {}
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return {}
        raw = os.read(fd, 1_000_000)
    finally:
        os.close(fd)
    try:
        files = json.loads(raw).get("files", {})
    except (ValueError, AttributeError):
        return {}
    return {k: v for k, v in files.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(files, dict) else {}


def _current_hash(path: Path) -> str | None:
    """Hash of the regular file at `path`, or None if absent. A non-regular file (symlink, directory)
    raises: it is not ours and not safe to replace."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except FileNotFoundError:
        return None
    except OSError as error:
        raise SkillSyncError(f"{path} cannot be read safely: {error}") from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise SkillSyncError(f"{path} is not a regular file")
        return _sha(os.read(fd, _MAX_FILE + 1))
    finally:
        os.close(fd)


def _write_atomic(path: Path, data: bytes, mode: int) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".gaca-skill.")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _prune_empty(folder: Path, root: Path) -> None:
    """Remove `folder` and its parents up to (not including) `root` while they are empty, so a retired
    skill does not leave an empty directory behind."""
    while folder != root and root in folder.parents:
        try:
            os.rmdir(folder)
        except OSError:
            return
        folder = folder.parent


@dataclass
class Edit:
    relative: str
    local: bytes
    upstream: bytes


def _read_bytes(path: Path) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise SkillSyncError(f"{path} is not a regular file")
        return os.read(fd, _MAX_FILE + 1)
    finally:
        os.close(fd)


def edits(source: Path, skills_dir: Path, *, default_profile: bool = False) -> list[Edit]:
    """The installed GACA skill files that someone has changed since GACA wrote them, with both versions.
    These are exactly the files `sync` leaves alone, so they no longer receive upgrades."""
    wanted = read_source(source)
    if not default_profile:
        wanted = {rel: v for rel, v in wanted.items() if rel.split("/", 1)[0] not in DEFAULT_PROFILE_ONLY}
    root = skills_dir / CATEGORY
    if not root.is_dir() or root.is_symlink():
        return []
    manifest = _read_manifest(root)
    found: list[Edit] = []
    for relative, (data, _mode) in wanted.items():
        try:
            current = _current_hash(root / relative)
        except SkillSyncError:
            continue
        if current is None or current == _sha(data) or manifest.get(relative) == current:
            continue
        found.append(Edit(relative, _read_bytes(root / relative), data))
    return found


def restore(
    source: Path, skills_dir: Path, keep_dir: Path, *, default_profile: bool = False, only: set[str] | None = None
) -> list[str]:
    """Put GACA's version back over every edited file (or just those of the skills named in `only`),
    first saving the edited one under `keep_dir` so nothing is lost. Returns the files restored."""
    wanted = read_source(source)
    done: list[str] = []
    for edit in edits(source, skills_dir, default_profile=default_profile):
        if only and edit.relative.split("/", 1)[0] not in only:
            continue
        saved = keep_dir / edit.relative
        saved.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        _write_atomic(saved, edit.local, 0o600)
        _write_atomic(skills_dir / CATEGORY / edit.relative, edit.upstream, wanted[edit.relative][1])
        done.append(edit.relative)
    if done:
        sync(source, skills_dir, default_profile=default_profile)  # bring the manifest up to date
    return done


def sync(
    source: Path,
    skills_dir: Path,
    *,
    create_skills_dir: bool = False,
    dry_run: bool = False,
    default_profile: bool = False,
) -> SyncResult:
    """Install the skills under `source` into `<skills_dir>/gaca/`. `skills_dir` is a Hermes
    profile's own skills folder: it must already exist unless `create_skills_dir` (a profile that
    was only just made may not have one yet). `dry_run` reports what would change and writes nothing.
    `default_profile` says this is the default profile's folder; only it gets DEFAULT_PROFILE_ONLY
    skills, and an unmodified copy already in another profile is removed like any retired skill."""
    wanted = read_source(source)
    if not default_profile:
        wanted = {rel: v for rel, v in wanted.items() if rel.split("/", 1)[0] not in DEFAULT_PROFILE_ONLY}
    if dry_run and not skills_dir.exists():
        return SyncResult(written=list(wanted))
    _real_dir(skills_dir, create=create_skills_dir and not dry_run)
    root = skills_dir / CATEGORY
    if dry_run and not root.exists():
        return SyncResult(written=list(wanted))
    _real_dir(root, create=not dry_run)
    manifest = _read_manifest(root)
    result = SyncResult()
    recorded: dict[str, str] = {}

    for relative, (data, mode) in wanted.items():
        target = root / relative
        folder = root
        for part in Path(relative).parent.parts:
            folder = folder / part
            if dry_run and not folder.exists():
                break
            _real_dir(folder, create=not dry_run)
        desired = _sha(data)
        current = _current_hash(target) if (not dry_run or folder.exists()) and (not dry_run or target.exists()) else None
        if current is None:
            if not dry_run:
                _write_atomic(target, data, mode)
            result.written.append(relative)
            recorded[relative] = desired
        elif current == desired:
            result.unchanged += 1
            recorded[relative] = desired
        elif manifest.get(relative) == current:  # untouched since we put it there: safe to update
            if not dry_run:
                _write_atomic(target, data, mode)
            result.updated.append(relative)
            recorded[relative] = desired
        else:  # edited since (or never ours): leave it, and keep remembering what we last wrote
            result.left_alone.append(relative)
            if relative in manifest:
                recorded[relative] = manifest[relative]

    for relative, old_hash in manifest.items():
        if relative in wanted:
            continue
        target = root / relative
        try:
            current = _current_hash(target)
        except SkillSyncError:
            continue
        if current is None:
            continue
        if current == old_hash:
            if not dry_run:
                os.unlink(target)
                _prune_empty(target.parent, root)
            result.removed.append(relative)
        else:
            result.left_alone.append(relative)
            recorded[relative] = old_hash

    if not dry_run:
        _write_atomic(root / MANIFEST, json.dumps({"files": recorded}, indent=2, sort_keys=True).encode(), 0o644)
    return result
