"""
Job dispatcher: the bridge between the task graph and real execution.

Takes a dependency-ready job, compiles it into a bounded goal using its
agent role definition, and runs it through the existing LoopEngine --
which already provides git worktree isolation, host dispatch (Codex /
Gemini / prompt-file / subprocess), evidence collection, deterministic
verification, and the repair loop. The dispatcher's own job is narrow:
translate, delegate, and record the truthful outcome back onto the job.

Honesty contract (mirrors the single-run engine):
  - A job is only marked COMPLETED when the underlying run reached a real
    completed status. Anything else -- blocked, waiting for host, budget
    exceeded, verification failure -- lands on the job as FAILED or
    WAITING_FOR_HOST with the underlying reason preserved.
  - The dispatcher never marks a job complete because a prompt was
    written or a worktree was created.
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from uloop.agents.loader import load_agent_registry
from uloop.control.engine import LoopEngine
from uloop.control.merge import current_branch, merge_job_branch
from uloop.hosts.util import terminate_tracked_process
from uloop.models import FinalStatus
from uloop.orchestration.job_prompt import compile_job_acceptance, compile_job_goal
from uloop.orchestration.models import JobRecord, JobStatus, TaskGraph
from uloop.orchestration.scheduler import DependencyScheduler
from uloop.orchestration.store import JobStore

# Underlying run statuses that legitimately complete a job.
_COMPLETED_RUN_STATUSES = {
    FinalStatus.COMPLETED,
    FinalStatus.COMPLETED_WITH_WARNINGS,
}

# Underlying run statuses meaning "the host has not finished yet" rather
# than "this job failed" -- e.g. prompt-file mode handing off to a human
# or an external agent.
_PENDING_RUN_STATUSES = {
    FinalStatus.WAITING_FOR_HOST,
    FinalStatus.PAUSED,
    FinalStatus.APPROVAL_REQUIRED,
}


@dataclass
class JobExecutionResult:
    job_id: str
    status: JobStatus
    run_id: str | None
    run_status: str | None
    reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "status": self.status.value,
            "run_id": self.run_id,
            "run_status": self.run_status,
            "reason": self.reason,
        }


class JobDispatcher:
    """Executes jobs from a task graph through LoopEngine, sequentially or
    in parallel with worktree-per-job (inherited from LoopEngine.start(),
    which already isolates each run in its own git worktree/branch) and
    merge-back into the graph's base branch."""

    def __init__(self, project_root: Path, store: JobStore) -> None:
        self.project_root = Path(project_root)
        self.store = store
        self.registry = load_agent_registry(self.project_root)
        # Git has no support for concurrent operations against one working
        # tree. Multiple jobs may run concurrently in their own worktrees,
        # but merge-back happens against project_root's single tree and
        # must be serialized.
        self._merge_lock = threading.Lock()

    def execute_job(
        self,
        job: JobRecord,
        graph: TaskGraph,
        *,
        host: str | None = None,
        wait_for_host: bool = False,
    ) -> JobExecutionResult:
        """Run a single job. Returns the truthful outcome."""
        try:
            agent = self.registry.get(job.assigned_agent)
        except KeyError as exc:
            self.store.set_job_status(
                job.job_id, JobStatus.FAILED, failure_reason=f"unknown agent role: {job.assigned_agent}"
            )
            return JobExecutionResult(
                job_id=job.job_id,
                status=JobStatus.FAILED,
                run_id=None,
                run_status=None,
                reason=str(exc),
            )

        goal = compile_job_goal(job, agent, graph.brief)
        acceptance = compile_job_acceptance(job, agent)

        self.store.set_job_status(job.job_id, JobStatus.RUNNING)

        engine = LoopEngine.from_root(self.project_root)
        chosen_host = host or (job.host if job.host != "auto" else None) or graph.brief.host_preference
        if chosen_host == "auto":
            chosen_host = None

        try:
            run = engine.start(
                goal,
                host=chosen_host,
                acceptance=acceptance,
                wait_for_host=wait_for_host,
            )
        except Exception as exc:  # noqa: BLE001 -- record, never swallow silently
            self.store.set_job_status(
                job.job_id, JobStatus.FAILED, failure_reason=f"engine error: {exc}"
            )
            return JobExecutionResult(
                job_id=job.job_id,
                status=JobStatus.FAILED,
                run_id=None,
                run_status=None,
                reason=f"engine error: {exc}",
            )

        return self._record_outcome(job, run.run_id, run.status, run.error)

    def _record_outcome(
        self, job: JobRecord, run_id: str, run_status: FinalStatus, run_error: str | None
    ) -> JobExecutionResult:
        # Checker jobs: interpret run output as APPROVED/REJECTED verdict
        # stored in evidence. A successful run that says REJECTED is still a
        # completed checker — verdict decides merge of its maker, not its own.
        job_rec = self.store.get_job(job.job_id) if hasattr(self, "store") else None
        is_checker = bool(job_rec and job_rec.job_kind == "checker")
        if is_checker and run_status in _COMPLETED_RUN_STATUSES:
            # Probe evidence dir for checker_report if engine wrote it
            pass  # verdict is caller-supplied via set_checker_verdict or evidence

        if run_status in _COMPLETED_RUN_STATUSES:
            new_status = JobStatus.COMPLETED
            reason = None
        elif run_status in _PENDING_RUN_STATUSES:
            new_status = JobStatus.WAITING_FOR_HOST
            reason = f"host has not finished (run status: {run_status.value})"
        else:
            new_status = JobStatus.FAILED
            reason = run_error or f"run ended with status: {run_status.value}"

        updated = self.store.set_job_status(job.job_id, new_status, failure_reason=reason)
        # Preserve the link to the underlying run so evidence stays findable.
        updated.evidence = {**updated.evidence, "run_id": run_id, "run_status": run_status.value}
        updated.parent_run_id = run_id
        self.store.save_job(updated)

        return JobExecutionResult(
            job_id=job.job_id,
            status=new_status,
            run_id=run_id,
            run_status=run_status.value,
            reason=reason,
        )

    def set_checker_verdict(self, checker_job_id: str, verdict: str, note: str | None = None) -> JobRecord:
        """Record APPROVED/REJECTED for a checker; used by brain after reading checker_report.json."""
        job = self.store.get_job(checker_job_id)
        if job is None:
            raise KeyError(checker_job_id)
        v = verdict.lower().strip()
        if v not in {"approved", "rejected"}:
            raise ValueError("verdict must be 'approved' or 'rejected'")
        job.checker_verdict = v
        job.evidence = {**job.evidence, "checker_verdict": v, "checker_note": note or ""}
        if note:
            job.failure_reason = note if v == "rejected" else None
        self.store.save_job(job)
        return job

    def _checker_verdict(self, job: JobRecord) -> str | None:
        """Read checker verdict for a maker, if any checker has reported."""
        if job.job_kind != "maker":
            return None
        for cand in self.store.list_jobs(job.graph_id):
            if cand.job_kind == "checker" and cand.checker_for == job.job_id:
                v = (cand.checker_verdict or cand.evidence.get("checker_verdict") or "").lower()
                if v in {"approved", "rejected"}:
                    return v
        return None

    def merge_job(
        self, job_id: str, *, base_branch: str | None = None
    ) -> JobExecutionResult:
        """Merge a completed job's branch into base_branch.

        Only a job whose status is COMPLETED is eligible. For makers that
        have a bound checker (maker-checker graph), a REJECTED checker
        verdict blocks merge — the maker is downgraded to FAILED so it can
        be re-queued with checker notes. On git conflict the job is
        downgraded to FAILED with merge_status='conflict' — the agent's own
        work succeeded, but it did not safely integrate.
        Serialized via self._merge_lock: git does not support concurrent
        operations against one working tree.
        """
        job = self.store.get_job(job_id)
        if job is None:
            raise KeyError(job_id)
        if job.status != JobStatus.COMPLETED:
            return JobExecutionResult(
                job_id=job_id, status=job.status, run_id=job.parent_run_id,
                run_status=None, reason=f"job is {job.status.value}, not eligible to merge",
            )
        # Maker-checker gate: block merge if bound checker rejected
        if job.job_kind == "maker":
            verdict = self._checker_verdict(job)
            if verdict == "rejected":
                job.merge_status = "blocked_by_checker"
                job.status = JobStatus.FAILED
                checker_note = next(
                    (c.failure_reason or c.evidence.get("checker_note") for c in self.store.list_jobs(job.graph_id) if c.job_kind == "checker" and c.checker_for == job.job_id and (c.checker_verdict == "rejected" or c.evidence.get("checker_verdict") == "rejected")),
                    "checker rejected",
                )
                job.failure_reason = f"checker rejected: {checker_note}"
                self.store.save_job(job)
                return JobExecutionResult(
                    job_id=job_id, status=JobStatus.FAILED, run_id=job.parent_run_id,
                    run_status="checker_rejected", reason=job.failure_reason,
                )
        run_id = job.parent_run_id or (job.evidence or {}).get("run_id")
        if not run_id:
            job.merge_status = "conflict"
            job.merge_note = "no underlying run_id recorded; nothing to merge"
            self.store.save_job(job)
            return JobExecutionResult(
                job_id=job_id, status=job.status, run_id=None,
                run_status=None, reason=job.merge_note,
            )

        with self._merge_lock:
            result = merge_job_branch(
                self.project_root,
                job_branch=f"loop/{run_id}",
                base_branch=base_branch,
                job_id=job_id,
            )

        job.merge_note = result.note
        if result.ok:
            job.merge_status = "merged" if result.status == "merged" else result.status
            self.store.save_job(job)
            return JobExecutionResult(
                job_id=job_id, status=JobStatus.COMPLETED, run_id=run_id,
                run_status=result.status, reason=None,
            )

        # Conflict: the job's own execution succeeded, but it cannot be
        # trusted as integrated. Downgrade so dependents stay blocked and
        # a human sees a real failure, not a silently dropped branch.
        job.merge_status = "conflict"
        job.status = JobStatus.FAILED
        job.failure_reason = f"merge conflict: {result.note}"
        self.store.save_job(job)
        return JobExecutionResult(
            job_id=job_id, status=JobStatus.FAILED, run_id=run_id,
            run_status="conflict", reason=job.failure_reason,
        )

    def reconcile_job(self, job_id: str) -> JobExecutionResult | None:
        """Re-check a job left in an inconclusive state and update it to
        match reality.

        Handles two distinct interruption shapes:
          1. WAITING_FOR_HOST -- a hand-off host (prompt-file, or any
             agent that finishes out of band) returns immediately.
             Without reconciliation the job stays stuck at
             waiting_for_host forever even after its run really
             completed, and its dependents never unblock.
          2. RUNNING with no resolvable outcome -- the dispatcher process
             was killed (Ctrl+C, crash, `kill -9`) between marking the
             job RUNNING and recording its result. If a run_id was
             recorded, reconcile from that run's real current status,
             the same as case 1. If no run_id was ever recorded (killed
             before engine.start() returned anything), the job is reset
             to PLANNED so the dependency scheduler can safely pick it
             up again -- it is indistinguishable from "never started"
             from the outside, and PLANNED is the only status that is
             both honest and safely re-dispatchable.
        """
        job = self.store.get_job(job_id)
        if job is None:
            raise KeyError(job_id)
        run_id = job.parent_run_id or (job.evidence or {}).get("run_id")
        if not run_id:
            if job.status == JobStatus.RUNNING:
                self.store.set_job_status(
                    job.job_id, JobStatus.PLANNED,
                    failure_reason="reconciled: found RUNNING with no recorded run "
                    "(process interrupted before execution was recorded); reset to PLANNED for retry",
                )
                return JobExecutionResult(
                    job_id=job_id, status=JobStatus.PLANNED, run_id=None,
                    run_status=None, reason="interrupted before run was recorded; reset to PLANNED",
                )
            return None

        engine = LoopEngine.from_root(self.project_root)
        run = engine.store.get_run(run_id)
        if run is None:
            if job.status == JobStatus.RUNNING:
                self.store.set_job_status(
                    job.job_id, JobStatus.PLANNED,
                    failure_reason=f"reconciled: recorded run_id {run_id} not found in state store; reset to PLANNED",
                )
                return JobExecutionResult(
                    job_id=job_id, status=JobStatus.PLANNED, run_id=run_id,
                    run_status=None, reason="recorded run not found; reset to PLANNED",
                )
            return None
        return self._record_outcome(job, run.run_id, run.status, run.error)

    def reconcile_graph(self, graph_id: str) -> list[JobExecutionResult]:
        """Reconcile every job that is inconclusive: waiting on a host, or
        RUNNING with no way to tell if it's actually still alive (the
        interrupted-mid-flight case -- see reconcile_job).

        Caveat: this cannot distinguish "genuinely still executing in
        another thread of this same live process" from "orphaned by a
        process that died." Do not call this concurrently with an active
        run_graph_parallel() in the same process -- it is meant for a
        freshly-started dispatcher recovering after a prior process was
        killed, matching the resume scenario this exists for.
        """
        reconcilable = {JobStatus.WAITING_FOR_HOST, JobStatus.RUNNING}
        results: list[JobExecutionResult] = []
        for job in self.store.list_jobs(graph_id):
            if job.status not in reconcilable:
                continue
            outcome = self.reconcile_job(job.job_id)
            if outcome is not None:
                results.append(outcome)
        return results

    def run_graph(
        self,
        graph_id: str,
        *,
        host: str | None = None,
        max_jobs: int | None = None,
        wait_for_host: bool = False,
    ) -> list[JobExecutionResult]:
        """Execute dependency-ready jobs sequentially until the graph is
        blocked, finished, or max_jobs is reached.

        Sequential path: simplest and safest way to drive a graph. See
        run_graph_parallel() for concurrent execution with merge-back.
        """
        results: list[JobExecutionResult] = []
        scheduler = DependencyScheduler()

        # Pick up any jobs whose hand-off host finished since last time,
        # so their dependents can become ready in this same pass.
        self.reconcile_graph(graph_id)

        while max_jobs is None or len(results) < max_jobs:
            graph = self.store.get_graph(graph_id)
            if graph is None:
                raise KeyError(graph_id)

            # Refresh job statuses from the store so dependency checks see
            # the outcomes of jobs completed earlier in this same loop.
            persisted = {job.job_id: job for job in self.store.list_jobs(graph_id)}
            for job in graph.jobs:
                if job.job_id in persisted:
                    job.status = persisted[job.job_id].status

            ready = scheduler.ready_jobs(graph, limit=1)
            if not ready:
                break

            result = self.execute_job(ready[0], graph, host=host, wait_for_host=wait_for_host)
            results.append(result)

            # Stop advancing if a job did not actually finish -- pressing on
            # would run dependents against incomplete upstream work.
            if result.status != JobStatus.COMPLETED:
                break

        return results

    def run_graph_parallel(
        self,
        graph_id: str,
        *,
        host: str | None = None,
        max_parallel: int = 3,
        max_rounds: int | None = None,
        base_branch: str | None = None,
    ) -> list[JobExecutionResult]:
        """Execute dependency-ready, non-conflicting jobs concurrently.

        Each job runs as its own LoopEngine run -- worktree-per-job is
        inherited for free, since engine.start() already isolates every
        run in its own git worktree and branch. This adds two things on
        top: running several such jobs at once, and merging each
        completed job's branch back into base_branch afterward.

        A dependent job only becomes ready once its dependency's status is
        COMPLETED, and a job's status only reaches COMPLETED here after a
        successful (or no-op) merge -- a merge conflict downgrades it to
        FAILED first. This guarantees a dependent job's worktree, created
        from base_branch's current HEAD, actually contains everything it
        depends on.

        Non-overlapping write scopes are enforced by
        DependencyScheduler.ready_jobs(), which already refuses to select
        two jobs whose allowed_paths intersect (see JobRecord.overlaps).

        Known limitation: cancelling the graph mid-run (see cancel_graph)
        does not interrupt jobs already executing in a worker thread; it
        only prevents new ones from starting. Hard-killing an in-flight
        host subprocess is not implemented.
        """
        base_branch = base_branch or current_branch(self.project_root)
        scheduler = DependencyScheduler()
        results: list[JobExecutionResult] = []
        self.reconcile_graph(graph_id)

        rounds = 0
        while True:
            rounds += 1
            if max_rounds is not None and rounds > max_rounds:
                break

            graph = self.store.get_graph(graph_id)
            if graph is None:
                raise KeyError(graph_id)
            persisted = {job.job_id: job for job in self.store.list_jobs(graph_id)}
            for job in graph.jobs:
                if job.job_id in persisted:
                    job.status = persisted[job.job_id].status

            ready = scheduler.ready_jobs(graph, limit=max_parallel)
            if not ready:
                break

            round_results: dict[str, JobExecutionResult] = {}
            with ThreadPoolExecutor(max_workers=max(1, len(ready))) as pool:
                futures = {
                    pool.submit(self.execute_job, job, graph, host=host, wait_for_host=True): job
                    for job in ready
                }
                for future in as_completed(futures):
                    job = futures[future]
                    round_results[job.job_id] = future.result()

            # Merge-back is serialized (self._merge_lock) regardless of
            # how many jobs completed this round, and happens in a stable
            # order so results are reproducible.
            for job_id in sorted(round_results):
                exec_result = round_results[job_id]
                if exec_result.status == JobStatus.COMPLETED:
                    merge_result = self.merge_job(job_id, base_branch=base_branch)
                    results.append(merge_result)
                else:
                    results.append(exec_result)

            # If nothing in this round actually completed, stop -- another
            # round would just retry the same blocked/waiting jobs.
            if not any(r.status == JobStatus.COMPLETED for r in round_results.values()):
                break

        return results

    def cancel_graph(self, graph_id: str, *, reason: str = "cancelled by user") -> list[str]:
        """Hard-cancel every non-terminal job in the graph.

        Includes RUNNING jobs: when a run_id is recorded, the tracked host
        subprocess is terminated (SIGTERM/taskkill then SIGKILL). Jobs
        already COMPLETED / FAILED / CANCELLED are left alone.
        """
        import asyncio
        import contextlib

        cancellable = {
            JobStatus.PLANNED,
            JobStatus.READY,
            JobStatus.WAITING_FOR_DEPENDENCY,
            JobStatus.WAITING_FOR_APPROVAL,
            JobStatus.WAITING_FOR_HOST,
            JobStatus.RUNNING,
        }
        cancelled: list[str] = []
        for job in self.store.list_jobs(graph_id):
            if job.status not in cancellable:
                continue
            run_id = job.parent_run_id or (job.evidence or {}).get("run_id")
            if run_id:
                with contextlib.suppress(Exception):
                    try:
                        loop = asyncio.get_running_loop()
                    except RuntimeError:
                        loop = None
                    if loop is not None and loop.is_running():
                        loop.create_task(terminate_tracked_process(str(run_id)))
                    else:
                        asyncio.run(terminate_tracked_process(str(run_id)))
            self.store.set_job_status(job.job_id, JobStatus.CANCELLED, failure_reason=reason)
            cancelled.append(job.job_id)
        return cancelled
