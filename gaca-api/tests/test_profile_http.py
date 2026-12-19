"""The person's profile (models/profile.py): known activity and important people over HTTP, and who may change what."""
import pytest

from tests.test_api_tokens_http import bearer, http, mint  # noqa: F401  (fixture + helpers)

URL = "/api/profile"


def test_a_new_profile_is_empty(http):
    assert http.get(URL, headers=http.session).json() == {"known_activity": [], "important_people": []}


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


def test_important_people_are_deduplicated_and_removable(http):
    first = http.post(f"{URL}/people", headers=http.session, json={"sender": " Mom@Example.com ", "reason": "you write weekly"})
    assert first.status_code == 201 and first.json()["sender"] == "mom@example.com" and first.json()["added_by"] == "app"
    again = http.post(f"{URL}/people", headers=http.session, json={"sender": "mom@example.com"})
    assert again.status_code == 200 and again.json()["id"] == first.json()["id"]
    assert http.post(f"{URL}/people", headers=http.session, json={"sender": "  "}).status_code == 422
    assert http.delete(f"{URL}/people/{first.json()['id']}", headers=http.session).status_code == 204
    assert http.delete(f"{URL}/people/{first.json()['id']}", headers=http.session).status_code == 404
    assert http.get(URL, headers=http.session).json()["important_people"] == []


def test_an_agent_token_may_read_add_and_keep_people_but_not_delete_known_activity(http):
    token = mint(http, name="hb", scopes=("heartbeat",))
    agent = bearer(token["token"])
    assert http.get(URL, headers=agent).status_code == 200
    added = http.post(f"{URL}/known-activity", headers=agent, json={"text": "My own Robinhood trades"})
    assert added.status_code == 201 and added.json()["added_by"] == "agent"
    assert http.delete(f"{URL}/known-activity/{added.json()['id']}", headers=agent).status_code == 403
    person = http.post(f"{URL}/people", headers=agent, json={"sender": "landlord@example.com", "reason": "you reply fast"})
    assert person.status_code == 201 and person.json()["added_by"] == "agent"
    assert http.delete(f"{URL}/people/{person.json()['id']}", headers=agent).status_code == 204
    assert http.put(URL, headers=agent, json={}).status_code in (403, 405)


def test_a_token_without_the_heartbeat_scope_cannot_touch_it(http):
    token = mint(http, name="alerts-only", scopes=("alerts",))
    agent = bearer(token["token"])
    assert http.get(URL, headers=agent).status_code == 403
    assert http.post(f"{URL}/known-activity", headers=agent, json={"text": "x"}).status_code == 403
