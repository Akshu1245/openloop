"""
Regression tests for worktree lifecycle safety.

The previous `loop clean` did an unconditional `shutil.rmtree()` on the
entire worktrees directory -- no check for uncommitted changes, no check
for active runs. These tests prove the replacement never destroys real
work.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from uloop.control.worktree import audit_worktrees, create_worktree, safe_clean_worktrees


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    for cmd in (["git", "init"], ["git", "config", "user.email", "a@a.com"], ["git", "config", "user.name", "a"]):
        subprocess.run(cmd, cwd=root, check=True, capture_output=True)
    (root / "README.md").write_text("# demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)
    return root


def test_genuinely_stale_clean_worktree_is_removed(repo: Path):
    wt_dir = repo / ".loop" / "worktrees"
    path, _branch = create_worktree(repo, wt_dir, "run_clean")
    removed, kept = safe_clean_worktrees(repo, wt_dir, active_run_ids=set())
    assert [r.run_id for r in removed] == ["run_clean"]
    assert kept == []
    assert not path.exists()


def test_worktree_with_uncommitted_changes_is_never_deleted(repo: Path):
    """The core safety guarantee: real agent work must survive cleanup."""
    wt_dir = repo / ".loop" / "worktrees"
    path, _branch = create_worktree(repo, wt_dir, "run_dirty")
    (path / "irreplaceable.py").write_text("# real work\n", encoding="utf-8")

    removed, kept = safe_clean_worktrees(repo, wt_dir, active_run_ids=set())

    assert removed == []
    assert [k.run_id for k in kept] == ["run_dirty"]
    assert path.exists()
    assert (path / "irreplaceable.py").exists()
    assert "uncommitted" in kept[0].reason


def test_active_run_worktree_is_never_removed_even_if_clean(repo: Path):
    wt_dir = repo / ".loop" / "worktrees"
    path, _branch = create_worktree(repo, wt_dir, "run_active")
    removed, kept = safe_clean_worktrees(repo, wt_dir, active_run_ids={"run_active"})
    assert removed == []
    assert kept[0].run_id == "run_active"
    assert kept[0].associated_run_status == "active"
    assert path.exists()


def test_loop_write_lock_alone_does_not_count_as_dirty(repo: Path):
    """Open Loop's own bookkeeping file must not make an otherwise clean
    worktree look dirty -- or nothing would ever be safely removable."""
    wt_dir = repo / ".loop" / "worktrees"
    path, _branch = create_worktree(repo, wt_dir, "run_lockonly")
    assert (path / ".loop-write-lock").exists()
    statuses = audit_worktrees(repo, wt_dir, active_run_ids=set())
    assert statuses[0].has_uncommitted_changes is False
    assert statuses[0].safe_to_remove is True


def test_mixed_batch_only_removes_what_is_safe(repo: Path):
    wt_dir = repo / ".loop" / "worktrees"
    clean_path, _ = create_worktree(repo, wt_dir, "run_a_clean")
    dirty_path, _ = create_worktree(repo, wt_dir, "run_b_dirty")
    (dirty_path / "work.py").write_text("real\n", encoding="utf-8")
    active_path, _ = create_worktree(repo, wt_dir, "run_c_active")

    removed, kept = safe_clean_worktrees(repo, wt_dir, active_run_ids={"run_c_active"})

    assert {r.run_id for r in removed} == {"run_a_clean"}
    assert {k.run_id for k in kept} == {"run_b_dirty", "run_c_active"}
    assert not clean_path.exists()
    assert dirty_path.exists()
    assert active_path.exists()


def test_audit_reports_nonexistent_worktrees_dir_as_empty(tmp_path: Path):
    assert audit_worktrees(tmp_path, tmp_path / "no_such_dir", active_run_ids=set()) == []


def test_git_worktree_bookkeeping_stays_consistent_after_removal(repo: Path):
    """Removed worktrees must be deregistered via `git worktree remove`,
    not just directory-deleted, or git's own metadata goes stale."""
    wt_dir = repo / ".loop" / "worktrees"
    create_worktree(repo, wt_dir, "run_clean")
    safe_clean_worktrees(repo, wt_dir, active_run_ids=set())
    result = subprocess.run(
        ["git", "worktree", "list", "--porcelain"], cwd=repo, capture_output=True, text=True, check=True
    )
    assert "run_clean" not in result.stdout


def test_user_file_ending_in_loop_write_lock_suffix_still_counts_as_dirty(repo: Path):
    """Regression test for the suffix-vs-basename bug: a real user file
    like 'service.loop-write-lock' must NOT be treated as Open Loop's
    own bookkeeping file, or safe_clean_worktrees() would silently
    delete it."""
    from uloop.control.worktree import _has_uncommitted_changes

    wt_dir = repo / ".loop" / "worktrees"
    path, _branch = create_worktree(repo, wt_dir, "run_suffix_trap")
    (path / "service.loop-write-lock").write_text("real user data\n", encoding="utf-8")

    dirty, _summary = _has_uncommitted_changes(path)
    assert dirty is True

    statuses = audit_worktrees(repo, wt_dir, active_run_ids=set())
    status = next(s for s in statuses if s.run_id == "run_suffix_trap")
    assert status.has_uncommitted_changes is True
    assert status.safe_to_remove is False

    removed, _kept = safe_clean_worktrees(repo, wt_dir, active_run_ids=set())
    assert removed == []
    assert (path / "service.loop-write-lock").exists()


def test_modified_user_file_ending_in_lock_suffix_still_counts_as_dirty(repo: Path):
    """Same trap, but via a tracked file that gets modified rather than
    a new untracked file -- covers the 'M' status-code path, not just '??'."""
    from uloop.control.worktree import _has_uncommitted_changes

    wt_dir = repo / ".loop" / "worktrees"
    # Commit the offending-suffix file to the base repo first so the
    # worktree starts with it tracked, then modify it inside the worktree.
    (repo / "job.loop-write-lock").write_text("original\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "add tracked lock-suffix file"], cwd=repo, check=True, capture_output=True)

    path, _branch = create_worktree(repo, wt_dir, "run_modified_suffix_trap")
    (path / "job.loop-write-lock").write_text("modified by agent\n", encoding="utf-8")

    dirty, _summary = _has_uncommitted_changes(path)
    assert dirty is True

    removed, _kept = safe_clean_worktrees(repo, wt_dir, active_run_ids=set())
    assert removed == []
    assert (path / "job.loop-write-lock").read_text(encoding="utf-8") == "modified by agent\n"


def test_real_lock_file_still_excluded_from_dirty(repo: Path):
    """Regression coverage: the fix must not overcorrect -- Open Loop's
    actual .loop-write-lock file must still be excluded from the dirty
    check, or nothing would ever be safely auto-removable."""
    from uloop.control.worktree import _has_uncommitted_changes

    wt_dir = repo / ".loop" / "worktrees"
    path, _branch = create_worktree(repo, wt_dir, "run_real_lock_only")
    assert (path / ".loop-write-lock").exists()

    dirty, _summary = _has_uncommitted_changes(path)
    assert dirty is False

    removed, _kept = safe_clean_worktrees(repo, wt_dir, active_run_ids=set())
    assert [r.run_id for r in removed] == ["run_real_lock_only"]
