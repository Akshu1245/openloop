"""Pytest fixtures."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest


@pytest.fixture()
def tmp_project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "README.md").write_text("# Fixture\n", encoding="utf-8")
    # Keep loop runtime state out of git so open SQLite WAL files cannot
    # block branch switches during merge / worktree tests on Windows.
    (root / ".gitignore").write_text(".loop/\n.loop-write-lock\n", encoding="utf-8")
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "loop@test"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Loop Test"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "init"],
        cwd=root,
        check=True,
        capture_output=True,
    )
    return root


@pytest.fixture()
def python_fixture(tmp_project: Path) -> Path:
    (tmp_project / "pyproject.toml").write_text("[project]\nname='demo'\nversion='0.0.1'\n", encoding="utf-8")
    tests = tmp_project / "tests"
    tests.mkdir()
    (tests / "test_ok.py").write_text("def test_ok():\n    assert 1 == 1\n", encoding="utf-8")
    return tmp_project
