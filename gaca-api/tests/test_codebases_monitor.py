"""The gaca-codebases daily check: what it finds, what it remembers, and when it lets the model sleep."""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

HELPER = Path(__file__).resolve().parents[2] / "skills" / "gaca-codebases" / "scripts" / "codebases.py"


class Site(BaseHTTPRequestHandler):
    status = 200

    def do_GET(self):
        self.send_response(Site.status)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


FAKE_GH = """#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
if args[:2] == ["auth", "status"]:
    sys.exit(0)
if os.environ.get("FAKE_GH_FAIL"):
    print("HTTP 401: Bad credentials", file=sys.stderr); sys.exit(1)
if args[:2] == ["run", "list"]:
    print(os.environ.get("FAKE_GH_RUNS", "[]"))
elif args[:2] == ["pr", "list"]:
    print(os.environ.get("FAKE_GH_PRS", "[]"))
"""
FAKE_HERMES = """#!/usr/bin/env python3
import os, sys
open(os.environ["FAKE_HERMES_LOG"], "a").write(" ".join(sys.argv[1:]) + "\\n")
if "list" in sys.argv:
    print(os.environ.get("FAKE_HERMES_LIST", ""))
"""


@pytest.fixture
def mon(tmp_path):
    server = HTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    Site.status = 200
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, text in (("gh", FAKE_GH), ("hermes", FAKE_HERMES)):
        (bin_dir / name).write_text(text)
        (bin_dir / name).chmod((bin_dir / name).stat().st_mode | stat.S_IEXEC)
    hermes_home = tmp_path / "hermes"

    class Mon:
        url = f"http://127.0.0.1:{server.server_port}/health"
        home = hermes_home
        log = tmp_path / "hermes.log"

        def run(self, *args, env=None, check=True):
            full = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(tmp_path), "HERMES_HOME": str(hermes_home),
                    "GACA_CODEBASES_RETRY_SECONDS": "0", "FAKE_HERMES_LOG": str(self.log), **(env or {})}
            done = subprocess.run([sys.executable, str(HELPER), *args], capture_output=True, text=True, env=full, timeout=120)
            if check:
                assert done.returncode == 0, done.stderr
            return done

        def codebase(self, name="app", toml=None):
            root = tmp_path / name
            (root / ".git").mkdir(parents=True, exist_ok=True)
            (root / ".gaca").mkdir(exist_ok=True)
            (root / ".gaca" / "codebase.toml").write_text(toml or f'name = "{name}"\n[production]\nhealth = ["{self.url}"]\n[tests]\nci = "github"\nworkflow = "test.yml"\n')
            self.run("add", str(root))
            return root

        def wake(self, out) -> bool:
            return json.loads(out.stdout.strip().splitlines()[-1])["wakeAgent"]

        def state(self):
            return json.loads((hermes_home / "gaca-codebases" / "state.json").read_text())

    yield Mon()
    server.shutdown()


GREEN = json.dumps([{"status": "completed", "conclusion": "success", "headSha": "abc1234567", "url": "u", "displayTitle": "t"}])
RED = json.dumps([{"status": "completed", "conclusion": "failure", "headSha": "def7654321", "url": "https://x/run/1", "displayTitle": "break it"}])


def test_an_empty_list_lets_the_model_sleep(mon):
    out = mon.run("monitor")
    assert "no codebases yet" in out.stdout and mon.wake(out) is False


def test_a_healthy_codebase_costs_nothing(mon):
    mon.codebase()
    out = mon.run("monitor", env={"FAKE_GH_RUNS": GREEN})
    assert "0 new problem(s)" in out.stdout and mon.wake(out) is False


def test_a_down_site_is_new_once_then_known_then_recovered(mon):
    mon.codebase()
    Site.status = 503
    first = mon.run("monitor", env={"FAKE_GH_RUNS": GREEN})
    assert mon.wake(first) is True and "NEW  app:" in first.stdout and "is down: answered 503" in first.stdout
    assert "dedupe key: codebase:app:health:" in first.stdout
    second = mon.run("monitor", env={"FAKE_GH_RUNS": GREEN})
    assert mon.wake(second) is False and "known  app:" in second.stdout  # told once, not every morning
    Site.status = 200
    third = mon.run("monitor", env={"FAKE_GH_RUNS": GREEN})
    assert mon.wake(third) is True and "RECOVERED" in third.stdout
    assert mon.wake(mon.run("monitor", env={"FAKE_GH_RUNS": GREEN})) is False


def test_failed_tests_on_the_default_branch_are_reported(mon):
    mon.codebase()
    out = mon.run("monitor", env={"FAKE_GH_RUNS": RED})
    assert mon.wake(out) is True and "tests failed on main (def7654: break it) https://x/run/1" in out.stdout


def test_an_unreadable_github_is_a_note_not_a_finding(mon):
    mon.codebase()
    out = mon.run("monitor", env={"FAKE_GH_FAIL": "1"})
    assert "could not read test results" in out.stdout and "Bad credentials" in out.stdout and mon.wake(out) is False


def test_stuck_pull_requests(mon):
    mon.codebase()
    prs = json.dumps([
        {"number": 7, "title": "old", "updatedAt": "2026-11-01T00:00:00Z", "url": "u7", "statusCheckRollup": []},
        {"number": 8, "title": "red", "updatedAt": "2026-12-10T00:00:00Z", "url": "u8", "statusCheckRollup": [{"conclusion": "FAILURE"}]},
        {"number": 9, "title": "fresh", "updatedAt": "2026-12-19T00:00:00Z", "url": "u9", "statusCheckRollup": []},
    ])
    out = mon.run("monitor", env={"FAKE_GH_RUNS": GREEN, "FAKE_GH_PRS": prs, "GACA_CODEBASES_NOW": "2026-12-20T08:00:00+00:00"})
    assert "PR #7" in out.stdout and "no activity for 49 days" in out.stdout
    assert "PR #8" in out.stdout and "failing checks" in out.stdout and "PR #9" not in out.stdout


def test_numbers_make_a_weekly_digest_and_flag_a_sharp_drop(mon):
    toml = f'name = "app"\n[production]\nhealth = ["{mon.url}"]\n[metrics]\ncommand = "echo \'{{\\"users\\": 100, \\"requests\\": 5000}}\'"\n'
    root = mon.codebase(toml=toml)
    first = mon.run("monitor", env={"FAKE_GH_RUNS": GREEN, "GACA_CODEBASES_NOW": "2026-12-01T08:00:00+00:00"})
    assert mon.wake(first) is True and "WEEKLY DIGEST DUE" in first.stdout and "users 100" in first.stdout
    for day in range(2, 8):  # the next six days: nothing to say
        out = mon.run("monitor", env={"FAKE_GH_RUNS": GREEN, "GACA_CODEBASES_NOW": f"2026-12-0{day}T08:00:00+00:00"})
        assert mon.wake(out) is False
    toml2 = toml.replace("100", "40")
    (root / ".gaca" / "codebase.toml").write_text(toml2)
    drop = mon.run("monitor", env={"FAKE_GH_RUNS": GREEN, "GACA_CODEBASES_NOW": "2026-12-08T08:00:00+00:00"})
    assert mon.wake(drop) is True and "users fell to 40 from a recent typical 100" in drop.stdout and "WEEKLY DIGEST DUE" in drop.stdout


def test_a_broken_metrics_command_is_a_finding(mon):
    mon.codebase(toml=f'name = "app"\n[production]\nhealth = ["{mon.url}"]\n[metrics]\ncommand = "echo nope"\n')
    out = mon.run("monitor", env={"FAKE_GH_RUNS": GREEN})
    assert "did not print JSON" in out.stdout and mon.wake(out) is True


def test_a_codebase_without_a_file_is_a_note(mon, tmp_path):
    root = tmp_path / "bare"
    (root / ".git").mkdir(parents=True)
    mon.run("add", str(root))
    out = mon.run("monitor")
    assert "note  bare: no .gaca/codebase.toml" in out.stdout and mon.wake(out) is False


def test_check_prints_a_readable_report(mon):
    mon.codebase()
    Site.status = 500
    out = mon.run("check", env={"FAKE_GH_RUNS": GREEN}).stdout
    assert "app: 1 finding(s)" in out and "! " in out


def test_schedule_installs_the_prerun_and_creates_the_job_once(mon):
    mon.run("schedule", "--at", "30 7 * * *")
    script = mon.home / "scripts" / "gaca-codebases-prerun.py"
    assert script.is_file() and oct(script.stat().st_mode & 0o777) == "0o700" and "codebases.py" in script.read_text()
    log = mon.log.read_text()
    assert "--profile default cron create 30 7 * * *" in log and "--script gaca-codebases-prerun.py" in log and "--name gaca-codebases" in log
    mon.log.write_text("")
    again = mon.run("schedule", env={"FAKE_HERMES_LIST": "gaca-codebases  every day"}).stdout
    assert "already scheduled" in again and "cron create" not in mon.log.read_text()


def test_unschedule_removes_the_job_by_its_id(mon):
    assert "not scheduled" in mon.run("unschedule").stdout
    (mon.home / "cron").mkdir(parents=True)
    (mon.home / "cron" / "jobs.json").write_text(json.dumps({"jobs": [{"id": "j42", "name": "gaca-codebases"}]}))
    assert "removed" in mon.run("unschedule").stdout
    assert "cron remove j42" in mon.log.read_text()
