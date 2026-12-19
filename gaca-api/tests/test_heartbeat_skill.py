"""The gaca-heartbeat helper (skills/gaca-heartbeat/scripts/heartbeat.py), run for real against a fake GACA.

The helper is what keeps the heartbeat from burning the user's plan or nagging them, so its limits
are tested as behaviour: quiet hours, the daily run budget, the alert cap and gap, "the user already
dismissed this", and the pause after a rate-limit.
"""
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

HELPER = Path(__file__).resolve().parents[2] / "skills" / "gaca-heartbeat" / "scripts" / "heartbeat.py"


class Fake(BaseHTTPRequestHandler):
    alerts: list = []
    posted: list = []
    settings = None        # the app's heartbeat settings; None = this GACA has no such endpoint (404)
    settings_status = 200  # or 403: a token without the scope
    profile = None         # the person's profile; None = this GACA has no such endpoint (404)

    def _send(self, payload):
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode())

    def do_GET(self):
        if self.path == "/api/profile":
            if Fake.profile is None:
                self.send_response(404)
                self.end_headers()
                return
            return self._send(Fake.profile)
        if self.path == "/api/heartbeat/settings":
            if Fake.settings is None or Fake.settings_status != 200:
                self.send_response(Fake.settings_status if Fake.settings_status != 200 else 404)
                self.end_headers()
                return
            return self._send(Fake.settings)
        self._send({"alerts": Fake.alerts})

    def do_POST(self):
        length = int(self.headers.get("content-length") or 0)
        Fake.posted.append((self.path, self.headers.get("authorization"), json.loads(self.rfile.read(length))))
        self._send({"id": "new-alert"})

    def log_message(self, *args):
        pass


@pytest.fixture
def beat(tmp_path):
    Fake.alerts, Fake.posted, Fake.settings, Fake.settings_status, Fake.profile = [], [], None, 200, None
    server = HTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()

    def run(*args, at="2026-10-31T12:00:00+00:00", stdin="", check=True, env_extra=None):
        env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "HERMES_HOME": str(tmp_path / "hermes"),
               "GACA_BASE_URL": f"http://127.0.0.1:{server.server_port}", "GACA_API_TOKEN": "tok-123",
               "GACA_HEARTBEAT_NOW": at, **(env_extra or {})}
        result = subprocess.run([sys.executable, str(HELPER), *args], input=stdin, capture_output=True,
                                text=True, env=env, timeout=60)
        if check:
            assert result.returncode == 0, result.stderr
        return result

    yield run
    server.shutdown()


def gate(beat, **kw):
    return json.loads(beat("gate", **kw).stdout)


def stored(kind="reply.needed", status="new", key="k1", created="2026-10-30T09:00:00+00:00"):
    return {"source": "heartbeat", "kind": "heartbeat." + kind, "title": "t", "effective_status": status,
            "dedupe_key": key, "created_at": created}


ALERT = json.dumps({"kind": "reply.needed", "title": "Landlord wants Thursday", "dedupe_key": "mail:1:reply"})


def test_it_runs_in_the_daytime(beat):
    assert gate(beat)["run"] is True


@pytest.mark.parametrize("at", ["2026-10-31T23:30:00+00:00", "2026-10-31T03:00:00+00:00", "2026-10-31T06:59:00+00:00"])
def test_it_stays_quiet_at_night(beat, at):
    verdict = gate(beat, at=at)
    assert verdict["run"] is False and "quiet hours" in verdict["reason"]


def test_the_daily_run_budget_stops_it(beat):
    beat("config", "--set", "max_runs_per_day=2")
    assert [gate(beat)["run"] for _ in range(3)] == [True, True, False]


def test_the_budget_starts_over_the_next_day(beat):
    beat("config", "--set", "max_runs_per_day=1")
    assert gate(beat)["run"] is True and gate(beat)["run"] is False
    assert gate(beat, at="2026-11-01T12:00:00+00:00")["run"] is True


def test_a_rate_limit_pauses_it_until_the_pause_is_over(beat):
    beat("done", "--outcome", "rate_limited")
    assert gate(beat, at="2026-10-31T13:00:00+00:00")["run"] is False
    assert gate(beat, at="2026-10-31T16:00:00+00:00")["run"] is True


def test_the_pause_survives_midnight(beat):
    beat("done", "--outcome", "rate_limited", at="2026-10-31T21:30:00+00:00")
    verdict = gate(beat, at="2026-11-01T00:30:00+00:00")  # still paused, and also quiet hours
    assert verdict["run"] is False


def test_an_alert_is_posted_with_the_token_source_and_prefixed_kind(beat):
    beat("alert", stdin=ALERT)
    path, auth, body = Fake.posted[0]
    assert (path, auth) == ("/api/alerts", "Bearer tok-123")
    assert body["source"] == "heartbeat" and body["kind"] == "heartbeat.reply.needed" and body["crew"] == "default"


def test_the_daily_alert_cap_holds_back_the_next_one(beat):
    beat("config", "--set", "max_alerts_per_day=1", "--set", "min_minutes_between_alerts=0")
    beat("alert", stdin=ALERT)
    second = beat("alert", stdin=json.dumps({"kind": "x", "title": "other", "dedupe_key": "other"}), check=False)
    assert second.returncode == 3 and "HOLD" in second.stderr and len(Fake.posted) == 1


def test_alerts_must_be_spaced_out(beat):
    beat("alert", stdin=ALERT)
    soon = beat("alert", at="2026-10-31T12:20:00+00:00",
                stdin=json.dumps({"kind": "x", "title": "other", "dedupe_key": "other"}), check=False)
    assert soon.returncode == 3 and "minutes ago" in soon.stderr
    later = beat("alert", at="2026-10-31T13:10:00+00:00",
                 stdin=json.dumps({"kind": "x", "title": "other", "dedupe_key": "other"}))
    assert later.returncode == 0


def test_urgent_goes_past_the_cap_and_the_gap(beat):
    beat("alert", stdin=ALERT)
    urgent = beat("alert", stdin=json.dumps({"kind": "fire", "title": "now", "severity": "urgent", "dedupe_key": "f"}))
    assert urgent.returncode == 0 and len(Fake.posted) == 2


def test_something_the_user_already_dismissed_is_not_raised_again(beat):
    Fake.alerts = [stored(status="dismissed", key="mail:1:reply")]
    held = beat("alert", stdin=ALERT, check=False)
    assert held.returncode == 3 and "dismissed" in held.stderr and Fake.posted == []


@pytest.mark.parametrize("closed", ["done_by_gaca", "done_by_me", "noted", "not_useful"])
def test_any_way_of_closing_an_alert_holds_a_repeat(beat, closed):
    Fake.alerts = [stored(status=closed, key="mail:1:reply")]
    held = beat("alert", stdin=ALERT, check=False)
    assert held.returncode == 3 and closed in held.stderr and Fake.posted == []


def test_an_open_alert_can_be_updated_without_spending_the_budget(beat):
    Fake.alerts = [stored(status="new", key="mail:1:reply")]
    beat("config", "--set", "max_alerts_per_day=1")
    beat("alert", stdin=ALERT)
    beat("alert", stdin=ALERT)
    assert len(Fake.posted) == 2  # both went through: a re-post of an open alert is free


def test_a_bad_severity_or_missing_kind_never_reaches_the_server(beat):
    assert beat("alert", stdin=json.dumps({"kind": "x", "title": "t", "severity": "loud"}), check=False).returncode != 0
    assert beat("alert", stdin=json.dumps({"title": "t"}), check=False).returncode != 0
    assert beat("alert", stdin="{nope", check=False).returncode != 0
    assert Fake.posted == []


def test_context_says_what_the_user_did_with_earlier_alerts(beat):
    Fake.alerts = [stored(status="dismissed", kind="newsletter", key="a"), stored(status="dismissed", kind="newsletter", key="b"),
                   stored(status="acted", kind="reply.needed", key="c"),
                   {**stored(key="foreign-key"), "source": "someone-else"},                       # not the heartbeat's
                   stored(key="stale-key", created="2026-01-01T00:00:00+00:00")]              # outside the window
    out = beat("context").stdout
    assert "heartbeat.newsletter: 2 dismissed" in out and "heartbeat.reply.needed: 1 acted" in out
    assert "foreign-key" not in out and "stale-key" not in out
    assert "3 of 3 left" in out


def test_context_reports_the_four_ways_an_alert_can_end_and_what_each_means(beat):
    Fake.alerts = [stored(status="not_useful", kind="newsletter", key="a"), stored(status="noted", kind="newsletter", key="b"),
                   stored(status="done_by_me", kind="reply.needed", key="c"), stored(status="done_by_gaca", kind="calendar", key="d")]
    out = beat("context").stdout
    assert "heartbeat.newsletter: 1 not_useful, 1 noted" in out
    assert "heartbeat.reply.needed: 1 done_by_me" in out and "heartbeat.calendar: 1 done_by_gaca" in out
    assert "belongs in the daily briefing" in out and "raise the bar" in out and "you offered no action" in out


def test_context_with_no_history_says_so(beat):
    assert "no record of what this user cares about" in beat("context").stdout


def test_config_changes_stick_and_bad_ones_are_refused(beat):
    assert json.loads(beat("config", "--set", "max_alerts_per_day=5").stdout)["max_alerts_per_day"] == 5
    assert json.loads(beat("config").stdout)["max_alerts_per_day"] == 5
    assert beat("config", "--set", "nonsense=1", check=False).returncode != 0
    assert beat("config", "--set", "quiet_start_hour=30", check=False).returncode != 0
    assert beat("config", "--set", "max_runs_per_day=lots", check=False).returncode != 0


# ── the limits come from the app ─────────────────────────────────────

def app(**changes):
    Fake.settings = {"enabled": True, "paused_until": None, "timezone": None, "quiet_start_hour": 22, "quiet_end_hour": 7,
                     "max_alerts_per_day": 3, "min_minutes_between_alerts": 60, "max_runs_per_day": 30, **changes}


def test_the_apps_quiet_hours_replace_the_local_ones(beat):
    app(quiet_start_hour=11, quiet_end_hour=13)  # the user wants noon to be quiet
    verdict = gate(beat, at="2026-10-31T12:00:00+00:00")
    assert verdict["run"] is False and "quiet hours (11:00-13:00)" in verdict["reason"] and verdict["settings_from"] == "app"


def test_without_app_settings_it_says_the_limits_are_local(beat):
    assert gate(beat)["settings_from"] == "local"


@pytest.mark.parametrize("status", [403, 404])
def test_a_gaca_that_cannot_supply_settings_means_the_local_limits(beat, status):
    Fake.settings, Fake.settings_status = {"max_runs_per_day": 0}, status  # 403 = a token without the scope
    beat("config", "--set", "max_runs_per_day=1")
    verdict = gate(beat)
    assert verdict["run"] is True and verdict["settings_from"] == "local"
    assert gate(beat)["run"] is False  # the local budget of 1 held


def test_when_gaca_does_not_answer_at_all_it_still_runs_on_the_local_limits(beat, tmp_path):
    import subprocess as sp
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "HERMES_HOME": str(tmp_path / "h"),
           "GACA_BASE_URL": "http://127.0.0.1:9", "GACA_API_TOKEN": "tok", "GACA_HEARTBEAT_NOW": "2026-10-31T12:00:00+00:00"}
    out = sp.run([sys.executable, str(HELPER), "gate"], capture_output=True, text=True, env=env, timeout=60)
    assert out.returncode == 0 and json.loads(out.stdout)["run"] is True


def test_the_switch_in_the_app_stops_it(beat):
    app(enabled=False)
    verdict = gate(beat)
    assert verdict["run"] is False and "switched off in the app" in verdict["reason"]


def test_a_pause_in_the_app_holds_until_it_ends(beat):
    app(paused_until="2026-10-31T15:00:00Z")
    assert gate(beat, at="2026-10-31T13:00:00+00:00")["run"] is False
    assert gate(beat, at="2026-10-31T16:00:00+00:00")["run"] is True


def test_the_apps_alert_cap_wins_over_a_looser_local_one(beat):
    beat("config", "--set", "max_alerts_per_day=10", "--set", "min_minutes_between_alerts=0")
    app(max_alerts_per_day=1, min_minutes_between_alerts=0)
    beat("alert", stdin=ALERT)
    held = beat("alert", stdin=json.dumps({"kind": "x", "title": "other", "dedupe_key": "other"}), check=False)
    assert held.returncode == 3 and len(Fake.posted) == 1


def test_a_zero_cap_in_the_app_silences_it_except_for_urgent(beat):
    app(max_alerts_per_day=0)
    assert beat("alert", stdin=ALERT, check=False).returncode == 3
    assert beat("alert", stdin=json.dumps({"kind": "fire", "title": "now", "severity": "urgent", "dedupe_key": "f"})).returncode == 0


# ── the pre-run: decides without the model whether the model is needed ──

def prerun(beat, mail, at="2026-10-31T12:00:00+00:00"):
    out = beat("prerun", at=at, env_extra={"GACA_HEARTBEAT_MAIL_JSON": mail if isinstance(mail, str) else json.dumps(mail)}).stdout
    last = [line for line in out.splitlines() if line.strip()][-1]
    return json.loads(last)["wakeAgent"], out


MAIL = [{"id": "m1", "from": "Landlord <l@example.com>", "subject": "Thursday?"}]


def test_prerun_fires_reminders_and_stays_asleep_at_night(beat):
    woke, out = prerun(beat, MAIL, at="2026-10-31T23:30:00+00:00")
    assert woke is False and "quiet hours" in out
    assert any(path == "/api/reminders/fire-due" for path, _, _ in Fake.posted)  # reminders fire anyway


def test_prerun_wakes_for_new_mail_and_hands_over_the_context(beat):
    woke, out = prerun(beat, MAIL)
    assert woke is True
    assert "ALREADY DONE" in out and "Landlord <l@example.com> | Thursday?" in out and "context (step 2)" in out
    assert gate(beat, at="2026-10-31T12:05:00+00:00")["runs_today"] == 2  # the pre-run counted its run


def test_prerun_skips_the_model_when_nothing_new_came_in_since_the_last_look(beat):
    assert prerun(beat, MAIL)[0] is True
    woke, out = prerun(beat, MAIL, at="2026-10-31T12:30:00+00:00")
    assert woke is False and "no new mail" in out
    assert gate(beat, at="2026-10-31T12:31:00+00:00")["runs_today"] == 2  # the skipped run cost no budget


def test_prerun_still_takes_a_full_look_every_so_often(beat):
    assert prerun(beat, MAIL)[0] is True
    woke, out = prerun(beat, MAIL, at="2026-10-31T14:05:00+00:00")  # 125 minutes later
    assert woke is True and "new mail since the last look: none" in out


def test_prerun_wakes_whenever_mail_cannot_be_checked(beat):
    assert prerun(beat, "unavailable")[0] is True
    woke, out = prerun(beat, "unavailable", at="2026-10-31T12:30:00+00:00")
    assert woke is True and "not checked by the pre-run" in out


def test_full_look_minutes_zero_never_skips(beat):
    beat("config", "--set", "full_look_minutes=0")
    assert prerun(beat, MAIL)[0] is True
    assert prerun(beat, MAIL, at="2026-10-31T12:30:00+00:00")[0] is True


def test_prerun_respects_the_switch_in_the_app(beat):
    app(enabled=False)
    woke, out = prerun(beat, MAIL)
    assert woke is False and "switched off" in out


def test_prerun_without_a_token_hands_every_step_back(beat):
    out = beat("prerun", env_extra={"GACA_API_TOKEN": "", "GACA_HEARTBEAT_MAIL_JSON": "[]"}).stdout
    assert "run every step" in out and "ALREADY DONE" not in out
    assert json.loads(out.strip().splitlines()[-1]) == {"wakeAgent": True}


# ── known activity and important people (the person's profile) ──

ROUTINE = {"id": "m2", "from": "Robinhood <noreply@robinhood.com>", "subject": "Your order was executed"}
SECURITY = {"id": "m3", "from": "Robinhood <noreply@robinhood.com>", "subject": "New device sign-in to your account"}
RULE = {"id": "k1", "text": "Trades I place myself on Robinhood", "sender": "robinhood.com", "subject_contains": None}


def settle(beat):
    """A first look, so the next one is a periodic skip unless there is new mail."""
    assert prerun(beat, MAIL)[0] is True


def test_mail_matching_known_activity_does_not_wake_the_model(beat):
    Fake.profile = {"known_activity": [RULE], "important_people": []}
    settle(beat)
    woke, out = prerun(beat, [*MAIL, ROUTINE], at="2026-10-31T12:30:00+00:00")
    assert woke is False and "no new mail" in out


def test_a_security_looking_subject_is_never_skipped_by_a_rule(beat):
    Fake.profile = {"known_activity": [RULE], "important_people": []}
    settle(beat)
    woke, out = prerun(beat, [*MAIL, SECURITY], at="2026-10-31T12:30:00+00:00")
    assert woke is True and "New device sign-in" in out


def test_other_new_mail_still_wakes_it_and_the_skipped_count_is_reported(beat):
    Fake.profile = {"known_activity": [RULE], "important_people": []}
    settle(beat)
    woke, out = prerun(beat, [*MAIL, ROUTINE, {"id": "m9", "from": "Mom <mom@example.com>", "subject": "Dinner?"}],
                       at="2026-10-31T12:30:00+00:00")
    assert woke is True and "Dinner?" in out and "Your order was executed" not in out
    assert "known activity: 1 new message(s) matched" in out


def test_an_entry_with_no_sender_or_subject_only_guides_the_model(beat):
    Fake.profile = {"known_activity": [{"id": "k2", "text": "Chase scheduled payments are routine"}], "important_people": []}
    settle(beat)
    woke, out = prerun(beat, [*MAIL, {"id": "m5", "from": "Chase <a@chase.com>", "subject": "Payment scheduled"}],
                       at="2026-10-31T12:30:00+00:00")
    assert woke is True and "Payment scheduled" in out
    assert "Chase scheduled payments are routine" in out and "NORMAL" in out


def test_mail_from_an_important_person_is_marked_with_the_reason(beat):
    Fake.profile = {"known_activity": [], "important_people": [{"id": "p1", "sender": "landlord", "reason": "you reply within the hour"}]}
    woke, out = prerun(beat, [{"id": "v1", "from": "The Landlord <l@example.com>", "subject": "Inspection"}])
    assert woke is True and "Inspection (id v1)  [important person: you reply within the hour; always worth a look]" in out
    assert "People who matter" in out and "landlord" in out


def test_the_agent_keeps_the_people_list_itself(beat):
    out = beat("people", "add", "--sender", "mom@example.com", "--reason", "you write every week").stdout
    path, auth, body = Fake.posted[-1]
    assert path == "/api/profile/people" and body == {"sender": "mom@example.com", "reason": "you write every week"}
    assert "tok-123" not in out


def test_no_profile_means_nothing_is_skipped(beat):
    settle(beat)  # the fake GACA has no /api/profile (404)
    woke, out = prerun(beat, [*MAIL, ROUTINE], at="2026-10-31T12:30:00+00:00")
    assert woke is True and "Your order was executed" in out


def test_known_activity_add_posts_only_what_was_given(beat):
    out = beat("known-activity", "add", "--text", "My Robinhood trades", "--sender", "robinhood.com").stdout
    path, auth, body = Fake.posted[-1]
    assert path == "/api/profile/known-activity" and auth == "Bearer tok-123"
    assert body == {"text": "My Robinhood trades", "sender": "robinhood.com"}
    assert "tok-123" not in out


def test_known_activity_list_shows_the_rules(beat):
    Fake.profile = {"known_activity": [RULE], "important_people": []}
    out = beat("known-activity", "list").stdout
    assert "Trades I place myself on Robinhood" in out and "sender~robinhood.com" in out


def test_a_registered_mail_source_is_used_and_can_be_tested(beat, tmp_path):
    script = tmp_path / "mail.py"
    script.write_text("import json; print(json.dumps([{'id': 'x1', 'from': 'Bob <b@example.com>', 'subject': 'Hello'}]))")
    assert "saved" in beat("mail-source", "set", "--", sys.executable, str(script)).stdout
    assert str(script) in beat("mail-source", "show").stdout
    out = beat("mail-source", "test").stdout
    assert "1 recent message(s)" in out and "Bob" in out and "Hello" in out
    assert "cleared" in beat("mail-source", "clear").stdout
    assert "none" in beat("mail-source", "show").stdout


def test_a_broken_mail_source_fails_the_test_and_never_skips_the_model(beat, tmp_path):
    beat("mail-source", "set", "--", sys.executable, "-c", "print('not json')")
    assert beat("mail-source", "test", check=False).returncode != 0
