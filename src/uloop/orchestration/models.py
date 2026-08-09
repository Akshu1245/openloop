from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field, model_validator


def now_utc() -> datetime:
    return datetime.now(UTC)


def job_id() -> str:
    return f"job_{uuid4().hex[:12]}"


def graph_id() -> str:
    return f"graph_{uuid4().hex[:12]}"


class JobStatus(str, Enum):
    PLANNED = "planned"
    BLOCKED = "blocked"
    READY = "ready"
    RUNNING = "running"
    WAITING_FOR_HOST = "waiting_for_host"
    WAITING_FOR_DEPENDENCY = "waiting_for_dependency"
    WAITING_FOR_APPROVAL = "waiting_for_approval"
    VERIFYING = "verifying"
    REPAIRING = "repairing"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class JobRecord(BaseModel):
    job_id: str = Field(default_factory=job_id)
    graph_id: str
    parent_run_id: str | None = None
    title: str
    goal: str
    assigned_agent: str
    host: str = "auto"
    dependencies: list[str] = Field(default_factory=list)
    allowed_paths: list[str] = Field(default_factory=list)
    prohibited_actions: list[str] = Field(default_factory=list)
    required_checks: list[str] = Field(default_factory=list)
    priority: int = Field(default=50, ge=0, le=100)
    risk: str = "low"
    # Maker-checker extension: checkers are first-class jobs that review a
    # specific maker job. `job_kind` stays backward-compatible ("maker" by
    # default) so existing graphs/tests see no change.
    job_kind: str = "maker"  # maker | checker
    checker_for: str | None = None  # maker job_id this checker reviews
    checker_verdict: str | None = None  # None | approved | rejected
    status: JobStatus = JobStatus.PLANNED
    attempt_count: int = 0
    maximum_iterations: int = Field(default=3, ge=1, le=20)
    budget: dict[str, Any] = Field(default_factory=dict)
    evidence: dict[str, Any] = Field(default_factory=dict)
    failure_reason: str | None = None
    handoff: str | None = None
    created_at: datetime = Field(default_factory=now_utc)
    started_at: datetime | None = None
    ended_at: datetime | None = None
    # Merge-back state: a job can finish its own execution successfully
    # yet still fail to integrate if its branch conflicts with work another
    # concurrently-running job already merged. These are deliberately
    # separate from `status` so "the agent's work is done" and "the work
    # is safely integrated" are never conflated.
    merge_status: str = "not_applicable"  # not_applicable | pending | merged | conflict
    merge_note: str | None = None

    def overlaps(self, other: JobRecord) -> bool:
        if not self.allowed_paths or not other.allowed_paths:
            return True
        left = {p.replace("\\", "/").rstrip("/") for p in self.allowed_paths}
        right = {p.replace("\\", "/").rstrip("/") for p in other.allowed_paths}
        return any(a == b or a.startswith(b + "/") or b.startswith(a + "/") for a in left for b in right)


class DiscoveryQuestion(BaseModel):
    key: str
    question: str
    required: bool = True
    reason: str


class ProjectBrief(BaseModel):
    goal: str
    project_type: str = "website"
    business_name: str | None = None
    industry: str | None = None
    services: list[str] = Field(default_factory=list)
    location: str | None = None
    reference_urls: list[str] = Field(default_factory=list)
    visual_direction: str | None = None
    target_audience: str | None = None
    required_pages: list[str] = Field(default_factory=list)
    features: list[str] = Field(default_factory=list)
    tech_constraints: list[str] = Field(default_factory=list)
    deadline: str | None = None
    host_preference: str = "auto"
    answers: dict[str, Any] = Field(default_factory=dict)


class TaskGraph(BaseModel):
    graph_id: str = Field(default_factory=graph_id)
    goal: str
    brief: ProjectBrief
    questions: list[DiscoveryQuestion] = Field(default_factory=list)
    jobs: list[JobRecord] = Field(default_factory=list)
    status: str = "draft"
    created_at: datetime = Field(default_factory=now_utc)
    updated_at: datetime = Field(default_factory=now_utc)

    @model_validator(mode="after")
    def validate_dependencies(self) -> TaskGraph:
        ids = {job.job_id for job in self.jobs}
        by_id = {job.job_id: job for job in self.jobs}
        for job in self.jobs:
            missing = set(job.dependencies) - ids
            if missing:
                raise ValueError(f"job {job.job_id} has unknown dependencies: {sorted(missing)}")
            if job.job_id in job.dependencies:
                raise ValueError(f"job {job.job_id} depends on itself")
            if job.job_kind == "checker" and job.checker_for and job.checker_for not in ids:
                raise ValueError(f"checker {job.job_id} references unknown maker {job.checker_for}")
        # Cycle detection (DFS with a recursion-stack set). The hardcoded
        # website-delivery graph built by LoopBrain is acyclic by
        # construction, so this is dormant today — but nothing upstream
        # guarantees that stays true once a graph can be built dynamically
        # (a future LLM planner, or an imported graph), and a real cycle
        # here would otherwise deadlock the scheduler silently: every job
        # in the cycle sits at WAITING_FOR_DEPENDENCY forever with no error.
        visiting: set[str] = set()
        visited: set[str] = set()

        def _visit(job_id: str, path: list[str]) -> None:
            if job_id in visited:
                return
            if job_id in visiting:
                cycle = " -> ".join([*path, job_id])
                raise ValueError(f"dependency cycle detected: {cycle}")
            visiting.add(job_id)
            for dep in by_id[job_id].dependencies:
                _visit(dep, [*path, job_id])
            visiting.discard(job_id)
            visited.add(job_id)

        for job in self.jobs:
            _visit(job.job_id, [])
        return self
