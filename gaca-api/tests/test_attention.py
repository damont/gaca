"""The detach layer: what may buzz the phone, the morning release, the end-of-day wrap and the
week in review (services/attention.py, services/attention_watch.py)."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from gaca_api.config import settings
from gaca_api.db import alerts as alerts_db
from gaca_api.db import client
from gaca_api.models.alert import AlertDoc
from gaca_api.models.user import CrewMember
from gaca_api.schemas.alert import AlertCreate
from gaca_api.services import alerts as alerts_service
from gaca_api.services import attention, attention_watch
from tests.conftest import make_owner

REAL_IN_QUIET_HOURS = attention.in_quiet_hours

# 2026-12-16 is a Wednesday. New York is UTC-5 in winter.
def ny(day, hour, minute=0):
    return datetime(2026, 12, day, tzinfo=timezone.utc) + timedelta(hours=hour + 5, minutes=minute)


@pytest.fixture(autouse=True)
def real_quiet_hours(monkeypatch):
    monkeypatch.setattr(attention, "in_quiet_hours", REAL_IN_QUIET_HOURS)


@pytest.fixture
def world(tmp_path, monkeypatch):
    settings.db_path = str(tmp_path / "t.db")
    buzzes = []

    async def notify(user_id, **kw):
        buzzes.append(kw)

    monkeypatch.setattr(alerts_service.push_service, "notify", notify)
    monkeypatch.setattr(attention_watch.push_service, "notify", notify)
    clock = {"now": ny(16, 12)}
    monkeypatch.setattr(alerts_service, "utcnow", lambda: clock["now"])
    return {"buzzes": buzzes, "clock": clock}


def run_in_db(coro_fn, **heartbeat):
    async def go():
        await client.connect()
        try:
            owner = await make_owner()
            owner = owner.model_copy(update={
                "crew": [CrewMember(name="default", port=1, api_key="k", color="blue")],
                "heartbeat": owner.heartbeat.model_copy(update={"timezone": "America/New_York", **heartbeat})})
            from gaca_api.db import users as users_db
            await users_db.replace(owner)
            return await coro_fn(owner)
        finally:
            await client.close()
    return asyncio.run(go())


def post(owner, title="Landlord wants Thursday", kind="email.flagged", severity="info", key=None):
    return alerts_service.create(owner.id, AlertCreate(kind=kind, severity=severity, title=title, dedupe_key=key))


def test_quiet_hours_wrap_midnight_and_equal_hours_mean_none():
    from gaca_api.models.heartbeat import HeartbeatSettings
    s = HeartbeatSettings()
    local = lambda h: datetime(2026, 12, 16, h)  # noqa: E731
    assert [REAL_IN_QUIET_HOURS(s, local(h)) for h in (6, 7, 12, 21, 22, 23)] == [True, False, False, False, True, True]
    assert not REAL_IN_QUIET_HOURS(HeartbeatSettings(quiet_start_hour=8, quiet_end_hour=8), local(3))


def test_an_ordinary_alert_buzzes_by_day_and_waits_out_the_night(world):
    async def go(owner):
        day, _ = await post(owner, "Daytime")
        world["clock"]["now"] = ny(16, 23)
        night, _ = await post(owner, "Late")
        return day, night

    day, night = run_in_db(go)
    assert day.pushed is True and night.pushed is False and night.held_reason == "quiet hours"
    assert [b["title"] for b in world["buzzes"]] == ["Daytime"]


def test_urgent_and_reminders_always_buzz_and_reports_never_do(world):
    async def go(owner):
        world["clock"]["now"] = ny(16, 23)
        return [(await post(owner, k, kind=k, severity=s))[0].pushed
                for k, s in (("a", "urgent"), ("reminder", "warn"), ("efficiency.weekly", "info"), ("attention.wrap", "warn"))]

    assert run_in_db(go) == [True, True, False, False]


def test_past_the_daily_limit_alerts_are_kept_but_stop_buzzing(world):
    async def go(owner):
        outcomes = [(await post(owner, f"n{i}"))[0].pushed for i in range(4)]
        urgent, _ = await post(owner, "fire", severity="urgent")
        world["clock"]["now"] = ny(17, 12)
        tomorrow, _ = await post(owner, "next day")
        return outcomes, urgent.pushed, tomorrow.pushed, len(await alerts_db.find_by_user(owner.id))

    outcomes, urgent, tomorrow, stored = run_in_db(go, max_pushes_per_day=2)
    assert outcomes == [True, True, False, False] and urgent is True and tomorrow is True and stored == 6


def test_a_repost_of_an_open_alert_does_not_buzz_again_but_a_reopened_one_does(world):
    async def go(owner):
        first, _ = await post(owner, "Disk", key="disk")
        again, created = await post(owner, "Disk 90%", key="disk")
        await alerts_service.dismiss(owner.id, first.id)
        reopened, _ = await post(owner, "Disk 95%", key="disk")
        return created, again.title

    created, title = run_in_db(go)
    assert created is False and title == "Disk 90%"
    assert [b["title"] for b in world["buzzes"]] == ["Disk", "Disk 95%"]


def test_what_waited_overnight_reaches_the_phone_as_one_push_in_the_morning(world):
    async def go(owner):
        world["clock"]["now"] = ny(16, 23)
        await post(owner, "Late one")
        await post(owner, "Late two")
        early = await attention_watch.release(owner, ny(17, 5))
        morning = await attention_watch.release(owner, ny(17, 8))
        again = await attention_watch.release(owner, ny(17, 9))
        return early, morning, again, [a.pushed for a in await alerts_db.find_by_user(owner.id)]

    early, morning, again, flags = run_in_db(go)
    assert (early, morning, again) == (0, 2, 0) and flags == [True, True]
    assert [b["title"] for b in world["buzzes"]] == ["2 things waited overnight"]


def alert(owner_id, title, days_ago=0, status="new", pushed=True, kind="email.flagged", minutes_open=0, base=None):
    created = (base or ny(16, 12)) - timedelta(days=days_ago)
    return AlertDoc(user_id=owner_id, kind=kind, title=title, status=status, created_at=created,
                    status_changed_at=created + timedelta(minutes=minutes_open), pushed=pushed,
                    held_reason=None if pushed else "daily limit")


def test_the_wrap_says_what_happened_and_what_is_left_and_waits_for_its_hour(world):
    async def go(owner):
        for a in (alert(owner.id, "Done", status="done_by_gaca"), alert(owner.id, "Mine", status="done_by_me"),
                  alert(owner.id, "Waiting", pushed=False), alert(owner.id, "Old open", days_ago=3)):
            await alerts_db.insert(a)
        early = await attention_watch.wrap(owner, ny(16, 17))
        posted = await attention_watch.wrap(owner, ny(16, 18))
        again = await attention_watch.wrap(owner, ny(16, 20))
        return early, posted, again

    early, posted, again = run_in_db(go)
    assert early is None and again is None
    assert posted.kind == "attention.wrap" and posted.severity == "info" and posted.pushed is False
    assert posted.title == "Today: 2 things still open"
    assert "3 alerts came in today: 1 handled by GACA, 1 by you" in posted.body
    assert "1 stayed off your phone (1 daily limit)" in posted.body
    assert "- Waiting" in posted.body and "- Old open" in posted.body
    assert "needs you tonight" not in posted.body and "stays open in the app" in posted.body
    assert world["buzzes"] == []


def test_a_clear_day_says_so_and_an_empty_day_posts_nothing(world):
    async def go(owner):
        empty = await attention_watch.wrap(owner, ny(15, 19))
        await alerts_db.insert(alert(owner.id, "Done", status="noted"))
        clear = await attention_watch.wrap(owner, ny(16, 19))
        return empty, clear

    empty, clear = run_in_db(go)
    assert empty is None
    assert clear.title == "Today: nothing left waiting on you" and "put the phone down" in clear.body


def test_the_wrap_can_be_switched_off(world):
    async def go(owner):
        await alerts_db.insert(alert(owner.id, "x"))
        return await attention_watch.wrap(owner, ny(16, 19))

    assert run_in_db(go, wrap_enabled=False) is None


def test_on_sunday_the_wrap_is_the_week_and_offers_to_hear_less_of_a_noisy_kind(world):
    sunday = ny(20, 19)

    async def go(owner):
        for i in range(4):
            await alerts_db.insert(alert(owner.id, f"Promo {i}", days_ago=1 + i % 3, status="not_useful",
                                         kind="email.promo", minutes_open=30, base=sunday))
        await alerts_db.insert(alert(owner.id, "Real", days_ago=2, status="done_by_me", minutes_open=10, base=sunday))
        await alerts_db.insert(alert(owner.id, "Last week", days_ago=9, base=sunday))
        return await attention_watch.wrap(owner, sunday)

    posted = run_in_db(go)
    assert posted.kind == "attention.week" and posted.dedupe_key == "week:2026-W51"
    assert posted.title == "Your week: 5 alerts, 4 more than last week"
    assert "1 the week before" in posted.body and "not screen time" in posted.body
    [action] = posted.suggested_actions
    assert action.label == "Alert me less about email.promo" and "gaca-preferences" in action.prompt
    assert "gaca-heartbeat" in action.prompt


# ── putting unused pages away ────────────────────────────────────────────────

from gaca_api.schemas.artifact import ArtifactCreate  # noqa: E402
from gaca_api.services import artifacts as artifacts_service  # noqa: E402


def test_pages_nobody_used_for_a_month_and_a_half_are_put_away_not_deleted(world, monkeypatch):
    async def go(owner):
        now = ny(20, 12)
        for title, age in (("Old costco", 60), ("Fresh trip", 5), ("Quiet but opened", 70)):
            monkeypatch.setattr(artifacts_service, "utcnow", lambda age=age: now - timedelta(days=age))
            page = await artifacts_service.create(owner.id, ArtifactCreate(title=title, html="<p>x</p>"))
            if title == "Quiet but opened":
                monkeypatch.setattr(artifacts_service, "utcnow", lambda: now - timedelta(days=3))
                await artifacts_service.mark_opened(owner.id, page.id)
        monkeypatch.setattr(artifacts_service, "utcnow", lambda: now)
        put_away = await attention_watch.tidy_pages(owner, now)
        again = await attention_watch.tidy_pages(owner, now + timedelta(hours=2))
        listed = [a.title for a in (await artifacts_service.list_for_user(owner.id)).artifacts]
        everything = [a.title for a in (await artifacts_service.list_for_user(owner.id, include_archived=True)).artifacts]
        alerts = await alerts_db.find_by_user(owner.id)
        return put_away, again, listed, everything, alerts

    put_away, again, listed, everything, alerts = run_in_db(go)
    assert put_away == ["Old costco"] and again == []
    assert sorted(listed) == ["Fresh trip", "Quiet but opened"] and len(everything) == 3
    [report] = alerts
    assert report.kind == "attention.pages" and report.pushed is False and "- Old costco" in report.body
    [action] = report.suggested_actions
    assert action.label == "Bring back Old costco" and "unarchive" in action.prompt


def test_putting_pages_away_can_be_switched_off(world, monkeypatch):
    async def go(owner):
        now = ny(20, 12)
        monkeypatch.setattr(artifacts_service, "utcnow", lambda: now - timedelta(days=200))
        await artifacts_service.create(owner.id, ArtifactCreate(title="Ancient", html="<p>x</p>"))
        return await attention_watch.tidy_pages(owner, now)

    assert run_in_db(go, archive_unused_pages_days=0) == []
