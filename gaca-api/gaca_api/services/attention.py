"""When an alert may buzz the phone. Pure rules, no model, no HTTP.

The aim is less phone, not more pings. An alert is always kept (the app, the end-of-day wrap and
the briefing show it); this only decides whether it also *buzzes*:

  * `urgent` and reminders always buzz: the person asked for the second and the first is an emergency.
  * Reports (the end-of-day wrap, the weekly efficiency check, skill-drift notices) never buzz.
  * Everything else waits out the owner's quiet hours, and stops buzzing after a daily limit
    (`max_pushes_per_day`, all sources together). Held alerts are released as ONE push when quiet
    hours end (services/attention_watch.py).

Severity is not the rule for "report" because the heartbeat posts real, needs-you alerts as `info`.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from ..models.alert import AlertDoc
from ..models.heartbeat import HeartbeatSettings
from ..models.user import UserDoc

REPORT_PREFIXES = ("attention.", "efficiency.", "skill.drift")
ALWAYS_PREFIXES = ("reminder",)

QUIET_HOURS = "quiet hours"
DAILY_LIMIT = "daily limit"
REPORT = "report"


@dataclass(frozen=True)
class Verdict:
    push: bool
    reason: str | None = None


def zone(user: UserDoc):
    name = user.heartbeat.timezone
    if name:
        try:
            return ZoneInfo(name)
        except Exception:  # noqa: BLE001 - a bad stored name falls back to the machine's zone
            pass
    return datetime.now().astimezone().tzinfo


def is_report(kind: str) -> bool:
    return kind.startswith(REPORT_PREFIXES)


def in_quiet_hours(settings: HeartbeatSettings, local: datetime) -> bool:
    start, end, hour = settings.quiet_start_hour, settings.quiet_end_hour, local.hour
    if start == end:
        return False
    return hour >= start or hour < end if start > end else start <= hour < end


def counts_against_limit(alert: AlertDoc) -> bool:
    return bool(alert.pushed) and alert.severity != "urgent" and not alert.kind.startswith(ALWAYS_PREFIXES)


def decide(user: UserDoc | None, kind: str, severity: str, now: datetime, earlier: list[AlertDoc]) -> Verdict:
    """Should this alert buzz? `earlier` is the owner's other alerts (for the day's count)."""
    if is_report(kind):
        return Verdict(False, REPORT)
    if user is None or severity == "urgent" or kind.startswith(ALWAYS_PREFIXES):
        return Verdict(True)
    local = now.astimezone(zone(user))
    if in_quiet_hours(user.heartbeat, local):
        return Verdict(False, QUIET_HOURS)
    today = local.date()
    sent = sum(
        1 for a in earlier
        if counts_against_limit(a) and a.pushed_at and a.pushed_at.astimezone(local.tzinfo).date() == today
    )
    if sent >= user.heartbeat.max_pushes_per_day:
        return Verdict(False, DAILY_LIMIT)
    return Verdict(True)
