"""
Integration test for merge-conflict reporting through run_graph_parallel.

dispatcher.merge_job downgrades a conflicting job to FAILED with
merge_status='conflict' and a failure_reason. This proves the surfaced
message is actually actionable (names the conflicting file, signals it's
a conflict) rather than an empty string or a bare exit code -- using a
REAL git conflict (two branches editing the same line), not a mocked one,
so the assertion is about genuine git output, not a fabricated string.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import patch

from uloop.control.merge import current_branch
from uloop.orchestration import JobDispatcher, JobStatus, JobStore
from uloop.orchestration.dispatcher import JobExecutionResult
from uloop.orchestration.models import JobRecord, ProjectBrief, TaskGraph


def _seed_repo(root: Path) -> str:
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
    for cmd in (["git", "config", "user.email", "a@a.com"], ["git", "config", "user.name", "a"]):
        subprocess.run(cmd, cwd=root, check=True, capture_output=True)
    # Runtime state (.loop/ SQLite + WAL) must never be staged; otherwise
    # open JobStore connections dirty jobs.db-wal and block branch switches.
    (root / ".gitignore").write_text(".loop/\n.loop-write-lock\n", encoding="utf-8")
    (root / "README.md").write_text("original line 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "seed"], cwd=root, check=True, capture_output=True)
    return current_branch(root)


def _two_job_graph(root: Path) -> TaskGraph:
    """Two independent (no dependency between them, per the scheduler)
    jobs that will each modify the same line of the same file -- a real
    merge conflict once both are merged back, not a scope-overlap the
    scheduler would have refused to run concurrently in the first place."""
    brief = ProjectBrief(
        goal="site", business_name="Acme", industry="construction",
        services=["x"], visual_direction="premium",
    )
    graph = TaskGraph(goal="site", brief=brief)
    graph.jobs = [
        JobRecord(
            graph_id=graph.graph_id, title="Job 1", goal="edit readme",
            assigned_agent="research_agent", allowed_paths=["README.md"],
        ),
        JobRecord(
            graph_id=graph.graph_id, title="Job 2", goal="edit readme differently",
            assigned_agent="research_agent", allowed_paths=["README.md"],
        ),
    ]
    return graph


def _make_conflicting_branch(root: Path, base: str, run_id: str, content: str) -> None:
    """Simulate a completed job's isolated branch (as LoopEngine.start()
    would have created) by hand, so this test controls exactly what each
    'job' changed without needing a real host to run."""
    branch = f"loop/{run_id}"
    subprocess.run(["git", "checkout", base], cwd=root, check=True, capture_output=True)
    # create if missing, no-op if exists
    subprocess.run(["git", "branch", branch], cwd=root, check=False, capture_output=True)
    subprocess.run(["git", "checkout", branch], cwd=root, check=True, capture_output=True)
    (root / "README.md").write_text(content, encoding="utf-8")
    # Stage only the intentional conflict file — never `git add -A`, which
    # would pick up open SQLite WAL files under .loop/ on some setups.
    subprocess.run(["git", "add", "README.md"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", f"{run_id} work"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "checkout", base], cwd=root, check=True, capture_output=True)


def test_conflicting_jobs_produce_actionable_failure_reason(tmp_project: Path):
    base = _seed_repo(tmp_project)
    graph = _two_job_graph(tmp_project)
    store = JobStore(tmp_project / ".loop" / "jobs.db")
    store.save_graph(graph)

    job1, job2 = graph.jobs
    run1_id, run2_id = f"run_{job1.job_id}", f"run_{job2.job_id}"
    _make_conflicting_branch(tmp_project, base, run1_id, "job1 changed line 1\n")
    _make_conflicting_branch(tmp_project, base, run2_id, "job2 changed line 1 differently\n")

    dispatcher = JobDispatcher(tmp_project, store)

    def _fake_execute(job: JobRecord, graph_arg, *, host=None, wait_for_host=True) -> JobExecutionResult:
        run_id = run1_id if job.job_id == job1.job_id else run2_id
        store.set_job_status(job.job_id, JobStatus.COMPLETED)
        updated = store.get_job(job.job_id)
        updated.parent_run_id = run_id
        updated.evidence = {**updated.evidence, "run_id": run_id, "run_status": "completed"}
        store.save_job(updated)
        return JobExecutionResult(
            job_id=job.job_id, status=JobStatus.COMPLETED, run_id=run_id,
            run_status="completed", reason=None,
        )

    with patch.object(JobDispatcher, "execute_job", side_effect=_fake_execute):
        results = dispatcher.run_graph_parallel(
            graph.graph_id, max_parallel=1, max_rounds=2, base_branch=base
        )

    by_job = {r.job_id: r for r in results}
    outcomes = {by_job[job1.job_id].status, by_job[job2.job_id].status}
    assert JobStatus.FAILED in outcomes, (
        "two jobs editing the same line of the same file must produce a real "
        "merge conflict -- neither job failed"
    )
    assert JobStatus.COMPLETED in outcomes, "the first-merged job must succeed cleanly"

    conflicted_job_id = next(jid for jid, r in by_job.items() if r.status == JobStatus.FAILED)
    conflicted_job = store.get_job(conflicted_job_id)
    reason = conflicted_job.failure_reason or ""

    assert reason, "a conflicting merge must never leave an empty failure_reason"
    assert "README.md" in reason, "the failure reason must name the conflicting file"
    assert "conflict" in reason.lower(), "the failure reason must actually signal that this was a conflict"
    assert conflicted_job.merge_status == "conflict"

    # The successfully-merged job's work must genuinely be in the base
    # branch -- a failed merge must never make completed work disappear.
    subprocess.run(["git", "checkout", base], cwd=tmp_project, check=True, capture_output=True)
    content = (tmp_project / "README.md").read_text(encoding="utf-8")
    assert "job1 changed line 1" in content or "job2 changed line 1 differently" in content


def test_failure_reason_is_not_just_an_exit_code(tmp_project: Path):
    """Guard against a regression that satisfies the letter of 'has a
    failure_reason' with something useless like 'exit 1'."""
    base = _seed_repo(tmp_project)
    graph = _two_job_graph(tmp_project)
    store = JobStore(tmp_project / ".loop" / "jobs.db")
    store.save_graph(graph)

    job1, job2 = graph.jobs
    run1_id, run2_id = f"run_{job1.job_id}", f"run_{job2.job_id}"
    _make_conflicting_branch(tmp_project, base, run1_id, "alpha\n")
    _make_conflicting_branch(tmp_project, base, run2_id, "beta\n")

    dispatcher = JobDispatcher(tmp_project, store)
    for job_id, run_id in ((job1.job_id, run1_id), (job2.job_id, run2_id)):
        job = store.get_job(job_id)
        job.status = JobStatus.COMPLETED
        job.parent_run_id = run_id
        store.save_job(job)

    dispatcher.merge_job(job1.job_id, base_branch=base)
    result = dispatcher.merge_job(job2.job_id, base_branch=base)

    reason = store.get_job(job2.job_id).failure_reason or ""
    assert reason.strip().lower() not in {"exit 1", "failed", "error", ""}
    assert len(reason) > 20, "a genuinely actionable message is more than a terse code"
    assert result.status == JobStatus.FAILED
