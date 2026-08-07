from __future__ import annotations

from uloop.orchestration.models import JobRecord, JobStatus, TaskGraph


class DependencyScheduler:
    """Deterministic scheduler that prevents overlapping write scopes."""

    def ready_jobs(self, graph: TaskGraph, *, running: list[JobRecord] | None = None, limit: int = 3) -> list[JobRecord]:
        by_id = {job.job_id: job for job in graph.jobs}
        active = list(running or [])
        ready: list[JobRecord] = []
        candidates = sorted(graph.jobs, key=lambda job: (-job.priority, job.created_at, job.job_id))
        for job in candidates:
            if job.status not in {JobStatus.PLANNED, JobStatus.READY, JobStatus.WAITING_FOR_DEPENDENCY}:
                continue
            if any(by_id[dependency].status != JobStatus.COMPLETED for dependency in job.dependencies):
                job.status = JobStatus.WAITING_FOR_DEPENDENCY
                continue
            if any(job.overlaps(other) for other in [*active, *ready]):
                continue
            job.status = JobStatus.READY
            ready.append(job)
            if len(ready) >= max(1, limit):
                break
        return ready
