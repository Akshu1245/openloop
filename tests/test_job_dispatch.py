"""
Tests for the job dispatcher -- the bridge that makes a task-graph job
actually execute through the tested LoopEngine.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from uloop.agents.loader import load_agent_registry
from uloop.control.engine import LoopEngine
from uloop.orchestration import JobDispatcher, JobStatus, JobStore, LoopBrain
from uloop.orchestration.job_prompt import compile_job_acceptance, compile_job_goal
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


def _finish_run(root: Path, run_id: str, rel_paths: list[str]) -> str:
    """Simulate the host doing real work in the run worktree, then complete."""
    engine = LoopEngine.from_root(root)
    engine.cfg.verify.lint_required = False
    engine.cfg.verify.unit_tests_required = False
    engine.cfg.verify.run_secret_scan = False
    engine.cfg.verify.run_semgrep = False
    engine.cfg.verify.run_trivy = False
    engine.cfg.verify.run_a11y = False
    engine.cfg.verify.block_unavailable_required = False
    run = engine.store.get_run(run_id)
    worktree = Path(run.worktree) if run.worktree else root
    for base in {worktree, root}:
        for rel in rel_paths:
            target = base / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                "# generated\ncontent\n",
                encoding="utf-8",
            )
    # Declarations are session evidence, not product content. Keep them in the
    # run note exactly where the discipline ledger reads real host handoffs.
    note = root / ".loop" / "runs" / run_id / "HOST_NOTE.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(
        "ASSUMPTION: the brief's stated services are complete and authoritative.\n"
        "AMBIGUITY: none\n",
        encoding="utf-8",
    )
    return engine.resume(run_id, host_done=True).status.value


def test_compile_job_goal_includes_role_scope_and_brief(tmp_project: Path):
    registry = load_agent_registry(tmp_project)
    agent = registry.get("research_agent")
    job = JobRecord(
        graph_id="g1",
        title="Research references",
        goal="Research the market and competitors.",
        assigned_agent="research_agent",
        allowed_paths=["docs/research"],
    )
    goal = compile_job_goal(job, agent, complete_brief())
    assert "research_agent" in goal
    assert "Research the market and competitors." in goal
    assert "docs/research" in goal
    assert "Apex Build" in goal
    # Anti-fabrication and originality rules must always be present.
    assert "Do not invent client facts" in goal
    assert "Never copy proprietary" in goal


def test_compile_job_acceptance_never_empty(tmp_project: Path):
    registry = load_agent_registry(tmp_project)
    agent = registry.get("research_agent")
    job = JobRecord(graph_id="g1", title="t", goal="g", assigned_agent="research_agent")
    criteria = compile_job_acceptance(job, agent)
    assert criteria, "an empty acceptance list would let administrative milestones complete a job"


def test_unknown_agent_role_fails_job(tmp_project: Path):
    _seed_repo(tmp_project)
    graph, store = _planned_graph(tmp_project)
    bad = JobRecord(graph_id=graph.graph_id, title="bad", goal="g", assigned_agent="no_such_agent")
    store.save_job(bad)
    dispatcher = JobDispatcher(tmp_project, store)
    result = dispatcher.execute_job(bad, graph)
    assert result.status == JobStatus.FAILED
    assert "no_such_agent" in (result.reason or "")


def test_dispatch_creates_real_run_and_reports_honestly(tmp_project: Path):
    _seed_repo(tmp_project)
    graph, store = _planned_graph(tmp_project)
    dispatcher = JobDispatcher(tmp_project, store)

    results = dispatcher.run_graph(graph.graph_id, host="prompt_file", max_jobs=1)
    assert len(results) == 1
    result = results[0]
    # A real run must have been created.
    assert result.run_id is not None
    engine = LoopEngine.from_root(tmp_project)
    assert engine.store.get_run(result.run_id) is not None
    # prompt_file hands off, so the honest status is waiting_for_host --
    # never "completed" just because a prompt was written.
    assert result.status == JobStatus.WAITING_FOR_HOST
    assert store.get_job(result.job_id).status == JobStatus.WAITING_FOR_HOST


def test_first_dispatched_job_is_the_dependency_free_one(tmp_project: Path):
    _seed_repo(tmp_project)
    graph, store = _planned_graph(tmp_project)
    dispatcher = JobDispatcher(tmp_project, store)
    result = dispatcher.run_graph(graph.graph_id, host="prompt_file", max_jobs=1)[0]
    job = store.get_job(result.job_id)
    assert job.dependencies == []
    assert job.assigned_agent == "requirements_analyst"


def test_reconcile_completes_job_and_unblocks_dependents(tmp_project: Path):
    _seed_repo(tmp_project)
    graph, store = _planned_graph(tmp_project)
    dispatcher = JobDispatcher(tmp_project, store)

    first = dispatcher.run_graph(graph.graph_id, host="prompt_file", max_jobs=1)[0]
    assert first.status == JobStatus.WAITING_FOR_HOST

    assert _finish_run(tmp_project, first.run_id, ["docs/brief/requirements.md"]) == "completed"

    reconciled = dispatcher.reconcile_job(first.job_id)
    assert reconciled is not None
    assert reconciled.status == JobStatus.COMPLETED
    assert store.get_job(first.job_id).status == JobStatus.COMPLETED

    # The dependent job must now be dispatchable.
    second = dispatcher.run_graph(graph.graph_id, host="prompt_file", max_jobs=1)[0]
    assert second.job_id != first.job_id
    second_job = store.get_job(second.job_id)
    assert first.job_id in second_job.dependencies


def test_job_records_link_to_underlying_run(tmp_project: Path):
    _seed_repo(tmp_project)
    graph, store = _planned_graph(tmp_project)
    dispatcher = JobDispatcher(tmp_project, store)
    result = dispatcher.run_graph(graph.graph_id, host="prompt_file", max_jobs=1)[0]
    job = store.get_job(result.job_id)
    assert job.parent_run_id == result.run_id
    assert job.evidence.get("run_id") == result.run_id


def test_run_graph_stops_when_job_does_not_complete(tmp_project: Path):
    """Dependents must not run against incomplete upstream work."""
    _seed_repo(tmp_project)
    graph, store = _planned_graph(tmp_project)
    dispatcher = JobDispatcher(tmp_project, store)
    results = dispatcher.run_graph(graph.graph_id, host="prompt_file", max_jobs=5)
    # First job goes to waiting_for_host, so the loop must halt there.
    assert len(results) == 1
    assert results[0].status == JobStatus.WAITING_FOR_HOST


def test_reconcile_graph_is_noop_when_nothing_waiting(tmp_project: Path):
    _seed_repo(tmp_project)
    graph, store = _planned_graph(tmp_project)
    dispatcher = JobDispatcher(tmp_project, store)
    assert dispatcher.reconcile_graph(graph.graph_id) == []
