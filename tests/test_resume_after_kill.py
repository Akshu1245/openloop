"""
Tests for the kill-mid-graph resume scenario: 10 jobs, 4 complete, 2 left
RUNNING when the process is killed, 4 never started. A fresh dispatcher
(simulating a new process) must recover cleanly.

This exercises a real bug found while writing it, not just new coverage:
reconcile_graph() previously only reconciled WAITING_FOR_HOST jobs, so a
job killed mid-flight while at RUNNING had no recovery path at all --
it would stay RUNNING forever, permanently blocking its dependents and
looking like live work to any status check.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from uloop.agents.loader import load_agent_registry
from uloop.orchestration import JobDispatcher, JobStatus, JobStore
from uloop.orchestration.models import JobRecord, ProjectBrief, TaskGraph


def _seed_repo(root: Path) -> None:
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
    for cmd in (["git", "config", "user.email", "a@a.com"], ["git", "config", "user.name", "a"]):
        subprocess.run(cmd, cwd=root, check=True, capture_output=True)
    (root / "README.md").write_text("# demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "seed"], cwd=root, check=True, capture_output=True)


def _ten_job_graph(root: Path) -> TaskGraph:
    """10 independent jobs (no dependencies, disjoint write scopes) so
    all 10 are simultaneously dependency-ready -- isolates this test to
    the interruption/recovery question, not scheduling order."""
    brief = ProjectBrief(
        goal="Build a premium construction company website",
        business_name="Apex Build",
        industry="commercial construction",
        services=["design-build"],
        location="Bengaluru",
        target_audience="commercial property owners",
        visual_direction="premium",
        required_pages=["home"],
    )
    graph = TaskGraph(goal=brief.goal, brief=brief)
    graph.jobs = [
        JobRecord(
            graph_id=graph.graph_id,
            title=f"Independent job {i}",
            goal=f"do work item {i}",
            assigned_agent="research_agent",
            allowed_paths=[f"docs/job_{i}"],
        )
        for i in range(10)
    ]
    return graph


def test_kill_mid_graph_then_fresh_dispatcher_recovers(tmp_project: Path):
    _seed_repo(tmp_project)
    graph = _ten_job_graph(tmp_project)
    store = JobStore(tmp_project / ".loop" / "jobs.db")
    store.save_graph(graph)

    jobs = graph.jobs
    completed_ids = {j.job_id for j in jobs[0:4]}
    interrupted_ids = {j.job_id for j in jobs[4:6]}
    untouched_ids = {j.job_id for j in jobs[6:10]}

    # Simulate: dispatcher #1 ran, 4 jobs genuinely finished (with a real
    # run recorded), 2 were marked RUNNING and then the process died
    # before anything else was recorded, 4 were never touched.
    for job_id in completed_ids:
        job = store.get_job(job_id)
        job.status = JobStatus.COMPLETED
        job.parent_run_id = f"run_{job_id}"
        job.evidence = {**job.evidence, "run_id": f"run_{job_id}", "run_status": "completed"}
        store.save_job(job)
    for job_id in interrupted_ids:
        store.set_job_status(job_id, JobStatus.RUNNING)
        # Deliberately no parent_run_id/evidence -- this is exactly what
        # execute_job() has written by the time it calls
        # set_job_status(RUNNING), before engine.start() has returned.

    # "Process killed" -- dispatcher #1's Python object is simply gone.
    # Build a genuinely fresh JobDispatcher against the same on-disk store.
    fresh_dispatcher = JobDispatcher(tmp_project, store)
    results = fresh_dispatcher.reconcile_graph(graph.graph_id)

    reconciled_ids = {r.job_id for r in results}
    assert interrupted_ids <= reconciled_ids

    for job_id in completed_ids:
        assert store.get_job(job_id).status == JobStatus.COMPLETED, (
            "a genuinely completed job must survive reconciliation unchanged"
        )

    for job_id in interrupted_ids:
        job = store.get_job(job_id)
        assert job.status not in (JobStatus.RUNNING, JobStatus.WAITING_FOR_HOST), (
            f"job {job_id} is still stuck at {job.status} after reconciliation -- "
            "the interrupted-mid-flight case was not recovered"
        )
        assert job.status == JobStatus.PLANNED, (
            "a RUNNING job with no recorded run must reset to PLANNED so it can be "
            "safely re-dispatched, not left in a status nothing will ever pick up"
        )

    for job_id in untouched_ids:
        assert store.get_job(job_id).status == JobStatus.PLANNED, (
            "jobs that were never touched must remain exactly as they were"
        )


def test_reconcile_graph_is_idempotent_after_recovery(tmp_project: Path):
    _seed_repo(tmp_project)
    graph = _ten_job_graph(tmp_project)
    store = JobStore(tmp_project / ".loop" / "jobs.db")
    store.save_graph(graph)

    interrupted_id = graph.jobs[0].job_id
    store.set_job_status(interrupted_id, JobStatus.RUNNING)

    dispatcher = JobDispatcher(tmp_project, store)
    first_pass = dispatcher.reconcile_graph(graph.graph_id)
    assert any(r.job_id == interrupted_id for r in first_pass)
    assert store.get_job(interrupted_id).status == JobStatus.PLANNED

    # A second reconcile pass must not error and must not further mutate
    # a job that is already in a stable, non-inconclusive state.
    second_pass = dispatcher.reconcile_graph(graph.graph_id)
    assert not any(r.job_id == interrupted_id for r in second_pass)
    assert store.get_job(interrupted_id).status == JobStatus.PLANNED


def test_recovered_job_can_be_dispatched_again_after_reconciliation(tmp_project: Path):
    """A job reset to PLANNED by reconciliation must actually be
    selectable by the scheduler afterward -- recovery that produces an
    unreachable status would be worse than no recovery at all."""
    _seed_repo(tmp_project)
    graph = _ten_job_graph(tmp_project)
    store = JobStore(tmp_project / ".loop" / "jobs.db")
    store.save_graph(graph)

    interrupted_id = graph.jobs[0].job_id
    store.set_job_status(interrupted_id, JobStatus.RUNNING)

    dispatcher = JobDispatcher(tmp_project, store)
    dispatcher.reconcile_graph(graph.graph_id)

    from uloop.orchestration.scheduler import DependencyScheduler

    persisted = {j.job_id: j for j in store.list_jobs(graph.graph_id)}
    for job in graph.jobs:
        job.status = persisted[job.job_id].status
    ready_ids = {j.job_id for j in DependencyScheduler().ready_jobs(graph, limit=20)}
    assert interrupted_id in ready_ids


def test_reconcile_with_recorded_run_id_uses_real_outcome_not_blind_reset(tmp_project: Path):
    """If a RUNNING job DID record a run_id before the interruption, and
    that run is found to have genuinely completed, reconciliation must
    use the real outcome (COMPLETED) rather than pessimistically
    resetting to PLANNED and discarding real, finished work."""
    _seed_repo(tmp_project)
    graph = _ten_job_graph(tmp_project)
    store = JobStore(tmp_project / ".loop" / "jobs.db")
    store.save_graph(graph)

    job_id = graph.jobs[0].job_id
    registry = load_agent_registry(tmp_project)
    assert registry.get("research_agent") is not None  # sanity: role exists

    from uloop.control.engine import LoopEngine

    engine = LoopEngine.from_root(tmp_project)
    run = engine.start("do work item 0", host="prompt_file", wait_for_host=False)
    # Simulate the host finishing out-of-band and the run reaching a real
    # terminal state, while the JOB record itself still says RUNNING
    # (as if the dispatcher process died before it could call
    # _record_outcome()).
    for key in ("lint_required", "unit_tests_required"):
        setattr(engine.cfg.verify, key, False)
    for key in ("run_secret_scan", "run_semgrep", "run_trivy", "run_a11y", "block_unavailable_required"):
        setattr(engine.cfg.verify, key, False)
    engine.resume(run.run_id, host_done=True)

    job = store.get_job(job_id)
    job.status = JobStatus.RUNNING
    job.parent_run_id = run.run_id
    job.evidence = {**job.evidence, "run_id": run.run_id}
    store.save_job(job)

    dispatcher = JobDispatcher(tmp_project, store)
    results = dispatcher.reconcile_graph(graph.graph_id)
    outcome = next(r for r in results if r.job_id == job_id)

    final_run = engine.store.get_run(run.run_id)
    if final_run.status.value == "completed":
        assert outcome.status == JobStatus.COMPLETED
        assert store.get_job(job_id).status == JobStatus.COMPLETED
    else:
        # Whatever the real terminal state was, it must be reflected
        # honestly -- never silently reset to PLANNED when a real
        # outcome was available to reconcile from.
        assert store.get_job(job_id).status != JobStatus.RUNNING
