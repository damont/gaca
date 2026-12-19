"""The gaca-projects helper: a first draft of a project's file from its repo, and the list of projects an agent looks after."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

HELPER = Path(__file__).resolve().parents[2] / "skills" / "gaca-projects" / "scripts" / "projects.py"


@pytest.fixture
def projects(tmp_path):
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


def test_a_python_app_in_a_subfolder_is_found_and_the_draft_is_valid_toml(projects, tmp_path):
    root = repo(tmp_path, files={"api/pyproject.toml": "[tool.pytest.ini_options]\n", "api/uv.lock": "", "web/package.json": '{"scripts": {"test": "x"}}'})
    out = projects("init", str(root)).stdout
    data = tomllib.loads((root / ".gaca" / "project.toml").read_text())
    assert data["name"] == "app" and data["tests"]["command"] == "cd api && uv run pytest -q"
    assert data["tests"]["ci"] == "none" and data["deploy"]["how"] == "manual" and data["production"]["health"] == []
    assert "GitHub Actions" in out and "health URLs" in out and "user and traffic" in out
    assert "# also: cd web && npm test" in (root / ".gaca" / "project.toml").read_text()


@pytest.mark.parametrize("files, command", [
    ({"gradlew": "", "build.gradle.kts": ""}, "./gradlew test"),
    ({"Cargo.toml": ""}, "cargo test"),
    ({"go.mod": ""}, "go test ./..."),
    ({"Makefile": "test:\n\techo hi\n"}, "make test"),
    ({"package.json": '{"scripts": {"test": "jest"}}'}, "npm test"),
    ({"pyproject.toml": "pytest"}, "python -m pytest -q"),
])
def test_other_stacks_are_recognised(projects, tmp_path, files, command):
    root = repo(tmp_path, files=files)
    projects("init", str(root))
    assert tomllib.loads((root / ".gaca" / "project.toml").read_text())["tests"]["command"] == command


def test_an_xcode_project_gets_a_scheme_to_fill_in(projects, tmp_path):
    root = repo(tmp_path, files={})
    (root / "App.xcodeproj").mkdir()
    projects("init", str(root))
    assert "<scheme>" in tomllib.loads((root / ".gaca" / "project.toml").read_text())["tests"]["command"]


def test_existing_github_actions_are_used(projects, tmp_path):
    root = repo(tmp_path, files={".github/workflows/deploy.yml": "", ".github/workflows/ci.yml": "", "go.mod": ""})
    projects("init", str(root))
    tests = tomllib.loads((root / ".gaca" / "project.toml").read_text())["tests"]
    assert tests["ci"] == "github" and tests["workflow"] == "ci.yml"


def test_an_existing_file_is_never_overwritten_without_force(projects, tmp_path):
    root = repo(tmp_path, files={"go.mod": ""})
    projects("init", str(root))
    (root / ".gaca" / "project.toml").write_text('name = "mine"\n')
    assert projects("init", str(root), check=False).returncode == 1
    assert 'name = "mine"' in (root / ".gaca" / "project.toml").read_text()
    projects("init", str(root), "--force")
    assert 'name = "app"' in (root / ".gaca" / "project.toml").read_text()


def test_validate_reports_gaps_as_notes_and_an_unreadable_file_as_failure(projects, tmp_path):
    root = repo(tmp_path, files={"go.mod": ""})
    projects("init", str(root))
    out = projects("validate", str(root)).stdout
    assert "no health URL" in out and "no logs command" in out and "notes, not failures" in out
    (root / ".gaca" / "project.toml").write_text("name = ")
    bad = projects("validate", str(root), check=False)
    assert bad.returncode == 1 and "cannot read" in bad.stdout
    assert projects("show", str(root), check=False).returncode == 1


def test_show_prints_the_file_as_json(projects, tmp_path):
    root = repo(tmp_path, files={"go.mod": ""})
    projects("init", str(root))
    assert json.loads(projects("show", str(root)).stdout)["tests"]["command"] == "go test ./..."


def test_the_list_is_kept_per_machine_and_needs_a_git_checkout(projects, tmp_path):
    root = repo(tmp_path, files={"go.mod": ""})
    assert "no projects yet" in projects("list").stdout
    assert "run `init`" in projects("add", str(root)).stdout
    projects("init", str(root))
    assert str(root) in projects("list").stdout and "gap(s)" in projects("list").stdout
    plain = tmp_path / "plain"
    plain.mkdir()
    assert projects("add", str(plain), check=False).returncode == 1
    projects("remove", str(root))
    assert "no projects yet" in projects("list").stdout
    assert projects("remove", str(root), check=False).returncode == 1


def test_the_repos_own_project_file_is_valid():
    root = Path(__file__).resolve().parents[2]
    data = tomllib.loads((root / ".gaca" / "project.toml").read_text())
    assert data["tests"]["ci"] == "github" and (root / ".github" / "workflows" / data["tests"]["workflow"]).is_file()
    assert data["deploy"]["how"] == "manual"
