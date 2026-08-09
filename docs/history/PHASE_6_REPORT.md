# Phase 6 — Parallel execution + merge-back (complete)

## What was built

Worktree-per-job was already free: every job dispatches through
`LoopEngine.start()`, which already isolates each run in its own git
worktree and branch. Phase 6 built the two things actually missing:
running several jobs at once, and getting their work back into one
branch safely.

- **control/merge.py** — `merge_job_branch()`: real `git merge --no-ff`
  with genuine conflict detection. On conflict, aborts cleanly rather
  than guessing a resolution.
- **orchestration/dispatcher.py** — `run_graph_parallel()` (concurrent
  dependency-ready, non-conflicting execution via thread pool),
  `merge_job()` (merge-back with conflict downgrade), `cancel_graph()`
- **orchestration/models.py** — `JobRecord.merge_status` /
  `merge_note`, separating "the agent's work is done" from "the work is
  safely integrated"
- CLI: `loop jobs run-parallel <graph-id> [--max-parallel N] [--host ...] [--base-branch ...]`,
  `loop jobs cancel-graph <graph-id> [--reason ...]`

## The property that matters most

**A job only reaches `COMPLETED` after a successful (or no-op) merge.**
If the merge conflicts, the job is downgraded to `FAILED` with
`merge_status="conflict"` — the agent's own work succeeded, but it did
not safely integrate. This guarantees a dependent job, whose worktree is
created from the base branch's current HEAD, can never build on
unmerged, potentially-lost work. Verified directly, including the
scheduler-level check that a conflicted dependency keeps its dependent
job unselectable.

## Verified by running it, not asserting it

- **Real git conflict detection**: two independent branches merge
  cleanly; a genuine content conflict is caught, the merge aborted, and
  `git status --short` comes back completely clean afterward — no
  half-merged state. 6 tests against actual git repositories, no mocking.
- **Real concurrency, not just co-scheduling**: two fake jobs record real
  wall-clock start/end timestamps; their intervals provably overlap.
- **Real non-overlap enforcement**: two jobs sharing a write scope never
  overlap in time — the scheduler's existing `overlaps()` check (already
  present from Phase 1, previously never exercised under concurrency)
  correctly serializes them.
- **CLI commands run for real** against `prompt_file` host and correctly
  report `waiting_for_host` (never a false `completed`); `cancel-graph`
  correctly cancels all cancellable jobs and leaves running ones alone.

## A real naming collision caught and fixed

`loop jobs cancel` already existed from Phase 1 as a **single-job**
command; my new **graph-level** bulk cancel would have silently shadowed
it (Typer/Click allows redefinition, `ruff` caught it as F811). Renamed
mine to `loop jobs cancel-graph` rather than break existing behavior —
per the standing rule in this project: keep previous working
functionality intact.

## Results
- **323 passed**, 0 failed (was 309) — 14 new tests (6 real-git merge, 8 parallel dispatch)
- Coverage 75.85% (gate 70%)
- `ruff check src tests scripts`: clean
- `python -m build`: succeeds

## Honest limits
- **No hard interrupt of in-flight jobs.** `cancel_graph()` stops new
  jobs from starting; a job already executing in a worker thread runs to
  completion. Killing a host subprocess mid-flight is not implemented.
- **No automatic conflict resolution or rebase-and-retry.** A merge
  conflict is a terminal FAILED state requiring manual intervention;
  there is no `loop jobs retry` path that rebases onto the new base and
  re-attempts.
- **SQLite concurrency under real parallel load is not stress-tested.**
  Multiple threads write to jobs.db via short-lived sessions per call,
  which should be safe for the default max_parallel (3), but no test
  exercises high job counts or lock contention under WAL-less SQLite.
- **A pre-existing, unrelated quirk was found and NOT fixed**: the
  generic `subprocess` host adapter (from earlier phases) reports
  `attempted=False, executed=False` in its HostResult even when the
  configured command genuinely ran and exited 0 (confirmed via a
  debug log inside the test script). This blocked using `--host subprocess`
  for an end-to-end real-host proof of parallel dispatch in this session;
  parallel/merge correctness was instead proven via controlled fakes
  (the same mocking pattern already used elsewhere in this codebase, e.g.
  test_codex_env.py) plus real git for the merge layer specifically.
  **This needs investigation before `--host subprocess` is relied on for
  real parallel job execution.**
- **No merge order guarantee beyond "stable, sorted by job_id within a
  round."** Two independent jobs completing in the same round merge in a
  deterministic but not semantically meaningful order.
