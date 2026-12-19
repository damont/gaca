"""What this box's Hermes can actually do for the person: mail and calendar, web search, code tools.

GACA does not care which mail, calendar or search provider the person uses, and nothing here prefers one. The
agent can reach mail and calendars any way it likes (a Google sign-in, IMAP, a calendar the person built). What
GACA can see from outside is limited to the integrations it can recognise, today Google's saved sign-in, so
"not found" here means "not found by GACA", never "not available": `gaca-setup` has the agent say what it
can reach itself.

`gaca-api doctor` shows it, and the `gaca-setup` skill asks the agent to check the same things against its own
tools. Nothing here is a problem when missing: these are the optional senses GACA's skills use when they are
there (gaca-heartbeat reads mail, gaca-briefing searches the web, the development playbook uses git). Each
line says what the missing one costs and how to add it, in words rather than a tutorial.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from .installer.shell import Shell


@dataclass(frozen=True)
class Capability:
    key: str
    found: bool
    what: str          # "Google mail and calendar are connected"
    missing: str = ""  # what it means if absent, and the one-line way to add it


def _google_scopes(home: Path) -> set[str] | None:
    """The permissions the google-workspace skill's saved sign-in holds, or None if there is no sign-in."""
    scopes: set[str] | None = None
    for base in (home, *sorted((home / "profiles").glob("*"))):
        path = base / "google_token.json"
        if not path.is_file():
            continue
        scopes = scopes or set()
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        granted = data.get("scopes") or data.get("scope") or []
        scopes.update(granted.split() if isinstance(granted, str) else granted)
    return scopes


def _web_backend(home: Path) -> str | None:
    """The web-search provider named in Hermes's config (`web:` then `backend:`), if it is a real one."""
    try:
        text = (home / "config.yaml").read_text(errors="replace")
    except OSError:
        return None
    block = re.search(r"^web:\s*\n((?:[ \t]+.*\n?|\n)+)", text, re.M)
    match = re.search(r"^\s+backend:\s*['\"]?([\w.-]+)", block.group(1), re.M) if block else None
    backend = match.group(1) if match else None
    return None if backend in (None, "", "none", "null", "local") else backend


def detect(shell: Shell, home: Path) -> list[Capability]:
    found: list[Capability] = []
    scopes = _google_scopes(home)
    if scopes is None:
        found.append(Capability("mail", False, "mail and calendar: no Google sign-in found (the agent may reach them another way)",
                                "GACA only recognises Google's sign-in from here; ask your agent what mail and calendar it can reach, or run the gaca-setup skill"))
    else:
        has = lambda *needles: any(n in scope for scope in scopes for n in needles)  # noqa: E731
        if has("gmail.modify", "mail.google.com"):
            found.append(Capability("mail", True, "mail (Google): the agent can read it and tidy it (move to Trash, never delete for good)"))
        elif has("gmail"):
            found.append(Capability("mail", True, "mail (Google): the agent can read it but not change it",
                                    "to let it clear clutter into Trash, sign Google in again with the gmail.modify permission (gaca-mail explains)"))
        else:
            found.append(Capability("mail", False, "mail: Google is signed in but without Gmail access",
                                    "sign Google in again and allow Gmail (read-only is enough to start)"))
        if has("calendar"):
            found.append(Capability("calendar", True, "calendar (Google): the agent can see it"))
        else:
            found.append(Capability("calendar", False, "calendar (Google): signed in without calendar access",
                                    "fine if your calendar is somewhere else; otherwise sign Google in again and allow Calendar"))
    backend = _web_backend(home)
    if backend:
        found.append(Capability("web_search", True, f"web search: {backend}"))
    else:
        found.append(Capability("web_search", False, "web search: no provider set in Hermes",
                                "briefings can't include news or weather lookups; set `web.backend` in Hermes's config.yaml (e.g. tavily) and its API key"))
    if shell.which("git"):
        gh = shell.which("gh") or next((str(p) for p in (Path.home() / ".local" / "bin" / "gh", Path("/snap/bin/gh")) if p.is_file()), None)
        found.append(Capability("code", True, "development: git is installed" + (", and gh for GitHub" if gh else "")))
        if gh is None:
            found.append(Capability("github", False, "development: the GitHub CLI (gh) is not installed",
                                    "the agent can't open pull requests or read test results here; install gh and run `gh auth login`"))
        elif shell.run([gh, "auth", "status"], timeout=20).returncode != 0:
            found.append(Capability("github", False, "development: gh is installed but not signed in to GitHub",
                                    "run `gh auth login` as the user the agent runs as; until then it can prepare changes but not open pull requests"))
    else:
        found.append(Capability("code", False, "development: git is not installed", "the agent can't look after code projects here"))
    return found
