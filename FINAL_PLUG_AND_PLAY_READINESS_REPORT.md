# Final Plug-and-Play Readiness Report

## 1. Final verdict

**NOT YET PLUG-AND-PLAY READY.**

The hardening in this pass is real, verified, and worth keeping. But
Steps 10 (real-host end-to-end validation) and 11 (Windows validation)
were not completed -- no Claude Code, Codex, or Gemini CLI is installed
in this sandbox, and this sandbox is Linux-only. Those two steps are the
actual acceptance test the spec defines, and they remain unverified.

## 2. Bugs found and fixed (root cause, not just symptom)

### Bug 1: subprocess adapter reported attempted=False, executed=False on successful runs
- **Root cause**: `SubprocessAdapter.execute()` constructed `HostResult(...)`
  without ever passing `attempted=`/`executed=`, so they silently kept
  their Pydantic-default `False` values even when `run_cmd` genuinely ran
  the command and returned a real exit code.
- **Affected file**: `src/uloop/hosts/subprocess_host.py`
- **Fix**: `attempted=True` whenever the OS was asked to start the
  process; `executed=True` unless the binary was never found (exit 127).
  Added `duration_seconds`, `timed_out` to the result.
- **Verified**: ran a real script through the adapter; confirmed both
  fields flipped from the previously-always-False state to True.

### Bug 2: orphaned processes on timeout (found while fixing Bug 1, more serious)
- **Root cause**: `asyncio.wait_for()` timing out cancels the *await*,
  not the underlying OS process. The child process kept running after
  Open Loop gave up waiting on it.
- **Affected file**: `src/uloop/hosts/util.py`
- **Fix**: added a live-process registry (`_LIVE_PROCESSES`) and a
  `_terminate()` helper (SIGTERM then SIGKILL on POSIX, `Process.terminate()`
  on Windows -- there is no softer stop signal for an arbitrary child on
  Windows) called on timeout and on `asyncio.CancelledError`.
- **Verified**: a script that wrote its own PID and slept 60s was
  provably still alive after the old timeout path returned; provably
  dead after the fix.

### Bug 3: SubprocessAdapter.cancel() was a complete no-op
- **Root cause**: `async def cancel(self, session_id): return None`.
- **Affected file**: `src/uloop/hosts/subprocess_host.py`
- **Fix**: now resolves the run_id from the session_id and calls
  `terminate_tracked_process()`.
- **Verified**: started a long-running process, called `cancel()`,
  confirmed the PID was dead afterward.

### Bug 4: naive command-template parsing broke paths with spaces
- **Root cause**: `rendered.split()` with no quote-awareness. Any path
  containing a space (routine on Windows: `C:\Program Files\...`) was
  silently split into multiple wrong arguments.
- **Affected file**: `src/uloop/hosts/subprocess_host.py`
- **Fix**: `shlex.split()`, with `posix=False` on Windows so backslash
  paths aren't mangled by shlex's own escape-character handling.
- **Verified**: a quoted path containing a space now parses as one
  argument and the command executes successfully; previously this class
  of path would fail with "file not found."

### Bug 5 (most serious): `loop clean --yes` did a blind, unconditional delete of every worktree
- **Root cause**: `clean_cmd` called `shutil.rmtree(root/".loop"/"worktrees")`
  directly -- no check for uncommitted changes, no check for whether a
  run was still active. This directly violated the project's own stated
  rule ("never blindly delete uncommitted user work") and was a real,
  standing data-loss risk for anyone who ran `loop clean` while a job had
  uncommitted work in its worktree.
- **Affected files**: `src/uloop/control/worktree.py`, `src/uloop/cli.py`
- **Fix**: `audit_worktrees()` / `safe_clean_worktrees()` classify each
  worktree as safe to remove only if it belongs to no active run AND has
  no uncommitted changes (`git status --porcelain`, with Open Loop's own
  `.loop-write-lock` bookkeeping file excluded from that check -- a
  sub-bug caught while writing the fix, since without that exclusion
  *every* worktree looked dirty and nothing would ever auto-clean).
  Anything not safe is reported with a reason, never deleted, unless the
  new explicit `--force` flag is passed (which still refuses to touch an
  active run's worktree).
- **Verified**: a batch of three worktrees (clean+stale, dirty+stale,
  active) cleaned correctly -- only the clean/stale one was removed; the
  dirty one's file and the active one's directory both survived, both
  reported by name with a specific reason.

## 3. Changes made

- `src/uloop/hosts/subprocess_host.py` -- attempted/executed/duration fix,
  real `cancel()`, shlex-based command parsing
- `src/uloop/hosts/util.py` -- process registry, `_terminate()`,
  `terminate_tracked_process()`, `terminate_all_tracked_processes()`,
  `run_cmd()` now kills on timeout/cancellation, accepts `run_id`, closes
  transports explicitly (fixed a real `PytestUnraisableExceptionWarning`
  surfaced while testing the timeout fix)
- `src/uloop/models.py` -- added `duration_seconds`, `timed_out`,
  `cancelled` to `HostResult`
- `src/uloop/sqlite_utils.py` (new) -- `harden_sqlite_engine()`: WAL mode
  + 30s busy timeout + synchronous=NORMAL
- `src/uloop/orchestration/store.py`, `src/uloop/memory/store.py` -- wired
  in the hardening above
- `src/uloop/control/worktree.py` -- `WorktreeStatus`, `audit_worktrees()`,
  `safe_clean_worktrees()`
- `src/uloop/cli.py` -- `clean_cmd` rewritten to use safe cleanup with
  clear reporting and an explicit, still-safety-gated `--force`
- `README.md` -- synced the multi-agent section, which previously claimed
  parallel execution and merge-back were "the next milestone" when Phase
  6 had already built both
- New tests: `tests/test_subprocess_host_fixes.py` (10),
  `tests/test_sqlite_hardening.py` (7), `tests/test_worktree_safety.py` (7)

## 4. Host compatibility

| Host | Status |
|---|---|
| Claude Code | **IMPLEMENTED BUT NOT ENVIRONMENT-VERIFIED** -- not installed/authenticated in this sandbox |
| Codex CLI | **IMPLEMENTED BUT NOT ENVIRONMENT-VERIFIED** -- same reason; adapter logic was verified earlier in this engagement via mocked subprocess calls, not a live CLI |
| Gemini CLI | **IMPLEMENTED BUT NOT ENVIRONMENT-VERIFIED** -- adapter's flag syntax WAS verified earlier in this engagement against a real installed `gemini-cli` 0.53.1 binary via npm, but that was preflight/auth diagnosis, not a full task-execution run |
| Generic subprocess | **VERIFIED** -- extensively, including all five bugs above |
| prompt_file | **VERIFIED** -- used as the deterministic test harness throughout this whole engagement |
| Other adapters (OpenCode, JCode, Goose, Aider, OpenHands) | unchanged this pass; status as documented in earlier phase reports (native-ready/experimental) |

No host adapter's real CLI-invocation path was touched in this pass
except the generic subprocess one -- Codex/Gemini classification logic
was hardened in earlier sessions, not this one.

## 5. Tests

**347 passed, 0 failed.** Coverage 76.05% (gate: 70%). `ruff check src
tests scripts`: clean. `python -m build`: succeeds. No test was deleted
or weakened to reach this result; 24 new tests were added this pass
(10 subprocess/orphan-process, 7 SQLite concurrency, 7 worktree safety).

## 6. Real-host tests

**None performed.** No Claude Code, Codex CLI, or Gemini CLI is
installed in this environment. Per the spec's own instruction to skip
and clearly report rather than fabricate, this is reported as skipped.

## 7. Windows readiness

**Audited via code reasoning, not verified on Windows.** Concretely
fixed: the space-in-path command-parsing bug (directly Windows-relevant)
and the SIGTERM-vs-`Process.terminate()` distinction in process
termination. Not run on an actual Windows machine -- this sandbox is
Linux only. PowerShell installer, file locking, and Windows-specific
SQLite behavior were not independently audited this pass.

## 8. Remaining limitations

- No real-host (Claude Code/Codex/Gemini) end-to-end smoke test
- No Windows execution of any kind
- `loop doctor` was not extended with a dedicated parallel-execution
  readiness category (reviewed; existing categories cover most of the
  spec's checklist, but not a specific "parallel engine" check)
- Resume/recovery under interruption (10 jobs, 4 done, 2 running, kill,
  resume) was not tested this pass
- Merge-failure recovery reporting (conflicting files, retry path) was
  built in Phase 6 but not re-audited against this spec's specific
  reporting requirements in this pass
- Broader security review items not reached: path traversal in worktree
  paths beyond what export/import already hardened, symlink handling in
  prompt files specifically, environment-variable leakage into logs
- SQLite hardening could not be proven against a reproduced pre-fix
  failure in this sandbox (see prior report) -- WAL is verifiably active
  and survives real concurrent load, but the specific "database is
  locked" failure mode was not reproduced here to prove the fix defeats it

## 9. Plug-and-play instructions (shortest path)

```
git clone <repo>
cd universal-loop
pip install -e .
loop doctor
loop start --goal "Make a small safe improvement to this project" --host codex
```

Authenticated CLI hosts (Codex, Gemini, Claude Code) are used directly
in `host_native` mode -- no separate provider API key is required or
read by Open Loop for these.

## 10. Release recommendation

**Do not release yet.** Fix quality in this pass is genuine -- five real
bugs found and fixed, each verified by reproducing the failure before
and the correct behavior after, not merely asserted. But the two most
important open items are exactly the ones a release decision hinges on:
does this actually work against a real Claude Code/Codex/Gemini install,
and does it actually work on Windows. Both remain unverified. Run this
against a real host on a real machine (ideally including Windows) before
shipping.
