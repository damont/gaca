"""The person's profile (models/profile.py): known activity and VIP senders over HTTP, and who may change what."""
import pytest

from tests.test_api_tokens_http import bearer, http, mint  # noqa: F401  (fixture + helpers)

URL = "/api/profile"


def test_a_new_profile_is_empty(http):
    assert http.get(URL, headers=http.session).json() == {"known_activity": [], "vip_senders": []}


def test_known_activity_is_added_cleaned_and_listed(http):
    r = http.post(f"{URL}/known-activity", headers=http.session, json={
        "text": "  Trades I place   myself on Robinhood ", "sender": " Robinhood.com ", "subject_contains": "Order Executed"})
    assert r.status_code == 201
    entry = r.json()
    assert entry["text"] == "Trades I place myself on Robinhood"
    assert entry["sender"] == "robinhood.com" and entry["subject_contains"] == "order executed"
    assert entry["added_by"] == "app"
    assert http.get(URL, headers=http.session).json()["known_activity"][0]["id"] == entry["id"]


def test_saying_the_same_thing_twice_keeps_one_entry(http):
    body = {"text": "Chase scheduled payments", "sender": "chase.com"}
    first = http.post(f"{URL}/known-activity", headers=http.session, json=body)
    again = http.post(f"{URL}/known-activity", headers=http.session, json={**body, "text": "chase SCHEDULED payments"})
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json()["id"] == first.json()["id"]
    assert len(http.get(URL, headers=http.session).json()["known_activity"]) == 1


def test_an_entry_can_be_deleted_by_the_app(http):
    entry = http.post(f"{URL}/known-activity", headers=http.session, json={"text": "Normal thing"}).json()
    assert http.delete(f"{URL}/known-activity/{entry['id']}", headers=http.session).status_code == 204
    assert http.get(URL, headers=http.session).json()["known_activity"] == []
    assert http.delete(f"{URL}/known-activity/{entry['id']}", headers=http.session).status_code == 404


def test_blank_text_is_refused(http):
    assert http.post(f"{URL}/known-activity", headers=http.session, json={"text": "   "}).status_code == 422


def test_the_list_is_capped(http):
    from gaca_api.models.profile import MAX_KNOWN

    for i in range(MAX_KNOWN):
        assert http.post(f"{URL}/known-activity", headers=http.session, json={"text": f"normal {i}"}).status_code == 201
    assert http.post(f"{URL}/known-activity", headers=http.session, json={"text": "one too many"}).status_code == 422


def test_vip_senders_are_set_by_the_app_and_deduplicated(http):
    r = http.put(URL, headers=http.session, json={"vip_senders": [" Mom ", "mom", "landlord@example.com", ""]})
    assert r.status_code == 200 and r.json()["vip_senders"] == ["Mom", "landlord@example.com"]
    # leaving the field out leaves it alone
    assert http.put(URL, headers=http.session, json={}).json()["vip_senders"] == ["Mom", "landlord@example.com"]


def test_an_agent_token_may_read_and_add_but_not_delete_or_change_the_vips(http):
    token = mint(http, name="hb", scopes=("heartbeat",))
    agent = bearer(token["token"])
    assert http.get(URL, headers=agent).status_code == 200
    added = http.post(f"{URL}/known-activity", headers=agent, json={"text": "My own Robinhood trades"})
    assert added.status_code == 201 and added.json()["added_by"] == "agent"
    assert http.delete(f"{URL}/known-activity/{added.json()['id']}", headers=agent).status_code == 403
    assert http.put(URL, headers=agent, json={"vip_senders": ["x"]}).status_code == 403


def test_a_token_without_the_heartbeat_scope_cannot_touch_it(http):
    token = mint(http, name="alerts-only", scopes=("alerts",))
    agent = bearer(token["token"])
    assert http.get(URL, headers=agent).status_code == 403
    assert http.post(f"{URL}/known-activity", headers=agent, json={"text": "x"}).status_code == 403
