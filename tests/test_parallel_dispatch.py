"""
Tests for parallel job execution and merge-back.

Merge-back correctness against real git conflicts is proven separately in
test_merge.py. Here, `execute_job` and `merge_job_branch` are controlled
directly (the same pattern test_codex_env.py uses for host subprocess
calls) so these tests exercise the dispatcher's own orchestration logic
-- concurrent scheduling, non-overlap enforcement, conflict downgrade,
cancellation -- deterministically rather than depending on a real host
adapter completing work synchronously.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from unittest.mock import patch

from uloop.agents.loader import load_agent_registry
from uloop.control.merge import MergeResult
from uloop.orchestration import JobDispatcher, JobStatus, JobStore, LoopBrain
from uloop.orchestration.dispatcher import JobExecutionResult
from uloop.orchestration.models import JobRecord, ProjectBrief


def complete_brief() -> ProjectBrief:
    return ProjectBrief(
        goal="Build a premium construction company website",
        business_name="Apex Build",
        industry="commercial construction",
        services=["design-build", "renovation"],
        location="Bengaluru",
        target_audience="commercial property owners",
        visual_direction="premium",
        required_pages=["home", "services"],
    )


def _seed_repo(root: Path) -> None:
    (root / "README.md").write_text("# demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "seed"], cwd=root, check=True, capture_output=True)


def _planned_graph(root: Path):
    graph = LoopBrain(load_agent_registry(root)).build_graph(complete_brief())
    store = JobStore(root / ".loop" / "jobs.db")
    store.save_graph(graph)
    return graph, store


class _FakeCompleter:
    """Stand-in for a host that completes instantly, recording concurrency
    evidence and touching the store the same way a real completion would."""

    def __init__(self, store: JobStore) -> None:
        self.store = store
        self.log: list[tuple[str, str, float]] = []

    def __call__(self, job: JobRecord, graph, *, host=None, wait_for_host=True) -> JobExecutionResult:
        self.log.append((job.job_id, "start", time.time()))
        time.sleep(0.15)  # long enough that two real threads visibly overlap
        self.log.append((job.job_id, "end", time.time()))
        run_id = f"run_fake_{job.job_id}"
        self.store.set_job_status(job.job_id, JobStatus.COMPLETED)
        updated = self.store.get_job(job.job_id)
        updated.parent_run_id = run_id
        updated.evidence = {**updated.evidence, "run_id": run_id, "run_status": "completed"}
        self.store.save_job(updated)
        return JobExecutionResult(
            job_id=job.job_id, status=JobStatus.COMPLETED, run_id=run_id,
            run_status="completed", reason=None,
        )

    def overlap_detected(self, job_ids: set[str] | None = None) -> bool:
        """Check whether any two *of the given job_ids* (default: all
        logged jobs) had overlapping [start, end] intervals. Restricting
        to specific ids matters when other, unrelated jobs in the same
        graph legitimately run concurrently -- that's correct behavior,
        not a conflict, and must not be flagged as one."""
        intervals: dict[str, list[float]] = {}
        for job_id, event, ts in self.log:
            if job_ids is not None and job_id not in job_ids:
                continue
            intervals.setdefault(job_id, [None, None])
            intervals[job_id][0 if event == "start" else 1] = ts
        spans = list(intervals.values())
        for i, (s1, e1) in enumerate(spans):
            for s2, e2 in spans[i + 1:]:
                if None not in (s1, e1, s2, e2) and s1 < e2 and s2 < e1:
                    return True
        return False


def test_independent_jobs_run_concurrently(tmp_project: Path):
    """Two dependency-free, non-overlapping jobs must actually overlap in
    wall-clock time, not just be selected together and run one after
    another."""
    _seed_repo(tmp_project)
    graph, store = _planned_graph(tmp_project)
    dispatcher = JobDispatcher(tmp_project, store)
    fake = _FakeCompleter(store)

    jobs = graph.jobs
    a, b = jobs[0], jobs[1]
    a.dependencies = []
    a.allowed_paths = ["docs/a"]
    b.dependencies = []
    b.allowed_paths = ["docs/b"]
    store.save_graph(graph)

    with (
        patch.object(JobDispatcher, "execute_job", side_effect=fake),
        patch("uloop.orchestration.dispatcher.merge_job_branch") as merge_mock,
    ):
        merge_mock.return_value = MergeResult(ok=True, status="merged", note="ok")
        results = dispatcher.run_graph_parallel(graph.graph_id, max_parallel=2, max_rounds=1)

    assert len(results) == 2
    assert all(r.status == JobStatus.COMPLETED for r in results)
    assert fake.overlap_detected({a.job_id, b.job_id}), (
        "jobs never overlapped in wall-clock time -- parallel dispatch is not actually concurrent"
    )


def test_overlapping_jobs_are_not_dispatched_together(tmp_project: Path):
    """Two jobs whose write scopes intersect must never run concurrently,
    regardless of max_parallel."""
    _seed_repo(tmp_project)
    graph, store = _planned_graph(tmp_project)
    dispatcher = JobDispatcher(tmp_project, store)
    fake = _FakeCompleter(store)

    jobs = graph.jobs
    a, b = jobs[0], jobs[1]
    a.dependencies = []
    a.allowed_paths = ["docs/shared"]
    b.dependencies = []
    b.allowed_paths = ["docs/shared"]  # same scope -> must serialize
    store.save_graph(graph)

    with (
        patch.object(JobDispatcher, "execute_job", side_effect=fake),
        patch("uloop.orchestration.dispatcher.merge_job_branch") as merge_mock,
    ):
        merge_mock.return_value = MergeResult(ok=True, status="merged", note="ok")
        dispatcher.run_graph_parallel(graph.graph_id, max_parallel=5, max_rounds=2)

    assert not fake.overlap_detected({a.job_id, b.job_id}), (
        "jobs with overlapping write scopes ran concurrently"
    )


def test_merge_conflict_downgrades_job_to_failed(tmp_project: Path):
    _seed_repo(tmp_project)
    graph, store = _planned_graph(tmp_project)
    dispatcher = JobDispatcher(tmp_project, store)

    job = store.list_jobs(graph.graph_id)[0]
    job.status = JobStatus.COMPLETED
    job.parent_run_id = "run_conflict_test"
    store.save_job(job)

    with patch("uloop.orchestration.dispatcher.merge_job_branch") as merge_mock:
        merge_mock.return_value = MergeResult(
            ok=False, status="conflict", note="CONFLICT (content): Merge conflict in a.txt"
        )
        result = dispatcher.merge_job(job.job_id, base_branch="main")

    assert result.status == JobStatus.FAILED
    stored = store.get_job(job.job_id)
    assert stored.status == JobStatus.FAILED
    assert stored.merge_status == "conflict"
    assert "conflict" in (stored.failure_reason or "").lower()


def test_successful_merge_keeps_job_completed(tmp_project: Path):
    _seed_repo(tmp_project)
    graph, store = _planned_graph(tmp_project)
    dispatcher = JobDispatcher(tmp_project, store)

    job = store.list_jobs(graph.graph_id)[0]
    job.status = JobStatus.COMPLETED
    job.parent_run_id = "run_ok_test"
    store.save_job(job)

    with patch("uloop.orchestration.dispatcher.merge_job_branch") as merge_mock:
        merge_mock.return_value = MergeResult(ok=True, status="merged", note="ok")
        result = dispatcher.merge_job(job.job_id, base_branch="main")

    assert result.status == JobStatus.COMPLETED
    stored = store.get_job(job.job_id)
    assert stored.status == JobStatus.COMPLETED
    assert stored.merge_status == "merged"


def test_merge_job_refuses_non_completed_job(tmp_project: Path):
    _seed_repo(tmp_project)
    graph, store = _planned_graph(tmp_project)
    dispatcher = JobDispatcher(tmp_project, store)
    job = store.list_jobs(graph.graph_id)[0]
    assert job.status != JobStatus.COMPLETED

    with patch("uloop.orchestration.dispatcher.merge_job_branch") as merge_mock:
        result = dispatcher.merge_job(job.job_id)

    merge_mock.assert_not_called()
    assert "not eligible" in (result.reason or "")


def test_dependent_job_only_becomes_ready_after_merge(tmp_project: Path):
    """A dependent job must not be selectable until its dependency's
    status is COMPLETED -- which only happens after a successful merge,
    per merge_job(). A conflicted dependency must keep the dependent
    blocked."""
    _seed_repo(tmp_project)
    graph, store = _planned_graph(tmp_project)
    dispatcher = JobDispatcher(tmp_project, store)

    jobs = graph.jobs
    upstream = jobs[0]
    downstream = next(j for j in jobs if upstream.job_id in j.dependencies)

    upstream.status = JobStatus.COMPLETED
    upstream.parent_run_id = "run_x"
    store.save_job(upstream)

    with patch("uloop.orchestration.dispatcher.merge_job_branch") as merge_mock:
        merge_mock.return_value = MergeResult(ok=False, status="conflict", note="conflict")
        dispatcher.merge_job(upstream.job_id)

    from uloop.orchestration.scheduler import DependencyScheduler

    refreshed_upstream = store.get_job(upstream.job_id)
    for job in graph.jobs:
        if job.job_id == refreshed_upstream.job_id:
            job.status = refreshed_upstream.status
    ready = DependencyScheduler().ready_jobs(graph, limit=10)
    assert downstream.job_id not in {j.job_id for j in ready}


def test_cancel_graph_cancels_pending_and_running_jobs(tmp_project: Path):
    """Hard cancel: planned *and* running jobs are cancelled, and any
    tracked host process for a running job is asked to terminate. Soft
    'leave running alone' was the original Phase-6 limitation; hard cancel
    is the bulletproof behaviour (user said stop the graph)."""
    _seed_repo(tmp_project)
    graph, store = _planned_graph(tmp_project)
    dispatcher = JobDispatcher(tmp_project, store)

    running_job = store.list_jobs(graph.graph_id)[0]
    running_job.status = JobStatus.RUNNING
    store.save_job(running_job)

    cancelled_ids = dispatcher.cancel_graph(graph.graph_id, reason="test cancel")

    assert running_job.job_id in cancelled_ids
    assert store.get_job(running_job.job_id).status == JobStatus.CANCELLED
    assert store.get_job(running_job.job_id).failure_reason == "test cancel"
    for job in store.list_jobs(graph.graph_id):
        assert job.status == JobStatus.CANCELLED
        assert job.failure_reason == "test cancel"


def test_cancelled_jobs_never_become_ready(tmp_project: Path):
    _seed_repo(tmp_project)
    graph, store = _planned_graph(tmp_project)
    dispatcher = JobDispatcher(tmp_project, store)
    dispatcher.cancel_graph(graph.graph_id)

    from uloop.orchestration.scheduler import DependencyScheduler

    persisted = {j.job_id: j for j in store.list_jobs(graph.graph_id)}
    for job in graph.jobs:
        job.status = persisted[job.job_id].status
    assert DependencyScheduler().ready_jobs(graph, limit=10) == []
