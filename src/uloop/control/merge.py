"""
Merge-back: integrate a completed job's isolated branch into the graph's
base branch.

Each job runs as its own LoopEngine run, which already creates its own
git worktree and branch (loop/<run_id>) -- worktree-per-job is inherited
for free from the single-run engine. This module is the missing half:
getting that work back into the branch other jobs and the human build
from.

Conflict handling is conservative by design: on any merge conflict, the
merge is aborted and the job is marked merge_status="conflict" rather
than attempting an automatic resolution. Auto-resolving a conflict is
indistinguishable from silently discarding one side's work, which is
exactly the failure mode this module exists to prevent.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass
class MergeResult:
    ok: bool
    status: str  # merged | conflict | no_changes | error
    note: str


def _run(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd, cwd=str(cwd), capture_output=True, text=True, check=False, timeout=120
    )


def current_branch(project_root: Path) -> str:
    result = _run(["git", "rev-parse", "--abbrev-ref", "HEAD"], project_root)
    branch = result.stdout.strip()
    return branch if branch and branch != "HEAD" else "main"


def merge_job_branch(
    project_root: Path,
    *,
    job_branch: str,
    base_branch: str | None = None,
    job_id: str,
) -> MergeResult:
    """Merge `job_branch` into `base_branch` (defaults to the repo's
    current branch at call time) with `--no-ff` so every job leaves a
    visible commit, and abort cleanly on conflict.

    Runs on the shared project_root working tree, not inside any job's
    worktree -- callers must serialize calls to this function (the
    ParallelDispatcher does, via a merge lock) since git does not support
    concurrent operations against one working tree.
    """
    project_root = Path(project_root)
    base_branch = base_branch or current_branch(project_root)

    status_check = _run(["git", "status", "--porcelain"], project_root)
    if status_check.returncode == 0 and status_check.stdout.strip():
        uncommitted = [
            line for line in status_check.stdout.splitlines()
            if line.strip() and not line.strip().split()[-1].strip('"').startswith(".loop")
        ]
        if uncommitted:
            return MergeResult(
                ok=False,
                status="error",
                note=f"cannot merge into base branch '{base_branch}': project_root has uncommitted changes",
            )

    branch_check = _run(["git", "rev-parse", "--verify", job_branch], project_root)
    if branch_check.returncode != 0:
        return MergeResult(
            ok=False, status="error", note=f"branch '{job_branch}' does not exist"
        )

    checkout = _run(["git", "checkout", base_branch], project_root)
    if checkout.returncode != 0:
        return MergeResult(
            ok=False, status="error",
            note=f"could not check out base branch '{base_branch}': {checkout.stderr.strip()[:200]}",
        )

    diff = _run(["git", "diff", "--quiet", base_branch, job_branch], project_root)
    if diff.returncode == 0:
        return MergeResult(ok=True, status="no_changes", note="job branch has no changes to merge")

    merge = _run(
        [
            "git", "-c", "user.email=loop@local", "-c", "user.name=Universal Loop",
            "merge", "--no-ff", "-m", f"loop: merge job {job_id}", job_branch,
        ],
        project_root,
    )
    if merge.returncode == 0:
        return MergeResult(ok=True, status="merged", note=f"merged {job_branch} into {base_branch}")

    # Conflict (or another real failure): abort rather than leave the
    # working tree in a half-merged state, and never guess a resolution.
    abort = _run(["git", "merge", "--abort"], project_root)
    note = merge.stdout.strip()[:300] or merge.stderr.strip()[:300]
    if abort.returncode != 0:
        note += " (WARNING: merge --abort also failed; working tree may need manual cleanup)"
    return MergeResult(ok=False, status="conflict", note=note or "merge conflict")
