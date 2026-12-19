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

The list lives in $HERMES_HOME/gaca-codebases/codebases.json, one per Hermes profile, so each profile
looks after its own codebases.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tomllib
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
    args = parser.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
