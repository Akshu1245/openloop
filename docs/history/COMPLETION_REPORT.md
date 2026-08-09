# Universal Loop — Completion Report (updated)

This supersedes the previous COMPLETION_REPORT.md, which was written before
the repair-loop, skill-projection, and export/import work below and no
longer reflected the codebase.

## Scope note

This report covers **Universal Loop as a single-host engineering loop** —
the scope actually worked on across this engagement. It does not cover a
multi-agent "Loop Brain" / job-graph / specialized-agent-team / research /
SEO / AEO / security-orchestration platform. No such scope was ever
described earlier in this engagement; if that is the intended direction,
it needs its own spec and is a substantially separate project, not an
extension of the hardening work done here.

## Verified facts (clean venv, not the dev environment used to write the code)

- `pytest -q --cov=uloop --cov-fail-under=70`: **139 passed, 0 failed**,
  **74.46% coverage** (113 test *functions*; 139 *cases* once
  parametrization is expanded — both counts are correct, they measure
  different things)
- `ruff check src tests`: **0 errors**
- `python -m build`: succeeds; wheel installs and the CLI runs from a fresh
  venv with no dependency resolution issues, on Python 3.12
- Python 3.13 was not tested in this environment (not available here);
  `pyproject.toml` continues to declare 3.11/3.12 support only

## Work completed, by area

### 1. Core bug fixes (verified against real tooling, not assumed)
- `prompts/compiler.py` crash on non-empty `allowed_files` — fixed, regression-tested
- Gemini `waiting_for_host` misclassification — root-caused and fixed
  against a real installed `gemini-cli` 0.53.1, not mocked
- Codex had no failure classification (`quota_exhausted`,
  `authentication_required`, etc.) — added; **quota/auth hint phrasing is
  [Guessing]**, not verified against a live Codex quota failure, since no
  Codex CLI/credentials are available in this environment
- Anti-cheat deleted-test-file detection never fired on a real `git diff`
  (checked `dev/null` and the test path on the same line; they're never on
  the same line in real diff output) — fixed, verified against an actual
  `git diff` of a real deletion
- `readiness/score.py` computed the state-DB path but never checked it —
  fixed

### 2. CI / packaging
- `ruff check src tests || true` removed from CI; 144 pre-existing lint
  errors triaged and fixed (not suppressed) — two of them were real bugs
  (a dead no-op ternary in `codex_env.py`; the anti-cheat issue above)
- Coverage gate added (`--cov-fail-under=70`, set below current coverage
  with a small buffer, not inflated)
- `scripts/make_release_zip.py` — denylist-based release packaging (no
  git dependency; this checkout has no `.git`), verified to exclude all
  runtime state (`.loop/`, `__pycache__`, pytest tmp dirs, credentials)
- Placeholder repo URLs replaced with `REPLACE_WITH_OWNER` per instruction
  (no owner invented)

### 3. Repair loop (was previously unverified)
- Building a real, deterministic repair-loop test (iteration 1 fails ->
  repair prompt -> iteration 2 fixes -> completes) surfaced a genuine,
  previously-hidden bug: `LoopEngine.resume(host_done=True)` bypassed
  `_phase_execute()` -- the only place the iteration/budget counter ticks --
  and `BudgetGuard.iterations` was never seeded from the persisted
  `run.iteration`. Since real CLI usage creates a fresh process (and fresh
  `LoopEngine`) per `loop resume` call, **`max_iterations` enforcement was
  silently broken across process restarts for the realistic CLI usage
  pattern**, not just the repair-cycle path. Both fixed; two tests prove
  iteration count increments correctly, verification genuinely fails then
  genuinely passes, evidence from iteration 1 survives, and an unfixable
  goal terminates at `max_iterations` rather than looping forever.

### 4. Skill projection
- Real gap: `PreparedHostTask.env` was empty by default, so child host
  processes inherited the real `CODEX_HOME`/`GEMINI_HOME` and would see the
  user's full global skill set regardless of the pre-existing (already
  conservative) worktree-local projection, which the host never actually
  reads from. Built an isolated per-run host-home
  (`hosts/skill_projection.py`): copies only allowlisted auth/config files,
  writes only the task-selected skills (capped at 15, comfortably under the
  spec's <20), points the child process at it via env override, and cleans
  up on run termination. 8 tests.

### 5. Export/import security and portability
- No `loop export <run-id> --output run.zip` / `loop import run.zip`
  existed previously -- only an unrelated Krater-specific result handoff
  command shared the `export`/`import` names. Built from scratch:
  - `portability/safe_archive.py` -- safe ZIP extraction: rejects `../`,
    backslash traversal, absolute Unix paths, Windows drive paths, UNC
    paths, NUL bytes, symlink entries, writes-through-symlinked-directories,
    duplicate normalized paths, oversized files/archives, excessive file
    count, excessive path length/depth, compression-ratio zip bombs.
    Extracts one entry at a time with pre- and post-write containment
    checks -- never `ZipFile.extractall()` on untrusted input.
  - `portability/run_package.py` -- versioned manifest with SHA-256+size
    per file; atomic import (temp-dir staging, filesystem move only after
    full validation, DB write only after the filesystem move succeeds);
    duplicate-run policy (`reject` default / `rename` / `replace` requiring
    explicit approval); absolute-to-portable path conversion; imported runs
    forced to `PAUSED` with `requires_review=True`,
    `host_executed=False`, `pending_approval=None`, and env/command-shaped
    metadata keys stripped before the run is ever persisted.
  - `security/redaction.py` -- strengthened secret redaction (filename
    exclusion for `.env`/credentials/keys/tokens, plus content patterns for
    API keys, JWTs, PEM private key blocks, URL-embedded credentials,
    cookies, connection strings). **Not claimed as complete secret
    detection** -- pattern-based, reports what it scanned and matched.
  - Two real bugs found and fixed while building this (both now covered by
    regression tests): `import_run()` crashed on any run with no evidence
    directory yet (the common case for a freshly-started run); the
    secret-scan report was scanning already-redacted text, so it always
    came back empty.
  - CLI: `loop export <run-id> --output run.zip`,
    `loop import <zip> [--on-conflict reject|rename|replace] [--dry-run]`,
    `loop import-inspect <zip>`. The spec asked for `loop import inspect
    <zip>` as a nested subcommand; this hit a real, reproducible Click/Typer
    parsing conflict between a group callback's positional argument and
    subcommand dispatch, so it shipped as a flat `import-inspect` command
    instead -- functionally identical, disclosed rather than silently
    changed. The legacy `--host krater` export/import path is unchanged and
    still works (verified).
  - **Windows junction/reparse-point protection is implemented (the
    post-write containment check would catch a redirected write in
    principle) but is NOT integration-tested -- this environment is
    Linux-only.** Do not treat it as verified on Windows.
  - Audit logging of export/import operations (item 13 of that spec) was
    not built -- CLI output includes the relevant structured fields, but
    nothing is persisted to an append-only log yet.

## Honest status by area

| Area | Status |
|---|---|
| Prompt compilation | fixed, tested |
| Gemini native execution / classification | fixed, verified against real CLI |
| Codex native execution / classification | working but unverified against a live quota/auth failure |
| Anti-cheat | fixed, tested |
| CI lint/coverage enforcement | complete |
| Packaging / release zip | complete |
| Repair loop | fixed (real bug found), tested |
| Skill projection | complete, tested |
| Export/import safe extraction | complete, tested |
| Export/import atomicity and duplicate handling | complete, tested |
| Export/import secret redaction | best-effort, disclosed as such |
| Export/import Windows junction protection | implemented, NOT integration-tested |
| Export/import audit log | missing |
| Worktree isolation edge cases (concurrent runs, dirty parent, path spaces, stale locks) | not audited |
| Process security (arg injection, PowerShell quoting, output flooding, disk exhaustion) | not audited |
| SQLite concurrency (multi-process, corrupted DB, migrations) | not audited |
| Documentation (architecture, threat model, host matrix, troubleshooting) | not built |
| Multi-agent job engine / Loop Brain / specialized agent roles / research / SEO / AEO / security orchestration | **out of scope for this engagement -- not started, not spec'd here** |

## Commands to run locally

```powershell
pip install -e ".[dev]"
ruff check src tests
pytest -q --cov=uloop --cov-report=term-missing --cov-fail-under=70
python -m build
pip install dist/universal_loop-0.1.0-py3-none-any.whl
loop --help
loop export <run-id> --output test-run.zip
loop import-inspect test-run.zip
loop import test-run.zip --dry-run
python scripts/make_release_zip.py
```

## What I will not claim

I will not claim the multi-agent platform described in the last review is
built, partially built, or planned in this codebase -- it isn't, and I have
no spec for it beyond a list of feature names. I will not claim Windows
junction protection is integration-tested when it hasn't run on Windows.
I will not claim Codex's quota/auth classification is verified against a
real failure when it's pattern-matching I couldn't test live.
