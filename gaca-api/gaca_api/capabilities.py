"""What this box's Hermes can actually do for the person: mail and calendar, web search, code tools.

`gaca-api doctor` shows it, and the `gaca-setup` skill asks the agent to check the same things against its own
tools. Nothing here is a problem when missing: these are the optional senses GACA's skills use when they are
there (gaca-heartbeat reads mail, gaca-briefing searches the web, the development playbook uses git). Each
line says what the missing one costs and how to add it, in words rather than a tutorial.
"""
from __future__ import annotations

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


def _google(home: Path) -> bool:
    """A Google sign-in the google-workspace skill saved (Gmail, Calendar, Drive share one token)."""
    return any((p / "google_token.json").is_file() for p in (home, *sorted((home / "profiles").glob("*"))))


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
    if _google(home):
        found.append(Capability("mail_calendar", True, "mail and calendar: Google is connected, so the agent can read mail and see your calendar"))
    else:
        found.append(Capability("mail_calendar", False, "mail and calendar: no Google sign-in found",
                                "without one the agent can't watch mail or the calendar; ask your agent to set up the google-workspace skill"))
    backend = _web_backend(home)
    if backend:
        found.append(Capability("web_search", True, f"web search: {backend}"))
    else:
        found.append(Capability("web_search", False, "web search: no provider set in Hermes",
                                "briefings can't include news or weather lookups; set `web.backend` in Hermes's config.yaml (e.g. tavily) and its API key"))
    if shell.which("git"):
        gh = shell.which("gh")
        found.append(Capability("code", True, "development: git is installed" + (", and gh for GitHub" if gh else "")))
        if not gh:
            found.append(Capability("github", False, "development: the GitHub CLI (gh) is not installed",
                                    "the agent can't open pull requests or read CI here; install gh and run `gh auth login`"))
    else:
        found.append(Capability("code", False, "development: git is not installed", "the agent can't look after code projects here"))
    return found
