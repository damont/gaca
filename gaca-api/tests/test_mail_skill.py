"""The gaca-mail guardrail script: what an agent may move to Trash, and the ledger that makes it undoable."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

HELPER = Path(__file__).resolve().parents[2] / "skills" / "gaca-mail" / "scripts" / "mail.py"


class Fake(BaseHTTPRequestHandler):
    profile: dict | None = {"important_people": [{"id": "p1", "sender": "mom@example.com", "reason": "you write weekly"}]}

    def do_GET(self):
        code = 200 if Fake.profile is not None else 404
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(Fake.profile or {}).encode())

    def log_message(self, *args):
        pass


@pytest.fixture
def mail(tmp_path):
    Fake.profile = {"important_people": [{"id": "p1", "sender": "mom@example.com", "reason": "you write weekly"}]}
    server = HTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()

    def run(*args, stdin="", check=True, token="tok"):
        env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "HERMES_HOME": str(tmp_path / "hermes"),
               "GACA_BASE_URL": f"http://127.0.0.1:{server.server_port}", "GACA_API_TOKEN": token}
        done = subprocess.run([sys.executable, str(HELPER), *args], input=stdin, capture_output=True, text=True, env=env, timeout=60)
        if check:
            assert done.returncode == 0, done.stderr
        return done

    yield run
    server.shutdown()


def msg(id="m1", **kw):
    return {"id": id, "from": "Shop <news@shop.example>", "subject": "This week's deals", "age_days": 90, **kw}


def check(mail, candidates, *args):
    return json.loads(mail("check", *args, stdin=json.dumps(candidates)).stdout)


def reasons(result):
    return {b["id"]: b["reason"] for b in result["blocked"]}


def test_ordinary_old_clutter_is_allowed(mail):
    assert check(mail, [msg()]) == {"allowed": ["m1"], "blocked": [], "cap": 100}


@pytest.mark.parametrize("extra, why", [
    ({"starred": True}, "starred"),
    ({"important": True}, "important"),
    ({"replied": True}, "replied"),
    ({"from": "Mom <mom@example.com>"}, "matters"),
    ({"subject": "Your verification code"}, "security"),
    ({"subject": "Your receipt from Shop"}, "money"),
    ({"subject": "Appointment confirmation"}, "appointment"),
    ({"unread": True, "age_days": 3}, "unread"),
    ({"unread": True, "age_days": None, "date": None}, "age is unknown"),
])
def test_what_is_never_cleared(mail, extra, why):
    blocked = reasons(check(mail, [msg(**extra)]))
    assert "m1" in blocked and why in blocked["m1"]


def test_old_unread_mail_can_go_but_young_unread_cannot(mail):
    result = check(mail, [msg("old", unread=True, age_days=45), msg("new", unread=True, age_days=5)])
    assert result["allowed"] == ["old"] and "new" in reasons(result)


def test_age_is_read_from_an_email_date_header(mail):
    result = check(mail, [msg("a", age_days=None, date="Mon, 01 Jan 2024 10:00:00 +0000", unread=True)])
    assert result["allowed"] == ["a"]


def test_one_run_is_capped_and_the_cap_has_a_ceiling(mail):
    many = [msg(f"m{i}") for i in range(250)]
    assert len(check(mail, many)["allowed"]) == 100
    assert len(check(mail, many, "--cap", "30")["allowed"]) == 30
    assert len(check(mail, many, "--cap", "9999")["allowed"]) == 200
    assert "over the limit" in reasons(check(mail, many, "--cap", "1"))["m1"]


def test_it_refuses_when_gaca_cannot_say_who_matters(mail):
    Fake.profile = None
    done = mail("check", stdin=json.dumps([msg()]), check=False)
    assert done.returncode == 3 and "nothing is cleared" in done.stderr
    assert mail("check", stdin=json.dumps([msg()]), check=False, token="").returncode == 3


def test_bad_input_is_refused(mail):
    assert mail("check", stdin="{nope", check=False).returncode == 2
    assert mail("check", stdin='{"a": 1}', check=False).returncode == 2


def test_a_run_is_recorded_listed_and_undone(mail):
    assert "nothing has been moved" in mail("runs").stdout
    run = mail("record", "--rule", "Shop newsletters older than 14 days", stdin=json.dumps([msg("m1"), msg("m2")])).stdout.strip()
    assert "2 moved" in mail("runs").stdout and "Shop newsletters" in mail("runs").stdout
    undo = json.loads(mail("undo").stdout)
    assert undo["run"] == run and [m["id"] for m in undo["messages"]] == ["m1", "m2"]
    mail("undone", "--run", run)
    assert "(put back)" in mail("runs").stdout
    assert mail("undo", check=False).returncode == 1  # nothing left to put back


def test_recording_needs_a_rule_and_something_moved(mail):
    assert mail("record", "--rule", " ", stdin=json.dumps([msg()]), check=False).returncode == 2
    assert mail("record", "--rule", "x", stdin="[]", check=False).returncode == 2
