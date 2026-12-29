"""The quiet side of the detach layer, run by the app with no model (so no tokens):

  * the morning release: alerts held back overnight reach the phone as ONE push when quiet hours end;
  * the end-of-day wrap: one alert, no buzz, saying what came in, what was handled and by whom, what
    is still open, and what stayed off the phone, so the day can be closed;
  * on Sundays the wrap becomes the week in review: volume against last week, how many buzzed,
    how long things waited, and a button to hear less about whatever the person keeps closing as
    not useful.

It can measure alerts, not screen time or app opens: nothing in the API sees those.
Rules for what buzzes live in services/attention.py.
"""
from __future__ import annotations

import asyncio
import logging
import statistics
from contextlib import suppress
from datetime import datetime, timedelta, timezone

from ..config import settings
from ..db import alerts as alerts_db
from ..db import meta as meta_db
from ..db import users as users_db
from ..models.alert import AlertDoc, SuggestedAction
from ..models.user import UserDoc
from ..schemas.alert import AlertCreate
from ..db import artifacts as artifacts_db
from ..schemas.artifact import ArtifactPatch
from . import alerts as alerts_service
from . import artifacts as artifacts_service
from . import attention
from . import push as push_service
from .efficiency_watch import _crew_for_alert

logger = logging.getLogger(__name__)

DAY_KIND = "attention.wrap"
WEEK_KIND = "attention.week"
_CHECK_SECONDS = 1800.0
_NOISY_AT = 3          # closed as not useful this many times in a week: offer to hear less of that kind
_MAX_LISTED = 5


def _real(alerts: list[AlertDoc]) -> list[AlertDoc]:
    return [a for a in alerts if not a.kind.startswith("attention.")]


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _outcomes(alerts: list[AlertDoc]) -> str:
    gaca = sum(a.status == "done_by_gaca" for a in alerts)
    me = sum(a.status == "done_by_me" for a in alerts)
    noted = sum(a.status == "noted" for a in alerts)
    useless = sum(a.status == "not_useful" for a in alerts)
    parts = [f"{gaca} handled by GACA", f"{me} by you", f"{noted} noted", f"{useless} not useful"]
    return ", ".join(parts)


def _held(alerts: list[AlertDoc]) -> list[AlertDoc]:
    return [a for a in alerts if a.pushed is False and a.held_reason != attention.REPORT]


def build_day(user: UserDoc, alerts: list[AlertDoc], local: datetime) -> AlertCreate | None:
    today = [a for a in _real(alerts) if a.created_at.astimezone(local.tzinfo).date() == local.date()]
    open_now = [a for a in _real(alerts) if a.status == "new"]
    if not today and not open_now:
        return None  # a day with nothing in it earns no alert
    lines = []
    if today:
        held = _held(today)
        lines.append(f"{_plural(len(today), 'alert')} came in today: {_outcomes(today)}.")
        if held:
            lines.append(f"{len(held)} stayed off your phone ({_reasons(held)}).")
    if open_now:
        lines.append("Still open:\n" + "\n".join(f"- {a.title}" for a in open_now[:_MAX_LISTED])
                     + (f"\n- and {len(open_now) - _MAX_LISTED} more" if len(open_now) > _MAX_LISTED else ""))
        lines.append("None of it needs you tonight. It will be in the morning briefing.")
        title = f"Today: {_plural(len(open_now), 'thing')} still open"
    else:
        lines.append("Nothing is waiting on you. You can put the phone down.")
        title = "Today: nothing left waiting on you"
    return AlertCreate(
        kind=DAY_KIND, severity="info", title=title, body="\n\n".join(lines),
        data={"date": local.date().isoformat(), "came_in": len(today), "open": len(open_now)},
        dedupe_key=f"wrap:{local.date().isoformat()}", source="gaca-api", crew=_crew_for_alert(user),
    )


def _reasons(held: list[AlertDoc]) -> str:
    seen: dict[str, int] = {}
    for a in held:
        seen[a.held_reason or "held"] = seen.get(a.held_reason or "held", 0) + 1
    return ", ".join(f"{n} {why}" for why, n in seen.items())


def _minutes_to_close(alerts: list[AlertDoc]) -> int | None:
    waits = [(a.status_changed_at - a.created_at).total_seconds() / 60
             for a in alerts if a.status in ("done_by_me", "noted", "not_useful") and a.status_changed_at > a.created_at]
    return round(statistics.median(waits)) if waits else None


def build_week(user: UserDoc, alerts: list[AlertDoc], local: datetime) -> AlertCreate | None:
    real = _real(alerts)
    since = local - timedelta(days=7)
    week = [a for a in real if a.created_at.astimezone(local.tzinfo) > since]
    before = [a for a in real if since - timedelta(days=7) < a.created_at.astimezone(local.tzinfo) <= since]
    if not week:
        return None
    buzzed = sum(1 for a in week if a.pushed is not False)
    parts = [f"{_plural(len(week), 'alert')} this week, {len(before)} the week before. "
             f"{buzzed} buzzed your phone; {len(week) - buzzed} waited in the app."]
    parts.append(f"{_outcomes(week)}.")
    wait = _minutes_to_close(week)
    if wait is not None:
        parts.append(f"The ones you closed waited about {wait} minutes, typically.")
    useless: dict[str, list[AlertDoc]] = {}
    for a in week:
        if a.status == "not_useful":
            useless.setdefault(a.kind, []).append(a)
    noisy = sorted((k for k, v in useless.items() if len(v) >= _NOISY_AT), key=lambda k: -len(useless[k]))[:2]
    actions = [
        SuggestedAction(
            label=f"Alert me less about {kind}", kind="preferences.update",
            params={"detail": f"{len(useless[kind])} closed as not useful this week"},
            prompt=(f"Use the gaca-preferences skill. I closed {len(useless[kind])} alerts of kind '{kind}' as not "
                    f"useful this week (for example \"{useless[kind][0].title}\"). Under the heading gaca-heartbeat, "
                    f"record that I do not want alerts of that kind unless they need a decision today. "
                    "Reply in one line with what you wrote."),
        )
        for kind in noisy
    ]
    if noisy:
        parts.append("You closed these as not useful three or more times: " + ", ".join(noisy) + ".")
    parts.append("GACA can count alerts, not screen time, so this is only what reached you.")
    delta = len(week) - len(before)
    title = (f"Your week: {_plural(len(week), 'alert')}" +
             (f", {abs(delta)} {'fewer' if delta < 0 else 'more'} than last week" if before and delta else ""))
    key = local.isocalendar()
    return AlertCreate(
        kind=WEEK_KIND, severity="info", title=title, body="\n\n".join(parts), suggested_actions=actions,
        data={"alerts": len(week), "previous": len(before), "buzzed": buzzed},
        dedupe_key=f"week:{key[0]}-W{key[1]:02d}", source="gaca-api", crew=_crew_for_alert(user),
    )


async def wrap(user: UserDoc, now: datetime | None = None, *, force: bool = False) -> AlertDoc | None:
    """Post today's wrap (the week in review on Sundays) once the wrap hour has passed."""
    settings_ = user.heartbeat
    now = now or datetime.now(timezone.utc)
    local = now.astimezone(attention.zone(user))
    marker = f"attention:wrap:{user.id}:{local.date().isoformat()}"
    if not force and (not settings_.wrap_enabled or local.hour < settings_.wrap_hour
                      or await meta_db.get(marker) is not None):
        return None
    alerts = await alerts_db.find_by_user(user.id)
    payload = build_week(user, alerts, local) if local.weekday() == 6 else build_day(user, alerts, local)
    await meta_db.put(marker, {"at": now.isoformat(), "posted": payload is not None})
    if payload is None:
        return None
    alert, _ = await alerts_service.create(user.id, payload)
    return alert


async def release(user: UserDoc, now: datetime | None = None) -> int:
    """When quiet hours end, push what waited as one notification. Returns how many it covered."""
    now = now or datetime.now(timezone.utc)
    local = now.astimezone(attention.zone(user))
    marker = f"attention:released:{user.id}:{local.date().isoformat()}"
    if attention.in_quiet_hours(user.heartbeat, local) or await meta_db.get(marker) is not None:
        return 0
    waiting = [a for a in await alerts_db.find_by_user(user.id)
               if a.status == "new" and a.held_reason == attention.QUIET_HOURS and a.pushed is False]
    await meta_db.put(marker, {"at": now.isoformat(), "count": len(waiting)})
    if not waiting:
        return 0
    newest = waiting[0]
    for a in waiting:
        await alerts_db.replace(a.model_copy(update={"pushed": True, "pushed_at": now, "held_reason": None}))
    await push_service.notify(
        user.id,
        title=newest.title if len(waiting) == 1 else f"{len(waiting)} things waited overnight",
        body=newest.body or "" if len(waiting) == 1 else "; ".join(a.title for a in waiting[:3]),
        alert_id=newest.id,
        severity="warn" if any(a.severity != "info" for a in waiting) else "info",
    )
    return len(waiting)


def _utc(moment: datetime) -> datetime:
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment.astimezone(timezone.utc)


PAGES_KIND = "attention.pages"
_MAX_PUT_AWAY = 10


async def tidy_pages(user: UserDoc, now: datetime | None = None) -> list[str]:
    """Once a day, put away pages nobody has opened, changed or created for `archive_unused_pages_days`.
    Archived, never deleted: the data stays and a tap brings the page back. One quiet alert names them.
    Returns the titles."""
    days = user.heartbeat.archive_unused_pages_days
    now = now or datetime.now(timezone.utc)
    marker = f"attention:pages:{user.id}:{now.astimezone(attention.zone(user)).date().isoformat()}"
    if days <= 0 or await meta_db.get(marker) is not None:
        return []
    cutoff = now - timedelta(days=days)
    rows = await artifacts_db.find_many(user.id, False, None, None, 1000)
    stale = []
    for row in rows:
        seen = max(_utc(t) for t in (row.doc.last_opened_at, row.doc.created_at, row.updated_at) if t)
        if seen < cutoff:
            stale.append((seen, row))
    stale.sort(key=lambda pair: pair[0])
    put_away = stale[:_MAX_PUT_AWAY]
    await meta_db.put(marker, {"at": now.isoformat(), "count": len(put_away)})
    if not put_away:
        return []
    for _, row in put_away:
        await artifacts_service.patch(user.id, row.doc.id, ArtifactPatch(archived=True))
    titles = [row.doc.title for _, row in put_away]
    await alerts_service.create(user.id, AlertCreate(
        kind=PAGES_KIND, severity="info", source="gaca-api", crew=_crew_for_alert(user),
        title=f"Put away {_plural(len(titles), 'unused page')}",
        body=(f"Nobody opened or changed these for {days} days, so they were archived (nothing was deleted):\n"
              + "\n".join(f"- {t}" for t in titles) + "\n\nThey are under Archived in the Artifacts tab."),
        dedupe_key=f"pages:{now.date().isoformat()}",
        suggested_actions=[SuggestedAction(
            label=f"Bring back {row.doc.title}", kind="artifact.unarchive",
            prompt=(f'Use the gaca-artifacts skill: run `unarchive {row.doc.id}` to bring the page "{row.doc.title}" '
                    "back, then confirm in one line."))
            for _, row in put_away[:5]],
    ))
    return titles


async def _loop() -> None:
    await asyncio.sleep(90.0)
    while True:
        try:
            user = await users_db.first()
            if user is not None:
                await release(user)
                await tidy_pages(user)
                await wrap(user)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("attention pass failed")
        await asyncio.sleep(_CHECK_SECONDS)


def start() -> asyncio.Task | None:
    if not settings.attention_watch:
        return None
    return asyncio.create_task(_loop(), name="attention-watch")


async def stop(task: asyncio.Task | None) -> None:
    if task is None:
        return
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task
