# Phase A — Job execution bridge (complete)

## What this phase changed

Before: the task graph could be planned, persisted, and queried, but no
job ever reached an agent. `loop jobs ready` told you what *could* run;
nothing pressed go.

After: a job compiles into a bounded prompt from its agent role and the
client brief, executes through the existing tested LoopEngine (git
worktree isolation, host dispatch, evidence collection, deterministic
verification, repair loop), and records a truthful outcome that unblocks
its dependents.

## Files added
- `src/uloop/orchestration/job_prompt.py` — job + AGENT.md role + brief → bounded goal + acceptance criteria
- `src/uloop/orchestration/dispatcher.py` — execute, record outcome, reconcile, advance the graph
- `tests/test_job_dispatch.py` — 9 tests

## Files modified
- `src/uloop/orchestration/store.py` — added `save_job()` (full record persistence, incl. evidence + run link)
- `src/uloop/orchestration/models.py` — real dependency-cycle detection (DFS)
- `src/uloop/orchestration/__init__.py` — exports
- `src/uloop/cli.py` — `loop jobs run`, `loop jobs sync`, `loop orchestrate --execute`
- `tests/test_orchestration.py` — 3 cycle-detection tests

## New commands
```
loop orchestrate --goal "..." --business-name "..." ... --execute --max-jobs 1
loop jobs run <graph-id> [--host codex|gemini|prompt_file] [--max-jobs N]
loop jobs sync <graph-id>
```

## Verified end to end (run, not assumed)
- Incomplete brief → 6 discovery questions, no jobs built
- Complete brief → 12-job dependency graph persisted
- `run_graph` dispatches the dependency-free job (requirements_analyst) first
- A real run is created with a real worktree; job links to it via `parent_run_id`
- prompt-file hand-off correctly reports `waiting_for_host`, never `completed`
- After the run genuinely completes, `reconcile_job` flips the job to `completed`
- The dependent job (research_agent) then becomes ready and dispatches
- Unknown agent role → job FAILED with the reason preserved
- A non-completing job halts the loop; dependents do not run against incomplete work

## Results
- **157 passed**, 0 failed (was 148)
- Coverage **74.70%** (gate: 70%)
- `ruff check src tests`: clean
- `python -m build`: succeeds

## Honest limits of Phase A
- **Sequential only.** One job at a time. Parallel execution needs
  worktree-per-job plus merge-conflict handling — not built.
- **No merge-back.** A completed job's work stays in its run worktree;
  nothing merges it to your branch.
- **No job-level repair loop.** The repair loop runs *inside* a single
  run. A job that fails verification is marked FAILED; retry is manual
  (`loop jobs retry`).
- **Agent roles are prompts, not tools.** research/SEO/AEO/security
  agents have no search, Lighthouse, crawler, or scanner behind them yet.
- **Codex/Gemini native execution unverified here** — no credentials in
  the build environment. The dispatcher is host-agnostic and passes
  `--host` straight through to the already-tested adapters, but a real
  Codex/Gemini job run has not been executed.
