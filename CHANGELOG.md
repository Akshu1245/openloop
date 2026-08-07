# Changelog

All notable changes to this project are documented in this file.

## 0.1.4 — 2026-08-07

### Added (discipline plane)

Andrej Karpathy's four LLM-coding principles, implemented as machine-checked controls instead of prose advice. No model call anywhere in this plane — the same diff and session note always produce the same report.

- **The charter** (`uloop/discipline/charter.py`) — four principles (think before coding, simplicity first, surgical changes, goal-driven execution), each with concrete checks and a named gate, injected into every bounded-execution prompt as a contract rather than a suggestion.
- **The declaration ledger** (`uloop/discipline/ledger.py`) — the host must end its session with parseable `ASSUMPTION:` / `AMBIGUITY:` / `TRADEOFF:` / `PUSHBACK:` / `OUT_OF_SCOPE:` lines. Silence on a non-trivial diff **fails** the gate: silence is an unmanaged assumption, not certainty. `ASSUMPTION: none` is an explicit, auditable claim. Every block is journalled to `.loop/discipline/DECLARATIONS.jsonl`.
- **Deterministic diff gates** (`uloop/discipline/gates.py`, `diffscan.py`) — size and new-abstraction budgets, speculative-code shapes (`for future use`, `just in case`), out-of-scope files against the task's `allowed_files`, orphaned comment deletions, and formatting-only churn. Scored 0–100 and written to `.loop/evidence/<run-id>/discipline.{json,md}`.
- **Autonomy-aware strictness** — advisory at L1/L2 (findings become run warnings); at L3, where nobody is watching, warnings become failures and a failed gate marks the verification failed, so the run cannot claim success. Budget overruns fail at every level.
- **Untracked-file diffs** — `collect_unified_diff()` appends untracked files as synthetic create hunks, since plain `git diff` omits exactly where an agent's new code lives.
- **`loop discipline` command group** — `charter`, `check` (non-zero exit on failure, CI-ready), `journal`.
- [docs/discipline.md](docs/discipline.md) and 11 unit tests covering parsing, each gate, strict promotion, scope claims and diff shapes. Engine integration is soft-fail: a malformed note can never take down a run that would otherwise verify.

## 0.1.3 — 2026-08-07

### Added (context engineering plane)

Two abstractions, both deterministic, both host-native — no second model API bill.

- **Context as a variable** (`uloop/context/variables.py`) — large artifacts (test logs, schema dumps, research output) are stored once in `.loop/context/vars/` and injected into prompts as `@ctx:name` **handles plus a one-line preview**, not as bytes. The host queries recursively with `loop context peek NAME --head/--tail/--lines A:B/--grep RE -C N`. Hard caps: 4 MB per artifact (truncated with an explicit marker, never silently), 32 KB per peek, coldest-first eviction via `loop context prune --budget-mb`. Names are validated against traversal and shell metacharacters.
- **Durable context files** (`uloop/context/files.py`) — project-local Markdown notes with front matter (`kind`, `scope`, `confidence`, `evidence`, `uses`) under `.loop/context/`. Selection is deterministic (confidence + scope match + goal keyword overlap), so the same goal always compiles the same prompt. Injected as data under a header instructing the host to trust its own observation over a stale note, and screened for prompt-injection shapes before use.
- **Evidence-gated self-improvement** (`uloop/context/learn.py`) — context edits are proposed **only from runs the deterministic verification plane passed**; a self-reported success produces zero proposals. Edits are append-only single bullets (≤400 chars, ≤3 per run), journalled to `.loop/context/JOURNAL.jsonl` with run id and evidence, auto-applied only at autonomy L3, and revertible with `loop context revert`. A repeated lesson raises confidence instead of duplicating a line. No model call happens anywhere in this path.
- **`loop context` command group** — `ls`, `put`, `peek`, `rm`, `prune`, `add`, `show`, `learn`, `journal`, `revert`.
- **Engine integration** — a context-selection phase before bounded execution and a learning phase during reporting, both **soft-fail**: a missing or malformed context file can never take down a run that would otherwise verify.
- [docs/context-engineering.md](docs/context-engineering.md) and 48 unit tests covering caps, traversal, determinism, injection screening, the evidence gate, provenance, and revert.

## 0.1.2 — 2026-08-07

### Fixed (readiness honesty)

- **Score inflation** — `compute_readiness` summed categories whose designed maxima exceeded 100 and then clipped with `min(100, total)`. A project with **zero** security tooling could still report 99/100 and pass the `l3_min_readiness` gate for unattended runs. The score is now normalized against an explicit `CATEGORY_WEIGHTS` table, and every category value is clamped to its own weight.
- **Install-layout path resolution** — `resume`, `parallel_engine`, `multi_agent`, `skills`, and `design_pipeline` checks resolved paths through `parents[3] / "src" / "uloop"`, which only exists in a source checkout. Installed wheels silently scored 0 on real features. Paths now resolve from the package directory, with repo-only checks (`README.md`, `tests/`) falling back to distribution metadata.
- **L3 security gate** — unattended autonomy is now withheld (with an explicit warning) unless at least one secret scanner is available, regardless of the numeric score.

### Added

- `CATEGORY_WEIGHTS` and `L3_MIN_SECURITY_SCORE` as public, inspectable constants.
- Regression tests covering weight normalization, the L3 security gate, and package-relative path resolution.
- Dependabot config and a feature-request issue template.

## 0.1.1 — 2026-08-07

### Fixed (Windows readiness + data-loss guards)

- **`StateStore` corruption** — reconstructed `memory/store.py` after a broken merge left an `IndentationError` that prevented the package from importing.
- **Pytest discovery** — verification now finds `pytest`/`ruff` next to `sys.executable` (venv Scripts) and falls back to `python -m pytest` when the console script is not on `PATH`.
- **Process lifecycle (Windows)** — `process_alive()` handles WinError 87/6; timeout/cancel uses `taskkill /T /F` for process trees; orphaned host children are killed on timeout.
- **Merge / worktree tests** — `.loop/` gitignore is ensured so open SQLite WAL files cannot block branch switches; `loop init` appends `.loop/` and `.loop-write-lock` to project `.gitignore`.
- **Worktree clean** — never deletes dirty trees or active runs without explicit force (active runs still protected).
- **Verifier output redaction** — secrets in test/lint output are redacted before evidence is written.
- **Kill-mid-graph resume** — `RUNNING` jobs with no live process are reconciled and re-dispatchable.
- **Hard graph cancel** — `loop jobs cancel-graph` cancels pending **and** running jobs and terminates tracked host processes.

### Hardened

- SQLite WAL + busy timeout on run state and jobs DB
- Safe run export/import (zip bomb / path traversal / secret redaction)
- Skill projection into isolated host homes
- Repair-loop iteration counter across process restarts

## 0.1.0 — 2026-08-04

- Initial open-source release
- Host-native control plane with prompt-file fallback
- Adapters: Claude Code, Codex, Gemini/Antigravity, OpenCode, JCode, Krater, Goose, Aider, OpenHands, ACP/MCP scaffolds
- Deterministic phase engine, worktrees, budgets, HITL, readiness score
- Design intelligence (VoltAgent catalogue as untrusted refs)
- Semgrep / Gitleaks / Trivy integration when available
- Multi-agent job graph, parallel dispatch, merge-back
- Research / SEO / AEO / security orchestration surfaces
- Typer CLI, tests, Docker, install scripts
