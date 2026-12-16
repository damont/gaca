"""The heartbeat's check for GACA skills an agent edited in place (services/skill_drift.py): one alert per
new edit, none for an edit it already told you about, buttons that move the change into the
gaca-preferences skill or restore GACA's version, and nothing for a token that may not ask."""
import pytest

from gaca_api.config import settings
from gaca_api.provisioning import skill_sync
from gaca_api.services import push as push_service
from tests.test_api_tokens_http import bearer, http, mint  # noqa: F401  (fixture + helpers)

URL = "/api/heartbeat/skill-drift"


@pytest.fixture(autouse=True)
def pushes(monkeypatch):
    async def fake(user_id, *, title, body, alert_id, severity):
        return None

    monkeypatch.setattr(push_service, "notify", fake)


@pytest.fixture
def hermes(tmp_path, monkeypatch):
    """A Hermes home with GACA's skills installed (a tiny source), the default profile and one named."""
    source = tmp_path / "src"
    (source / "gaca-heartbeat").mkdir(parents=True)
    (source / "gaca-heartbeat" / "SKILL.md").write_text("heartbeat v1\nline two")
    (source / "gaca-alerts").mkdir()
    (source / "gaca-alerts" / "SKILL.md").write_text("alerts v1")
    home = tmp_path / "hermes"
    (home / "profiles" / "toolshed").mkdir(parents=True)
    (home / ".env").write_text("")
    (home / "profiles" / "toolshed" / ".env").write_text("")
    for skills, default in ((home / "skills", True), (home / "profiles" / "toolshed" / "skills", False)):
        skills.mkdir()
        skill_sync.sync(source, skills, default_profile=default)
    monkeypatch.setattr(settings, "agent_access", "local")
    monkeypatch.setattr(settings, "hermes_home", str(home))
    monkeypatch.setattr(skill_sync, "default_source", lambda: source)
    return home


def edit(home, text, skill="gaca-heartbeat", profile="default"):
    base = home / "skills" if profile == "default" else home / "profiles" / profile / "skills"
    (base / "gaca" / skill / "SKILL.md").write_text(text)


def drift_alerts(http):
    r = http.get("/api/alerts?status=new&status=noted&status=done_by_gaca", headers=http.session)
    return [a for a in r.json()["alerts"] if a["kind"] == "skill.drift"]


def check(http, headers=None):
    r = http.post(URL, headers=headers or http.session)
    assert r.status_code == 200, r.text
    return r.json()


def test_nothing_edited_raises_nothing(http, hermes):
    assert check(http) == {"checked": True, "edited": 0, "raised": 0}
    assert drift_alerts(http) == []


def test_an_edit_raises_one_alert_with_two_buttons(http, hermes):
    edit(hermes, "heartbeat v1\nalert on every personal email\nline two")
    assert check(http) == {"checked": True, "edited": 1, "raised": 1}
    [alert] = drift_alerts(http)
    assert alert["title"] == "An agent changed the GACA skill gaca-heartbeat"
    assert "+1 −0" in alert["body"] and "alert on every personal email" in alert["body"]
    labels = [a["label"] for a in alert["suggested_actions"]]
    assert labels == ["Move my changes to preferences", "Restore GACA's version"]
    move, restore = alert["suggested_actions"]
    assert "gaca-preferences" in move["prompt"] and "+alert on every personal email" in move["prompt"]
    assert "gaca-api skills restore gaca-heartbeat --profile default" in move["prompt"]
    assert "If saving the preferences failed, do not restore" in move["prompt"]
    assert "gaca-api skills restore gaca-heartbeat --profile default" in restore["prompt"]


def test_the_same_edit_is_not_raised_again_even_after_it_is_closed(http, hermes):
    edit(hermes, "changed")
    assert check(http)["raised"] == 1
    [alert] = drift_alerts(http)
    assert http.post(f"/api/alerts/{alert['id']}/close", headers=http.session, json={"reason": "noted"}).status_code == 200
    assert check(http)["raised"] == 0
    assert [a["status"] for a in drift_alerts(http)] == ["noted"]  # kept as is, and stays closed


def test_a_further_edit_raises_a_new_alert(http, hermes):
    edit(hermes, "changed once")
    check(http)
    edit(hermes, "changed twice")
    assert check(http)["raised"] == 1
    assert len(drift_alerts(http)) == 2


def test_each_skill_and_profile_gets_its_own_alert(http, hermes):
    edit(hermes, "a")
    edit(hermes, "b", skill="gaca-alerts")
    edit(hermes, "c", skill="gaca-alerts", profile="toolshed")
    assert check(http) == {"checked": True, "edited": 3, "raised": 3}
    profiles = sorted((a["data"]["profile"], a["data"]["skill"]) for a in drift_alerts(http))
    assert profiles == [("default", "gaca-alerts"), ("default", "gaca-heartbeat"), ("toolshed", "gaca-alerts")]


def test_a_restored_skill_no_longer_counts(http, hermes):
    edit(hermes, "changed")
    skill_sync.restore((hermes.parent / "src"), hermes / "skills", hermes / "kept", default_profile=True)
    assert check(http) == {"checked": True, "edited": 0, "raised": 0}


def test_a_server_that_cannot_see_hermes_says_so_and_raises_nothing(http, hermes, monkeypatch):
    edit(hermes, "changed")
    monkeypatch.setattr(settings, "agent_access", "ssh")
    assert check(http) == {"checked": False, "edited": 0, "raised": 0}
    assert drift_alerts(http) == []


def test_a_heartbeat_token_may_ask_but_an_alerts_only_token_may_not(http, hermes):
    edit(hermes, "changed")
    ok = mint(http, name="hb", scopes=("heartbeat",))
    assert http.post(URL, headers=bearer(ok["token"])).status_code == 200
    no = mint(http, name="alerts-only", scopes=("alerts",))
    assert http.post(URL, headers=bearer(no["token"])).status_code == 403
