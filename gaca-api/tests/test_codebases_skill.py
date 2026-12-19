"""The gaca-codebases helper: a first draft of a codebase's file from the repo, and the list of codebases an agent looks after."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

HELPER = Path(__file__).resolve().parents[2] / "skills" / "gaca-codebases" / "scripts" / "codebases.py"


@pytest.fixture
def codebases(tmp_path):
    def run(*args, check=True):
        env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "HERMES_HOME": str(tmp_path / "hermes")}
        done = subprocess.run([sys.executable, str(HELPER), *args], capture_output=True, text=True, env=env, timeout=60)
        if check:
            assert done.returncode == 0, done.stderr
        return done

    return run


def repo(tmp_path, name="app", files=None):
    root = tmp_path / name
    (root / ".git").mkdir(parents=True)
    for path, text in (files or {}).items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    return root


def test_a_python_app_in_a_subfolder_is_found_and_the_draft_is_valid_toml(codebases, tmp_path):
    root = repo(tmp_path, files={"api/pycodebase.toml": "[tool.pytest.ini_options]\n", "api/uv.lock": "", "web/package.json": '{"scripts": {"test": "x"}}'})
    out = codebases("init", str(root)).stdout
    data = tomllib.loads((root / ".gaca" / "codebase.toml").read_text())
    assert data["name"] == "app" and data["tests"]["command"] == "cd api && uv run pytest -q"
    assert data["tests"]["ci"] == "none" and data["deploy"]["how"] == "manual" and data["production"]["health"] == []
    assert "GitHub Actions" in out and "health URLs" in out and "user and traffic" in out
    assert "# also: cd web && npm test" in (root / ".gaca" / "codebase.toml").read_text()


@pytest.mark.parametrize("files, command", [
    ({"gradlew": "", "build.gradle.kts": ""}, "./gradlew test"),
    ({"Cargo.toml": ""}, "cargo test"),
    ({"go.mod": ""}, "go test ./..."),
    ({"Makefile": "test:\n\techo hi\n"}, "make test"),
    ({"package.json": '{"scripts": {"test": "jest"}}'}, "npm test"),
    ({"pycodebase.toml": "pytest"}, "python -m pytest -q"),
])
def test_other_stacks_are_recognised(codebases, tmp_path, files, command):
    root = repo(tmp_path, files=files)
    codebases("init", str(root))
    assert tomllib.loads((root / ".gaca" / "codebase.toml").read_text())["tests"]["command"] == command


def test_an_xcode_project_gets_a_scheme_to_fill_in(codebases, tmp_path):
    root = repo(tmp_path, files={})
    (root / "App.xcodeproj").mkdir()
    codebases("init", str(root))
    assert "<scheme>" in tomllib.loads((root / ".gaca" / "codebase.toml").read_text())["tests"]["command"]


def test_existing_github_actions_are_used(codebases, tmp_path):
    root = repo(tmp_path, files={".github/workflows/deploy.yml": "", ".github/workflows/ci.yml": "", "go.mod": ""})
    codebases("init", str(root))
    tests = tomllib.loads((root / ".gaca" / "codebase.toml").read_text())["tests"]
    assert tests["ci"] == "github" and tests["workflow"] == "ci.yml"


def test_an_existing_file_is_never_overwritten_without_force(codebases, tmp_path):
    root = repo(tmp_path, files={"go.mod": ""})
    codebases("init", str(root))
    (root / ".gaca" / "codebase.toml").write_text('name = "mine"\n')
    assert codebases("init", str(root), check=False).returncode == 1
    assert 'name = "mine"' in (root / ".gaca" / "codebase.toml").read_text()
    codebases("init", str(root), "--force")
    assert 'name = "app"' in (root / ".gaca" / "codebase.toml").read_text()


def test_validate_reports_gaps_as_notes_and_an_unreadable_file_as_failure(codebases, tmp_path):
    root = repo(tmp_path, files={"go.mod": ""})
    codebases("init", str(root))
    out = codebases("validate", str(root)).stdout
    assert "no health URL" in out and "no logs command" in out and "notes, not failures" in out
    (root / ".gaca" / "codebase.toml").write_text("name = ")
    bad = codebases("validate", str(root), check=False)
    assert bad.returncode == 1 and "cannot read" in bad.stdout
    assert codebases("show", str(root), check=False).returncode == 1


def test_show_prints_the_file_as_json(codebases, tmp_path):
    root = repo(tmp_path, files={"go.mod": ""})
    codebases("init", str(root))
    assert json.loads(codebases("show", str(root)).stdout)["tests"]["command"] == "go test ./..."


def test_the_list_is_kept_per_machine_and_needs_a_git_checkout(codebases, tmp_path):
    root = repo(tmp_path, files={"go.mod": ""})
    assert "no codebases yet" in codebases("list").stdout
    assert "run `init`" in codebases("add", str(root)).stdout
    codebases("init", str(root))
    assert str(root) in codebases("list").stdout and "gap(s)" in codebases("list").stdout
    plain = tmp_path / "plain"
    plain.mkdir()
    assert codebases("add", str(plain), check=False).returncode == 1
    codebases("remove", str(root))
    assert "no codebases yet" in codebases("list").stdout
    assert codebases("remove", str(root), check=False).returncode == 1


def test_the_repos_own_codebase_file_is_valid():
    root = Path(__file__).resolve().parents[2]
    data = tomllib.loads((root / ".gaca" / "codebase.toml").read_text())
    assert data["tests"]["ci"] == "github" and (root / ".github" / "workflows" / data["tests"]["workflow"]).is_file()
    assert data["deploy"]["how"] == "manual"
