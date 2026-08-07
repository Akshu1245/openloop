"""Tests for merge-back against real git repositories (no mocking --
merge conflict detection must be proven against real git behavior)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from uloop.control.merge import current_branch, merge_job_branch


def _git(args: list[str], cwd: Path) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(["init"], root)
    _git(["config", "user.email", "a@a.com"], root)
    _git(["config", "user.name", "a"], root)
    (root / "base.txt").write_text("base\n", encoding="utf-8")
    _git(["add", "-A"], root)
    _git(["commit", "-m", "init"], root)
    return root


def _branch_with_file(repo: Path, branch: str, filename: str, content: str, base: str) -> None:
    _git(["checkout", base], repo)
    _git(["branch", branch], repo)
    _git(["checkout", branch], repo)
    (repo / filename).write_text(content, encoding="utf-8")
    _git(["add", "-A"], repo)
    _git(["commit", "-m", f"work on {branch}"], repo)
    _git(["checkout", base], repo)


def test_clean_merge_of_non_conflicting_branch(repo: Path):
    base = current_branch(repo)
    _branch_with_file(repo, "loop/job1", "new_file.txt", "job1 work\n", base)
    result = merge_job_branch(repo, job_branch="loop/job1", base_branch=base, job_id="job1")
    assert result.ok is True
    assert result.status == "merged"
    assert (repo / "new_file.txt").read_text(encoding="utf-8") == "job1 work\n"


def test_two_independent_branches_both_merge_cleanly(repo: Path):
    base = current_branch(repo)
    _branch_with_file(repo, "loop/jobA", "a.txt", "A\n", base)
    _branch_with_file(repo, "loop/jobB", "b.txt", "B\n", base)
    result_a = merge_job_branch(repo, job_branch="loop/jobA", base_branch=base, job_id="jobA")
    result_b = merge_job_branch(repo, job_branch="loop/jobB", base_branch=base, job_id="jobB")
    assert result_a.ok and result_b.ok
    assert (repo / "a.txt").exists()
    assert (repo / "b.txt").exists()


def test_real_conflict_is_detected_and_working_tree_left_clean(repo: Path):
    base = current_branch(repo)
    _branch_with_file(repo, "loop/first", "base.txt", "first changed it\n", base)
    _branch_with_file(repo, "loop/second", "base.txt", "second changed it differently\n", base)

    first = merge_job_branch(repo, job_branch="loop/first", base_branch=base, job_id="first")
    assert first.ok is True

    second = merge_job_branch(repo, job_branch="loop/second", base_branch=base, job_id="second")
    assert second.ok is False
    assert second.status == "conflict"
    assert "conflict" in second.note.lower() or "CONFLICT" in second.note

    # The working tree must be left clean after the aborted merge -- no
    # half-merged state, no leftover conflict markers.
    status = subprocess.run(
        ["git", "status", "--short"], cwd=repo, capture_output=True, text=True, check=True
    )
    assert status.stdout.strip() == ""
    # And the file must still hold "first"'s content, not a mangled merge.
    assert (repo / "base.txt").read_text(encoding="utf-8") == "first changed it\n"


def test_nonexistent_branch_is_an_error_not_silently_ok(repo: Path):
    result = merge_job_branch(repo, job_branch="loop/does-not-exist", base_branch=current_branch(repo), job_id="x")
    assert result.ok is False
    assert result.status == "error"


def test_branch_with_no_changes_reports_no_changes(repo: Path):
    base = current_branch(repo)
    _git(["branch", "loop/empty"], repo)
    result = merge_job_branch(repo, job_branch="loop/empty", base_branch=base, job_id="empty")
    assert result.ok is True
    assert result.status == "no_changes"


def test_merge_uses_current_branch_when_base_not_specified(repo: Path):
    base = current_branch(repo)
    _branch_with_file(repo, "loop/implicit", "implicit.txt", "x\n", base)
    result = merge_job_branch(repo, job_branch="loop/implicit", job_id="implicit")
    assert result.ok is True
    assert (repo / "implicit.txt").exists()
