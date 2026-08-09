# Things to be fixed

Note: this file did not exist in this session's checkout prior to this
pass — the audit prompt referenced `/workspace/repo/THINGS_TO_BE_FIXED.md`,
which was never actually uploaded or present here. This file is created
fresh, containing only the resolution log for the five fixes below, each
independently verified against real reproductions in this sandbox.

## Resolution log

- **Fix 1 (worktree suffix-misclassification, HIGH, real data-loss bug)**
  — `src/uloop/control/worktree.py`, `_has_uncommitted_changes()`.
  Reproduced first: a real user file `service.loop-write-lock` was
  silently deleted by `safe_clean_worktrees()` before the fix. Replaced
  the `str.endswith(".loop-write-lock")` filter with basename equality
  against a new `_OPEN_LOOP_LOCK_NAME` constant, correctly handling
  quoted/renamed `git status --porcelain` lines. Covered by
  `tests/test_worktree_safety.py::test_user_file_ending_in_loop_write_lock_suffix_still_counts_as_dirty`,
  `::test_modified_user_file_ending_in_lock_suffix_still_counts_as_dirty`,
  `::test_real_lock_file_still_excluded_from_dirty` (regression guard on
  the original, correct exclusion).

- **Fix 2 (verifier output redaction, MEDIUM)** —
  `src/uloop/verify/runners.py` (`_run()`) and `src/uloop/control/engine.py`
  (verification serialization). Reproduced first: `_run()` returned a
  planted secret (`api_key=sk-...`) verbatim. Fixed by applying
  `redact_text()` inside `_run()` (covers every caller: pytest.txt,
  npm_test.txt, ruff.txt, and others) plus a defense-in-depth
  `redact_json()` wrap around the assembled verification payload before
  it is written to `verification.json` / `run.metadata["verification"]`.
  Covered by `tests/test_verifier_redaction.py` (5 tests), including a
  full end-to-end run through the real `LoopEngine` proving a secret
  embedded in a failing test's assertion message never reaches
  `pytest.txt`.

- **Fix 3 (`loop doctor` parallel-engine/multi-agent categories, MEDIUM)**
  — `src/uloop/readiness/score.py`. Added `_score_parallel_engine()`
  (checks the dispatcher module imports and `JobDispatcher`'s
  constructor/`run_graph_parallel` still match the signature production
  code uses) and `_score_multi_agent()` (counts `agent_defs/*.md` role
  files). Replaced the hardcoded `cats["resume"] = 5` with
  `_score_resume()`, which checks both `orchestration/store.py` and
  `memory/store.py` for real `harden_sqlite_engine` wiring. Covered by
  `tests/test_readiness.py` (7 tests), including a direct proof that the
  resume score varies (5/2/0) against three synthetic package layouts
  rather than being a constant.

- **Fix 4 (kill-mid-graph resume, MEDIUM)** — found a genuine bug while
  writing the required test, not just added coverage:
  `src/uloop/orchestration/dispatcher.py`, `reconcile_job()` and
  `reconcile_graph()`. `reconcile_graph()` previously only reconciled
  jobs at `WAITING_FOR_HOST`; a job killed mid-flight while at `RUNNING`
  (marked running before `engine.start()` returns, then the process
  dies) had no recovery path and would stay `RUNNING` forever, blocking
  dependents permanently. Fixed to also handle `RUNNING`: reconcile from
  the real run outcome if one was recorded, otherwise reset to `PLANNED`
  so it is safely re-dispatchable. Documented the caveat that this must
  not be called concurrently with a live `run_graph_parallel()` in the
  same process, since `RUNNING`-with-no-run-id is indistinguishable from
  "genuinely still executing." Covered by `tests/test_resume_after_kill.py`
  (4 tests): the 10-job/4-complete/2-interrupted/4-untouched scenario,
  idempotency of a second reconcile pass, re-dispatchability of a
  recovered job, and correct use of a real recorded outcome instead of a
  blind reset when one is available.

- **Fix 5 (merge-conflict reporting, LOW, test-only)** — no code change;
  the existing `dispatcher.merge_job()` failure-reason path was already
  sound. Added `tests/test_merge_conflict_reporting.py` (2 tests) proving
  it end-to-end with a **real** git conflict (two branches editing the
  same line of the same file, driven through `run_graph_parallel`): the
  conflicting job's `failure_reason` names the conflicting file
  (`README.md`), contains the word "conflict", is not a bare exit code
  or empty string, and the successfully-merged job's work is confirmed
  still present in the base branch afterward.
