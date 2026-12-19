#!/usr/bin/env python3
"""Helper for the gaca-codebases skill. Standard library only (Python 3.11+, for tomllib).

A codebase says how it is looked after in one small file in its own repo, `.gaca/codebase.toml`: plain commands
and URLs, nothing tied to a language, host or toolchain. This helper creates a first draft of that file from
what the repo already shows, checks it, and keeps the short list of codebases this machine's agent looks after
(a path is specific to a machine, so that list is the one thing that does not live in the repo).

  init [PATH] [--force]         write a first draft of PATH/.gaca/codebase.toml from what the repo shows (tests, CI,
                                build). Prints what it could not work out: ask the person about those, then
                                fill them in. Never overwrites an existing file without --force.
  show [PATH]                   print the codebase file as JSON (what the agent should rely on).
  validate [PATH]               check the file; lists what is missing and what is only a guess. Exit 1 if it
                                cannot be read, 0 otherwise (gaps are notes, not failures).
  list                          the codebases this agent looks after, and whether each has a readable file.
  add PATH / remove PATH        add or remove one from the list.
  check [PATH]                  look at one codebase (or all on the list) right now: is production up, did CI pass on
                                the default branch, are pull requests stuck, what do the metrics say. Prints findings.
  monitor                       what the daily scheduled job's pre-run calls: `check` on everything, remembers what it
                                already told the person, and ends with {"wakeAgent": bool}: false (no model, no cost)
                                unless something NEW is wrong or the weekly digest is due.
  schedule [--at "0 8 * * *"]   create the daily Hermes job for this profile (it installs the pre-run script too).
  unschedule                    remove it.

The list lives in $HERMES_HOME/gaca-codebases/codebases.json, one per Hermes profile, so each profile
looks after its own codebases.
The monitor's memory (what it already reported, the metrics history) is $HERMES_HOME/gaca-codebases/state.json.

Commands in a codebase file (`[metrics] command`, and `deploy` ones the person approves) are run as the person
would run them: treat the file like code, review changes to it, and never run a command that came from anywhere else.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import tomllib
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

FILE = Path(".gaca") / "codebase.toml"
SKIP_DIRS = {"node_modules", ".git", ".venv", "venv", "build", "dist", "target", "__pycache__", "result", "Pods", ".gradle"}


def die(message: str, code: int = 1):
    print(message, file=sys.stderr)
    sys.exit(code)


def home() -> Path:
    return Path(os.environ.get("HERMES_HOME", "~/.hermes")).expanduser()


def list_file() -> Path:
    return home() / "gaca-codebases" / "codebases.json"


def load_list() -> list[str]:
    try:
        data = json.loads(list_file().read_text())
    except (OSError, ValueError):
        return []
    return [p for p in data.get("codebases", []) if isinstance(p, str)] if isinstance(data, dict) else []


def save_list(paths: list[str]) -> None:
    list_file().parent.mkdir(parents=True, exist_ok=True)
    list_file().write_text(json.dumps({"codebases": sorted(set(paths))}, indent=1))


def root(arg: str | None) -> Path:
    path = Path(arg or ".").expanduser().resolve()
    if not path.is_dir():
        die(f"{path} is not a folder")
    return path


def read_codebase(path: Path) -> tuple[dict | None, str | None]:
    """(data, None) or (None, why not)."""
    file = path / FILE
    if not file.is_file():
        return None, "no .gaca/codebase.toml"
    try:
        return tomllib.loads(file.read_text()), None
    except (OSError, tomllib.TOMLDecodeError) as error:
        return None, f"cannot read .gaca/codebase.toml: {error}"


# ── guessing from the repo ──────────────────────────────────────────

def subdirs(path: Path):
    for child in sorted(path.iterdir()):
        if child.is_dir() and child.name not in SKIP_DIRS and not child.name.startswith("."):
            yield child


def detect_tests(path: Path) -> list[tuple[str, str]]:
    """[(command, why)] for each way of running tests the repo shows, best guess first. Looks at the root and
    one folder down (a repo often keeps its app in a subfolder)."""
    found: list[tuple[str, str]] = []
    for folder in [path, *subdirs(path)]:
        prefix = "" if folder == path else f"cd {folder.name} && "
        rel = "the repo root" if folder == path else f"{folder.name}/"
        pyproject = folder / "pycodebase.toml"
        if pyproject.is_file() and "pytest" in pyproject.read_text(errors="replace"):
            found.append((prefix + ("uv run pytest -q" if (folder / "uv.lock").is_file() else "python -m pytest -q"), f"pytest in {rel}"))
        package = folder / "package.json"
        if package.is_file():
            try:
                scripts = json.loads(package.read_text()).get("scripts", {})
            except ValueError:
                scripts = {}
            if "test" in scripts:
                found.append((prefix + "npm test", f"a test script in {rel}package.json"))
        if (folder / "gradlew").is_file():
            found.append((prefix + "./gradlew test", f"Gradle in {rel}"))
        if (folder / "Cargo.toml").is_file():
            found.append((prefix + "cargo test", f"Cargo in {rel}"))
        if (folder / "go.mod").is_file():
            found.append((prefix + "go test ./...", f"Go in {rel}"))
        makefile = folder / "Makefile"
        if makefile.is_file() and re.search(r"^test:", makefile.read_text(errors="replace"), re.M):
            found.append((prefix + "make test", f"a test target in {rel}Makefile"))
        if any(folder.glob("*.xcodeproj")):
            found.append((prefix + "xcodebuild test -scheme <scheme> -destination 'platform=iOS Simulator,name=iPhone 15'",
                          f"an Xcodebase in {rel} (fill in the scheme)"))
    return found


def detect_ci(path: Path) -> tuple[str | None, list[str]]:
    flows = sorted(p.name for p in (path / ".github" / "workflows").glob("*.y*ml")) if (path / ".github" / "workflows").is_dir() else []
    pick = next((f for f in flows if re.search(r"test|ci", f, re.I)), None)
    return pick, flows


def toml_str(value: str) -> str:
    return json.dumps(value)  # JSON strings are valid TOML basic strings


def draft(path: Path) -> tuple[str, list[str]]:
    """The text of a first codebase file, and the things it could not work out."""
    unknown: list[str] = []
    tests = detect_tests(path)
    workflow, flows = detect_ci(path)
    lines = [
        "# How this codebase is looked after. Read by GACA's gaca-codebases skill; edit freely, it is yours.",
        "# Plain commands and URLs only: nothing here is tied to a language, host or toolchain.",
        "",
        f"name = {toml_str(path.name)}",
        'summary = ""   # one line: what this is and who uses it',
        "",
        "[tests]",
    ]
    if tests:
        lines.append(f"command = {toml_str(tests[0][0])}   # a guess from {tests[0][1]}; check it")
        for command, why in tests[1:4]:
            lines.append(f"# also: {command}   ({why})")
    else:
        lines.append('command = ""   # how to run the tests locally')
        unknown.append("how to run the tests")
    if workflow:
        lines += ['ci = "github"   # test results come from GitHub Actions: the agent waits for them, it does not run them',
                  f"workflow = {toml_str(workflow)}"]
    else:
        lines += ['ci = "none"   # set to "github" and name the workflow once there is one', 'workflow = ""']
        unknown.append("GitHub Actions to run the tests (there are none yet)")
    lines += ["", "[build]", 'command = ""   # how to build it, if that is a separate step', "",
              "[deploy]",
              'how = "manual"   # "manual": the agent never deploys on its own. Or "command": it runs the line below, after you say go',
              'command = ""',
              'verify = ""   # a URL or command that proves the deploy worked', "",
              "[production]",
              "health = []   # URLs that answer 200 when it is up, e.g. [\"https://example.com/health\"]",
              'logs = ""   # a command that prints recent logs, e.g. "ssh host journalctl -u app -n 100 --no-pager"', "",
              "[metrics]",
              "# A command that prints JSON numbers for the weekly digest, e.g. {\"users\": 12, \"requests_7d\": 3400}.",
              "# Where they come from (a database, an analytics service) is yours: the command hides it.",
              'command = ""', "",
              "[rules]",
              'never = []   # things the agent must never do here, in words, e.g. ["touch the billing tables"]']
    unknown += ["what to check to know production is up (health URLs)", "how to read its logs", "where user and traffic numbers come from",
                "how it is deployed"]
    return "\n".join(lines) + "\n", unknown


def cmd_init(args) -> int:
    path = root(args.path)
    target = path / FILE
    if target.exists() and not args.force:
        die(f"{target} already exists (use --force to replace it, or edit it)")
    text, unknown = draft(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)
    print(f"wrote {target}")
    print("not worked out (ask the person, then fill these in):")
    for item in unknown:
        print(f"  - {item}")
    return 0


def problems(data: dict) -> list[str]:
    notes = []
    tests = data.get("tests", {})
    if not tests.get("command") and tests.get("ci") != "github":
        notes.append("tests: no command and no GitHub Actions, so nothing can say whether it works")
    if tests.get("ci") == "github" and not tests.get("workflow"):
        notes.append("tests: ci is github but no workflow is named")
    if data.get("deploy", {}).get("how") == "command" and not data["deploy"].get("command"):
        notes.append("deploy: how is 'command' but there is no command")
    if not data.get("production", {}).get("health"):
        notes.append("production: no health URL, so the daily monitor cannot tell whether it is up")
    if not data.get("production", {}).get("logs"):
        notes.append("production: no logs command, so a failure cannot be looked into")
    if not data.get("metrics", {}).get("command"):
        notes.append("metrics: no command, so there are no user or traffic numbers in the weekly digest")
    return notes


def cmd_show(args) -> int:
    data, why = read_codebase(root(args.path))
    if data is None:
        die(why or "unreadable")
    print(json.dumps(data, indent=1))
    return 0


def cmd_validate(args) -> int:
    path = root(args.path)
    data, why = read_codebase(path)
    if data is None:
        print(why)
        return 1
    notes = problems(data)
    for note in notes:
        print(f"- {note}")
    print("complete" if not notes else f"{len(notes)} gap(s): these are notes, not failures")
    return 0


def cmd_list(_args) -> int:
    paths = load_list()
    for p in paths:
        data, why = read_codebase(Path(p))
        print(f"{p}  (" + (f"{data.get('name', Path(p).name)}: {len(problems(data))} gap(s)" if data else str(why)) + ")")
    if not paths:
        print("(this agent looks after no codebases yet: `codebases.py add PATH`)")
    return 0


def cmd_add(args) -> int:
    path = root(args.path)
    if not (path / ".git").exists():
        die(f"{path} is not a git checkout")
    save_list([*load_list(), str(path)])
    print(f"added {path}" + ("" if (path / FILE).is_file() else "  (no .gaca/codebase.toml yet: run `init`)"))
    return 0


def cmd_remove(args) -> int:
    path = str(root(args.path))
    paths = load_list()
    if path not in paths:
        die("not on the list")
    save_list([p for p in paths if p != path])
    print(f"removed {path}")
    return 0


# ── the daily check ─────────────────────────────────────────────────

NAME = "gaca-codebases"
PRERUN_SCRIPT = "gaca-codebases-prerun.py"
PROMPT = "Run the gaca-codebases skill's daily check. Follow its section on the daily check exactly."
STALE_PR_DAYS = 14
DIGEST_EVERY_DAYS = 7
DROP_FRACTION = 0.4   # a metric that falls this far below its recent median is worth a look
HISTORY_DAYS = 60


def state_file() -> Path:
    return home() / "gaca-codebases" / "state.json"


def load_state() -> dict:
    try:
        data = json.loads(state_file().read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_state(state: dict) -> None:
    state_file().parent.mkdir(parents=True, exist_ok=True)
    state_file().write_text(json.dumps(state, indent=1, sort_keys=True))


def now() -> datetime:
    override = os.environ.get("GACA_CODEBASES_NOW")
    return datetime.fromisoformat(override) if override else datetime.now(timezone.utc)


def check_url(url: str) -> tuple[bool, str]:
    """(is it up, what to say). One retry after a few seconds, so a blip is not a finding."""
    last = "no answer"
    for attempt in range(2):
        started = time.perf_counter()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "gaca-codebases-monitor/1.0"})
            with urllib.request.urlopen(req, timeout=20) as response:
                if 200 <= response.status < 300:
                    return True, f"{response.status} in {int((time.perf_counter() - started) * 1000)} ms"
                last = f"answered {response.status}"
        except urllib.error.HTTPError as error:
            last = f"answered {error.code}"
        except (urllib.error.URLError, OSError) as error:
            last = f"no answer ({getattr(error, 'reason', error)})"
        if attempt == 0:
            time.sleep(float(os.environ.get("GACA_CODEBASES_RETRY_SECONDS", "5")))
    return False, last


def gh_json(path: Path, *args: str) -> tuple[object | None, str]:
    """Run `gh ... --json` inside the codebase. (parsed, "") or (None, why not)."""
    gh = shutil.which("gh") or next((str(p) for p in (Path.home() / ".local" / "bin" / "gh",) if p.is_file()), None)
    if gh is None:
        return None, "the GitHub CLI (gh) is not installed"
    try:
        done = subprocess.run([gh, *args], cwd=path, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as error:
        return None, f"gh did not run ({error})"
    if done.returncode != 0:
        return None, "gh could not read GitHub: " + (done.stderr.strip().splitlines() or ["failed"])[-1][:160]
    try:
        return json.loads(done.stdout or "null"), ""
    except ValueError:
        return None, "gh gave an answer that is not JSON"


def default_branch(path: Path) -> str:
    done = subprocess.run(["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"], cwd=path, capture_output=True, text=True)
    return done.stdout.strip().removeprefix("origin/") if done.returncode == 0 and done.stdout.strip() else "main"


def run_metrics(path: Path, command: str) -> tuple[dict[str, float] | None, str]:
    try:
        done = subprocess.run(command, shell=True, cwd=path, capture_output=True, text=True, timeout=90)
    except (OSError, subprocess.SubprocessError) as error:
        return None, f"the metrics command did not run ({error})"
    if done.returncode != 0:
        return None, "the metrics command failed: " + (done.stderr.strip().splitlines() or ["no message"])[-1][:160]
    try:
        data = json.loads(done.stdout)
    except ValueError:
        return None, "the metrics command did not print JSON"
    if not isinstance(data, dict):
        return None, "the metrics command did not print a JSON object"
    return {k: float(v) for k, v in data.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}, ""


def check_codebase(path: Path) -> dict:
    """{"name", "findings": [{"key", "text"}], "notes": [str], "metrics": {...}|None}. A finding is something
    wrong; a note is something the person should know is not being watched."""
    data, why = read_codebase(path)
    name = (data or {}).get("name") or path.name
    out: dict = {"name": name, "path": str(path), "findings": [], "notes": [], "metrics": None}
    if data is None:
        out["notes"].append(why or "no codebase file")
        return out
    for url in data.get("production", {}).get("health") or []:
        up, detail = check_url(str(url))
        if not up:
            out["findings"].append({"key": f"health:{url}", "text": f"{url} is down: {detail}"})
    tests = data.get("tests", {})
    if tests.get("ci") == "github":
        branch = default_branch(path)
        args = ["run", "list", "--branch", branch, "--limit", "1", "--json", "status,conclusion,headSha,url,displayTitle"]
        if tests.get("workflow"):
            args[2:2] = ["--workflow", str(tests["workflow"])]
        runs, why = gh_json(path, *args)
        if runs is None:
            out["notes"].append(f"could not read test results: {why}")
        elif isinstance(runs, list) and runs:
            run = runs[0]
            if run.get("status") == "completed" and run.get("conclusion") not in ("success", "skipped", "neutral"):
                out["findings"].append({"key": f"ci:{str(run.get('headSha'))[:7]}",
                                        "text": f"tests failed on {branch} ({str(run.get('headSha'))[:7]}: {run.get('displayTitle')}) {run.get('url')}"})
        elif isinstance(runs, list):
            out["notes"].append(f"no test runs found on {branch}")
    elif not tests.get("command"):
        out["notes"].append("no way to tell whether the tests pass (no GitHub Actions, no command)")
    if (path / ".git").exists():
        prs, why = gh_json(path, "pr", "list", "--state", "open", "--json", "number,title,updatedAt,url,statusCheckRollup")
        if isinstance(prs, list):
            for pr in prs:
                try:
                    idle = (now() - datetime.fromisoformat(str(pr["updatedAt"]).replace("Z", "+00:00"))).days
                except (KeyError, ValueError):
                    continue
                checks = [c.get("conclusion") for c in pr.get("statusCheckRollup") or [] if isinstance(c, dict)]
                if "FAILURE" in checks and idle >= 3:
                    out["findings"].append({"key": f"pr-red:{pr['number']}", "text": f"PR #{pr['number']} \"{pr['title']}\" has failing checks and has sat for {idle} days {pr.get('url', '')}"})
                elif idle >= STALE_PR_DAYS:
                    out["findings"].append({"key": f"pr-stale:{pr['number']}", "text": f"PR #{pr['number']} \"{pr['title']}\" has had no activity for {idle} days {pr.get('url', '')}"})
    command = (data.get("metrics") or {}).get("command")
    if command:
        values, why = run_metrics(path, str(command))
        if values is None:
            out["findings"].append({"key": "metrics-broken", "text": why})
        else:
            out["metrics"] = values
    return out


def drops(history: list[dict], today: dict[str, float]) -> list[str]:
    """Metrics that fell sharply below their recent median (needs a week of history and a meaningful size)."""
    found = []
    for key, value in today.items():
        past = sorted(h[key] for h in history if key in h)
        if len(past) < 5:
            continue
        median = past[len(past) // 2]
        if median >= 20 and value < median * (1 - DROP_FRACTION):
            found.append(f"{key} fell to {value:g} from a recent typical {median:g}")
    return found


def cmd_check(args) -> int:
    paths = [root(args.path)] if args.path else [Path(p) for p in load_list()]
    if not paths:
        print("(no codebases on the list: `add PATH`)")
        return 0
    for path in paths:
        result = check_codebase(path)
        bad = len(result["findings"])
        print(f"{result['name']}: " + ("all well" if not bad and not result["notes"] else f"{bad} finding(s)" if bad else "nothing wrong, with notes"))
        for finding in result["findings"]:
            print(f"  ! {finding['text']}")
        for note in result["notes"]:
            print(f"  · {note}")
        if result["metrics"]:
            print("  numbers: " + ", ".join(f"{k} {v:g}" for k, v in result["metrics"].items()))
    return 0


def cmd_monitor(_args) -> int:
    paths = [Path(p) for p in load_list()]
    if not paths:
        print("gaca-codebases: this agent looks after no codebases yet, so there is nothing to check.")
        print(json.dumps({"wakeAgent": False}))
        return 0
    state = load_state()
    reported: dict = state.setdefault("reported", {})
    history: dict = state.setdefault("metrics", {})
    today = now().date().isoformat()
    new, still, recovered, notes, numbers, drop_lines = [], [], [], [], {}, []
    seen_keys: set[str] = set()
    for path in paths:
        result = check_codebase(path)
        name = result["name"]
        for finding in result["findings"]:
            key = f"{name}|{finding['key']}"
            seen_keys.add(key)
            (still if key in reported else new).append((name, key, finding["text"]))
        notes += [f"{name}: {n}" for n in result["notes"]]
        if result["metrics"]:
            numbers[name] = result["metrics"]
            series = history.setdefault(name, {})
            drop_lines += [f"{name}: {d}" for d in drops([v for d, v in sorted(series.items()) if d != today], result["metrics"])]
            series[today] = result["metrics"]
            for old in sorted(series)[:-HISTORY_DAYS]:
                del series[old]
    for key in list(reported):
        if key not in seen_keys:
            recovered.append(key)
            del reported[key]
    for _name, key, _text in new:
        reported[key] = today
    last_digest = state.get("last_digest")
    digest_due = bool(numbers) and (not last_digest or (now() - datetime.fromisoformat(last_digest)).days >= DIGEST_EVERY_DAYS)
    new_drops = [d for d in drop_lines if f"drop|{d}" not in reported]
    for d in new_drops:
        reported[f"drop|{d}"] = today
    if digest_due:
        state["last_digest"] = now().isoformat(timespec="seconds")
    save_state(state)

    wake = bool(new or new_drops or recovered or digest_due)
    print(f"gaca-codebases daily check: {len(paths)} codebase(s), {len(new)} new problem(s), {len(still)} already reported, {len(recovered)} recovered.")
    for name, key, text in new:
        print(f"NEW  {name}: {text}  (dedupe key: codebase:{key.replace('|', ':')})")
    for d in new_drops:
        print(f"NEW  {d}")
    for key in recovered:
        print(f"RECOVERED  {key.replace('|', ': ', 1)}")
    for name, key, text in still:
        print(f"known  {name}: {text}")
    for n in notes:
        print(f"note  {n}")
    if digest_due:
        print("WEEKLY DIGEST DUE. Numbers (today, and the earlier days kept):")
        for name, values in numbers.items():
            print(f"  {name}: " + ", ".join(f"{k} {v:g}" for k, v in values.items()))
            series = history.get(name, {})
            for day in sorted(series)[-8:-1]:
                print(f"    {day}: " + ", ".join(f"{k} {v:g}" for k, v in series[day].items()))
    print(json.dumps({"wakeAgent": wake}))
    return 0


PRERUN_SOURCE = '''#!/usr/bin/env python3
# gaca:codebases-prerun (written by GACA's gaca-codebases skill; `codebases.py schedule` rewrites it)
"""Pre-run for the gaca-codebases daily job. Hermes runs this before waking the model and skips the model entirely
when the last line printed is {"wakeAgent": false}. The work is done by the skill's own helper (`codebases.py monitor`)."""
import os
import subprocess
import sys
from pathlib import Path

home = Path(__file__).resolve().parent.parent
helper = home / "skills" / "gaca" / "gaca-codebases" / "scripts" / "codebases.py"
if not helper.is_file():
    print("gaca-codebases pre-run: the skill's helper is missing, so run the daily check yourself.")
    sys.exit(0)
env = dict(os.environ)
env.setdefault("HERMES_HOME", str(home))
try:
    done = subprocess.run([sys.executable, str(helper), "monitor"], env=env, capture_output=True, text=True, timeout=600)
except Exception as error:  # noqa: BLE001
    print(f"gaca-codebases pre-run failed ({type(error).__name__}), so run the daily check yourself.")
    sys.exit(0)
sys.stdout.write(done.stdout)
if done.returncode != 0:
    print(f"gaca-codebases pre-run failed (exit {done.returncode}): {done.stderr[-300:]}")
    print("Run the daily check yourself.")
'''


def hermes_bin() -> str | None:
    return (os.environ.get("GACA_HERMES_BIN") or shutil.which("hermes")
            or next((str(p) for p in (Path.home() / ".local" / "bin" / "hermes",) if p.is_file()), None))


def profile_name() -> str:
    h = home().resolve()
    return h.name if h.parent.name == "profiles" else "default"


def cmd_schedule(args) -> int:
    binary = hermes_bin()
    if binary is None:
        die("the hermes command was not found (set GACA_HERMES_BIN)")
    scripts = home() / "scripts"
    scripts.mkdir(mode=0o700, parents=True, exist_ok=True)
    (scripts / PRERUN_SCRIPT).write_text(PRERUN_SOURCE)
    os.chmod(scripts / PRERUN_SCRIPT, 0o700)
    profile = profile_name()
    listing = subprocess.run([binary, "--profile", profile, "cron", "list", "--all"], capture_output=True, text=True, timeout=60)
    if listing.returncode != 0:
        die("could not list Hermes's jobs: " + (listing.stderr or listing.stdout).strip()[:200])
    if NAME in listing.stdout:
        print(f"already scheduled in profile {profile} (edit it with `hermes --profile {profile} cron edit`)")
        return 0
    made = subprocess.run([binary, "--profile", profile, "cron", "create", args.at, PROMPT, "--name", NAME, "--skill", NAME,
                           "--script", PRERUN_SCRIPT, "--deliver", "local"], capture_output=True, text=True, timeout=60)
    if made.returncode != 0:
        die("could not create the job: " + (made.stderr or made.stdout).strip()[:200])
    print(f"scheduled in profile {profile}: {args.at}. It wakes the model only when something new is wrong, and once a week with the numbers.")
    return 0


def job_id() -> str | None:
    try:
        data = json.loads((home() / "cron" / "jobs.json").read_text())
    except (OSError, ValueError):
        return None
    jobs = data.get("jobs", []) if isinstance(data, dict) else data
    return next((str(j["id"]) for j in jobs if isinstance(j, dict) and j.get("name") == NAME and j.get("id")), None) if isinstance(jobs, list) else None


def cmd_unschedule(_args) -> int:
    binary = hermes_bin()
    if binary is None:
        die("the hermes command was not found (set GACA_HERMES_BIN)")
    profile, found = profile_name(), job_id()
    if found is None:
        print(f"not scheduled in profile {profile}")
        return 0
    removed = subprocess.run([binary, "--profile", profile, "cron", "remove", found], capture_output=True, text=True, timeout=60)
    print(f"removed from profile {profile}" if removed.returncode == 0 else "Hermes would not remove it: " + (removed.stderr or removed.stdout).strip()[:160])
    return 0 if removed.returncode == 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, fn in (("init", cmd_init), ("show", cmd_show), ("validate", cmd_validate), ("add", cmd_add), ("remove", cmd_remove)):
        p = sub.add_parser(name)
        p.add_argument("path", nargs="?")
        if name == "init":
            p.add_argument("--force", action="store_true")
        p.set_defaults(fn=fn)
    sub.add_parser("list").set_defaults(fn=cmd_list)
    check = sub.add_parser("check")
    check.add_argument("path", nargs="?")
    check.set_defaults(fn=cmd_check)
    sub.add_parser("monitor").set_defaults(fn=cmd_monitor)
    schedule = sub.add_parser("schedule")
    schedule.add_argument("--at", default="0 8 * * *", help="a cron schedule in the person's time zone (default 8:00 daily)")
    schedule.set_defaults(fn=cmd_schedule)
    sub.add_parser("unschedule").set_defaults(fn=cmd_unschedule)
    args = parser.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
