from pathlib import Path

import pytest
from pydantic import ValidationError

from uloop.agents import load_agent_registry
from uloop.orchestration import JobStatus, JobStore, LoopBrain
from uloop.orchestration.models import JobRecord, ProjectBrief, TaskGraph
from uloop.orchestration.scheduler import DependencyScheduler


def complete_brief() -> ProjectBrief:
    return ProjectBrief(
        goal="Build a premium construction company website",
        business_name="Apex Build",
        industry="commercial construction",
        services=["design-build", "renovation"],
        location="Bengaluru",
        visual_direction="premium industrial",
        target_audience="property owners and developers",
        required_pages=["Home", "Services", "Projects", "About", "Contact"],
    )


def test_agent_definitions_are_editable_and_load(tmp_path: Path) -> None:
    registry = load_agent_registry(tmp_path)
    assert len(registry.list()) >= 12
    agent = registry.get("frontend-engineer")
    assert agent.name == "frontend_engineer"
    assert agent.source_path is not None
    assert agent.source_path.is_relative_to(tmp_path / ".loop" / "agents")


def test_brain_asks_missing_discovery_questions(tmp_path: Path) -> None:
    graph = LoopBrain(load_agent_registry(tmp_path)).build_graph(ProjectBrief(goal="Build a website"))
    assert graph.status == "awaiting_answers"
    keys = {question.key for question in graph.questions}
    assert {"business_name", "industry", "services", "visual_direction"}.issubset(keys)
    assert graph.jobs == []


def test_brain_builds_provider_neutral_job_graph(tmp_path: Path) -> None:
    graph = LoopBrain(load_agent_registry(tmp_path)).build_graph(complete_brief())
    assert graph.status == "planned"
    assert len(graph.jobs) >= 10
    roles = {job.assigned_agent for job in graph.jobs}
    assert {"requirements_analyst", "frontend_engineer", "seo_agent", "aeo_agent", "security_agent", "reviewer_agent"}.issubset(roles)
    review = next(job for job in graph.jobs if job.assigned_agent == "reviewer_agent")
    assert len(review.dependencies) >= 2


def test_job_store_round_trip(tmp_path: Path) -> None:
    registry = load_agent_registry(tmp_path)
    graph = LoopBrain(registry).build_graph(complete_brief())
    store = JobStore(tmp_path / ".loop" / "jobs.db")
    store.save_graph(graph)
    loaded = store.get_graph(graph.graph_id)
    assert loaded is not None
    assert len(loaded.jobs) == len(graph.jobs)
    assert len(store.list_jobs(graph.graph_id)) == len(graph.jobs)


def test_scheduler_respects_dependencies_and_scope_overlap() -> None:
    graph = TaskGraph(goal="x", brief=complete_brief())
    first = JobRecord(graph_id=graph.graph_id, title="first", goal="x", assigned_agent="a", allowed_paths=["src/frontend"], priority=100)
    second = JobRecord(graph_id=graph.graph_id, title="second", goal="x", assigned_agent="b", allowed_paths=["docs"], dependencies=[first.job_id], priority=90)
    overlap = JobRecord(graph_id=graph.graph_id, title="overlap", goal="x", assigned_agent="c", allowed_paths=["src"], priority=80)
    independent = JobRecord(graph_id=graph.graph_id, title="independent", goal="x", assigned_agent="d", allowed_paths=["tests"], priority=70)
    graph.jobs = [first, second, overlap, independent]
    ready = DependencyScheduler().ready_jobs(graph, limit=3)
    assert [job.job_id for job in ready] == [first.job_id, independent.job_id]
    assert second.status == JobStatus.WAITING_FOR_DEPENDENCY


def test_scheduler_unlocks_completed_dependency() -> None:
    graph = TaskGraph(goal="x", brief=complete_brief())
    first = JobRecord(graph_id=graph.graph_id, title="first", goal="x", assigned_agent="a", allowed_paths=["src"])
    second = JobRecord(graph_id=graph.graph_id, title="second", goal="x", assigned_agent="b", allowed_paths=["tests"], dependencies=[first.job_id])
    first.status = JobStatus.COMPLETED
    graph.jobs = [first, second]
    ready = DependencyScheduler().ready_jobs(graph)
    assert [job.job_id for job in ready] == [second.job_id]


def test_dependency_cycle_rejected() -> None:
    """
    Regression test: TaskGraph previously only checked for unknown and
    direct self-dependencies. A genuine cycle (A depends on B, B depends
    on A) passed validation and would silently deadlock
    DependencyScheduler.ready_jobs() -- both jobs sit at
    WAITING_FOR_DEPENDENCY forever with no error raised anywhere.
    """
    graph_id = "g_cycle"
    a = JobRecord(graph_id=graph_id, title="a", goal="x", assigned_agent="a")
    b = JobRecord(graph_id=graph_id, title="b", goal="x", assigned_agent="b", dependencies=[a.job_id])
    a.dependencies = [b.job_id]
    with pytest.raises(ValidationError, match="cycle"):
        TaskGraph(goal="x", brief=complete_brief(), jobs=[a, b])


def test_longer_dependency_cycle_rejected() -> None:
    graph_id = "g_cycle3"
    a = JobRecord(graph_id=graph_id, title="a", goal="x", assigned_agent="a")
    b = JobRecord(graph_id=graph_id, title="b", goal="x", assigned_agent="b", dependencies=[a.job_id])
    c = JobRecord(graph_id=graph_id, title="c", goal="x", assigned_agent="c", dependencies=[b.job_id])
    a.dependencies = [c.job_id]
    with pytest.raises(ValidationError, match="cycle"):
        TaskGraph(goal="x", brief=complete_brief(), jobs=[a, b, c])


def test_real_brain_graph_has_no_cycles(tmp_path: Path) -> None:
    """The hardcoded website-delivery graph must remain acyclic as it
    evolves -- this fails loudly if a future edit to brain.py introduces
    a dependency cycle, instead of surfacing only as a runtime deadlock."""
    registry = load_agent_registry(tmp_path)
    graph = LoopBrain(registry).build_graph(complete_brief())
    assert len(graph.jobs) > 0
