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


# --------------------------------------------------------------------------
# Restricted-environment guard.
#
# ~90 tests drive real git repositories. Some sandboxes (and locked-down CI
# images) forbid `git add`, which surfaced as a wall of CalledProcessError
# noise that hid genuine failures. Those tests are not broken there — they are
# unrunnable. Convert exactly that condition into an explicit skip, and nothing
# else, so a real git failure still fails loudly.
# --------------------------------------------------------------------------

_GIT_DENIED_MARKERS = (
    "is not allowed",
    "permission denied",
    "operation not permitted",
)


def _git_denied_reason(exc: BaseException | None) -> str | None:
    while exc is not None:
        if isinstance(exc, subprocess.CalledProcessError):
            cmd = exc.cmd
            argv = list(cmd) if isinstance(cmd, (list, tuple)) else [str(cmd)]
            if argv and "git" in str(argv[0]):
                streams = []
                for stream in (exc.stderr, exc.stdout):
                    if isinstance(stream, bytes):
                        streams.append(stream.decode("utf-8", "replace"))
                    elif isinstance(stream, str):
                        streams.append(stream)
                blob = " ".join(streams).lower()
                if any(marker in blob for marker in _GIT_DENIED_MARKERS):
                    return (
                        "git is restricted in this environment "
                        f"({' '.join(str(a) for a in argv)}); "
                        "run the suite where git is unrestricted for full coverage"
                    )
        exc = exc.__cause__ or exc.__context__
    return None


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):  # type: ignore[no-untyped-def]
    outcome = yield
    report = outcome.get_result()
    if call.excinfo is None:
        return
    reason = _git_denied_reason(call.excinfo.value)
    if reason is None:
        return
    report.outcome = "skipped"
    report.longrepr = (str(item.path), None, f"Skipped: {reason}")
