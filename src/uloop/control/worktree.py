"""Git worktree isolation."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from uloop.logging_setup import get_logger

log = get_logger("worktree")

# The exact filename Open Loop writes into a worktree for its own
# exclusive-writer bookkeeping (see create_worktree). Must be compared by
# exact basename, never by suffix -- see _has_uncommitted_changes.
_OPEN_LOOP_LOCK_NAME = ".loop-write-lock"


def _run(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, check=False)


def ensure_git_repo(project_root: Path) -> None:
    if (project_root / ".git").exists():
        return
    _run(["git", "init"], project_root)
    # Ensure at least one commit for worktree support
    gitignore = project_root / ".gitignore"
    if not gitignore.exists():
        gitignore.write_text(".loop/\n", encoding="utf-8")
    _run(["git", "add", "-A"], project_root)
    _run(["git", "-c", "user.email=loop@local", "-c", "user.name=Universal Loop", "commit", "-m", "loop: init"], project_root)


def create_worktree(project_root: Path, worktrees_dir: Path, run_id: str) -> tuple[Path, str]:
    ensure_git_repo(project_root)
    worktrees_dir.mkdir(parents=True, exist_ok=True)
    branch = f"loop/{run_id}"
    path = worktrees_dir / run_id
    if path.exists():
        return path, branch
    # Create branch from HEAD
    _run(["git", "branch", branch], project_root)
    result = _run(["git", "worktree", "add", str(path), branch], project_root)
    if result.returncode != 0:
        # Fallback: copy tree (still isolated path)
        log.warning("worktree_add_failed", stderr=result.stderr, fallback="copy")
        if path.exists():
            shutil.rmtree(path, ignore_errors=True)
        shutil.copytree(
            project_root,
            path,
            ignore=shutil.ignore_patterns(".loop", ".git", "node_modules", ".venv", "venv"),
            dirs_exist_ok=True,
        )
        _run(["git", "init"], path)
    lock = path / _OPEN_LOOP_LOCK_NAME
    lock.write_text(run_id, encoding="utf-8")
    return path, branch


def assert_exclusive_writer(worktree: Path, run_id: str) -> None:
    lock = worktree / _OPEN_LOOP_LOCK_NAME
    if lock.exists() and lock.read_text(encoding="utf-8").strip() != run_id:
        raise RuntimeError(f"Worktree {worktree} locked by another run: {lock.read_text()}")


def remove_worktree(project_root: Path, worktree: Path) -> None:
    if not worktree.exists():
        return
    result = _run(["git", "worktree", "remove", "--force", str(worktree)], project_root)
    if result.returncode != 0 and worktree.exists():
        shutil.rmtree(worktree, ignore_errors=True)


@dataclass
class WorktreeStatus:
    run_id: str
    path: Path
    exists: bool
    is_registered_git_worktree: bool
    has_uncommitted_changes: bool
    dirty_summary: str = ""
    associated_run_status: str | None = None  # None if no matching run found in the state store
    safe_to_remove: bool = False
    reason: str = ""


def _registered_git_worktrees(project_root: Path) -> set[Path]:
    result = _run(["git", "worktree", "list", "--porcelain"], project_root)
    paths: set[Path] = set()
    for line in result.stdout.splitlines():
        if line.startswith("worktree "):
            paths.add(Path(line[len("worktree "):]).resolve())
    return paths


def _has_uncommitted_changes(worktree: Path) -> tuple[bool, str]:
    result = _run(["git", "status", "--porcelain"], worktree)
    if result.returncode != 0:
        # Cannot determine cleanliness (e.g. corrupted worktree metadata)
        # -- fail closed and treat as dirty rather than risk data loss.
        return True, f"could not check git status: {result.stderr.strip()[:200]}"
    # .loop-write-lock is Open Loop's own bookkeeping file (see
    # create_worktree), not user or agent work -- it must not make an
    # otherwise-genuinely-clean worktree look dirty, or safe auto-cleanup
    # would never remove anything.
    #
    # Regression note: an earlier version of this filter used
    # str.endswith(".loop-write-lock"), which also matched real user
    # files like "service.loop-write-lock" or "job.loop-write-lock" --
    # silently excluding them from the dirty check and letting
    # safe_clean_worktrees() delete real, uncommitted user work. Basename
    # equality against the exact bookkeeping filename fixes this.
    lines: list[str] = []
    for raw in result.stdout.splitlines():
        line = raw.strip()
        if not line:
            continue
        # `git status --porcelain` format: "XY PATH" (renames use
        # "XY OLD -> NEW"; the current/new path is always the last
        # whitespace-separated token). Quoted paths (spaces/unicode) are
        # wrapped in double quotes by git -- strip those before comparing.
        basename = Path(line.split()[-1].strip('"')).name
        if basename == _OPEN_LOOP_LOCK_NAME:
            continue
        lines.append(line)
    return bool(lines), "\n".join(lines[:20])


def audit_worktrees(project_root: Path, worktrees_dir: Path, *, active_run_ids: set[str]) -> list[WorktreeStatus]:
    """Inspect every directory under worktrees_dir and classify whether it
    is safe to remove.

    A worktree is safe to remove ONLY if all of:
      - it is not associated with a run_id in `active_run_ids` (still
        running / waiting / paused -- callers should pass every non-
        terminal run's id here);
      - `git status --porcelain` inside it reports no uncommitted changes;
      - if it's still registered with git, `git worktree remove` is used
        (not a raw directory delete) so git's own bookkeeping stays
        consistent.
    Anything else is reported, never silently deleted.
    """
    statuses: list[WorktreeStatus] = []
    if not worktrees_dir.is_dir():
        return statuses

    registered = _registered_git_worktrees(project_root)
    for entry in sorted(worktrees_dir.iterdir()):
        if not entry.is_dir():
            continue
        run_id = entry.name
        is_registered = entry.resolve() in registered
        if run_id in active_run_ids:
            statuses.append(
                WorktreeStatus(
                    run_id=run_id, path=entry, exists=True,
                    is_registered_git_worktree=is_registered,
                    has_uncommitted_changes=False,
                    associated_run_status="active",
                    safe_to_remove=False,
                    reason="run is still active (running/waiting/paused) -- never remove a live run's worktree",
                )
            )
            continue

        dirty, summary = _has_uncommitted_changes(entry)
        statuses.append(
            WorktreeStatus(
                run_id=run_id, path=entry, exists=True,
                is_registered_git_worktree=is_registered,
                has_uncommitted_changes=dirty,
                dirty_summary=summary,
                associated_run_status="terminal_or_unknown",
                safe_to_remove=not dirty,
                reason=(
                    "uncommitted changes present -- would delete real work" if dirty
                    else "no active run, no uncommitted changes"
                ),
            )
        )
    return statuses


def safe_clean_worktrees(
    project_root: Path, worktrees_dir: Path, *, active_run_ids: set[str]
) -> tuple[list[WorktreeStatus], list[WorktreeStatus]]:
    """Remove only worktrees classified safe_to_remove. Returns
    (removed, kept) so the caller can report exactly what happened and
    what remains for manual review."""
    statuses = audit_worktrees(project_root, worktrees_dir, active_run_ids=active_run_ids)
    removed: list[WorktreeStatus] = []
    kept: list[WorktreeStatus] = []
    for status in statuses:
        if status.safe_to_remove:
            if status.is_registered_git_worktree:
                remove_worktree(project_root, status.path)
            elif status.path.exists():
                shutil.rmtree(status.path, ignore_errors=True)
            removed.append(status)
        else:
            kept.append(status)
    return removed, kept
